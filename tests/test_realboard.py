# The finish phase on a real KiCad board (tests/realboard.py): KiCad's DRC and zone fill, the island search,
# the plain-pass trial setup and the trial itself, as a run goes through them. Needs KiCad; runs by default.
import os, types

import pytest

from tests import realboard
from tests.test_example import kicad_ok

pytestmark = pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')


@pytest.fixture(scope='module')
def rb(tmp_path_factory):
    from pcbroute import __main__ as M
    from pcbroute.config import compile_config
    out = str(tmp_path_factory.mktemp('realboard'))
    cfg = M.load_cfg(realboard.build(out))
    cfg['board_json'] = os.path.join(cfg['out'], 'board.json'); os.makedirs(cfg['out'], exist_ok=True)
    base = M.extract(cfg)
    cfg = dict(compile_config(cfg, base), board_json=cfg['board_json'])
    d = M.drc_summary(cfg, cfg['board'], [])
    return types.SimpleNamespace(M=M, cfg=cfg, d=d, board=cfg['board'])


def _terms(rb, net, pair, name):
    from pcbroute.stage import Ctx
    c2, st, label = rb.M.trial_setup(rb.cfg, rb.board, rb.d, net, name, pair=pair)
    return Ctx(c2, st, []).fixed_terms[net]


def _near(t, x, y, layer=None, r=0.05):
    return any(abs(px - x) < r and abs(py - y) < r and (layer is None or L == layer) for L, px, py in t)


def test_kicad_reports_what_was_left_open(rb):
    assert set(rb.d['unconnected_nets']) == {'GND', '+3V3', 'SIG'}
    assert not rb.d['pre'].get('shorting_items') and not rb.d['pre'].get('clearance')     # a sane board to start from


def test_the_plane_is_the_main_body_even_with_no_pad_on_it(rb):
    """every pad is off its plane here: the plane (most pour) is the main body, each piece is paired with it"""
    ps = rb.M.islands(rb.cfg, rb.board, ['GND', '+3V3'])
    got = {(p['net'], tuple(sorted(p['pads']))) for p in ps}
    assert ('GND', ('C2.2', 'C3.1')) in got and ('GND', ('U1.2',)) in got and ('+3V3', ('U1.3',)) in got
    assert all(p['pads'] for p in ps)                   # the plane's via is never reported as a cut-off piece
    for p in ps:
        main = [i for i in p['items'] if i.get('main')]
        assert len(main) == 1 and main[0]['k'] == 'via'


def test_an_island_trial_of_a_power_net_has_two_terminals(rb):
    """GND is a power net: the plain pass pulls it in by name. Its terminals are the piece and the plane, not
    every piece the model holds"""
    p = next(p for p in rb.M.islands(rb.cfg, rb.board, ['GND']) if sorted(p['pads']) == ['C2.2', 'C3.1'])
    T = _terms(rb, 'GND', p, 'rb_i')
    assert len(T) == 2 and not set(T[0]) & set(T[1])
    side = [t for t in T if _near(t, 20.2 + 1.6, 14.0, 'F.Cu', 0.5)]       # C2.2 at (21.8, 14)
    assert side and not _near(side[0], 14.5, 9.0)        # the plane's via is the other terminal, not this one


def test_a_pad_crossed_by_a_track_of_another_layer_is_its_own_terminal(rb):
    """U1.1 has a B.Cu leg of its net running under it and the leg's via beside it: neither joins the pad"""
    pair = next(u for u in rb.d['raw_unconnected'] if u['net'] == 'SIG' and any(i.get('ref') == 'U1' for i in u['items']))
    T = _terms(rb, 'SIG', pair, 'rb_s')
    x, y = realboard.PIN1
    assert len(T) == 2 and not set(T[0]) & set(T[1])
    pad = [t for t in T if _near(t, x, y, 'F.Cu', 0.3)]
    assert len(pad) == 1
    assert all(L == 'F.Cu' for L, px, py in pad[0])     # not the B.Cu leg's piece
    assert not _near(pad[0], x - 0.7, y - 0.75, None, 0.2)      # nor its via


def test_the_plain_pass_closes_the_board(rb, tmp_path):
    import shutil
    M = rb.M
    cur = str(tmp_path / 'board.kicad_pcb'); shutil.copy(rb.board, cur)
    shutil.copy(os.path.splitext(rb.board)[0] + '.kicad_pro', str(tmp_path / 'board.kicad_pro'))
    cfg = dict(rb.cfg, out=str(tmp_path))
    rep = {'stages': [], 'rounds': []}
    cur, d = M.plain_pass(cfg, types.SimpleNamespace(jobs=2), cur, rb.d, [], rep)
    assert d is not None
    assert d['unconnected_real'] == 0, d['unconnected_nets']
    assert not d.get('ours'), d.get('ours_list')


def test_a_trial_takes_its_own_pair_not_one_kept_from_an_earlier_trial(rb):
    """the board json of a trial (same board, same name) may be left from an earlier trial or run: the pair
    the caller names wins"""
    ps = rb.M.islands(rb.cfg, rb.board, ['GND'])
    a = next(p for p in ps if p['pads'] == ['U1.2']); b = next(p for p in ps if sorted(p['pads']) == ['C2.2', 'C3.1'])
    Ta = _terms(rb, 'GND', a, 'rb_same')
    Tb = _terms(rb, 'GND', b, 'rb_same')
    assert any(_near(t, 8.0, 9.37, 'F.Cu', 0.3) for t in Ta) and not any(_near(t, 8.0, 9.37, 'F.Cu', 0.3) for t in Tb)


def test_a_pair_is_the_same_pair_whatever_its_fill_points(rb):
    """the main body's fill points near a piece move with every board the pass writes: a pair tried once is not
    tried again because of them"""
    p = next(p for p in rb.M.islands(rb.cfg, rb.board, ['GND']) if p['pads'] == ['U1.2'])
    q = dict(p, items=[dict(i, x=i['x'] + 0.1) if i['k'] == 'fill' and i.get('grp') == 'm' else i for i in p['items']])
    assert any(i['k'] == 'fill' and i.get('grp') == 'm' for i in p['items'])
    assert rb.M.pair_key(p) == rb.M.pair_key(q)


def test_the_island_pass_joins_cut_off_pieces_with_a_via_to_their_plane(rb, tmp_path):
    """a piece of a power net off its plane (C2/C3, a decap pair joined only to each other): a via next to its
    pads joins it, the shortest way; a net without a plane gets no such trial"""
    import shutil
    M = rb.M
    cur = str(tmp_path / 'board.kicad_pcb'); shutil.copy(rb.board, cur)
    shutil.copy(os.path.splitext(rb.board)[0] + '.kicad_pro', str(tmp_path / 'board.kicad_pro'))
    cfg = dict(rb.cfg, out=str(tmp_path))
    rep = {'stages': [], 'rounds': []}
    cur, d = M.island_pass(cfg, types.SimpleNamespace(jobs=2), cur, rb.d, [], rep, 't', set())
    assert d['unconnected_real'] == 0, d['unconnected_nets']
    kept = [s['stage'] for s in rep['stages']]
    assert any(k.endswith('v') for k in kept), kept                 # a via trial was kept
