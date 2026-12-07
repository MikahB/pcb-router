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
DEFAULTS = {'silk': SILK, 'courtyard': COURTYARD}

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
