# silk.py : silkscreen reference texts placed so that the fab prints them (pcb-router silk). Plain python on the
# layout facts. A reference text is moved when it is off the board, over a solder mask opening (the fab clips it,
# KiCad: silk_over_copper) or over another part's silkscreen (silk_overlap). The new spot is the nearest of a ring
# of spots around the part's courtyard, at its own size or down to the minimum size, that is on the board (edge
# margin), clear of every mask opening on its side and of the other silkscreen, and, preferably, outside the other
# parts' courtyards. A text with no such spot is hidden, except on a user-facing part (connector, LED, button, test
# point), which is listed instead: it needs room made for its label. Hidden references of user-facing parts are
# shown again where they fit.
import math

from .quality import SILK as SILK_DEFAULTS, _box, _cpoly, _poly

DEFAULTS = {'edge_gap': 0.2, 'gap': 0.1, 'mask_gap': 0.05, 'hide': True, 'show_labels': True, 'reach': 3.0, 'step': 0.25}


def _settings(cfg):
    S = (cfg or {}).get('layout_rules') or {}
    s = dict(SILK_DEFAULTS, **(S.get('silk') if isinstance(S.get('silk'), dict) else {}))
    return dict(DEFAULTS, **s)


def text_box(x, y, txt, h, stroke, angle):
    """the box of a KiCad stroke-font text centred at x, y (about 0.8 h per character)"""
    w = max(len(txt), 1) * h * 0.8 + stroke
    hh = h + stroke
    if round(angle) % 180 == 90:
        w, hh = hh, w
    return [x - w / 2, y - hh / 2, x + w / 2, y + hh / 2]


def _obstacles(facts, C, ref, side, placed):
    """(mask openings, other silkscreen, other courtyards) on a side, as shapely geometries"""
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    mask = [_box(b).buffer(C['mask_gap']) for p in facts['pads'] for s, b in p.get('mask', []) if s == side]
    silk = []
    for sh in facts.get('silk_shapes', []):           # its own part's lines too: KiCad flags a text over them
        if sh['side'] != side:
            continue
        silk.append(LineString([sh['a'], sh['b']]).buffer(sh['w'] / 2 + C['gap']) if sh['k'] == 'seg' and sh['a'] != sh['b']
                    else _box(sh.get('bbox') or sh['a'] + sh['a']).buffer(C['gap']))
    for t in facts.get('silk', []):
        if t['side'] == side and t['ref'] != ref:
            silk.append(_box(t['bbox']).buffer(C['gap']))
    silk += [_box(b).buffer(C['gap']) for (s, r), b in placed.items() if s == side and r != ref]
    crt = [_cpoly(f) for f in facts['footprints'] if f['side'] == side and f['ref'] != ref]
    return unary_union(mask), unary_union(silk), unary_union(crt)


def plan(facts, cfg=None):
    """{'moves': [{ref, x, y, h, stroke, angle, visible, why}], 'hidden': [...], 'no_room': [...]}"""
    from .quality import check_silk, SILK as SD
    import re
    C = _settings(cfg)
    board = _poly(facts.get('outline') or [])
    inner = board.buffer(-C['edge_gap']) if not board.is_empty else board
    res = {'moves': [], 'hidden': [], 'no_room': [], 'shown': []}
    out = {'flags': []}
    check_silk(facts, dict(SD, **{k: C[k] for k in SD if k in C}), out)
    bad = {}
    for f in out['flags']:
        if f.get('ref') and f.get('kind') == 'reference':
            bad.setdefault(f['ref'], []).append(f['text'])
    unlabelled = set((out.get('silk') or {}).get('unlabelled', []))
    rx = re.compile(C['label_refs']) if C.get('label_refs') else None
    fx = re.compile(C['label_footprints']) if C.get('label_footprints') else None
    facing = lambda f: bool((rx and rx.search(f['ref'])) or (fx and fx.search(f.get('fpid', ''))))
    placed = {}
    for t in facts.get('silk', []):
        placed[(t['side'], t['ref'] or '')] = t['bbox']
    todo = []
    shown = {t['ref'] for t in facts.get('silk', []) if t.get('kind') == 'reference'}
    for f in facts['footprints']:
        rt = f.get('ref_text')
        if not rt:
            continue
        if rt.get('side') and rt['visible'] and f['ref'] in bad:
            todo.append((f, 'move'))
        elif f['ref'] not in shown and C['show_labels'] and facing(f) and f['ref'] in unlabelled:
            rt = f['ref_text'] = dict(rt, side=f['side'], h=max(rt['h'], C['min_height']),
                                      stroke=max(rt['stroke'], C['min_stroke']))
            todo.append((f, 'show'))
    for f, why in todo:
        rt = f['ref_text']
        side = rt['side']
        placed.pop((side, f['ref']), None)
        mask, silk, crt = _obstacles(facts, C, f['ref'], side, placed)
        best = _spot(f, rt, C, inner, mask, silk, crt)
        if best:
            x, y, h, ang, tier, bx = best
            stroke = min(rt['stroke'], h * 0.15) if h < rt['h'] else rt['stroke']
            stroke = max(stroke, C['min_stroke'])
            res['moves' if why == 'move' else 'shown'].append(
                dict({'ref': f['ref'], 'x': round(x, 3), 'y': round(y, 3), 'h': h, 'stroke': round(stroke, 3), 'angle': ang,
                      'visible': True, 'why': '; '.join(bad.get(f['ref'], [])) or 'user-facing part with no label',
                      'over_parts': tier > 0}, **({'layer': 'F.SilkS' if side == 'F' else 'B.SilkS'} if why == 'show' else {})))
            placed[(side, f['ref'])] = bx
        elif facing(f):
            res['no_room'].append({'ref': f['ref'], 'why': '; '.join(bad.get(f['ref'], [])) or 'no label'})
            if rt['visible']:
                placed[(side, f['ref'])] = rt['bbox']
        elif C['hide'] and rt['visible']:
            res['hidden'].append({'ref': f['ref'], 'visible': False, 'why': '; '.join(bad.get(f['ref'], []))})
    res['clip'] = clip_lines(facts, C) if C.get('clip', True) else []
    return res


def clip_lines(facts, C):
    """footprint silkscreen lines cut back from the solder mask openings on their side (KiCad: silk_over_copper)
    and from the silkscreen of larger parts (silk_overlap): [{id, ref, pieces: [[a, b], ...]}]; no pieces: the
    line goes. Only straight lines are cut; arcs, circles and polygons are left as they are"""
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    from shapely import STRtree
    area = {f['ref']: _cpoly(f).area for f in facts['footprints']}
    mask = {s: [] for s in 'FB'}
    for p in facts['pads']:
        for s, b in p.get('mask', []):
            mask[s].append(_box(b))
    shapes = [sh for sh in facts.get('silk_shapes', []) if sh.get('ref')]
    geo = [LineString([sh['a'], sh['b']]).buffer(sh['w'] / 2) if sh['k'] == 'seg' and sh['a'] != sh['b']
           else _box(sh.get('bbox') or sh['a'] + sh['a']) for sh in shapes]
    trees = {s: STRtree(m) if m else None for s, m in mask.items()}
    stree = STRtree(geo) if geo else None
    out = []
    for i, sh in enumerate(shapes):
        if sh['k'] != 'seg' or not sh.get('id'):
            continue
        side = sh['side']
        cut = []
        g = geo[i]
        if trees[side] is not None:
            cut += [mask[side][j].buffer(sh['w'] / 2 + C['mask_gap']) for j in trees[side].query(g, 'intersects')]
        if stree is not None:
            for j in stree.query(g, 'intersects'):
                o = shapes[int(j)]
                if o['side'] == side and o['ref'] != sh['ref'] and (area.get(o['ref'], 0), o['ref']) > (area.get(sh['ref'], 0), sh['ref']):
                    cut.append(geo[int(j)].buffer(sh['w'] / 2 + C['gap'] / 2))
        if not cut:
            continue
        line = LineString([sh['a'], sh['b']])
        rest = line.difference(unary_union(cut))
        if abs(rest.length - line.length) < 1e-4:
            continue
        pieces = [list(map(list, p.coords))[::len(p.coords) - 1] for p in getattr(rest, 'geoms', [rest])
                  if not p.is_empty and p.length >= max(2 * sh['w'], 0.2)]
        out.append({'id': sh['id'], 'ref': sh['ref'], 'pieces': [[[round(v, 4) for v in a], [round(v, 4) for v in b]] for a, b in pieces]})
    return out


def _spot(f, rt, C, inner, mask, silk, crt):
    """the nearest good spot for a reference text: (x, y, h, angle, tier, box), tier 0 clear of other parts'
    courtyards, 1 over them"""
    c = _cpoly(f)
    x0, y0, x1, y1 = c.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    txt = f['ref']
    sizes = [rt['h']] + ([C['min_height']] if C['min_height'] < rt['h'] - 1e-6 else [])
    best = None
    for h in sizes:
        for ang in (0, 90):
            w = text_box(0, 0, txt, h, rt['stroke'], ang)
            hw, hh = (w[2] - w[0]) / 2, (w[3] - w[1]) / 2
            d = 0.0
            while d <= C['reach'] + 1e-9:
                cands = [(cx, y0 - C['gap'] - hh - d), (cx, y1 + C['gap'] + hh + d),
                         (x0 - C['gap'] - hw - d, cy), (x1 + C['gap'] + hw + d, cy)]
                for x, y in cands:
                    bx = text_box(x, y, txt, h, rt['stroke'], ang)
                    g = _box(bx)
                    if not inner.contains(g) or g.intersects(mask) or g.intersects(silk):
                        continue
                    tier = 1 if g.intersects(crt) else 0
                    cost = (tier, h != rt['h'], ang != round(rt.get('angle') or 0) % 180, math.hypot(x - cx, y - cy))
                    if best is None or cost < best[0]:
                        best = (cost, (x, y, h, ang, tier, bx))
                if best and best[0][0] == 0:
                    break
                d += C['step']
            if best and best[0][0] == 0 and not best[0][1]:
                return best[1]
    return best[1] if best else None
