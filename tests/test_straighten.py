# straighten.py: runs of track between fixed points become the fewest 0/45/90 degree segments that pass the exact
# clearance check; pairs, excluded nets, locked tracks and T joints stay as they are.
import pytest

from pcbroute import straighten as S


class Rules:
    hole_clearance = 0.2; hole_to_hole = 0.25; edge_clearance = 0.3; neck = []

    def clearance(self, n):
        return 0.1


NO_CHAMFER = {'finish': {'straighten': {'chamfer': False}}}


def pad(net, x, y, h=0.2, ref='U1.1'):
    return {'k': 'poly', 'pts': [[x - h, y - h], [x + h, y - h], [x + h, y + h], [x - h, y + h]], 'net': net, 'ref': ref}


def board(shapes, keepouts=()):
    return {'layers': ['F.Cu', 'B.Cu'], 'shapes': {'F.Cu': shapes, 'B.Cu': []},
            'outline': [[[-5, -5], [12, -5], [12, 12], [-5, 12]]], 'keepouts': list(keepouts)}


def tracks(net, pts, tag, w=0.1, **kw):
    return [dict({'k': 'seg', 'a': list(p), 'b': list(q), 'r': w / 2, 'net': net, 'ref': 'trk', 'id': '%s%d' % (tag, i)}, **kw)
            for i, (p, q) in enumerate(zip(pts, pts[1:]))]


def staircase(x=0.0, y=0.0, steps=6, tail=2.0, step=0.25):
    pts = [(x, y)]
    for _ in range(steps):
        px, py = pts[-1]; pts += [(px + step, py), (px + step, py + step)]
    pts.append((pts[-1][0] + tail, pts[-1][1]))
    return pts


def angles_ok(segs):
    for s in segs:
        assert S.octilinear(s['a'], s['b'])
    for s, t in zip(segs, segs[1:]):
        assert S.turn_ok(S._dir(s['a'], s['b']), S._dir(t['a'], t['b']))


def test_connections_and_angles():
    assert S.connections((0, 0), (2, 0)) == [[(0, 0), (2, 0)]]
    a, b = S.connections((0, 0), (3, 1))
    assert a == [(0, 0), (1, 1), (3, 1)] and b == [(0, 0), (2, 0), (3, 1)]
    assert S.turn_ok((1, 0), (0, 1)) and S.turn_ok((1, 0), (0.7071, 0.7071)) and not S.turn_ok((1, 0), (-0.7071, 0.7071))


def test_a_staircase_becomes_one_diagonal_and_one_straight_piece():
    pts = staircase()
    b = board([pad('A', *pts[0]), pad('A', *pts[-1], ref='U2.1')] + tracks('A', pts, 't'))
    p = S.plan(b, Rules())
    assert p['nets']['A']['segments_before'] == 13 and p['nets']['A']['segments_after'] == 2
    assert p['nets']['A']['length_after'] < p['nets']['A']['length_before']
    assert sorted(p['remove']) == sorted('t%d' % i for i in range(13))
    segs = p['add']
    assert {tuple(segs[0]['a']), tuple(segs[-1]['b'])} == {tuple(pts[0]), tuple(pts[-1])}
    angles_ok(segs)
    assert all(s['w'] == 0.1 and s['layer'] == 'F.Cu' for s in segs)


def test_a_straight_run_of_short_pieces_becomes_one_segment():
    pts = [(0, 0), (0.05, 0), (0.1, 0), (0.6, 0), (2, 0)]
    b = board([pad('A', 0, 0, h=0.02), pad('A', 2, 0, h=0.02, ref='U2.1')] + tracks('A', pts, 't'))
    p = S.plan(b, Rules())
    assert [(s['a'], s['b']) for s in p['add']] in ([([0, 0], [2, 0])], [([2, 0], [0, 0])])
    # pieces inside a pad stay: the run starts where the track leaves the pad
    b = board([pad('A', 0, 0, h=0.12), pad('A', 2, 0, h=0.02, ref='U2.1')] + tracks('A', pts, 't'))
    assert sorted(S.plan(b, Rules())['remove']) == ['t2', 't3']


def test_a_shortcut_that_violates_clearance_is_not_taken():
    pts = staircase(steps=3, step=0.5)
    shapes = [pad('A', *pts[0], h=0.05), pad('A', *pts[-1], h=0.05, ref='U2.1')] + tracks('A', pts, 't')
    assert S.plan(board(list(shapes)), Rules())['nets']['A']['segments_after'] == 2
    # small pads of another net by both two-piece shortcuts (straight first, diagonal first), clear of the stairs
    shapes += [pad('B', 1.0, -0.15, h=0.05, ref='U3.1'), pad('B', 0.55, 0.8, h=0.05, ref='U3.2')]
    p = S.plan(board(shapes), Rules())
    assert p['nets'].get('A', {}).get('segments_after', 7) > 2
    from pcbroute.check import Checker
    C = Checker(board(shapes), Rules(), lambda s, L: False)
    new = [{'k': 'seg', 'a': s['a'], 'b': s['b'], 'r': 0.05, 'net': 'A', 'item': ('x', i)} for i, s in enumerate(p['add'])]
    assert C.check({'F.Cu': new}) == []         # what was taken is clear


def test_a_track_left_as_it_was_when_every_shortcut_violates():
    pts = [(0, 0), (1, 0), (1, 1), (2, 1)]
    shapes = [pad('A', 0, 0), pad('A', 2, 1, ref='U2.1')] + tracks('A', pts, 't')
    shapes += [pad('B', 1.0, 0.5, h=0.15, ref='U3.1')]          # inside the corner: every shortcut crosses it
    p = S.plan(board(shapes), Rules(), NO_CHAMFER)
    assert p['nets'] == {} and p['add'] == []
    # the corners still get a small chamfer that clears the pad
    p = S.plan(board(shapes), Rules())
    assert p['nets']['A']['chamfered'] == 2 and p['nets']['A']['segments_after'] == 5
    angles_ok(p['add'])


def test_pairs_excluded_and_locked_tracks_kept():
    pts = staircase()
    up = [(x, y + 0.3) for x, y in pts]
    shapes = [pad('D_P', *pts[0]), pad('D_P', *pts[-1], ref='U2.1'), pad('D_N', *up[0], h=0.1, ref='U1.2'),
              pad('D_N', *up[-1], h=0.1, ref='U2.2')]
    shapes += tracks('D_P', pts, 'p') + tracks('D_N', up, 'n')
    p = S.plan(board(shapes), Rules())
    assert p['nets'] == {} and p['excluded'] == {'D_P': 'differential pair', 'D_N': 'differential pair'}
    shapes = [pad('A', *pts[0]), pad('A', *pts[-1], ref='U2.1')] + tracks('A', pts, 't', locked=True)
    assert S.plan(board(shapes), Rules())['nets'] == {}
    assert S.plan(board(shapes), Rules(), locked=True)['nets']['A']['segments_after'] == 2
    assert S.plan(board(shapes), Rules(), cfg={'finish': {'straighten': {'exclude': ['^A$']}}}, locked=True)['nets'] == {}


def test_a_branch_point_stays():
    # A runs left to right; a branch of A ends on the middle of one of its pieces (no shared point)
    pts = [(0, 0), (0.5, 0), (1.0, 0), (1.0, 0.5), (1.5, 0.5), (1.5, 1.0), (3, 1.0)]
    shapes = [pad('A', 0, 0), pad('A', 3, 1, ref='U2.1'), pad('A', 0.75, -1, ref='U3.1')]
    shapes += tracks('A', pts, 't') + tracks('A', [(0.75, -1), (0.75, 0)], 'br')
    p = S.plan(board(shapes), Rules())
    assert 't1' not in p['remove'] and 'br0' not in p['remove']


def test_rule_areas_without_tracks_are_kept_clear():
    pts = staircase()
    shapes = [pad('A', *pts[0]), pad('A', *pts[-1], ref='U2.1')] + tracks('A', pts, 't')
    ko = {'layers': ['F.Cu'], 'pts': [[[1.6, -0.2], [2.4, -0.2], [2.4, 0.2], [1.6, 0.2]]], 'notracks': True}
    p = S.plan(board(shapes, [ko]), Rules())
    from shapely.geometry import LineString, Polygon
    g = Polygon(ko['pts'][0])
    assert not any(LineString([s['a'], s['b']]).buffer(0.05).intersects(g) for s in p['add'])


def test_neck_regions():
    pts = staircase()
    shapes = [pad('A', *pts[0]), pad('A', *pts[-1], ref='U2.1')] + tracks('A', pts, 't')
    R = Rules()
    # wholly inside a region: straightened, and the new pieces stay inside its box
    R.neck = [{'ref': 'U9', 'box': [-1, -1, 10, 10], 'w': 0.1, 'c': 0.1}]
    p = S.plan(board(shapes), R)
    assert p['nets']['A']['segments_after'] == 2
    # a region across the run: the pieces that reach into it stay, so the run splits there
    R.neck = [{'ref': 'U9', 'box': [0.9, -1, 1.2, 0.1], 'w': 0.1, 'c': 0.1}]
    p = S.plan(board(shapes), R)
    from shapely.geometry import LineString, Polygon
    box = Polygon([(0.9, -1), (1.2, -1), (1.2, 0.1), (0.9, 0.1)])
    assert not any(LineString([s['a'], s['b']]).buffer(0.05).intersects(box) for s in p['add'])
    # a box the shortcut would cut through: not taken
    R.neck = [{'ref': 'U9', 'box': [2.5, 0.1, 2.9, 0.5], 'w': 0.1, 'c': 0.1}]
    p = S.plan(board(shapes), R)
    assert not any(LineString([s['a'], s['b']]).buffer(0.05).intersects(Polygon([(2.5, 0.1), (2.9, 0.1), (2.9, 0.5), (2.5, 0.5)]))
                   for s in p['add'])


def test_stats():
    pts = staircase()
    st = S.stats(board(tracks('A', pts, 't') + tracks('B', [(0, 5), (1, 5.3)], 'b')))
    assert st['segments'] == 14 and st['off_angle'] == 1 and st['vias'] == 0 and st['corners_90'] == 12


# --- the tidy-up: zig-zags, 90 degree corners, connectivity ---------------------------------------------------------

def ends_of(segs):
    """the points where an odd number of track ends meet: a run's two ends"""
    from collections import Counter
    c = Counter(S._k(tuple(p)) for s in segs for p in (s['a'], s['b']))
    return {p for p, n in c.items() if n % 2}


def connected(segs, a, b):
    adj = {}
    for s in segs:
        p, q = S._k(tuple(s['a'])), S._k(tuple(s['b']))
        adj.setdefault(p, set()).add(q); adj.setdefault(q, set()).add(p)
    seen, todo = {a}, [a]
    while todo:
        for q in adj.get(todo.pop(), ()):
            if q not in seen:
                seen.add(q); todo.append(q)
    return b in seen


def test_a_zig_zag_becomes_one_straight_piece_and_stays_connected():
    pts = [(0, 0), (0.5, 0), (0.5, 0.2), (1.0, 0.2), (1.0, 0), (1.5, 0), (1.5, 0.2), (2.0, 0.2), (2.0, 0), (3, 0)]
    b = board([pad('A', 0, 0, h=0.05), pad('A', 3, 0, h=0.05, ref='U2.1')] + tracks('A', pts, 't'))
    p = S.plan(b, Rules())
    assert [sorted([tuple(s['a']), tuple(s['b'])]) for s in p['add']] == [[(0, 0), (3, 0)]]
    assert p['nets']['A']['segments_before'] == 9 and p['nets']['A']['segments_after'] == 1
    assert connected(p['add'], (0, 0), (3, 0))


def test_collinear_pieces_merge():
    pts = [(0, 0), (0.3, 0.3), (0.7, 0.7), (1.0, 1.0), (2.0, 1.0)]
    b = board([pad('A', 0, 0, h=0.05), pad('A', 2, 1, h=0.05, ref='U2.1')] + tracks('A', pts, 't'))
    p = S.plan(b, Rules())
    assert p['nets']['A']['segments_after'] == 2 and p['nets']['A']['chamfered'] == 0
    assert ends_of(p['add']) == {(0, 0), (2, 1)}


def pieces(p):
    return {tuple(sorted([tuple(float(v) for v in s['a']), tuple(float(v) for v in s['b'])])) for s in p['add']}


def corner_board(*extra):
    # an L whose diagonal shortcut would need as many pieces: only the chamfer changes it
    pts = [(0, 0), (3, 0), (3, 1)]
    return board([pad('A', 0, 0, h=0.05), pad('A', 3, 1, h=0.05, ref='U2.1')] + list(extra) + tracks('A', pts, 't'))


def test_a_90_degree_corner_is_chamfered():
    p = S.plan(corner_board(), Rules())
    assert p['nets']['A']['chamfered'] == 1
    assert pieces(p) == pieces({'add': [{'a': [0, 0], 'b': [2.5, 0]}, {'a': [2.5, 0], 'b': [3, 0.5]}, {'a': [3, 0.5], 'b': [3, 1]}]})
    assert p['nets']['A']['length_after'] < p['nets']['A']['length_before']
    assert p['nets']['A']['segments_before'] == 2 and p['nets']['A']['segments_after'] == 3
    angles_ok(p['add'])
    assert connected(p['add'], (0, 0), (3, 1))
    # chamfer_max sets the largest cut
    p = S.plan(corner_board(), Rules(), {'finish': {'straighten': {'chamfer_max': 0.2}}})
    assert ((2.8, 0.0), (3.0, 0.2)) in pieces(p)
    assert S.plan(corner_board(), Rules(), NO_CHAMFER)['nets'] == {}


def via(net, x, y, r=0.05):
    return {'k': 'circ', 'x': x, 'y': y, 'r': r, 'net': net, 'ref': 'via'}


def test_an_obstacle_makes_the_chamfer_smaller_or_keeps_the_corner():
    # a via of another net inside the corner: the 0.5 mm cut would pass too close, a 0.25 mm one clears it
    p = S.plan(corner_board(via('B', 2.7, 0.3)), Rules())
    assert ((2.75, 0.0), (3.0, 0.25)) in pieces(p)
    # closer to the corner (still clear of both straight pieces): no cut fits, the corner stays
    p = S.plan(corner_board(via('B', 2.799, 0.201)), Rules())
    assert p['nets'] == {} and p['add'] == []


def test_rf_class_nets_stay_unless_asked():
    class RFRules(Rules):
        def netclass(self, n):
            return 'RF_50' if n == 'ANT' else 'Default'
    pts = staircase()
    b = board([pad('ANT', *pts[0]), pad('ANT', *pts[-1], ref='U2.1')] + tracks('ANT', pts, 't'))
    p = S.plan(b, RFRules())
    assert p['nets'] == {} and p['excluded'] == {'ANT': 'RF net class'}
    p = S.plan(b, RFRules(), {'finish': {'straighten': {'rf': True}}})
    assert p['nets']['ANT']['segments_after'] == 2


# --- on a KiCad board --------------------------------------------------------------------------------------------

from tests import realboard
from tests.test_example import kicad_ok

needs_kicad = pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')


@needs_kicad
def test_straighten_a_board(tmp_path):
    import subprocess, sys
    from pcbroute import boardedit as E
    realboard.build(str(tmp_path))
    b = str(tmp_path / 'board.kicad_pcb')
    # a staircase on F.Cu that goes on from the end of J1.1's track (stopping short of U1, as the board has it)
    pts = [(17.0, 5.0)]
    for _ in range(6):
        x, y = pts[-1]; pts += [(x - 0.25, y), (x - 0.25, y + 0.25)]
    pts.append((13.0, pts[-1][1]))
    s1 = str(tmp_path / 's1.kicad_pcb')
    E.add_track(b, s1, 'SIG', 'F.Cu', pts, width=0.2)
    s2 = str(tmp_path / 's2.kicad_pcb')
    r = E.straighten(s1, s2)
    assert r['nets_changed'] == 1 and r['kept_back'] == {}
    assert r['after']['segments'] == r['before']['segments'] - 12      # J1.1's track and the 13 steps: 2 pieces
    assert r['after']['length_mm'] < r['before']['length_mm'] and r['after']['vias'] == r['before']['vias']
    from pcbroute.drc import drc
    d1, d2 = drc(s1, None), drc(s2, None)
    assert len(d2['unconnected']) == len(d1['unconnected'])
    hard = lambda d: sum(n for k, n in d['violations'].items() if not k.startswith(('silk', 'lib_')))
    assert hard(d2) <= hard(d1)
    with pytest.raises(E.EditError, match='copy'):
        E.straighten(s1, s1)
    p = subprocess.run([sys.executable, '-m', 'pcbroute', 'straighten', s1, str(tmp_path / 's3.kicad_pcb'), '--no-drc'],
                       capture_output=True, text=True)
    assert p.returncode == 0 and '1 nets straightened' in p.stdout, p.stderr


def test_the_run_gate_counts_islands_not_how_kicad_names_a_gap():
    from pcbroute.__main__ import islands_worse

    def d(*gaps):           # gaps: (net, real)
        return {'unconnected': len(gaps), 'unconnected_real': sum(r for _, r in gaps),
                'unconnected_nets': sorted({n for n, r in gaps if r}), 'raw_unconnected': [{'net': n} for n, _ in gaps]}
    before = d(('GND', False), ('GND', True), ('+1V8', True), ('SIG', True))
    # the same islands, a zone-to-zone gap of GND now named pad to pad: not worse
    assert not islands_worse(before, d(('GND', True), ('GND', True), ('+1V8', True), ('SIG', True)))
    # one more gap on a net, or a net newly with a real gap: worse
    assert islands_worse(before, d(('GND', False), ('GND', True), ('+1V8', True), ('+1V8', True), ('SIG', True)))
    assert islands_worse(before, d(('GND', False), ('GND', True), ('+3V3', True), ('SIG', True)))


def test_a_short_jog_out_of_a_pad_becomes_one_45_degree_piece():
    # 0.06 mm out of the pad, then a 90 degree turn: half of that piece is too short for a cut, so the cut takes
    # it whole and the track leaves the pad at 45 degrees
    pts = [(0, 0), (0, 0.06), (3, 0.06)]
    b = board([pad('A', 0, 0, h=0.03), pad('A', 3, 0.06, h=0.03, ref='U2.1')] + tracks('A', pts, 't'))
    p = S.plan(b, Rules())
    assert p['nets']['A']['chamfered'] == 1
    assert ((0.0, 0.0), (0.06, 0.06)) in pieces(p)
    angles_ok(p['add'])
    assert connected(p['add'], (0, 0), (3, 0.06))


def test_corners_on_a_via_or_inside_a_pad_do_not_count():
    L = tracks('A', [(0, 0), (2, 0), (2, 2)], 'a') + tracks('B', [(0, 5), (2, 5), (2, 7)], 'b')
    assert S.stats(board(L))['corners_90'] == 2
    assert S.stats(board(L + [via('A', 2, 0, r=0.2), pad('B', 2, 5, h=0.2)]))['corners_90'] == 0


def test_a_straighter_path_does_not_leave_the_reference_plane():
    # FAST runs (0, 0) -> (3, 0) -> (3, 3) over an L-shaped ground fill on the layer below; the diagonal shortcut
    # would cross the corner with no plane under it, so the run keeps its two pieces
    class RefRules(Rules):
        def netclass(self, n):
            return 'FAST' if n == 'A' else 'Default'
    pts = [(0, 0), (1.5, 0), (3, 0), (3, 1.5), (3, 3)]
    L = [[[-0.5, -0.5], [3.5, -0.5], [3.5, 3.5], [2.5, 3.5], [2.5, 0.5], [-0.5, 0.5]]]
    b = board([pad('A', 0, 0, h=0.05), pad('A', 3, 3, h=0.05, ref='U2.1')] + tracks('A', pts, 't'))
    b['zones'] = [{'layers': ['B.Cu'], 'net': 'GND', 'name': 'GND', 'pts': L, 'priority': 0}]
    b['pads'] = [{'ref': 'U1', 'n': '1', 'net': 'A', 'x': 0, 'y': 0}, {'ref': 'U2', 'n': '1', 'net': 'A', 'x': 3, 'y': 3}]
    b['footprints'] = []
    cfg = {'layout_rules': {'reference': [{'classes': ['FAST'], 'mode': 'require'}], 'fence': False}}
    free = S.plan(b, RefRules(), NO_CHAMFER)
    assert any(abs(s['a'][0] - s['b'][0]) > 1 and abs(s['a'][1] - s['b'][1]) > 1 for s in free['add'])   # a diagonal
    p = S.plan(b, RefRules(), dict(cfg, **NO_CHAMFER))
    for s in p['add']:
        assert not (abs(s['a'][0] - s['b'][0]) > 1 and abs(s['a'][1] - s['b'][1]) > 1)
    assert connected(p['add'], (0, 0), (3, 3)) if p['add'] else True
