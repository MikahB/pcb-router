# A pad's own clearance (KiCad: the pad's or its footprint's local clearance, 'cl' in the board json) holds for
# the router's copper: a fiducial asking 0.6 mm next to a net whose class asks 0.1 mm (issue #2: a via was put
# 0.59 mm from one)
import json, os, shutil, subprocess
import pytest
from shapely.geometry import LineString, Point, Polygon

from pcbroute.check import Checker
from pcbroute.model import Model
from pcbroute.rules import Rules, item_clearance
from tests.test_pairs import pad

FID = (7.5, 5.0)            # the fiducial's centre: a 0.5 mm square pad, no net, its own clearance 0.6 mm
OWN = 0.6


def setup(tmp_path, own=OWN):
    pro = {'net_settings': {'classes': [{'name': 'Default', 'clearance': 0.1, 'track_width': 0.15}], 'netclass_patterns': []},
           'board': {'design_settings': {'rules': {'min_clearance': 0.1, 'min_hole_clearance': 0.2, 'min_hole_to_hole': 0.25,
                                                   'min_copper_edge_clearance': 0.3}}}}
    (tmp_path / 'b.kicad_pro').write_text(json.dumps(pro))
    items = [pad('J1', '1', 'A', 2.0, 5.0), pad('J2', '1', 'A', 13.0, 5.0), pad('FID1', '1', '', FID[0], FID[1], s=0.25)]
    if own:
        for p, (L, s) in items[2:]:
            p['cl'] = own; s['cl'] = own
    layers = ['F.Cu', 'B.Cu']
    shapes = {L: [] for L in layers}
    for p, (L, s) in items:
        shapes[L].append(s)
    b = {'layers': layers, 'edge': [0, 0, 16, 10], 'outline': [[[0, 0], [16, 0], [16, 10], [0, 10]]],
         'pads': [p for p, _ in items], 'shapes': shapes, 'zones': [], 'keepouts': [], 'footprints': [], 'unconnected': []}
    (tmp_path / 'b.json').write_text(json.dumps(b))
    cfg = {'board_json': str(tmp_path / 'b.json'), 'project': str(tmp_path / 'b.kicad_pro'), 'layers': layers,
           'window': [0, 0, 16, 10], 'groups': []}
    st = {'name': 't', 'nets': {'match': ['^A$']}, 'layers': layers, 'vias': 'all', 'reserve': [], 'groups': [],
          'init': ['keep'], 'seeds': [1], 'iters': 20}
    return cfg, st, b


def fid_poly(b):
    return Polygon(next(s['pts'] for s in b['shapes']['F.Cu'] if s['ref'] == 'FID1.1'))


def test_item_clearance():
    class R:
        def clearance(self, n):
            return 0.2
    assert item_clearance(R(), {'net': 'X'}) == 0.2
    assert item_clearance(R(), {'net': 'X', 'cl': 0.6}) == 0.6
    assert item_clearance(R(), {'net': 'X', 'cl': 0.15}) == 0.2       # the larger of the two


@pytest.mark.parametrize('own', [OWN, None])
def test_model_keeps_vias_and_tracks_out_of_the_pad_clearance(tmp_path, own):
    cfg, st, b = setup(tmp_path, own)
    R = Rules(cfg['project'])
    m = Model(b, R, b['layers'], cfg['window'], via=(0.35, 0.2))
    edge = FID[0] + 0.25           # the pad's right edge
    near = edge + 0.175 + 0.59     # via copper 0.59 mm from the pad
    far = edge + 0.175 + 0.65
    assert m.via_ok(far, FID[1], 'A')
    assert m.via_ok(near, FID[1], 'A') == (own is None)
    # a 0.15 mm track: centreline 0.075 + 0.59 from the pad is not free, 0.075 + 0.65 is
    f = m.free('F.Cu', 'A', 0.15)
    assert f[m.fi(edge + 0.075 + 0.65, FID[1])]
    assert f[m.fi(edge + 0.075 + 0.59, FID[1])] == (own is None)
    # the other layer has no pad copper: free there
    assert m.free('B.Cu', 'A', 0.15)[m.fi(edge + 0.075 + 0.2, FID[1])]


def test_exact_check_uses_the_pad_clearance(tmp_path):
    cfg, st, b = setup(tmp_path)
    R = Rules(cfg['project'])
    C = Checker(b, R, lambda s, L: False, cfg['window'])
    x = FID[0] + 0.25 + 0.175 + 0.59
    via = {L: [{'k': 'circ', 'x': x, 'y': FID[1], 'r': 0.175, 'net': 'A', 'ref': 'via', 'item': (0, 'via', 'A', 0)}]
           for L in b['layers']}
    errs = C.check(via)
    assert [(e['rule'], e['need']) for e in errs] == [('clearance', OWN)], errs
    via = {L: [dict(s[0], x=x + 0.02)] for L, s in via.items()}
    assert C.check(via) == []


@pytest.mark.parametrize('own', [OWN, None])
def test_routed_copper_keeps_the_pad_clearance(tmp_path, own):
    """the fiducial sits on the straight way between the net's pads: the route goes round it, 0.6 mm away (without
    its own clearance the route passes closer, so the test sees the difference)"""
    from pcbroute.stage import run_scenario
    from pcbroute.check import violations
    from pcbroute.__main__ import context
    cfg, st, b = setup(tmp_path, own)
    res = run_scenario(cfg, st, [], 'keep', 1)
    assert res['failed'] == [], res['failed']
    P = fid_poly(b)
    w = res['w']['A']
    d = [P.distance(LineString([a, bb])) - w / 2 for L, a, bb in res['segs']['A'] if L == 'F.Cu']
    d += [P.distance(Point(v)) - 0.35 / 2 for v in res['vias'].get('A', [])]
    d += [P.distance(LineString([s['a'], s['b']])) - s['w'] / 2 for s in res['stubs'] if s['layer'] == 'F.Cu']
    assert d
    if own:
        assert min(d) >= OWN - 1e-6, min(d)
        board, skip, R = context(dict(cfg, stages=[st]), [res])
        assert not violations(board, R, [res], skip, (0.35, 0.2), cfg['window'])
    else:
        assert min(d) < OWN


def kicad_python():
    from pcbroute import kicad
    p = kicad.python()
    if not p or not (os.path.exists(p) or shutil.which(p)):
        return None
    return p if subprocess.run([p, '-c', 'import pcbnew'], capture_output=True).returncode == 0 else None


BOARD = '''(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A4")
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (setup (pad_to_mask_clearance 0))
  (net 0 "")
  (net 1 "A")
  (footprint "Fiducial:Fiducial_1mm_Mask2mm" (layer "F.Cu") (at 10 10)
    (property "Reference" "FID1" (at 0 -2 0) (layer "F.SilkS"))
    (pad "" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask") (clearance 0.6)))
  (footprint "R" (layer "F.Cu") (at 14 10)
    (property "Reference" "R1" (at 0 -2 0) (layer "F.SilkS"))
    (clearance 0.3)
    (pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "A"))
    (pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "A") (clearance 0.4)))
  (footprint "R" (layer "F.Cu") (at 6 10)
    (property "Reference" "R2" (at 0 -2 0) (layer "F.SilkS"))
    (pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "A")))
  (gr_rect (start 0 0) (end 20 20) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))
)
'''


def test_extract_records_the_pad_clearance(tmp_path):
    """extract.py (KiCad's python) writes 'cl' for pads with their own clearance (the pad's, else the footprint's),
    and nothing for the others"""
    py = kicad_python()
    if py is None:
        pytest.skip('needs KiCad')
    (tmp_path / 'b.kicad_pcb').write_text(BOARD)
    ex = os.path.join(os.path.dirname(__file__), '..', 'pcbroute', 'extract.py')
    r = subprocess.run([py, ex, str(tmp_path / 'b.kicad_pcb'), str(tmp_path / 'b.json')], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    b = json.load(open(tmp_path / 'b.json'))
    cl = {(p['ref'], p['n']): p.get('cl') for p in b['pads']}
    assert cl[('FID1', '')] == pytest.approx(0.6)
    assert cl[('R1', '1')] == pytest.approx(0.3)          # the footprint's
    assert cl[('R1', '2')] == pytest.approx(0.4)          # the pad's own wins over the footprint's
    assert 'cl' not in next(p for p in b['pads'] if p['ref'] == 'R2')
    sh = {s['ref']: s.get('cl') for s in b['shapes']['F.Cu'] if s['k'] == 'poly'}
    assert sh['FID1.'] == pytest.approx(0.6) and sh['R2.1'] is None
