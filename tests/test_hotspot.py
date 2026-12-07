# hotspot phase: the pure parts (merge of a local reroute, clustering, blocker kinds, competitors)
import types
import numpy as np
from pcbroute import hotspot


def _res():
    return {'stage': 's', 'init': 'keep', 'seed': 1, 'nets': ['A', 'B', 'C', 'F'], 'failed': ['F'],
            'segs': {'A': [['F.Cu', [0, 0], [1, 0]]], 'B': [['F.Cu', [0, 1], [1, 1]]], 'C': [['B.Cu', [5, 5], [6, 5]]]},
            'vias': {'A': [[1, 0]], 'GND': [[3, 3]]}, 'w': {'A': .1, 'B': .1, 'C': .1}, 'lengths': {'A': 1, 'B': 1, 'C': 1},
            'stubs': [{'net': 'B', 'layer': 'F.Cu', 'a': [0, 1], 'b': [0, 1.2], 'w': .1}], 'assign': {}, 'conflicts': 0}


def test_frozen_drops_involved_and_failed():
    f = hotspot.frozen(_res(), {'B', 'F'})
    assert set(f['segs']) == {'A', 'C'} and f['nets'] == ['A', 'C'] and f['stubs'] == [] and f['moves'] == []


def test_merge_keeps_rest_and_adds_reroute():
    b2 = {'stage': 's', 'init': 'keep', 'seed': 11, 'nets': ['B', 'F'], 'failed': [], 'segs': {'B': [['In2.Cu', [0, 1], [1, 1]]], 'F': [['F.Cu', [2, 2], [3, 2]]]},
          'vias': {'GND': [[4, 4]]}, 'w': {'B': .1, 'F': .1}, 'lengths': {'B': 1, 'F': 1}, 'stubs': [], 'conflicts': 0, 'moves': [], 'auto_rip': []}
    m = hotspot.merge(_res(), {'B', 'F'}, b2)
    assert m['failed'] == [] and set(m['segs']) == {'A', 'B', 'C', 'F'}
    assert m['segs']['B'][0][0] == 'In2.Cu'
    assert sorted(map(tuple, m['vias']['GND'])) == [(3, 3), (4, 4)]          # both rounds' vias of a shared power net
    assert m['nvias'] == 3 and m['length'] == 4 and m['seed'] == 1


def test_merge_keeps_not_involved_failures():
    b2 = {'nets': ['B'], 'failed': [], 'segs': {}, 'vias': {}, 'w': {}, 'lengths': {}, 'stubs': [], 'conflicts': 0}
    assert hotspot.merge(_res(), {'B'}, b2)['failed'] == ['F']


def test_kinds_and_competitors():
    bus = {'BUS0'}
    assert hotspot.kind_of({'k': 'poly', 'net': 'X'}, bus) == 'part'
    assert hotspot.kind_of({'k': 'circ', 'net': 'GND'}, bus) == 'power_via'
    assert hotspot.kind_of({'k': 'circ', 'net': 'SIG'}, bus) == 'via'
    assert hotspot.kind_of({'k': 'seg', 'net': 'BUS0'}, bus) == 'bus'
    pts = [('F.Cu', x, 0.05) for x in np.arange(0, 1, 0.05)]
    assert hotspot.competitors(_res(), 'F', pts) == ['A']


def test_cluster_groups_nearby_failures():
    recs = [{'net': 'a', 'anchors': [[0, 0]], 'blockers': [{'kind': 'power_via'}]},
            {'net': 'b', 'anchors': [[1, 0]], 'blockers': [{'kind': 'part', 'ref': 'R1'}]},
            {'net': 'c', 'anchors': [[20, 0]], 'blockers': []}]
    ctx = types.SimpleNamespace(layers=['F.Cu'], m=types.SimpleNamespace(shapes={'F.Cu': [{'k': 'circ', 'ref': 'via', 'x': 0.5, 'y': 0}]}))
    hs = hotspot.cluster(recs, ctx)
    assert len(hs) == 2 and sorted(hs[0]['nets']) == ['a', 'b'] and hs[0]['vias'] == 1 and hs[0]['parts'] == ['R1']
    assert recs[2]['hotspot'] == 2


def test_placement_keeps_decaps_close_and_near_rules():
    from pcbroute.unblock import placement_ok
    board = {'pads': [{'ref': 'U1', 'n': '1', 'x': 0, 'y': 0, 'net': '+3V3'}, {'ref': 'U1', 'n': '2', 'x': 0, 'y': 1, 'net': 'SIG'},
                      {'ref': 'C1', 'n': '1', 'x': 1, 'y': 0, 'net': '+3V3'}, {'ref': 'C1', 'n': '2', 'x': 1.5, 'y': 0, 'net': 'GND'},
                      {'ref': 'R1', 'n': '1', 'x': 1, 'y': 1, 'net': 'SIG'}, {'ref': 'R1', 'n': '2', 'x': 1.5, 'y': 1, 'net': 'X'}]}
    c1 = placement_ok({}, board, 'C1')
    assert c1(0.4, 0) and not c1(0.6, 0)                 # decap: 0.5 mm slack away from its pin
    r1 = placement_ok({}, board, 'R1')
    assert r1(1.4, 0) and not r1(1.6, 0)                 # other parts: 1.5 mm
    near = placement_ok({'placement': {'slack': 9, 'near': [{'refs': '^R1$', 'to': 'U1', 'max': 2}]}}, board, 'R1')
    assert near(0.5, 0) and not near(2.0, 0)


def test_pieces_join_tracks_vias_pads():
    import types
    from pcbroute.stage import Ctx
    sq = lambda x, y: [[x - .2, y - .2], [x + .2, y - .2], [x + .2, y + .2], [x - .2, y + .2]]
    shapes = {'F.Cu': [{'k': 'poly', 'net': 'N', 'ref': 'U1.1', 'pts': sq(0, 0)},
                       {'k': 'seg', 'net': 'N', 'ref': 'trk', 'a': [0, 0], 'b': [2, 0], 'r': .05},
                       {'k': 'circ', 'net': 'N', 'ref': 'via', 'x': 2, 'y': 0, 'r': .175},
                       {'k': 'poly', 'net': 'N', 'ref': 'U2.1', 'pts': sq(9, 9)}],
              'B.Cu': [{'k': 'circ', 'net': 'N', 'ref': 'via', 'x': 2, 'y': 0, 'r': .175},
                       {'k': 'seg', 'net': 'N', 'ref': 'trk', 'a': [2, 0], 'b': [2, 3], 'r': .05}]}
    c = types.SimpleNamespace(m=types.SimpleNamespace(shapes=shapes), layers=['F.Cu', 'B.Cu'])
    c._pieces = lambda n: Ctx._pieces(c, n)
    pieces, idx = c._pieces('N')
    assert sorted(len(g) for g in pieces) == [1, 4]           # pad+track+via+track, and the lone pad
    k = Ctx.piece_of(c, 'N', {'k': 'track', 'layer': 'B.Cu', 'x': 2, 'y': 3})
    pts = Ctx.piece_points(c, 'N', k)
    assert ('F.Cu', 1.3, 0.0) in [(L, round(x, 1), round(y, 1)) for L, x, y in pts]   # anywhere along the piece
    assert Ctx.piece_of(c, 'N', {'k': 'pad', 'ref': 'U2', 'n': '1', 'x': 9, 'y': 9}) is None


def test_a_via_at_a_pads_edge_joins_the_pad_on_another_layer():
    # KiCad joins copper that overlaps: a via whose centre is just off a bottom pad, a track ending at a pad's rim
    import types
    from pcbroute.stage import Ctx
    sq = lambda x, y: [[x - .3, y - .3], [x + .3, y - .3], [x + .3, y + .3], [x - .3, y + .3]]
    shapes = {'F.Cu': [{'k': 'circ', 'net': 'N', 'ref': 'via', 'x': 0, 'y': -0.4, 'r': .175},
                       {'k': 'poly', 'net': 'N', 'ref': 'D1.1', 'pts': sq(5, 0)},
                       {'k': 'seg', 'net': 'N', 'ref': 'trk', 'a': [5, 0.33], 'b': [5, 2], 'r': .05},
                       {'k': 'circ', 'net': 'N', 'ref': 'via', 'x': 9, 'y': -0.6, 'r': .175}],
              'B.Cu': [{'k': 'poly', 'net': 'N', 'ref': 'Q1.3', 'pts': sq(0, 0)},
                       {'k': 'poly', 'net': 'N', 'ref': 'Q2.1', 'pts': sq(9, 0)}]}
    c = types.SimpleNamespace(m=types.SimpleNamespace(shapes=shapes), layers=['F.Cu', 'B.Cu'])
    pieces, idx = Ctx._pieces(c, 'N')
    refs = sorted(sorted(sh.get('ref') for L, sh in g) for g in pieces)
    assert ['Q1.3', 'via'] in refs                            # overlaps by 0.075 mm: one piece
    assert ['D1.1', 'trk'] in refs                            # the track's end is 0.03 mm off the rim, its edge on it
    assert ['Q2.1'] in refs and ['via'] in refs               # 0.125 mm apart: two pieces


def test_fill_seeds():
    from pcbroute.__main__ import fill_seeds
    assert fill_seeds([('keep', 1)], 3) == [('keep', 1), ('keep', 2), ('keep', 3)]
    assert fill_seeds([('a', 1), ('b', 1)], 5) == [('a', 1), ('b', 1), ('a', 2), ('b', 2), ('a', 3)]
    assert fill_seeds([('a', 1), ('a', 2)], 1) == [('a', 1), ('a', 2)]


def test_renegotiate_window():
    from pcbroute.hotspot import renegotiate, _crosses, merge
    assert _crosses([0, 0], [10, 10], (4, 4, 5, 5)) and not _crosses([0, 0], [10, 0], (4, 4, 5, 5))
    assert _crosses([4.5, 4.5], [4.6, 4.6], (4, 4, 5, 5)) and not _crosses([0, 6], [6, 6], (4, 4, 5, 5))
    res = {'segs': {'A': [['F.Cu', [0, 4.5], [10, 4.5]]], 'B': [['F.Cu', [0, 20], [10, 20]]], 'GND': [['F.Cu', [0, 4.5], [9, 4.5]]],
                    'RF_X': [['F.Cu', [4.5, 0], [4.5, 9]]], 'S': [['F.Cu', [4.4, 0], [4.4, 9]]], 'P': [['F.Cu', [4.2, 0], [4.2, 9]]], 'N': [['F.Cu', [0, 30], [1, 30]]]},
           'vias': {'C': [[4.5, 4.6]]}, 'pairs': [['P', 'N']], 'assign': {'g': {'map': {'S': 'A1'}}}}
    mp = {'nets': [{'net': 'F', 'kind': 'blocked'}, {'net': 'Z', 'kind': 'fixed'}],
          'hotspots': [{'nets': ['F'], 'bbox': [4, 4, 5, 5], 'size': [1, 1]}, {'nets': ['Z'], 'bbox': [0, 19, 10, 21], 'size': [10, 2]}]}
    got = renegotiate({'protect': ['^RF_']}, {}, res, mp, {'F'})
    assert got == {'A', 'C', 'P', 'N'}          # not B (only in a walled-in window), GND, RF_X, S (swap group)
    assert renegotiate({}, {'hotspot_renegotiate': False}, res, mp, {'F'}) == set()
    # merge keeps pairs of nets not routed again, as lists
    r0 = dict(res, nets=['A', 'P', 'N'], failed=[], w={}, lengths={}, stubs=[], init='keep', seed=1, stage='s',
              pairs_failed=[{'pair': ['Q', 'R'], 'why': 'x'}], pairs=[['P', 'N'], ['Q2', 'R2']])
    b2 = {'segs': {}, 'vias': {}, 'nets': ['P', 'N'], 'failed': [], 'pairs': [['P', 'N']], 'pairs_failed': []}
    m = merge(r0, {'P', 'N'}, b2)
    assert m['pairs'] == [['Q2', 'R2'], ['P', 'N']] and m['pairs_failed'] == [{'pair': ['Q', 'R'], 'why': 'x'}]


def test_cut_capacity_counts_room_and_crossings():
    # a 2 mm gap (x 4..6) between walls, on one layer; tracks 0.1 + 0.1 clearance: pitch 0.2
    FG = 0.05
    m = types.SimpleNamespace(FG=FG, X0=0.0, Y0=0.0)
    m.free_pts = lambda L, net, w, J, I: (I * FG >= 4.0 - 1e-9) & (I * FG <= 6.0 + 1e-9)
    ctx = types.SimpleNamespace(m=m, layers=['F'], r=types.SimpleNamespace(netw={'A': 0.1}, netwl={}),
                                R=types.SimpleNamespace(clearance=lambda n: 0.1))
    h = {'bbox': [4.5, 0.0, 5.5, 10.0], 'nets': ['A']}        # tall: cuts are horizontal
    segs = {'n%d' % k: [('F', (4.0 + 0.2 * k, -1.0), (4.0 + 0.2 * k, 11.0))] for k in range(10)}
    recs = [{'net': 'A', 'path': [[5.0, -1.0], [5.0, 11.0]]}]
    c = hotspot.cut_capacity(ctx, {'segs': segs}, h, recs, margin=2.0)
    assert c['room'] == 11 and c['per_layer'] == {'F': 11}     # 2 mm / 0.2 + 1
    assert c['demand'] == 11 and c['nets'] == 11
    segs['n10'] = [('F', (5.1, -1.0), (5.1, 11.0))]
    assert hotspot.cut_capacity(ctx, {'segs': segs}, h, recs, margin=2.0)['demand'] == 12


def test_pads_at_finds_the_pad_a_power_stub_ends_in():
    sq = lambda x, y: [[x - 0.2, y - 0.2], [x + 0.2, y - 0.2], [x + 0.2, y + 0.2], [x - 0.2, y + 0.2]]
    board = {'shapes': {'F': [{'k': 'poly', 'pts': sq(1, 1), 'net': 'GND', 'ref': 'C1.2'},
                              {'k': 'poly', 'pts': sq(3, 1), 'net': 'VCC', 'ref': 'C1.1'}]}}
    assert hotspot._pads_at(board, (1.05, 1.0), 'GND') == [['C1', '2']]
    assert hotspot._pads_at(board, (3.0, 1.0), 'GND') == []


def test_alone_failures_unknown_net_counts_as_failing():
    from pcbroute import unblock

    class R:
        def route_net(self, n, T, c):
            return [1]

    class C:
        groups = []
        blocks = None
        nets = ['A']
        fixed_terms = {'A': []}
        r = R()

        def terms(self, n):
            return self.fixed_terms[n]

    assert unblock.alone_failures(C(), ['A', '+PWR']) == ['+PWR']


def test_turns_in_place_come_early():
    from pcbroute.unblock import order_candidates
    offs = [(round(0.1 * k, 2), 0.0, 0) for k in range(1, 30)] + [(0.0, 0.0, 90), (0.0, 0.0, 180), (0.0, 0.0, 270)] + \
           [(round(0.1 * k, 2), 0.0, 90) for k in range(1, 30)]
    o = order_candidates(offs, prefer=(1.0, 0.0))
    assert o[2:5] == [(0.0, 0.0, 180), (0.0, 0.0, 90), (0.0, 0.0, 270)]
    o = order_candidates(offs)
    assert o[1] == (0.0, 0.0, 180)
    assert sorted(o) == sorted(offs)


def test_unblock_rips_are_routed_again_in_the_same_stage():
    """copper unblock rips for a walled-in net belongs to other nets: their signal nets join the stage, the
    power pads a ripped item ended on go back to the stage's fan-out (on a test board six nets went open after a
    finish round, the last round has nothing after it)"""
    from pcbroute.unblock import rejoin
    sq = lambda x, y, s: [[x - s, y - s], [x + s, y - s], [x + s, y + s], [x - s, y + s]]
    board = {'shapes': {'F.Cu': [{'k': 'poly', 'pts': sq(1.0, 1.0, 0.2), 'net': 'GND', 'ref': 'C1.2'},
                                 {'k': 'poly', 'pts': sq(5.0, 1.0, 0.2), 'net': 'GND', 'ref': 'C2.2'}]}}
    items = [{'k': 'seg', 'layer': 'F.Cu', 'a': [1.0, 1.0], 'b': [2.0, 1.0], 'net': 'GND'},
             {'k': 'seg', 'layer': 'In2.Cu', 'a': [3.0, 3.0], 'b': [4.0, 3.0], 'net': '/SIG_A'},
             {'k': 'via', 'x': 4.0, 'y': 3.0, 'net': '/SIG_A'}]
    st = {'nets': {'unconnected': True, 'match': []}, 'fanout': {'nets': ['^GND$']}}
    out = rejoin(st, items, board, lg=lambda *a: None)
    assert out['nets']['match'] == ['^/SIG_A$'] and out['nets']['unconnected'] and out['nets']['rejoin'] == ['/SIG_A']
    assert out['fanout']['extra_pads'] == [['C1', '2']]
    assert st['nets']['match'] == [] and 'extra_pads' not in st['fanout']          # the input is not changed
    # no fan-out in the stage: only the signal nets
    out2 = rejoin({'nets': {'match': ['^X$']}}, items, board, lg=lambda *a: None)
    assert out2['nets']['match'] == ['^X$', '^/SIG_A$'] and 'fanout' not in out2


def test_ball_way_out_on_its_own_layer(tmp_path):
    """an outer-ring ball leaves the array on its own layer with no via; the router state of the net is
    left as it was"""
    from tests.test_miniboard import build, signal_stage
    from pcbroute.stage import Ctx, Component
    from pcbroute.hotspot import _ball_way_out
    cfg, b = build(tmp_path)
    ctx = Ctx(cfg, signal_stage(['F.Cu', 'B.Cu']), [])
    p = next(q for q in b['pads'] if q['ref'] == 'U1' and q['net'] == 'S0')
    comp = Component(b, 'U1')
    before = (ctx.r.netw.get('S0'), ctx.r.netlay.get('S0'), ctx.r.netvia.get('S0'))
    assert _ball_way_out(ctx, p, comp, 'S0')
    assert (ctx.r.netw.get('S0'), ctx.r.netlay.get('S0'), ctx.r.netvia.get('S0')) == before


def test_ball_walled_in_has_no_way_out(tmp_path):
    """a ball inside a closed frame of another net's copper on its layer has no way out without a via"""
    import json
    from tests.test_miniboard import build, signal_stage
    from pcbroute.stage import Ctx, Component
    from pcbroute.hotspot import _ball_way_out
    cfg, b = build(tmp_path)
    p = next(q for q in b['pads'] if q['ref'] == 'U1' and q['net'] == 'S0')
    x0, y0, x1, y1 = p['x'] - 0.5, p['y'] - 0.5, p['x'] + 0.5, p['y'] + 0.5
    for a, c in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        b['shapes']['F.Cu'].append({'k': 'seg', 'a': list(a), 'b': list(c), 'r': 0.1, 'net': 'GND', 'ref': 'trk'})
    open(cfg['board_json'], 'w').write(json.dumps(b))
    ctx = Ctx(cfg, signal_stage(['F.Cu', 'B.Cu']), [])
    assert not _ball_way_out(ctx, p, Component(b, 'U1'), 'S0')


def test_named_blocker_found_by_test(tmp_path):
    """a net walled in at one end by another net's loose track: that net is named, and only its copper near
    the end is ripped (on a test board a net routed in the relaxed context, yet the real masks blocked it)"""
    import json
    from tests.test_miniboard import build, signal_stage
    from pcbroute.stage import Ctx
    from pcbroute.unblock import named_blocker, alone_failures, prep
    cfg, b = build(tmp_path)
    p = next(q for q in b['pads'] if q['ref'] == 'J1' and q['net'] == 'S0')
    x0, y0, x1, y1 = p['x'] - 0.45, p['y'] - 0.45, p['x'] + 0.45, p['y'] + 0.45
    for a, c in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        b['shapes']['F.Cu'].append({'k': 'seg', 'a': list(a), 'b': list(c), 'r': 0.05, 'net': 'S4', 'ref': 'trk'})
    b['shapes']['F.Cu'].append({'k': 'seg', 'a': [2.0, 9.0], 'b': [4.0, 9.0], 'r': 0.05, 'net': 'S4', 'ref': 'trk'})  # far away
    open(cfg['board_json'], 'w').write(json.dumps(b))
    st = dict(signal_stage(['F.Cu']), nets={'match': ['^S0$']}, auto_rip=[], auto_moves=[])
    ctx = Ctx(cfg, st, [])
    assert alone_failures(ctx) == ['S0']
    pool = Ctx(cfg, st, [], relax='copper').relaxed
    m, items = named_blocker(cfg, st, [], ctx, 'S0', pool)
    assert m == 'S4' and len(items) == 4 and all(it['k'] == 'seg' for it in items)


def test_named_blocker_never_rips_a_power_net_whole(tmp_path):
    """a power net is ripped near the blocked end only, never whole, and no rip exceeds max_items"""
    import json
    from tests.test_miniboard import build, signal_stage
    from pcbroute.stage import Ctx
    from pcbroute.unblock import named_blocker
    cfg, b = build(tmp_path)
    p = next(q for q in b['pads'] if q['ref'] == 'J1' and q['net'] == 'S0')
    # a long GND track runs past the pad (far end beyond the cut) and closes the frame
    x0, y0, x1, y1 = p['x'] - 0.45, p['y'] - 0.45, p['x'] + 0.45, p['y'] + 0.45
    for a, c in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        b['shapes']['F.Cu'].append({'k': 'seg', 'a': list(a), 'b': list(c), 'r': 0.05, 'net': 'GND', 'ref': 'trk'})
    b['shapes']['F.Cu'].append({'k': 'seg', 'a': [2.0, 9.0], 'b': [4.0, 9.0], 'r': 0.05, 'net': 'GND', 'ref': 'trk'})
    open(cfg['board_json'], 'w').write(json.dumps(b))
    st = dict(signal_stage(['F.Cu']), nets={'match': ['^S0$']}, auto_rip=[], auto_moves=[])
    ctx = Ctx(cfg, st, [])
    pool = Ctx(cfg, st, [], relax='copper').relaxed
    m, items = named_blocker(cfg, st, [], ctx, 'S0', pool)
    if m is not None:
        assert m == 'GND' and len(items) == 4          # the frame near the end, not the far track
    m, items = named_blocker(cfg, st, [], ctx, 'S0', pool, max_items=2)
    assert m is None and items == []


def test_pair_mate_by_suffix():
    import types
    from pcbroute.unblock import pair_mate
    ctx = types.SimpleNamespace(pads={'/RF/TXB_P': [1], '/RF/TXB_N': [1], 'CLK+': [1], 'CLK-': [1], 'LONE_P': [1]})
    assert pair_mate('/RF/TXB_N', ctx, {}) == '/RF/TXB_P'
    assert pair_mate('/RF/TXB_P', ctx, {}) == '/RF/TXB_N'
    assert pair_mate('CLK-', ctx, {}) == 'CLK+'
    assert pair_mate('LONE_P', ctx, {}) is None
    assert pair_mate('GND', ctx, {}) is None


def test_scenarios_with_the_same_inputs_are_reused(tmp_path, monkeypatch):
    """a scenario that ran with the same stage, earlier results and board is not routed again"""
    import pcbroute.__main__ as M
    calls = []

    class FakeFut:
        def __init__(self, r): self.r = r
        def result(self): return self.r

    class FakeEx:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def submit(self, fn, cfg, st, results, i, s, logp):
            calls.append((i, s))
            return FakeFut({'init': i, 'seed': s, 'failed': [], 'conflicts': 0, 'nvias': s, 'length': 1.0})
    monkeypatch.setattr(M, 'ProcessPoolExecutor', FakeEx)
    M._SCEN.clear()
    cfg = {'out': str(tmp_path), 'board_json': None}
    st = {'name': 'x', 'nets': {}}
    M.run_scenarios(cfg, st, [], 2, [('keep', 1), ('keep', 2)])
    M.run_scenarios(cfg, st, [], 2, [('keep', 1), ('keep', 3)])
    assert calls == [('keep', 1), ('keep', 2), ('keep', 3)]
    M.run_scenarios(cfg, dict(st, auto_rip=[{'items': []}]), [], 2, [('keep', 1)])     # other inputs: routed
    assert calls[-1] == ('keep', 1) and len(calls) == 4
