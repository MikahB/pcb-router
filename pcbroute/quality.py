# quality.py : the placement and routing-hygiene part of the layout rules (route.json "layout_rules"), checked on
# the same facts as layoutrules.py (edit_kicad.py layout_facts):
#   silk        silkscreen text cropped by the board edge, over a solder mask opening, smaller than the fab prints,
#               and user-facing parts (connectors, LEDs, buttons, test points) with no label next to them.
#   courtyard   courtyards that overlap (error), or closer than min_gap (warning; the courtyard fixer aims for it).
#   mating      U.FL / MHF style connectors need room for the plug and the extraction tool: parts taller than
#               max_height within keepout of one. A part's height comes from its Height field, its 3D model (STEP
#               or VRML, the model's scale, rotation and offset applied), or an H<mm> in the model's name.
#   widths      one track width per net (its class's) apart from neck-downs at pads.
#   diff_pairs  P and N of a pair: the class's pair width, coupled at the class's gap, a length-match tolerance and
#               a limit on uncoupled length.
# The DRC gate after routing (dangling, unconnected, shorts) is gate() below, run by __main__ on the routed board.
# Plain python, no pcbnew.
import functools
import math
import os
import re

import numpy as np

SILK = {'min_height': 0.8, 'min_stroke': 0.15, 'edge': True, 'mask': True, 'labels': True, 'label_reach': 3.0,
        'label_refs': r'^(J|P|CN|USB|SW|S|BTN|TP|LED|BT|K)\d', 'label_footprints': r'(?i)(LED|TestPoint|Button|Switch)',
        'skip_refs': []}
COURTYARD = {'min_gap': 0.0, 'missing': True}
MATING = {'parts': r'(?i)(U\.?FL|MHF|I-?PEX|W\.FL|AMC|IPX)', 'keepout': 2.0, 'max_height': 1.0, 'unknown': 'warn',
          'skip': r'(?i)(Fiducial|MountingHole|TestPoint|NetTie)', 'model_dirs': []}
WIDTHS = {'max_changes': 0, 'neck_reach': 0.5, 'neck_len': 1.0, 'tol': 0.001, 'skip_nets': [], 'skip_classes': []}
DIFF_PAIRS = {'pairs': 'auto', 'suffixes': None, 'gap_tol': 0.03, 'width_tol': 0.005, 'length_tol': 0.5,
              'max_uncoupled': 3.0, 'step': 0.1, 'per_class': {}}
GATE = {'fail_on': ['shorting_items', 'tracks_crossing', 'track_dangling', 'via_dangling', 'clearance',
                    'hole_clearance', 'copper_edge_clearance', 'hole_to_hole'], 'unconnected': False, 'exit_code': 3}
DEFAULTS = {'silk': SILK, 'courtyard': COURTYARD, 'mating': MATING}

KICAD_MODELS = ['/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels', '/usr/share/kicad/3dmodels',
                '/usr/local/share/kicad/3dmodels', r'C:\Program Files\KiCad\share\kicad\3dmodels']


def _short(n):
    return n.split('/')[-1] or n


def _list(v):
    return [v] if isinstance(v, str) else list(v or [])


def _flag(out, rule, sev, text, at=None, **kw):
    f = {'rule': rule, 'severity': sev, 'text': text}
    if at is not None:
        f['at'] = [round(at[0], 2), round(at[1], 2)]
    f.update(kw)
    out['flags'].append(f)


def _box(b):
    from shapely.geometry import box
    return box(*b)


def _poly(rings):
    from .layoutrules import rings_poly
    return rings_poly(rings)


def _cpoly(f):
    """the part's courtyard (its box when it has none)"""
    g = _poly(f['crtyd']) if f.get('crtyd') else None
    return g if g is not None and not g.is_empty else _box(f['bbox'])


def check(facts, S, cls, out):
    """the checks of this module that S (layoutrules.settings) turns on; results into out"""
    if S.get('silk'):
        check_silk(facts, S['silk'], out)
    if S.get('courtyard'):
        check_courtyard(facts, S['courtyard'], out)
    if S.get('mating'):
        check_mating(facts, S['mating'], out)
    if S.get('widths'):
        check_widths(facts, S['widths'], S.get('diff_pairs'), cls, out)
    if S.get('diff_pairs'):
        check_pairs(facts, S['diff_pairs'], cls, out)


# --- silkscreen -----------------------------------------------------------------------------------------------------

def check_silk(facts, C, out):
    from shapely import STRtree
    texts = facts.get('silk', [])
    board = _poly(facts.get('outline') or [])
    masks = {'F': [], 'B': []}
    for p in facts['pads']:
        for side, b in p.get('mask', []):
            masks[side].append((p, _box(b)))
    trees = {s: STRtree([g for _, g in m]) for s, m in masks.items()}
    res = out.setdefault('silk', {'texts': len(texts), 'cropped': 0, 'over_mask': 0, 'small': 0, 'unlabelled': []})
    for t in texts:
        g = _box(t['bbox'])
        name = '%s "%s" (%s side)' % (t['ref'] or 'board text', t['text'], t['side'])
        if C['edge'] and not board.is_empty:
            off = g.difference(board).area
            if off > 0.01 * max(g.area, 1e-6):
                res['cropped'] += 1
                _flag(out, 'silk', 'error', '%s is off the board' % name if off > 0.99 * g.area else
                      '%s runs off the board edge: %.0f %% of it is cropped' % (name, 100 * off / g.area), (t['x'], t['y']), ref=t['ref'])
        if C['mask'] and masks[t['side']]:
            hit = [masks[t['side']][i][0] for i in trees[t['side']].query(g, 'intersects')
                   if masks[t['side']][i][1].intersection(g).area > 0.01]
            if hit:
                res['over_mask'] += 1
                pads = sorted({'%s.%s' % (p['ref'], p['n']) for p in hit})
                _flag(out, 'silk', 'warning', '%s lies over the mask opening of %s: the fab clips it' % (
                    name, ', '.join(pads[:4]) + (' ...' if len(pads) > 4 else '')), (t['x'], t['y']), ref=t['ref'])
        if t['h'] < C['min_height'] - 1e-6 or t['stroke'] < C['min_stroke'] - 1e-6:
            res['small'] += 1
            _flag(out, 'silk', 'warning', '%s is %.2f mm high with a %.2f mm stroke: the minimum is %.2f / %.2f mm' % (
                name, t['h'], t['stroke'], C['min_height'], C['min_stroke']), (t['x'], t['y']), ref=t['ref'])
    if C['labels']:
        rx = re.compile(C['label_refs']) if C.get('label_refs') else None
        fx = re.compile(C['label_footprints']) if C.get('label_footprints') else None
        skip = [re.compile(r) for r in _list(C.get('skip_refs'))]
        for f in facts['footprints']:
            if any(r.search(f['ref']) for r in skip):
                continue
            if not ((rx and rx.search(f['ref'])) or (fx and fx.search(f.get('fpid', '')))):
                continue
            if any(t['ref'] == f['ref'] for t in texts):
                continue
            near = _cpoly(f).buffer(C['label_reach'])
            if any(t['kind'] == 'board' and t['side'] == f['side'] and near.intersects(_box(t['bbox'])) for t in texts):
                continue
            res['unlabelled'].append(f['ref'])
            _flag(out, 'silk', 'warning', '%s (%s) is user-facing and has no silkscreen label: show its reference or put '
                  'a text within %.1f mm' % (f['ref'], f.get('value', ''), C['label_reach']), (f['x'], f['y']), ref=f['ref'])


# --- courtyards -----------------------------------------------------------------------------------------------------

def check_courtyard(facts, C, out):
    from shapely import STRtree
    fps = facts['footprints']
    polys = [_cpoly(f) for f in fps]
    tree = STRtree(polys)
    res = out.setdefault('courtyard', {'overlaps': [], 'close': [], 'missing': []})
    if C.get('missing'):
        for f in fps:
            if 'crtyd' in f and not f['crtyd']:         # (facts without courtyards at all: older extracts, tests)
                res['missing'].append(f['ref'])
                _flag(out, 'courtyard', 'warning', '%s has no courtyard: the overlap check uses its outline box' % f['ref'],
                      (f['x'], f['y']), ref=f['ref'])
    gap = C.get('min_gap') or 0.0
    for i, f in enumerate(fps):
        for j in tree.query(polys[i].buffer(gap) if gap else polys[i], 'intersects'):
            j = int(j)
            if j <= i or fps[j]['side'] != f['side']:
                continue
            a = polys[i].intersection(polys[j]).area
            pr = (f['ref'], fps[j]['ref'])
            at = polys[i].intersection(polys[j]).representative_point() if a > 0 else polys[i].centroid
            if a > 1e-4:
                res['overlaps'].append(list(pr))
                _flag(out, 'courtyard', 'error', '%s and %s: courtyards overlap (%.3f mm2)' % (pr + (a,)), (at.x, at.y), refs=list(pr))
            elif gap:
                d = polys[i].distance(polys[j])
                if d < gap - 1e-6:
                    res['close'].append(list(pr))
                    _flag(out, 'courtyard', 'warning', '%s and %s: courtyards %.2f mm apart, the minimum is %.2f mm' % (
                        pr + (d, gap)), (at.x, at.y), refs=list(pr))


# --- mating clearance -----------------------------------------------------------------------------------------------

def _num(s):
    m = re.search(r'(\d+(?:\.\d+)?)\s*(mm|mil|in)?', str(s))
    if not m:
        return None
    v = float(m.group(1))
    return v * 0.0254 if m.group(2) == 'mil' else v * 25.4 if m.group(2) == 'in' else v


def resolve_model(path, board=None, dirs=()):
    """a 3D model's file on disk (KiCad's ${VAR} paths, the other of .step/.wrl), or None"""
    def sub(m):
        v = m.group(1)
        if v == 'KIPRJMOD' and board:
            return os.path.dirname(board)
        if os.environ.get(v):
            return os.environ[v]
        if re.fullmatch(r'KICAD\d*_3DMODEL_DIR|KISYS3DMOD', v):
            for d in list(dirs) + KICAD_MODELS:
                if os.path.isdir(d):
                    return d
        return m.group(0)
    p = re.sub(r'\$\{(\w+)\}', sub, path)
    if not os.path.isabs(p) and board:
        p = os.path.join(os.path.dirname(board), p)
    stem, ext = os.path.splitext(p)
    for c in [p] + [stem + e for e in ('.step', '.stp', '.STEP', '.wrl', '.WRL') if e.lower() != ext.lower()]:
        if os.path.isfile(c):
            return c
    return None


_STEP_PT = re.compile(r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-\d.Ee+]+)\s*,\s*([-\d.Ee+]+)\s*,\s*([-\d.Ee+]+)\s*\)")


@functools.lru_cache(maxsize=512)
def model_box(path):
    """[(x0, y0, z0), (x1, y1, z1)] of a STEP or VRML model in mm, or None"""
    try:
        txt = open(path, 'r', errors='ignore').read()
    except OSError:
        return None
    if path.lower().endswith(('.step', '.stp')):
        pts = np.array([[float(v) for v in m] for m in _STEP_PT.findall(txt)], float)
        unit = 25.4 if re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'INCH'", txt) else 1.0
    else:
        nums = []
        for blk in re.findall(r'point\s*\[([^\]]*)\]', txt):
            nums += [float(v) for v in re.findall(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', blk)]
        pts = np.array(nums[:len(nums) // 3 * 3], float).reshape(-1, 3)
        if not len(pts):                # primitives: Box { size } placed by the Transform's translation before it
            F = r'([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)'
            tr = [0.0, 0.0, 0.0]; bx = []
            for m in re.finditer(r'translation\s+%s\s+%s\s+%s|Box\s*\{\s*size\s+%s\s+%s\s+%s' % ((F,) * 6), txt):
                if m.group(1) is not None:
                    tr = [float(m.group(k)) for k in (1, 2, 3)]
                else:
                    h = [float(m.group(k)) / 2 for k in (4, 5, 6)]
                    bx += [[tr[0] - h[0], tr[1] - h[1], tr[2] - h[2]], [tr[0] + h[0], tr[1] + h[1], tr[2] + h[2]]]
            pts = np.array(bx, float).reshape(-1, 3)
        unit = 2.54                     # KiCad's VRML models: one unit is 0.1 inch
    if not len(pts):
        return None
    return tuple(pts.min(0) * unit), tuple(pts.max(0) * unit)


def _rot(v, rx, ry, rz):
    x, y, z = v
    for ang, ax in ((rx, 0), (ry, 1), (rz, 2)):
        c, s = math.cos(math.radians(-ang)), math.sin(math.radians(-ang))
        if ax == 0:
            y, z = y * c - z * s, y * s + z * c
        elif ax == 1:
            x, z = x * c + z * s, -x * s + z * c
        else:
            x, y = x * c - y * s, x * s + y * c
    return x, y, z


def model_height(m, board=None, dirs=()):
    """the height above the board of one model entry of layout_facts (scale, rotation, offset applied), or None"""
    p = resolve_model(m.get('path') or m['file'], board, dirs)
    bx = model_box(p) if p else None
    if bx is None:
        return None
    sc, rt, of = m.get('scale', [1, 1, 1]), m.get('rotate', [0, 0, 0]), m.get('offset', [0, 0, 0])
    zs = []
    for cx in (bx[0][0], bx[1][0]):
        for cy in (bx[0][1], bx[1][1]):
            for cz in (bx[0][2], bx[1][2]):
                zs.append(_rot((cx * sc[0], cy * sc[1], cz * sc[2]), *rt)[2] + of[2])
    return max(max(zs), -min(zs), 0.0)


HEIGHT_FIELDS = ('Height', 'height', 'HEIGHT', 'Component Height', 'Height (mm)', 'MaxHeight', 'Max Height')


def part_height(f, board=None, dirs=()):
    """(height mm, where it came from) of a footprint record of layout_facts; (None, None) when unknown"""
    for k in HEIGHT_FIELDS:
        v = (f.get('fields') or {}).get(k)
        if v not in (None, '') and _num(v) is not None:
            return _num(v), 'field %s' % k
    hs = [h for h in (model_height(m, board, dirs) for m in f.get('models', []) if m.get('show', True)) if h is not None]
    if hs:
        return round(float(max(hs)), 3), '3D model'
    for m in f.get('models', []) + [{'file': f.get('fpid', '')}]:
        r = re.search(r'[-_]H(\d+(?:\.\d+)?)(?=[-_.]|$)', os.path.basename(m['file']))
        if r:
            return float(r.group(1)), 'name'
    return None, None


def check_mating(facts, C, out):
    rx = re.compile(C['parts'])
    fps = facts['footprints']
    conns = [f for f in fps if rx.search(f.get('value', '')) or rx.search(f.get('fpid', ''))]
    res = out.setdefault('mating', {'connectors': [f['ref'] for f in conns], 'tall': [], 'unknown': [], 'heights': {}})
    if not conns:
        return
    board = facts.get('board')
    dirs = _list(C.get('model_dirs'))
    names = {f['ref'] for f in conns}
    skip = re.compile(C['skip']) if C.get('skip') else None
    for c in conns:
        zone = _cpoly(c).buffer(C['keepout'])
        for f in fps:
            if f['ref'] in names or f['side'] != c['side'] or not zone.intersects(_cpoly(f)):
                continue
            if skip and (skip.search(f.get('fpid', '')) or skip.search(f['ref'])):
                continue
            if f['ref'] not in res['heights']:
                res['heights'][f['ref']] = part_height(f, board, dirs)
            h, src = res['heights'][f['ref']]
            d = _cpoly(c).distance(_cpoly(f))
            if h is None:
                res['unknown'].append([c['ref'], f['ref']])
                if C.get('unknown') in ('warn', 'error'):
                    _flag(out, 'mating', 'warning', '%s is %.1f mm from %s (%s) and its height is unknown: give it a Height '
                          'field or a 3D model' % (f['ref'], d, c['ref'], c.get('value', '')), (f['x'], f['y']),
                          refs=[c['ref'], f['ref']])
            elif h > C['max_height'] + 1e-6:
                res['tall'].append([c['ref'], f['ref'], h])
                _flag(out, 'mating', 'error', '%s (%.1f mm tall, from its %s) is %.1f mm from %s (%s): the plug and its '
                      'extraction tool need %.1f mm clear of parts taller than %.1f mm' % (
                          f['ref'], h, src, d, c['ref'], c.get('value', ''), C['keepout'], C['max_height']),
                      (f['x'], f['y']), refs=[c['ref'], f['ref']])
