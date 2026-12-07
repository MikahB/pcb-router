# hygiene.py : copper and assembly hygiene checks on the layout facts (route.json "layout_rules"), next to quality.py:
#
#   slivers      pours that break into small or thin pieces after the fill, and pieces held by a single via
#   via_in_pad   vias in pads: only BGA balls, exposed / thermal pads and RF ground pads want one, the rest a dog-bone;
#                and the fab has to fill and cap them (JLC does so by default from 6 layers)
#   via_pad      vias closer to a pad of another net than a preferred gap (the DRC minimum passes, the assembler
#                and the board house would rather have more)
#   geometry     T-junctions in the middle of a segment, angles that are not a multiple of 45 degrees, arcs, acute
#                angles (acid traps), collinear segments that could be one
#   assembly     fiducials, and paste on exposed pads (one opening over a large pad floats the part)
# All plain python on the facts (edit_kicad.py layout_facts), so the tests use synthetic boards.
import math
import re

from .quality import _flag, _short, _list, _box, _poly, _pad_geom, copper_pads, FIDUCIAL

SLIVERS = {'min_area': 1.0, 'min_width': 0.3, 'min_vias': 2, 'nets': None, 'layers': None, 'max_list': 20}
VIA_IN_PAD = {'bga_pitch': 1.0, 'exposed_area': 1.0, 'exposed_ratio': 3.0, 'rf_ground': True, 'allow_refs': [],
              'overlap': 0.25, 'max_list': 10}
VIA_PAD = {'gap': 0.15, 'risk': 0.12, 'max_list': 20}
GEOMETRY = {'t_junctions': True, 'angles': True, 'arcs': True, 'acute': 90.0, 'collinear': True, 'angle_tol': 1.0,
            'min_len': 0.05, 'max_list': 10}
ASSEMBLY = {'fiducials': 2, 'paste_area': 4.0, 'paste_max': 0.8, 'skip_refs': []}
DEFAULTS = {'slivers': SLIVERS, 'via_in_pad': VIA_IN_PAD, 'via_pad': VIA_PAD, 'geometry': GEOMETRY, 'assembly': ASSEMBLY}
# fab houses that fill and cap vias without asking, from this many copper layers
FILLED_BY_DEFAULT = {'jlc': 6, 'jlcpcb': 6}


def check(facts, S, cls, out):
    if S.get('slivers'):
        check_slivers(facts, S['slivers'], S, out)
    if S.get('via_in_pad'):
        check_via_in_pad(facts, S['via_in_pad'], S, cls, out)
    if S.get('via_pad'):
        check_via_pad(facts, S['via_pad'], out)
    if S.get('geometry'):
        check_geometry(facts, S['geometry'], out)
    if S.get('assembly'):
        check_assembly(facts, S['assembly'], out)


def _sel(v):
    return [re.compile(r) for r in _list(v)] if v else None


def _match(rx, s):
    return rx is None or any(r.search(s) for r in rx)


# --- pour slivers ---------------------------------------------------------------------------------------------------

def pour_pieces(facts, nets=None, layers=None):
    """{(net, layer): [polygon, ...]} the filled pieces of every pour, zones of one net and layer merged"""
    from shapely.ops import unary_union
    by = {}
    for z in facts.get('zones', []):
        if not z.get('fill') or not _match(nets, z['net']) or not _match(layers, z['layer']):
            continue
        g = _poly(z['fill'])
        if not g.is_empty:
            by.setdefault((z['net'], z['layer']), []).append(g)
    out = {}
    for k, gs in by.items():
        u = unary_union(gs)
        out[k] = list(getattr(u, 'geoms', [u]))
    return out


def _held(nv, held):
    v = '%d via%s' % (nv, '' if nv == 1 else 's') if nv else ''
    return ' and '.join(x for x in (v, 'a pad or track' if held else '') if x) or 'nothing'


def check_slivers(facts, C, S, out):
    """pieces of a pour smaller than min_area, or nowhere wider than min_width: remove them (a keep-out, a larger
    minimum width on the zone) or join them; pieces held by fewer than min_vias vias and nothing else (no pad,
    no track): stitch them with more vias, or don't pour there"""
    from shapely import STRtree
    from shapely.geometry import Point, LineString
    res = out.setdefault('slivers', {'layers': {}, 'small': [], 'single': []})
    pieces = pour_pieces(facts, _sel(C.get('nets')), _sel(C.get('layers')))
    vias, pads, tracks = {}, {}, {}
    for v in facts.get('vias', []):
        vias.setdefault(v['net'], []).append(Point(v['x'], v['y']))
    for p in facts.get('pads', []):
        for L in p.get('layers') or []:
            pads.setdefault((p['net'], L), []).append(_pad_geom(p))
    for t in facts.get('tracks', []):
        tracks.setdefault((t['net'], t['layer']), []).append(
            LineString([t['a'], t['b']]).buffer(t['w'] / 2) if t['a'] != t['b'] else Point(t['a']).buffer(t['w'] / 2))
    nsmall = nsingle = 0
    for (net, L), gs in sorted(pieces.items()):
        tree_v = STRtree(vias.get(net, [])) if vias.get(net) else None
        own = pads.get((net, L), []) + tracks.get((net, L), [])
        tree_o = STRtree(own) if own else None
        rec = res['layers'].setdefault('%s %s' % (_short(net), L), {'pieces': len(gs), 'small': 0, 'single': 0})
        for g in gs:
            nv = len(tree_v.query(g, 'contains')) if tree_v is not None else 0
            held = tree_o is not None and len(tree_o.query(g, 'intersects')) > 0
            c = g.representative_point()
            thin = g.buffer(-C['min_width'] / 2).is_empty
            if g.area < C['min_area'] or thin:
                rec['small'] += 1; nsmall += 1
                item = {'net': net, 'layer': L, 'at': [round(c.x, 2), round(c.y, 2)], 'area': round(g.area, 3),
                        'thin': thin, 'vias': nv, 'held': held}
                res['small'].append(item)
                if len(res['small']) <= C['max_list']:
                    _flag(out, 'slivers', 'warning', '%s %s: a %.2f mm2 piece of pour%s, held by %s: remove it (a keep-out, '
                          'or a minimum width of %.2f mm on the zone) or join it to the rest' % (
                              _short(net), L, g.area, ' nowhere %.2f mm wide' % C['min_width'] if thin else '',
                              _held(nv, held), C['min_width']),
                          (c.x, c.y), net=net, layer=L)
            elif 1 <= nv < C['min_vias'] and not held:      # (no via and nothing else: an island, KiCad's to remove)
                rec['single'] += 1; nsingle += 1
                res['single'].append({'net': net, 'layer': L, 'at': [round(c.x, 2), round(c.y, 2)], 'area': round(g.area, 3),
                                      'vias': nv})
                if len(res['single']) <= C['max_list']:
                    _flag(out, 'slivers', 'warning', '%s %s: a %.1f mm2 piece of pour held by %d via%s only: stitch it with at '
                          'least %d, or don\'t pour there' % (_short(net), L, g.area, nv, '' if nv == 1 else 's', C['min_vias']),
                          (c.x, c.y), net=net, layer=L)
    more = max(0, nsmall - C['max_list']) + max(0, nsingle - C['max_list'])
    if more:
        _flag(out, 'slivers', 'warning', '%d more pour pieces too small or held by too few vias (pcb-router layout-check '
              '--json lists them all)' % more)


# --- vias in pads ---------------------------------------------------------------------------------------------------

def _area_array(f, pads):
    """an area-array part (BGA, CSP): many pads named by row letter and column number, or a BGA-like footprint name"""
    if re.search(r'(?i)(BGA|CSP|WLP)', f.get('fpid', '')):
        return True
    named = [p for p in pads if re.fullmatch(r'[A-Z]{1,2}\d{1,2}', str(p['n']))]
    return len(pads) >= 9 and len(named) >= 0.8 * len(pads)


def _pitch(pads):
    import numpy as np
    if len(pads) < 2:
        return None
    xy = np.array([[p['x'], p['y']] for p in pads])
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    d[d == 0] = np.inf
    return float(d.min())


def _exposed(p, pads, C):
    """the large pad in the middle of a QFN / QFP / DFN / power part (also named EP or 0)"""
    g = _pad_geom(p)
    if str(p['n']).upper() in ('EP', 'PAD', 'TAB') and g.area >= 0.5:
        return True
    if len(pads) < 3 or g.area < C['exposed_area']:
        return False
    areas = sorted(_pad_geom(q).area for q in pads)
    med = areas[len(areas) // 2]
    return g.area >= C['exposed_ratio'] * med and g.area >= areas[-1] - 1e-9


def via_pad_hits(facts, C):
    """[(via, pad)]: vias that sit in a copper pad of their net (overlap at least C['overlap'] of the via)"""
    from shapely import STRtree
    from shapely.geometry import Point
    pads = copper_pads(facts)
    geo = [_pad_geom(p) for p in pads]
    tree = STRtree(geo)
    out = []
    for v in facts.get('vias', []):
        d = Point(v['x'], v['y']).buffer(v['r'], 16)
        for j in tree.query(d, 'intersects'):
            p = pads[int(j)]
            if p['net'] == v['net'] and p['net'] and d.intersection(geo[int(j)]).area >= C['overlap'] * d.area:
                out.append((v, p)); break
    return out


def fab_fills_vias(fab, layers):
    """(True / False / None for unknown, why): does the fab order fill and cap vias"""
    fab = fab or {}
    if fab.get('filled_vias') is not None:
        return bool(fab['filled_vias']), 'fab.filled_vias is %s' % ('true' if fab['filled_vias'] else 'false')
    house = str(fab.get('house') or '').lower()
    if house in FILLED_BY_DEFAULT:
        if layers >= FILLED_BY_DEFAULT[house]:
            return True, '%s fills and caps vias by default on %d+ layers' % (house.upper(), FILLED_BY_DEFAULT[house])
        return False, '%s fills and caps vias only from %d layers; this board has %d (a paid option below)' % (
            house.upper(), FILLED_BY_DEFAULT[house], layers)
    return None, 'no fab profile says the vias are filled and capped (fab.house, fab.filled_vias)'


def check_via_in_pad(facts, C, S, cls, out):
    """vias in pads where a dog-bone would do: only BGA balls, exposed / thermal pads and (rf_ground) ground pads of
    RF parts want one. And every via in a pad needs filled and capped vias at the fab"""
    rf = re.compile(S.get('rf_classes') or r'$^')
    gnd = re.compile(S.get('ground') or r'$^')
    by_ref = {}
    for p in facts['pads']:
        by_ref.setdefault(p['ref'], []).append(p)
    fps = {f['ref']: f for f in facts['footprints']}
    allow = _sel(C.get('allow_refs'))
    hits = via_pad_hits(facts, C)
    res = out.setdefault('via_in_pad', {'total': len(hits), 'ok': {}, 'bad': {}})
    bad = {}
    for v, p in hits:
        f = fps.get(p['ref'], {'fpid': '', 'ref': p['ref']})
        pads = [q for q in by_ref.get(p['ref'], []) if q.get('layers', True)]
        why = None
        if _area_array(f, pads) and (_pitch(pads) or 99) <= C['bga_pitch'] + 1e-6:
            why = 'BGA ball'
        elif _exposed(p, pads, C):
            why = 'exposed pad'
        elif C.get('rf_ground') and gnd.search(p['net']) and any(rf.fullmatch(cls(q['net'])) for q in pads if q['net']):
            why = 'RF ground pad'
        elif allow is not None and _match(allow, p['ref']):
            why = 'allowed'
        if why:
            res['ok'][why] = res['ok'].get(why, 0) + 1
        else:
            bad.setdefault(p['ref'], []).append(p)
    for k, (ref, ps) in enumerate(sorted(bad.items())):
        names = sorted({'%s (%s)' % (q['n'], _short(q['net'])) for q in ps})
        res['bad'][ref] = names
        if k == C['max_list']:
            rest = sorted(bad)[k:]
            _flag(out, 'via_in_pad', 'warning', '%d more parts with a via in a pad where a dog-bone would do: %s' % (
                len(rest), ', '.join(rest)), impact='assembly risk')
        if k >= C['max_list']:
            continue
        _flag(out, 'via_in_pad', 'warning', '%s: a via in pad %s: use a short dog-bone (via-in-pad only on BGA balls, exposed '
              'pads and RF ground pads)' % (ref, ', '.join(names)), (ps[0]['x'], ps[0]['y']), ref=ref, impact='assembly risk')
    if hits:
        ok, why = fab_fills_vias(S.get('fab'), len(facts.get('layers') or []))
        res['filled'] = ok; res['fab'] = why
        if not ok:
            _flag(out, 'via_in_pad', 'warning', '%d vias in pads need filled and capped vias in the fab order: %s' % (len(hits), why),
                  impact='blocks manufacture' if ok is False else 'assembly risk')


# --- via to pad margin ----------------------------------------------------------------------------------------------

def check_via_pad(facts, C, out):
    """vias closer than gap to a copper pad of another net (the DRC minimum passes; this is the margin the board house
    and the assembler would like). Listed closest first"""
    from shapely import STRtree
    from shapely.geometry import Point
    pads = copper_pads(facts)
    geo = [_pad_geom(p) for p in pads]
    tree = STRtree(geo)
    close = []
    for v in facts.get('vias', []):
        d = Point(v['x'], v['y']).buffer(v['r'], 16)
        best = None
        for j in tree.query(d.buffer(C['gap']), 'intersects'):
            p = pads[int(j)]
            if p['net'] == v['net'] and p['net']:
                continue
            g = d.distance(geo[int(j)])
            if g < C['gap'] - 1e-6 and (best is None or g < best[0]):
                best = (g, p)
        if best:
            close.append((round(best[0], 3), v, best[1]))
    close.sort(key=lambda x: x[0])
    out['via_pad'] = [{'gap': g, 'via': [v['x'], v['y']], 'via_net': v['net'], 'pad': '%s.%s' % (p['ref'], p['n']),
                       'pad_net': p['net']} for g, v, p in close]
    for g, v, p in close[:C['max_list']]:
        _flag(out, 'via_pad', 'warning', 'via of %s %.3f mm from pad %s.%s (%s); the preferred gap is %.2f mm' % (
            _short(v['net']), g, p['ref'], p['n'], _short(p['net']) or 'no net', C['gap']), (v['x'], v['y']),
            impact='assembly risk' if g < C['risk'] else 'review')
    if len(close) > C['max_list']:
        _flag(out, 'via_pad', 'warning', '%d more vias closer than %.2f mm to a pad of another net' % (
            len(close) - C['max_list'], C['gap']))


# --- geometry -------------------------------------------------------------------------------------------------------

def _ang(a, b):
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def geometry_issues(facts, C):
    """{'t_junction': [...], 'angle': [...], 'arc': [...], 'acute': [...], 'collinear': [...]}, each [{'net', 'layer',
    'at'}]: per net and layer, from the track segments"""
    from shapely import STRtree
    from shapely.geometry import Point, LineString
    out = {'t_junction': [], 'angle': [], 'arc': [], 'acute': [], 'collinear': []}
    stops = {}
    for v in facts.get('vias', []):
        stops.setdefault(v['net'], []).append(Point(v['x'], v['y']).buffer(v['r']))
    for p in facts.get('pads', []):
        stops.setdefault(p['net'], []).append(_pad_geom(p))
    stree = {n: STRtree(g) for n, g in stops.items()}

    def at_stop(net, pt):
        t = stree.get(net)
        return t is not None and len(t.query(Point(pt), 'intersects')) > 0
    by = {}
    arcs = set()
    for t in facts.get('tracks', []):
        if t.get('arc'):
            arcs.add((t['net'], t['layer'], t.get('id')))
            continue
        if t['a'] != t['b']:
            by.setdefault((t['net'], t['layer']), []).append(t)
    seen_arc = set()
    for t in facts.get('tracks', []):
        k = (t['net'], t['layer'], t.get('id'))
        if t.get('arc') and k not in seen_arc:
            seen_arc.add(k); out['arc'].append({'net': t['net'], 'layer': t['layer'], 'at': t['a']})
    tol = C['angle_tol']
    for (net, L), ts in by.items():
        lines = [LineString([t['a'], t['b']]) for t in ts]
        tree = STRtree(lines)
        ends = {}
        for i, t in enumerate(ts):
            ln = math.hypot(t['b'][0] - t['a'][0], t['b'][1] - t['a'][1])
            a = _ang(t['a'], t['b']) % 45
            if ln >= C['min_len'] and min(a, 45 - a) > tol and not (at_stop(net, t['a']) and at_stop(net, t['b'])):
                out['angle'].append({'net': net, 'layer': L, 'at': t['a']})
            for e in ('a', 'b'):
                ends.setdefault((round(t[e][0], 3), round(t[e][1], 3)), []).append((i, e))
        for pt, js in ends.items():
            if at_stop(net, pt):
                continue
            P = Point(pt)
            # a T-junction: this end lands in the middle of another segment
            for j in tree.query(P.buffer(0.002), 'intersects'):
                j = int(j)
                if any(j == i for i, _ in js):
                    continue
                s = ts[j]
                if min(math.hypot(pt[0] - s['a'][0], pt[1] - s['a'][1]), math.hypot(pt[0] - s['b'][0], pt[1] - s['b'][1])) > 0.002:
                    out['t_junction'].append({'net': net, 'layer': L, 'at': list(pt)})
                    break
            if len(js) == 2:
                (i, e), (j, f) = js
                ti, tj = ts[i], ts[j]
                oi = ti['b' if e == 'a' else 'a']; oj = tj['b' if f == 'a' else 'a']
                a1 = _ang(pt, oi); a2 = _ang(pt, oj)
                d = abs((a1 - a2 + 180) % 360 - 180)        # the angle between the two legs at the joint
                if d < C['acute'] - tol:
                    out['acute'].append({'net': net, 'layer': L, 'at': list(pt), 'angle': round(d, 1)})
                elif abs(d - 180) <= tol and abs(ti['w'] - tj['w']) < 1e-4:
                    out['collinear'].append({'net': net, 'layer': L, 'at': list(pt)})
    return out


NAMES = {'t_junction': ('t_junctions', 'T-junctions in the middle of a segment (branch at a pad or via instead)'),
         'angle': ('angles', 'segments at an angle that is not a multiple of 45 degrees'),
         'arc': ('arcs', 'arcs (a 45 degree step fits where a straight route does)'),
         'acute': ('acute', 'joints sharper than %g degrees (acid traps)'),
         'collinear': ('collinear', 'collinear segments that could be one (pcb-router stubs merges them)')}


def check_geometry(facts, C, out):
    g = geometry_issues(facts, C)
    out['geometry'] = {k: len(v) for k, v in g.items()}
    out['geometry_items'] = g
    for k, (opt, text) in NAMES.items():
        if not C.get(opt) or not g[k]:
            continue
        nets = sorted({_short(x['net']) for x in g[k]})
        _flag(out, 'geometry', 'warning', '%d %s: %s%s' % (
            len(g[k]), text % C['acute'] if '%' in text else text, ', '.join(nets[:C['max_list']]),
            ' and %d more nets' % (len(nets) - C['max_list']) if len(nets) > C['max_list'] else ''), g[k][0]['at'], kind=k)


# --- assembly -------------------------------------------------------------------------------------------------------

def check_assembly(facts, C, out):
    """fiducials: at least `fiducials` on each side that has SMD parts (global fiducials for the pick and place);
    exposed pads larger than paste_area with one paste opening over more than paste_max of the pad (the part
    floats and shorts): split the paste into windowpanes"""
    skip = _sel(C.get('skip_refs'))
    fps = facts['footprints']
    res = out.setdefault('assembly', {'fiducials': {}, 'paste': []})
    fid = [f for f in fps if FIDUCIAL.search(f.get('fpid', '')) or re.match(r'FID\d', f['ref'])]
    smd_sides = {}
    for p in facts['pads']:
        if p.get('layers') and not p.get('through'):
            smd_sides.setdefault(p['ref'], set()).add('B' if p['layers'] == [facts['layers'][-1]] else 'F')
    sides = {s for v in smd_sides.values() for s in v}
    for s in sorted(sides):
        n = sum(1 for f in fid if f['side'] == s)
        res['fiducials'][s] = n
        if n < C['fiducials']:
            _flag(out, 'assembly', 'warning', '%s side: %d fiducial%s, the pick and place wants at least %d (3 in an L is best)' % (
                'top' if s == 'F' else 'bottom', n, '' if n == 1 else 's', C['fiducials']), impact='assembly risk')
    by_ref = {}
    for p in facts['pads']:
        by_ref.setdefault(p['ref'], []).append(p)
    for ref, pads in by_ref.items():
        if skip and _match(skip, ref):
            continue
        cu = [p for p in pads if p.get('layers')]
        for p in cu:
            g = _pad_geom(p)
            if g.area < C['paste_area'] or not p.get('paste'):
                continue
            # the paste over this pad: its own opening, plus paste-only pads (windowpanes) on top of it
            own = p['paste'].get('area', 0.0)
            panes = [q for q in pads if not q.get('layers') and q.get('paste') and _pad_geom(q).intersects(g)]
            area = own + sum(q['paste'].get('area', 0.0) for q in panes)
            share = area / g.area
            res['paste'].append({'pad': '%s.%s' % (ref, p['n']), 'area': round(g.area, 2), 'paste': round(share, 2),
                                 'openings': (1 if own else 0) + len(panes)})
            if share > C['paste_max'] and len(panes) + (1 if own else 0) <= 1:
                _flag(out, 'assembly', 'warning', '%s.%s: one paste opening over %.0f %% of a %.1f mm2 exposed pad: split it into '
                      'windowpanes (50-80 %%) so the part does not float' % (ref, p['n'], 100 * share, g.area),
                      (p['x'], p['y']), ref=ref, impact='assembly risk')


# --- the assembly DFM report ----------------------------------------------------------------------------------------
# What an assembler would flag, from the same rules: pad gaps between parts, vias near or in pads, tall parts at
# connectors, missing courtyards, fiducials, paste on exposed pads; grouped by impact

DFM_RULES = ('courtyard', 'mating', 'via_pad', 'via_in_pad', 'assembly')
DFM_KINDS = {'pad_gap', 'courtyard', 'mating', 'via_pad', 'via_in_pad', 'assembly'}


def dfm(facts, cfg=None):
    """{'flags': [...], 'groups': {impact: [flag]}, ...}: the assembly side of layout-check"""
    from . import layoutrules, quality
    S = layoutrules.settings(cfg) or layoutrules.settings({})
    S = dict(S)
    for k in list(DEFAULTS) + list(quality.DEFAULTS):
        if k not in DFM_RULES:
            S[k] = False
    for k in DFM_RULES:                 # on in the DFM report even where the layout rules turn them off
        if not S.get(k):
            S[k] = dict(DEFAULTS.get(k) or quality.DEFAULTS.get(k))
    S['fab'] = (cfg or {}).get('fab') or {}
    nc = facts.get('netclass', {})
    cls = lambda n: nc.get(n, 'Default')
    out = {'flags': []}
    quality.check(facts, S, cls, out)
    check(facts, S, cls, out)
    for f in out['flags']:
        if f['rule'] == 'courtyard' and 'no courtyard' in f['text']:
            f['impact'] = 'assembly risk'
        f['impact'] = quality.impact(f)
    out['groups'] = {k: [f for f in out['flags'] if f['impact'] == k] for k in quality.IMPACTS}
    return out


def dfm_lines(res):
    from .quality import IMPACTS, IMPACT_NAMES
    L = ['Assembly DFM: %s.' % ', '.join('%s %d' % (IMPACT_NAMES[k].lower(), len(res['groups'][k])) for k in IMPACTS)]
    a = res.get('assembly') or {}
    if a.get('fiducials') is not None:
        L.append('Fiducials: %s' % (', '.join('%s %d' % ('top' if s == 'F' else 'bottom', n) for s, n in sorted(a['fiducials'].items())) or 'none'))
    vp = res.get('via_in_pad')
    if vp:
        L.append('Vias in pads: %d (%s); %d part(s) where a dog-bone would do; fab: %s' % (
            vp['total'], ', '.join('%s %d' % kv for kv in sorted(vp['ok'].items())) or 'none needed', len(vp['bad']), vp.get('fab', '-')))
    if res.get('via_pad') is not None:
        L.append('Vias closer than the preferred gap to a pad of another net: %d%s' % (
            len(res['via_pad']), ' (closest %.3f mm)' % res['via_pad'][0]['gap'] if res['via_pad'] else ''))
    for k in IMPACTS:
        fl = sorted(res['groups'][k], key=lambda f: (f['severity'] != 'error', f['rule']))
        if not fl:
            continue
        L += ['', '%s (%d):' % (IMPACT_NAMES[k], len(fl))]
        for f in fl:
            L.append('- %s[%s] %s' % ('' if f['severity'] == 'error' else '(warning) ', f['rule'], f['text']))
    return L
