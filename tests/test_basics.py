import os
import math
from pcbroute import detect
from pcbroute.stage import rip_fn, move_part, apply_assign


def bga(ref, n, pitch, x0=10.0, y0=10.0, net=lambda i, j: 'N%d_%d' % (i, j)):
    return [{'ref': ref, 'n': '%s%d' % (chr(65 + i), j + 1), 'net': net(i, j), 'x': x0 + j * pitch, 'y': y0 + i * pitch,
             'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': 'IO_L%dP_%d' % (j, 14 if i < n // 2 else 15), 'type': ''}
            for i in range(n) for j in range(n)]


def qfn(ref, per_side, pitch, x0=50.0, y0=50.0):
    out = []; k = 0; span = (per_side - 1) * pitch
    for s in range(4):
        for i in range(per_side):
            t = i * pitch
            x, y = [(x0 + t, y0), (x0 + span + 1, y0 + t), (x0 + span - t, y0 + span + 1), (x0 - 1, y0 + span - t)][s]
            k += 1
            out.append({'ref': ref, 'n': str(k), 'net': 'Q%d' % k, 'x': x, 'y': y, 'side': 'F', 'th': False,
                        'layers': ['F.Cu'], 'fn': '', 'type': ''})
    return out


def test_bga_detected_qfn_not():
    b = {'pads': bga('U1', 10, 0.8) + qfn('U2', 12, 0.5)}
    # every BGA net also lands somewhere else, so the pins count as signals
    b['pads'] += [dict(p, ref='J1', n=p['n']) for p in b['pads'] if p['ref'] == 'U1']
    found = {x['ref']: x for x in detect.bgas(b)}
    assert 'U1' in found and 'U2' not in found
    u = found['U1']
    assert abs(u['pitch'] - 0.8) < 1e-6 and u['cols'] == 10 and u['deepest_signal_ring'] == 5 and u['needs_escape']
    assert not u['escape']['via_in_pad']


def test_bus_through_series_resistor():
    pads = [
        {'ref': 'U1', 'n': '1', 'net': 'A', 'x': 0, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': 'IO_L1P_34'},
        {'ref': 'R1', 'n': '1', 'net': 'A', 'x': 1, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
        {'ref': 'R1', 'n': '2', 'net': 'B', 'x': 2, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
        {'ref': 'U2', 'n': '1', 'net': 'B', 'x': 3, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
        {'ref': 'U1', 'n': '2', 'net': 'C', 'x': 0, 'y': 1, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': 'IO_L2P_34'},
        {'ref': 'U2', 'n': '2', 'net': 'C', 'x': 3, 'y': 1, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
        {'ref': 'U2', 'n': '3', 'net': 'GND', 'x': 3, 'y': 2, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
        {'ref': 'U1', 'n': '3', 'net': 'GND', 'x': 0, 'y': 2, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
    ]
    b = {'pads': pads}
    assert detect.bus_nets(b, 'U1', 'U2') == ['A', 'B', 'C']
    assert detect.banks(b, 'U1') == {'34': ['1', '2']}


def test_rip_items_and_regions():
    skip = rip_fn([{'items': [{'k': 'seg', 'layer': 'F.Cu', 'a': [1, 2], 'b': [3, 4]}, {'k': 'via', 'x': 5, 'y': 5}]},
                   {'nets': ['^GND$'], 'region': [0, 0, 1, 1]}])
    seg = {'k': 'seg', 'a': [3, 4], 'b': [1, 2], 'r': 0.05, 'net': 'X', 'ref': 'trk'}
    assert skip(seg, 'F.Cu') and not skip(seg, 'B.Cu')
    assert skip({'k': 'circ', 'x': 5.0, 'y': 5.0, 'r': 0.1, 'net': 'Y', 'ref': 'hole'}, 'In1.Cu')
    assert skip({'k': 'circ', 'x': 0.5, 'y': 0.5, 'r': 0.1, 'net': 'GND', 'ref': 'via'}, 'F.Cu')
    assert not skip({'k': 'circ', 'x': 2, 'y': 2, 'r': 0.1, 'net': 'GND', 'ref': 'via'}, 'F.Cu')
    # pads and pad holes are never ripped
    assert not skip({'k': 'circ', 'x': 5.0, 'y': 5.0, 'r': 0.1, 'net': 'Y', 'ref': 'hole', 'id': 'J1.1'}, 'F.Cu')


def test_move_and_assign():
    b = {'pads': [{'ref': 'R1', 'n': '1', 'net': 'A', 'x': 1, 'y': 1}, {'ref': 'U1', 'n': 'A1', 'net': 'S1', 'x': 0, 'y': 0},
                  {'ref': 'U1', 'n': 'A2', 'net': 'S2', 'x': 0, 'y': 1}],
         'shapes': {'F.Cu': [{'k': 'poly', 'pts': [[0.9, 0.9], [1.1, 0.9], [1.1, 1.1]], 'net': 'A', 'ref': 'R1.1'},
                             {'k': 'poly', 'pts': [[0, 0], [0.1, 0], [0.1, 0.1]], 'net': 'S1', 'ref': 'U1.A1'}]},
         'footprints': [{'ref': 'R1', 'x': 1, 'y': 1, 'side': 'F', 'crtyd': [0.5, 0.5, 1.5, 1.5]}]}
    move_part(b, 'R1', 0.5, 0)
    assert b['pads'][0]['x'] == 1.5 and b['shapes']['F.Cu'][0]['pts'][0] == [1.4, 0.9] and b['footprints'][0]['crtyd'][0] == 1.0
    apply_assign(b, {'U1': {'S1': 'A2', 'S2': 'A1'}})
    assert b['pads'][1]['net'] == 'S2' and b['pads'][2]['net'] == 'S1' and b['shapes']['F.Cu'][1]['net'] == 'S2'


def test_movable():
    from pcbroute.stage import movable
    assert movable({}, 'R5', 2) and not movable({}, 'R5', 4) and not movable({}, 'U3', 2)
    assert movable({'move_max_pads': 4}, 'C1', 4)
    assert movable({'movable': ['J7', 'Q.*']}, 'J7', 6) and movable({'movable': ['J7', 'Q.*']}, 'Q2', 3)


def test_escape_demand_keeps_vias_off_the_way_out():
    from pcbroute.pins import Component, escape_demand
    # 4x4 balls at 0.8 mm; column x=0 carries signals that leave upwards (their net goes to y=-20)
    pads = []
    for i in range(4):
        for j in range(4):
            net = 'S%d' % j if i == 0 else '+1V0'
            pads.append({'ref': 'U1', 'n': '%d%d' % (i, j), 'x': 0.8 * i, 'y': 0.8 * j, 'net': net, 'layers': ['F.Cu'], 'th': False})
    pads += [{'ref': 'J1', 'n': str(j), 'x': 0.0, 'y': -20.0, 'net': 'S%d' % j, 'layers': ['F.Cu'], 'th': False} for j in range(4)]
    board = {'pads': pads, 'shapes': {}}
    c = Component(board, 'U1')
    sc = escape_demand(board, c, 0.4 + 0.175)
    assert sc(0.4, 0.4, []) > sc(1.2, 0.4, [])         # next to the signal column costs more than one column over
    assert sc(1.2, 1.2, [(1.2, 0.4, '+1V0')]) < sc(1.2, 1.2, [])   # lining up with a placed via is cheaper


def test_plan_all_lines_vias_up():
    from pcbroute.pins import Component, Escapes, escape_demand

    class M:            # a model where every spot is free
        G = 0.05; via_dia = 0.35; via_drill = 0.2; layers = ['F.Cu']; FG = 0.05

        class R:
            hole_to_hole = 0.25; min_clearance = 0.1; hole_clearance = 0.2

            @staticmethod
            def clearance(n):
                return 0.1

        def via_ok(self, x, y, net):
            return True

        def free(self, L, net, w):
            import numpy as np
            return np.ones((400, 400), bool)

        def free_pts(self, L, net, w, J, I):
            import numpy as np
            return np.ones(len(J), bool)

        def fi(self, x, y):
            return int(y / 0.05) + 100, int(x / 0.05) + 100
    pads = []
    for i in range(5):
        for j in range(5):
            net = 'S%d' % j if i in (0, 2, 4) else 'GND'
            pads.append({'ref': 'U1', 'n': '%d%d' % (i, j), 'x': 0.8 * i, 'y': 0.8 * j, 'net': net, 'layers': ['F.Cu'], 'th': False})
    pads += [{'ref': 'J1', 'n': str(j), 'x': 0.8 * 2, 'y': -20.0, 'net': 'S%d' % j, 'layers': ['F.Cu'], 'th': False} for j in range(5)]
    board = {'pads': pads, 'shapes': {}}
    c = Component(board, 'U1')
    e = Escapes(M(), c, {'via_in_pad': False, 'dogbone': 'diag'})
    e.score = escape_demand(board, c, 0.4 + 0.175)
    items = [(n, 'GND') for n, p in c.pads.items() if p['net'] == 'GND']
    got = e.plan_all(items)
    assert len(got) == len(items)
    xs = {round(v[0], 3) for v in got.values()}
    assert len(xs) <= 2          # the vias stand in columns (the signals leave vertically)


def test_move_part_turns_like_kicad():
    # KiCad: a 2-pad part at (7.8, 55.4) with pads at y -/+ 0.4, turned 90 deg -> pad 1 at (7.4, 55.4), pad 2 at (8.2, 55.4)
    b = {'pads': [{'ref': 'C1', 'n': '1', 'x': 7.8, 'y': 55.0}, {'ref': 'C1', 'n': '2', 'x': 7.8, 'y': 55.8}],
         'footprints': [{'ref': 'C1', 'x': 7.8, 'y': 55.4, 'rot': 0.0, 'crtyd': [7.5, 54.7, 8.1, 56.1]}],
         'shapes': {'F.Cu': [{'k': 'poly', 'ref': 'C1.1', 'pts': [[7.7, 54.9], [7.9, 54.9], [7.9, 55.1], [7.7, 55.1]]}]}}
    move_part(b, 'C1', 0.5, 0, 90)
    assert [(round(p['x'], 3), round(p['y'], 3)) for p in b['pads']] == [(7.9, 55.4), (8.7, 55.4)]
    f = b['footprints'][0]
    assert f['rot'] == 90 and [round(v, 3) for v in f['crtyd']] == [7.6, 55.1, 9.0, 55.7]
    assert sorted((round(x, 3), round(y, 3)) for x, y in b['shapes']['F.Cu'][0]['pts'])[0] == (7.8, 55.3)


def test_free_kernel_matches_numpy_form():
    """the fused free() kernel gives the same mask as the numpy expression, ties included"""
    import numpy as np
    from pcbroute.model import _free_grid
    rng = np.random.default_rng(3); f4 = np.float32
    for t in range(20):
        NY, NX, nn = 40, 50, 6
        CL = rng.choice([0.1, 0.127, 0.2], nn).astype(np.float32)
        N1 = rng.integers(0, nn, (NY, NX)).astype(np.int32); N2 = rng.integers(0, nn, (NY, NX)).astype(np.int32)
        h, M, c = 0.0635, 0.002, 0.127
        D1 = (rng.integers(0, 40, (NY, NX)) * 0.01).astype(np.float32)
        D2 = D1 + (rng.integers(0, 40, (NY, NX)) * 0.01).astype(np.float32)
        D1[::3] = f4(h + max(c, CL[0])) + f4(M)       # exact ties
        edge = (rng.random((NY, NX)) * 0.5).astype(np.float32); en = 0.2
        n = int(t % nn)
        need1 = h + np.maximum(c, CL[N1]) + M; need2 = h + np.maximum(c, CL[N2]) + M
        ref = np.where(N1 == n, D2 >= need2, (D1 >= need1) & ((N2 == n) | (D2 >= need2))) & (edge >= en)
        BIGA = np.full((NY, NX), 1e9, np.float32)
        got = _free_grid(D1, N1, D2, N2, CL, n, f4(c), f4(h), f4(M), edge, f4(en), BIGA, BIGA)
        assert (got == ref).all()
        # a neck-down region over the left half: half width and clearances capped there
        KH = BIGA.copy(); KC = BIGA.copy(); KH[:, :NX // 2] = f4(0.05); KC[:, :NX // 2] = f4(0.1)
        hh = np.minimum(f4(h), KH); cc = np.minimum(f4(c), KC)
        n1 = hh + np.maximum(cc, np.minimum(CL[N1], KC)) + f4(M); n2 = hh + np.maximum(cc, np.minimum(CL[N2], KC)) + f4(M)
        ref2 = np.where(N1 == n, D2 >= n2, (D1 >= n1) & ((N2 == n) | (D2 >= n2))) & (edge >= en)
        got2 = _free_grid(D1, N1, D2, N2, CL, n, f4(c), f4(h), f4(M), edge, f4(en), KH, KC)
        assert (got2 == ref2).all() and got2.sum() >= got.sum()


def test_escape_matching_serves_every_pin_greedy_would_starve():
    from pcbroute.pins import Escapes
    e = Escapes.__new__(Escapes); e.placed = []; e.o = {}
    cands = {'A': [(0, 0), (1, 0)], 'B': [(0, 0)]}          # A prefers B's only spot
    e.candidates = lambda n, toward=None: cands[n]
    e.ok = lambda n, net, x, y, own: not any((a, b) == (x, y) for a, b, _ in e.placed)
    greedy = Escapes.__new__(Escapes); greedy.placed = []; greedy.o = {}
    greedy.candidates = e.candidates; greedy.ok = lambda n, net, x, y, own: not any((a, b) == (x, y) for a, b, _ in greedy.placed)
    assert greedy.plan('A', 'a') == (0, 0) and greedy.plan('B', 'b') is None
    got = e.plan_match([('A', 'a'), ('B', 'b')])
    assert got == {'A': (1, 0), 'B': (0, 0)}


def test_neck_split_width_and_rule():
    from pcbroute import neck
    R = [{'ref': 'U1', 'box': [0.0, 0.0, 2.0, 2.0], 'w': 0.1, 'c': 0.1}]
    segs = neck.split(R, [('F', (1.0, 1.0), (5.0, 1.0)), ('F', (3.0, 3.0), (4.0, 3.0))])
    assert segs == [('F', (1.0, 1.0), (2.0, 1.0)), ('F', (2.0, 1.0), (5.0, 1.0)), ('F', (3.0, 3.0), (4.0, 3.0))]
    assert [neck.width(R, a, b, 0.18) for L, a, b in segs] == [0.1, 0.18, 0.18]
    assert neck.cap(R, *segs[0][1:]) == 0.1 and neck.cap(R, *segs[1][1:]) is None
    t = neck.dru(R, '(version 1)\n(rule "own" (constraint clearance (min 0.2mm)))\n')
    assert t.count('(version') == 1 and 'intersectsCourtyard(\'U1\')' in t and '(rule "own"' in t


def test_exact_check_gives_vias_the_neck_clearance():
    from pcbroute.check import new_shapes
    neck = [{'ref': 'U9', 'box': [0, 0, 5, 5], 'w': 0.1, 'c': 0.1}]
    res = {'segs': {}, 'vias': {'A': [(1.0, 1.0), (9.0, 9.0)]}, 'stubs': [], 'w': {}}
    sh = new_shapes([res], ['F.Cu'], (0.35, 0.2), neck=neck)['F.Cu']
    vias = [s for s in sh if s['ref'] == 'via']
    assert [s.get('nc') for s in vias] == [0.1, None]
    assert all('nc' not in s for s in sh if s['ref'] == 'hole')


def test_plain_pass_checks_with_design_rules(tmp_path, monkeypatch):
    """the plain pass writes a new board per net; KiCad must check it with the design rules (neck-down) beside
    it, or every result fails on clearance inside the neck-down regions and none is kept"""
    import pcbroute.__main__ as m
    proj = tmp_path / 'in.kicad_pro'; proj.write_text('{}')
    (tmp_path / 'in.kicad_dru').write_text('(version 1)\n')
    out = tmp_path / 'out'; out.mkdir()
    cfg = {'out': str(out), 'project': str(proj), 'stages': []}
    seen = []
    monkeypatch.setattr(m, 'finish_stage', lambda c: {'name': 'finish', 'nets': {}})
    monkeypatch.setattr(m, 'extract', lambda *a, **k: None)
    monkeypatch.setattr(m, 'run_stage', lambda *a, **k: {'segs': {'N': [1]}, 'vias': {}})
    monkeypatch.setattr(m, 'legalize_results', lambda *a, **k: None)
    monkeypatch.setattr(m, 'apply', lambda c, r, cur, nxt, ours=None: (open(nxt, 'w').write(''), {'added': [], 'dangling': 0})[1])

    def drc_summary(c, board, added=None):
        seen.append(os.path.exists(os.path.splitext(board)[0] + '.kicad_dru'))
        return {'unconnected': 1, 'unconnected_real': 1, 'violations': {}, 'unconnected_nets': ['N']}
    monkeypatch.setattr(m, 'drc_summary', drc_summary)
    d = {'unconnected_real': 1, 'violations': {}, 'unconnected_nets': ['N']}
    m.plain_pass(cfg, type('A', (), {'jobs': 1})(), str(tmp_path / 'b.kicad_pcb'), d, [], {'stages': [], 'rounds': []})
    assert seen == [True]


def test_plain_better_counts_dangling_against_the_gain():
    from pcbroute.__main__ import plain_better
    d = {'unconnected_real': 24, 'violations': {'courtyards_overlap': 1, 'track_dangling': 4}}
    assert plain_better(d, {'unconnected_real': 22, 'violations': {'courtyards_overlap': 1, 'track_dangling': 5}})
    assert not plain_better(d, {'unconnected_real': 23, 'violations': {'courtyards_overlap': 1, 'track_dangling': 6}})
    assert not plain_better(d, {'unconnected_real': 20, 'violations': {'courtyards_overlap': 1, 'clearance': 1, 'track_dangling': 4}})
    assert not plain_better(d, None)


def test_plain_better_keeps_a_rip_trial_only_when_the_real_count_drops():
    # a rip that closes one net and opens another (ripped a pad's plane via) leaves fewer dangling ends: a trade
    from pcbroute.__main__ import plain_better
    d = {'unconnected_real': 6, 'unconnected': 9, 'violations': {'track_dangling': 7}}
    d2 = {'unconnected_real': 6, 'unconnected': 9, 'violations': {'track_dangling': 5}}
    assert plain_better(d, d2)
    assert not plain_better(d, d2, strict=True)
    assert plain_better(d, dict(d2, unconnected_real=5), strict=True)
    # no net closed, but a zone piece joined and nothing worse: no trade, kept
    assert plain_better(d, dict(d2, unconnected=8, violations={'track_dangling': 7}), strict=True)
    assert not plain_better(d, dict(d2, unconnected=8, violations={'track_dangling': 8}), strict=True)


def test_plain_pass_fans_out_only_its_own_power_net(tmp_path, monkeypatch):
    import pcbroute.__main__ as m
    proj = tmp_path / 'in.kicad_pro'; proj.write_text('{}')
    out = tmp_path / 'out'; out.mkdir()
    cfg = {'out': str(out), 'project': str(proj), 'stages': [], 'finish': {}, 'layers': {'signal': ['F.Cu']}}
    seen = []
    monkeypatch.setattr(m, 'extract', lambda *a, **k: None)
    def run_stage(c, st, prev, jobs):
        seen.append((st.get('fanout') or {}).get('nets'))
        return {'segs': {}, 'vias': {'OTHER': [1]}}     # copper of another net only: no route for this one
    monkeypatch.setattr(m, 'run_stage', run_stage)
    monkeypatch.setattr(m, 'islands', lambda *a, **k: [])        # no KiCad: the board file doesn't exist, so no pieces
    monkeypatch.setattr(m, 'apply', lambda *a, **k: (_ for _ in ()).throw(AssertionError('applied')))
    d = {'unconnected': 2, 'unconnected_real': 2, 'violations': {}, 'unconnected_nets': ['+3V3', 'SIG']}
    m.plain_pass(cfg, type('A', (), {'jobs': 1})(), str(tmp_path / 'b.kicad_pcb'), d, [], {'stages': [], 'rounds': []})
    assert seen == [['^\\+3V3$'], None]


def test_plain_pass_routes_power_pairs_end_to_end(tmp_path, monkeypatch):
    """after its fan-out, a power net's KiCad pairs (two pieces of copper, no zone) are tried one by one, each
    with only that pair as the board's unconnected items and no fan-out"""
    import pcbroute.__main__ as m
    proj = tmp_path / 'in.kicad_pro'; proj.write_text('{}')
    out = tmp_path / 'out'; out.mkdir()
    cfg = {'out': str(out), 'project': str(proj), 'stages': [], 'finish': {}, 'layers': {'signal': ['F.Cu']}}
    known = []
    monkeypatch.setattr(m, 'extract', lambda c, drc_known=None: known.append([u['items'][0]['x'] for u in drc_known['raw_unconnected']]))
    fans = []; rejoin = []
    def run_stage(c, st, prev, jobs):
        f = st.get('fanout'); fans.append(bool(f) and ('only' if f.get('only_extra') else True))
        rejoin.append(st['nets'].get('rejoin'))
        return {'segs': {}, 'vias': {}}
    monkeypatch.setattr(m, 'run_stage', run_stage)
    monkeypatch.setattr(m, 'islands', lambda *a, **k: [])        # no KiCad: the board file doesn't exist, so no pieces
    tr = lambda x: {'k': 'track', 'x': x, 'y': 0.0, 'layer': 'B.Cu'}
    raw = [{'net': '+3V3', 'items': [tr(1.0), tr(2.0)]},
           {'net': '+3V3', 'items': [tr(3.0), {'k': 'zone', 'x': 3.0, 'y': 1.0}]},      # to a zone: the fan-out's job
           {'net': '+3V3', 'items': [{'k': 'pad', 'x': 5.0, 'y': 0.0}, tr(6.0)]}]
    d = {'unconnected': 3, 'unconnected_real': 3, 'violations': {}, 'unconnected_nets': ['+3V3'], 'raw_unconnected': raw}
    m.plain_pass(cfg, type('A', (), {'jobs': 1})(), str(tmp_path / 'b.kicad_pcb'), d, [], {'stages': [], 'rounds': []})
    # each pair: at the class width, then narrow, then with the blocker rips (nothing routes here); the rip trial
    # keeps a fan-out only for the power pads its rips cut off
    assert fans == [True, False, False, 'only', False, False, 'only']
    assert rejoin == [['+3V3']] * 7      # select_nets drops power nets unless rejoined
    assert known == [[1.0, 3.0, 5.0], [1.0], [1.0], [1.0], [5.0], [5.0], [5.0]]


def test_round_better_counts_zone_pieces_and_violations_in_order():
    from pcbroute.__main__ import round_better
    v = lambda real, tot, viol: {'unconnected_real': real, 'unconnected': tot, 'violations': {'x': viol}}
    assert round_better(v(11, 20, 9), v(12, 14, 0))       # fewer real items wins
    assert not round_better(v(12, 14, 0), v(11, 20, 9))
    assert round_better(v(12, 13, 5), v(12, 14, 0))        # as many real: fewer zone pieces
    assert round_better(v(12, 14, 1), v(12, 14, 2))        # then fewer violations
    assert not round_better(v(12, 14, 2), v(12, 14, 2))    # a tie is no progress
    assert not round_better(None, v(12, 14, 2))


def test_pair_ends_with_a_filter_on_each_net():
    from pcbroute import pairs
    pad = lambda ref, n, x, y: {'ref': ref, 'n': n, 'x': x, 'y': y, 'layers': ['F.Cu']}

    class C:
        pass
    c = C()
    # balls side by side, then an inductor couple 2 mm away, then capacitors further out
    c.pads = {'X_P': [pad('U1', 'A1', 0, 0), pad('L1', '2', 2.0, -0.4), pad('C1', '1', 4.0, -1.5)],
              'X_N': [pad('U1', 'A2', 0, 0.8), pad('L2', '1', 2.0, 1.2), pad('C2', '1', 4.0, 2.5)]}
    e = pairs._ends(c, 'X_P', 'X_N')
    assert [(a['ref'], b['ref']) for a, b in e] == [('U1', 'U1'), ('L1', 'L2')]
    c.pads = {'X_P': [pad('U1', 'A1', 0, 0)], 'X_N': [pad('U1', 'A2', 0, 0.8), pad('J1', '1', 5, 5)]}
    assert pairs._ends(c, 'X_P', 'X_N') is None


def test_later_rips_drop_earlier_copper_and_pulled_nets_keep_theirs():
    from pcbroute.__main__ import unripped
    from pcbroute.stage import stage_rips
    a = {'stage': 'a', 'nets': ['A', 'B'], 'segs': {'A': [['F.Cu', [0, 0], [1, 0]], ['F.Cu', [1, 0], [2, 0]]], 'B': [['F.Cu', [0, 1], [1, 1]]]},
         'vias': {'A': [[2, 0]]}, 'stubs': []}
    b = {'stage': 'b', 'nets': ['A', 'C'], 'rejoined': ['A'], 'segs': {}, 'vias': {}, 'stubs': [],
         'auto_rip': [{'items': [{'k': 'seg', 'layer': 'F.Cu', 'a': [1, 0], 'b': [2, 0]}]}]}
    assert stage_rips(b)[0] == {'nets': ['^C$']}               # the pulled-in net is not ripped whole
    out = unripped([a, b])
    assert out[0]['segs']['A'] == [['F.Cu', [0, 0], [1, 0]]]  # only the ripped item of A goes
    assert out[0]['segs']['B'] == [['F.Cu', [0, 1], [1, 1]]] and out[0]['vias']['A'] == [[2, 0]]
    assert out[1] is b


def test_cut_off_pads_after_a_rip_in_mid_trunk():
    from pcbroute.unblock import cut_off_pads
    sq = lambda x, y: [[x - .2, y - .2], [x + .2, y - .2], [x + .2, y + .2], [x - .2, y + .2]]
    b = {'shapes': {'F.Cu': [
        {'k': 'poly', 'ref': 'C1.1', 'net': 'P', 'pts': sq(0, 0)},
        {'k': 'poly', 'ref': 'C2.1', 'net': 'P', 'pts': sq(4, 0)},
        {'k': 'seg', 'a': [0, 0], 'b': [1, 0], 'r': .1, 'net': 'P', 'ref': 'trk'},
        {'k': 'seg', 'a': [1, 0], 'b': [3, 0], 'r': .1, 'net': 'P', 'ref': 'trk'},
        {'k': 'seg', 'a': [3, 0], 'b': [4, 0], 'r': .1, 'net': 'P', 'ref': 'trk'},
        {'k': 'seg', 'a': [4, 0], 'b': [5, 0], 'r': .1, 'net': 'P', 'ref': 'trk'},
        {'k': 'circ', 'x': 5, 'y': 0, 'r': .175, 'net': 'P', 'ref': 'via'}]}}
    cut = [{'k': 'seg', 'layer': 'F.Cu', 'a': [1, 0], 'b': [3, 0], 'net': 'P'}]
    # the C1 side reaches no via any more, the C2 side still has its via
    assert cut_off_pads(b, 'P', [(1, 0), (3, 0)], cut) == ['C1.1']


def test_neck_margin_grows_the_region_and_names_a_rule_area():
    from pcbroute.neck import dru
    r = {'ref': 'U2', 'box': [9.0, 9.0, 21.0, 21.0], 'w': 0.1, 'c': 0.1, 'area': 'pcbroute neck U2'}
    t = dru([r, {'ref': 'U1', 'box': [0, 0, 1, 1], 'w': 0.1, 'c': 0.1}])
    assert "A.intersectsArea('pcbroute neck U2')" in t and "A.intersectsCourtyard('U1')" in t


def test_a_rip_trial_keeps_a_fanout_for_the_power_pads_its_rips_cut_off(tmp_path, monkeypatch):
    # unblock.rejoin sends a power pad whose via a rip took back to the fan-out (extra_pads); a trial without one
    # traded that pad for its own net
    import pcbroute.__main__ as m
    proj = tmp_path / 'in.kicad_pro'; proj.write_text('{}')
    cfg = {'out': str(tmp_path), 'project': str(proj), 'stages': [], 'layers': {'signal': ['F.Cu']},
           'finish': {'fanout': {'nets': ['^\\\\+']}}}
    monkeypatch.setattr(m, 'extract', lambda *a, **k: None)
    d = {'unconnected_nets': ['SIG', '+1V8']}
    c2, st, label = m.trial_setup(cfg, 'b.kicad_pcb', d, 'SIG', 'x', rip=True)
    assert st['fanout']['only_extra'] and st['fanout']['extra_pads'] == [] and st['fanout']['nets'] == ['^$']
    c2, st, label = m.trial_setup(cfg, 'b.kicad_pcb', d, 'SIG', 'y')
    assert 'fanout' not in st


def test_a_rip_trial_held_back_by_dangling_ends_is_tidied_and_judged_again(tmp_path, monkeypatch):
    """a rip trial that closes a net but leaves the stubs of the copper its rips cut is kept once the last
    cleanup's tidy-up has removed them; a trial that closes nothing gets no tidy-up"""
    import pcbroute.__main__ as m
    cfg = {'out': str(tmp_path), 'project': str(tmp_path / 'p.kicad_pro'), 'finish': {}}
    d = {'unconnected': 7, 'unconnected_real': 5, 'violations': {'track_dangling': 7}}
    monkeypatch.setattr(m, 'trial_setup', lambda *a, **k: (cfg, {'name': 'plain_x'}, 'NET'))
    monkeypatch.setattr(m, 'run_stage', lambda *a, **k: {'segs': {'NET': [1]}, 'vias': {}})
    monkeypatch.setattr(m, 'legalize_results', lambda *a, **k: None)
    monkeypatch.setattr(m, 'apply', lambda *a, **k: {'added': [], 'dangling': []})
    monkeypatch.setattr(m, 'copy_project', lambda *a, **k: None)
    monkeypatch.setattr(m, 'summary', lambda b: {})
    tidied = []
    def cleanup(c, cur, d2, added, report, tries=5, prefix='routed_clean'):
        tidied.append(prefix)
        return cur + '.tidy', dict(d2, violations={'track_dangling': 7})
    monkeypatch.setattr(m, 'cleanup', cleanup)
    rep = {'stages': [], 'rounds': []}
    monkeypatch.setattr(m, 'drc_summary', lambda *a, **k: {'unconnected': 7, 'unconnected_real': 4, 'violations': {'track_dangling': 9}})
    b, d2 = m.plain_trial(cfg, type('A', (), {'jobs': 1})(), 'cur.kicad_pcb', d, [], rep, 'NET', 'x', False, rip=True)
    assert b.endswith('.tidy') and d2['unconnected_real'] == 4 and tidied == ['routed_plain_x_tidy']
    # nothing closed: no tidy-up, the board stays
    monkeypatch.setattr(m, 'drc_summary', lambda *a, **k: {'unconnected': 7, 'unconnected_real': 5, 'violations': {'track_dangling': 9}})
    b, d2 = m.plain_trial(cfg, type('A', (), {'jobs': 1})(), 'cur.kicad_pcb', d, [], rep, 'NET', 'y', False, rip=True)
    assert b == 'cur.kicad_pcb' and tidied == ['routed_plain_x_tidy']


def test_finish_first_puts_the_named_nets_ahead_in_its_order():
    from pcbroute.__main__ import order_first
    nets = ['/a/GND', '/x/SPI_CS', 'Net-(D5-K)', '/x/CFG_DONE', '+3V3']
    assert order_first(nets, ['CFG_DONE$', r'D5-K\)']) == ['/x/CFG_DONE', 'Net-(D5-K)', '/a/GND', '/x/SPI_CS', '+3V3']
    assert order_first(nets, []) == nets


def test_tidy_may_help_when_a_trial_closes_a_net_or_joins_a_zone_piece():
    from pcbroute.__main__ import tidy_may_help
    d = {'unconnected': 3, 'unconnected_real': 2, 'violations': {'track_dangling': 3}}
    assert tidy_may_help(d, {'unconnected': 2, 'unconnected_real': 2, 'violations': {'track_dangling': 5}})
    assert tidy_may_help(d, {'unconnected': 3, 'unconnected_real': 1, 'violations': {'track_dangling': 5}})
    assert not tidy_may_help(d, {'unconnected': 3, 'unconnected_real': 2, 'violations': {'track_dangling': 5}})
    assert not tidy_may_help(d, {'unconnected': 2, 'unconnected_real': 2, 'violations': {'track_dangling': 3}})
    assert not tidy_may_help(d, {'unconnected': 2, 'unconnected_real': 2, 'violations': {'track_dangling': 5, 'clearance': 1}})


def test_cleanup_keeps_the_dangling_ends_of_a_net_still_open():
    from pcbroute.__main__ import dangling_ids
    tr = lambda u, n: {'uuid': u, 'description': 'Track [%s] on In5.Cu, length 0.5 mm' % n, 'pos': {'x': 0, 'y': 0}}
    r = {'unconnected': [{'net': '/x/BUS_D7', 'items': []}],
         'items': [{'type': 'track_dangling', 'items': [tr('a', '/x/BUS_D7')]},
                   {'type': 'track_dangling', 'items': [tr('b', '+3V3')]},
                   {'type': 'clearance', 'items': [tr('c', '+3V3')]}]}
    assert dangling_ids(r) == ['b']


def test_an_open_nets_dangling_end_is_not_counted_as_our_violation():
    # cleanup keeps the dangling end of a net still unconnected (a partial route for the next pass): it is an
    # open end, not a violation of the router's copper; a dangling end on a connected net still is one
    from pcbroute.drc import attribute
    tr = lambda n, x: {'description': 'Track [%s] on In2.Cu, length 0.5 mm' % n, 'pos': {'x': x, 'y': 0}, 'uuid': n}
    added = [{'k': 'track', 'net': n, 'layer': 'In2.Cu', 'a': [x - 1, 0], 'b': [x + 1, 0], 'stage': 'finish_1'}
             for n, x in (('/x/OPEN', 1.0), ('/x/DONE', 5.0))]
    v = [{'type': 'track_dangling', 'items': [tr('/x/OPEN', 1.0)]}, {'type': 'track_dangling', 'items': [tr('/x/DONE', 5.0)]}]
    a = attribute(v, added, open_nets={'/x/OPEN'})
    assert a['ours'] == {'track_dangling': 1} and a['open_ends'] == 1 and a['ours_list'][0]['net'] == '/x/DONE'
    assert attribute(v, added)['ours'] == {'track_dangling': 2}


def test_finish_nets_exclude_keeps_nets_out_of_the_plain_pass(tmp_path, monkeypatch):
    """issue #7: a plain-pass trial rejoins its net, and rejoin wins over exclude in select_nets, so the nets
    finish.nets.exclude names (routed by hand) are left out of the plain pass and the island pass up front"""
    import pcbroute.__main__ as m
    proj = tmp_path / 'in.kicad_pro'; proj.write_text('{}')
    out = tmp_path / 'out'; out.mkdir()
    cfg = {'out': str(out), 'project': str(proj), 'stages': [], 'layers': {'signal': ['F.Cu']},
           'finish': {'nets': {'exclude': ['^/USB_D[PM]$']}}}
    monkeypatch.setattr(m, 'extract', lambda *a, **k: None)
    rejoin = []
    def run_stage(c, st, prev, jobs):
        rejoin.append(st['nets'].get('rejoin'))
        assert st['nets']['unconnected'] and '^/USB_D[PM]$' in st['nets']['exclude']
        return {'segs': {}, 'vias': {}}
    monkeypatch.setattr(m, 'run_stage', run_stage)
    island_nets = []
    monkeypatch.setattr(m, 'islands', lambda c, b, nets=(), first=(): island_nets.append(list(nets)) or [])
    tr = lambda x: {'k': 'track', 'x': x, 'y': 0.0, 'layer': 'F.Cu'}
    raw = [{'net': n, 'items': [tr(1.0), tr(2.0)]} for n in ('/USB_DP', '/SIG', '/USB_DM')]
    d = {'unconnected': 3, 'unconnected_real': 3, 'violations': {}, 'unconnected_nets': ['/USB_DP', '/SIG', '/USB_DM'],
         'raw_unconnected': raw}
    m.plain_pass(cfg, type('A', (), {'jobs': 1})(), str(tmp_path / 'b.kicad_pcb'), d, [], {'stages': [], 'rounds': []})
    assert rejoin and all(r == ['/SIG'] for r in rejoin)
    assert island_nets == [['/SIG']]
    assert m.finish_excluded(cfg, ['/USB_DP', '/SIG', '/USB_DM', '/USB_DP2']) == ['/USB_DP', '/USB_DM']


def test_finish_nets_merge_with_the_unconnected_default():
    """finish.nets replaced the whole selection, so a config with only an exclude routed nothing in the rounds"""
    from pcbroute.__main__ import finish_stage
    base = {'layers': ['F.Cu', 'B.Cu']}
    assert finish_stage(base)['nets'] == {'unconnected': True}
    assert finish_stage(dict(base, finish={'nets': {'exclude': ['^RF$']}}))['nets'] == {'unconnected': True, 'exclude': ['^RF$']}
    assert finish_stage(dict(base, finish={'nets': {'unconnected': False, 'match': ['^A$']}}))['nets'] == \
        {'unconnected': False, 'match': ['^A$']}


def test_diagnosis_names_excluded_nets_instead_of_a_routing_reason():
    from pcbroute.diagnose import excluded
    recs, rest = excluded({'nets': {'unconnected': True, 'exclude': ['^/USB_D[PM]$']}}, ['/USB_DP', '/SIG', '/USB_DM'])
    assert rest == ['/SIG']
    assert [(r['net'], r['reason']) for r in recs] == [('/USB_DP', 'excluded'), ('/USB_DM', 'excluded')]
    assert excluded({'nets': {'unconnected': True}}, ['/SIG']) == ([], ['/SIG'])
