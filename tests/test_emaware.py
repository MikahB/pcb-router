# Electrical awareness in the router (pcbroute/emaware.py): reference planes, widths, the crosstalk evaluation
# against the closed form, and the routing loop moving a victim away from a fast aggressor.
import json, math

import numpy as np
import pytest

from pcbroute import emaware as EA, emodel as E
from pcbroute.nets import is_power
from pcbroute.rules import Rules
from pcbroute.model import Model
from pcbroute.router import Router

LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
STACK = E.Stackup([
    {'name': 'F.Cu', 'kind': 'copper', 't': 0.035},
    {'name': 'd1', 'kind': 'dielectric', 't': 0.1, 'er': 4.2},
    {'name': 'In1.Cu', 'kind': 'copper', 't': 0.0175},
    {'name': 'd2', 'kind': 'dielectric', 't': 1.2, 'er': 4.5},
    {'name': 'In2.Cu', 'kind': 'copper', 't': 0.0175},
    {'name': 'd3', 'kind': 'dielectric', 't': 0.1, 'er': 4.2},
    {'name': 'B.Cu', 'kind': 'copper', 't': 0.035}], None, 'test')
W, H = 20.0, 10.0
FULL = [[0, 0], [W, 0], [W, H], [0, H]]


def board(slot=None, tracks=()):
    """a 4-layer board: GND on In1 (with a slot cut out when given), +3V3 on In2; tracks: (net, layer, a, b, w)"""
    gnd = [FULL] if slot is None else [[[0, 0], [W, 0], [W, slot[1]], [0, slot[1]]], [[0, slot[3]], [W, slot[3]], [W, H], [0, H]],
                                       [[0, slot[1]], [slot[0], slot[1]], [slot[0], slot[3]], [0, slot[3]]],
                                       [[slot[2], slot[1]], [W, slot[1]], [W, slot[3]], [slot[2], slot[3]]]]
    shapes = {L: [] for L in LAYERS}
    for n, L, a, b, w in tracks:
        shapes[L].append({'k': 'seg', 'a': list(a), 'b': list(b), 'r': w / 2, 'net': n, 'ref': 'trk'})
    return {'layers': LAYERS, 'shapes': shapes, 'pads': [], 'keepouts': [], 'footprints': [],
            'zones': [{'layers': ['In1.Cu'], 'net': 'GND', 'name': 'GND', 'pts': gnd, 'priority': 0},
                      {'layers': ['In2.Cu'], 'net': '+3V3', 'name': '3V3', 'pts': [FULL], 'priority': 0}],
            'outline': [FULL]}


def planes(b, g=0.05):
    return EA.Planes(b, STACK, 0.0, 0.0, g, int(H / g) + 1, int(W / g) + 1, is_power)


def test_planes_and_lines():
    P = planes(board(slot=(8, 2, 12, 8)))
    assert P.nominal('F.Cu') == ('In1.Cu', None) and P.nominal('B.Cu') == (None, 'In2.Cu')
    assert P.nominal('In2.Cu') == (None, 'In1.Cu')          # B.Cu holds no plane
    ln = P.line('F.Cu')
    assert ln.kind == 'microstrip' and ln.h1 == pytest.approx(0.1)
    gap = P.gap('F.Cu')
    j, i = P.ij(10, 5)
    assert gap[j, i] and not gap[P.ij(3, 5)]
    # over the slot the next plane down is In2, 1.3 mm away
    assert P.height('F.Cu')[j, i] == pytest.approx(1.3) and P.height('F.Cu')[P.ij(3, 5)] == pytest.approx(0.1)


def test_track_cuts_plane():
    """another net's track on the plane layer splits it"""
    P = planes(board(tracks=[('SIG', 'In1.Cu', (10, 0.5), (10, 9.5), 0.2)]))
    assert P.gap('F.Cu')[P.ij(10, 5)] and not P.gap('F.Cu')[P.ij(10.5, 5)]


def test_layer_widths():
    s = EA.settings({'electrical': {'classes': [{'nets': '^D', 'z0': 50}, {'nets': '^PWR', 'current_a': 2.0}]}})
    cl = EA.Classes(s)
    P = planes(board())
    wl = EA.layer_widths(s, cl, P, 'D0', ['F.Cu', 'B.Cu'])
    assert abs(P.line('F.Cu').z0(wl['F.Cu'])[0] - 50) < 0.2 and 0.15 < wl['F.Cu'] < 0.25
    assert EA.layer_widths(s, cl, P, 'X', ['F.Cu']) == {}
    assert EA.layer_widths(s, cl, P, 'PWR', ['F.Cu'])['F.Cu'] == pytest.approx(E.ipc2152_width(2.0, 0.035), abs=1e-3)
    # from a stack-up alone (no planes known): planes on every next layer
    assert EA.layer_widths(s, cl, STACK, 'D0', ['F.Cu'])['F.Cu'] == pytest.approx(wl['F.Cu'], rel=1e-3)


def test_crosstalk_matches_closed_form():
    """two parallel 15 mm tracks: the grid evaluation gives the closed form's NEXT / FEXT"""
    w = 0.18; d = 0.4
    b = board(tracks=[('A', 'F.Cu', (2, 5), (17, 5), w), ('V', 'F.Cu', (2, 5 + d), (17, 5 + d), w)])
    P = planes(b)
    s = EA.settings({'electrical': {'classes': [{'nets': '^V$', 'xtalk': 0.05}, {'nets': '^A$', 'rise_ns': 0.5}]}})
    cl = EA.Classes(s)
    G = EA.geoms_from_board(b, P)
    assert G['V'].length == pytest.approx(15, rel=1e-6)
    ev = EA.evaluate(G, P, s, cl, nets=['V'])['V']
    nx, fx = E.crosstalk(P.line('F.Cu'), w, d, 15.0, 0.5e-9)
    assert ev['aggressor'] == 'A'
    assert ev['xtalk_next'] == pytest.approx(nx, rel=0.1) and ev['xtalk_fext'] == pytest.approx(fx, rel=0.1)
    assert ev['coupled_mm'] == pytest.approx(15, rel=0.05) and not ev['return_breaks']
    assert ev['loop_mm2'] == pytest.approx(15 * 0.1, rel=0.05)
    assert ev['r_mohm'] == pytest.approx(1e3 * E.r_dc(15, w, 0.035), rel=0.01)


def test_return_path_gap_and_via():
    b = board(slot=(8, 2, 12, 8), tracks=[('V', 'F.Cu', (2, 5), (17, 5), 0.15)])
    P = planes(b)
    s = EA.settings({'electrical': {'classes': [{'nets': '^V$'}]}})
    G = EA.geoms_from_board(b, P)
    ev = EA.evaluate(G, P, s, EA.Classes(s), nets=['V'])['V']
    gaps = [x for x in ev['return_breaks'] if x['kind'] == 'gap']
    assert len(gaps) == 1 and gaps[0]['mm'] == pytest.approx(4, abs=0.15)
    assert ev['unreferenced_mm'] == pytest.approx(4, abs=0.15)
    # a via from F.Cu (over GND) to B.Cu (over +3V3) with no stitching via: a break; with one next to it, none
    g = EA.Geom(); g.cells = {'F.Cu': (np.array([100]), np.array([100]), np.array([0.05])),
                             'B.Cu': (np.array([100]), np.array([101]), np.array([0.05]))}
    g.w = {'F.Cu': 0.15, 'B.Cu': 0.15}; g.vias = [(100, 100, {'F.Cu', 'B.Cu'})]
    brk, area, _ = EA.return_path(g, planes(board()), np.zeros((0, 2), np.int64), 1.0)
    assert [x['kind'] for x in brk] == ['via']
    brk, _, _ = EA.return_path(g, planes(board()), np.array([[100, 104]]), 1.0)
    assert brk == []


# ---- in the routing loop ------------------------------------------------------------------------------------
def router_case(tmp_path, em):
    """aggressor A and victim V between pads 0.5 mm apart at both ends: plain routing runs them side by side"""
    pro = {'net_settings': {'classes': [{'name': 'Default', 'clearance': 0.1, 'track_width': 0.15}]},
           'board': {'design_settings': {'rules': {'min_clearance': 0.1, 'min_copper_edge_clearance': 0.3}}}}
    (tmp_path / 'b.kicad_pro').write_text(json.dumps(pro))
    b = board()
    pads = {'A': [(2, 4.75), (18, 4.75)], 'V': [(2, 5.25), (18, 5.25)]}
    for n, ps in pads.items():
        for x, y in ps:
            b['shapes']['F.Cu'].append({'k': 'poly', 'pts': [[x - .1, y - .1], [x + .1, y - .1], [x + .1, y + .1], [x - .1, y + .1]], 'net': n, 'ref': 'P'})
    R = Rules(str(tmp_path / 'b.kicad_pro'))
    m = Model(b, R, ['F.Cu'], (0, 0, W, H), 0.05, (0.35, 0.2))
    r = Router(m, (0, 0, W, H), ['F.Cu'])
    for n in pads:
        r.set_net(n, 0.15, ['F.Cu'], False)
    loop = None
    if em:
        s = EA.settings({'electrical': {'classes': [{'nets': '^V$', 'xtalk': 0.005}, {'nets': '^A$', 'rise_ns': 0.3}]}})
        loop = EA.Loop(r, b, STACK, s, EA.Classes(s, R), is_power, list(pads))
        r.net_cost = loop.cost; r.em = loop
    terms = lambda n: [[('F.Cu', x, y)] for x, y in pads[n]]
    best = r.run(list(pads), terms, iters=40)
    r.restore(best['paths'])
    return r, loop, best


def test_router_moves_victim_away(tmp_path):
    s = EA.settings({'electrical': {'classes': [{'nets': '^V$', 'xtalk': 0.005}, {'nets': '^A$', 'rise_ns': 0.3}]}})
    cl = EA.Classes(s)

    def worst(r):
        P = EA.Planes(board(), STACK, float(r.Xg[0, 0]), float(r.Yg[0, 0]), r.m.G, r.NY, r.NX, is_power)
        G = {n: EA.geom_from_path(p, r.layers, r.m.G, {'F.Cu': 0.15}) for n, p in r.paths.items()}
        x = EA.evaluate(G, P, s, cl, nets=['V'])['V']
        return max(x['xtalk_next'], abs(x['xtalk_fext'])), x
    r0, _, b0 = router_case(tmp_path, False)
    r1, loop, b1 = router_case(tmp_path, True)
    assert b0['score'] == 0 and b1['score'] == 0          # both legal
    x0, e0 = worst(r0); x1, e1 = worst(r1)
    assert x0 > 0.005                                      # plain: side by side, over the budget
    assert x1 <= 0.005 and x1 < x0 / 2, (x0, x1)           # electrical: within it
    assert r1.length('V') > r0.length('V')                # paid for with a detour
    assert b1.get('em', 0) == 0


def test_stage_uses_electrical(tmp_path):
    """a config with `electrical`: the stage's router gets the loop, and z0 nets their widths per layer"""
    from tests.test_miniboard import build, signal_stage
    from pcbroute.stage import Ctx, run_scenario
    cfg, b = build(tmp_path)
    cfg['electrical'] = {'classes': [{'nets': '^S[0-4]$', 'z0': 50, 'xtalk': 0.05, 'rise_ns': 0.5}]}
    st = signal_stage(['F.Cu', 'B.Cu'])
    ctx = Ctx(cfg, st, [])
    assert ctx.em is not None and ctx.r.net_cost == ctx.em.cost and ctx.r.em is ctx.em
    wl = ctx.r.netwl['S0']
    assert set(wl) == {'F.Cu', 'B.Cu'}
    for L, w in wl.items():         # (a default 1.6 mm stack-up: wide tracks, as 50 ohm needs there)
        assert abs(ctx.em.planes.line(L).z0(w)[0] - 50) < 0.5
    assert 'S9' not in ctx.r.netwl or not ctx.r.netwl['S9']
    res = run_scenario(cfg, st, [], 'keep', 1)
    assert res['segs']
    assert Ctx(cfg, dict(st, electrical=False), []).em is None


def test_check_board_report():
    b = board(slot=(8, 2, 12, 8), tracks=[('A', 'F.Cu', (2, 5), (17, 5), 0.18), ('V', 'F.Cu', (2, 5.3), (17, 5.3), 0.18),
                                          ('Q', 'B.Cu', (2, 1), (17, 1), 0.18)])
    s = EA.settings({'electrical': {'classes': [{'nets': '^V$', 'xtalk': 0.01, 'z0': 50}, {'nets': '^A$', 'rise_ns': 0.3}]}})
    res = EA.check_board(b, STACK, s, nets='^Q$')
    assert set(res['nets']) == {'V', 'A', 'Q'}
    v = res['nets']['V']
    assert v['xtalk_over'] and v['aggressor'] == 'A' and v['z0_target'] == 50 and v['return_breaks']
    assert res['stackup']['layers']['F.Cu']['kind'] == 'microstrip' and res['stackup']['layers']['In1.Cu']['planar']
    txt = '\n'.join(EA.check_lines(res))
    assert '| V |' in txt and '**' in txt and 'over their crosstalk budget' in txt
