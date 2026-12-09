from pcbroute.config import compile_config, check_config
from tests.test_basics import bga


def board():
    # U1: 10x10 BGA with banks 14 (rows A-E) and 15 (rows F-J); U2: 8x8 BGA; 6 nets U1 bank 14 -> U2
    u1 = bga('U1', 10, 0.8, net=lambda i, j: 'unconnected-x%d%d' % (i, j))
    u2 = bga('U2', 8, 0.8, x0=30, net=lambda i, j: 'unconnected-y%d%d' % (i, j))
    for k in range(6):
        u1[k]['net'] = 'D%d' % k            # pins A1..A6
        u2[k]['net'] = 'D%d' % k
    for p in u2:
        p['fn'] = ''
    u1[0]['fn'] = 'IO_L0P_T0_MRCC_14'
    return {'layers': ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'], 'edge': [0, 0, 50, 30], 'pads': u1 + u2, 'footprints': []}


def cfg(**kw):
    c = {'board': 'x.kicad_pcb', 'layers': {'signal': ['F.Cu', 'In2.Cu', 'B.Cu'], 'bus': ['In2.Cu']},
         'parts': {'U1': {'flexible': [{'name': 'b14', 'pins': '^IO_.*_14$', 'nets': ['bus:d'], 'fixed': ['A1']}]}},
         'buses': [{'name': 'd', 'between': ['U1', 'U2']}]}
    c.update(kw)
    return c


def test_compile():
    c = compile_config(cfg(), board())
    assert [g['name'] for g in c['groups']] == ['b14']
    assert len(c['groups'][0]['nets']) == 6
    st = {s['name']: s for s in c['stages']}
    assert st['d']['groups'] == ['b14'] and st['d']['layers'][0] == 'In2.Cu' and st['d']['vias'] == 'none'
    assert any(e['refs'] == '^U2$' for e in st['d']['escapes'])
    assert 'fanout_U1' not in st          # only outer-row signals: nothing to fan out
    assert check_config(cfg(), board()) == []


def test_check_finds_mistakes():
    bad = cfg(parts={'U1': {'flexible': [{'name': 'b14', 'pins': '^IO_.*_14$', 'nets': ['bus:d'], 'fixed': ['Z9'],
                                          'allow': {'D[0-5]': 'MRCC'}}]}, 'U7': {}})
    msgs = ' | '.join(m for l, m in check_config(bad, board()))
    assert 'U7 is not on the board' in msgs and 'Z9 does not exist' in msgs and 'only 1 pins match' in msgs
    assert any('does not compile' in m for l, m in check_config(cfg(buses=[{'name': 'q', 'between': ['U1', 'U2']}]), board()))


def test_window_lines_up_with_the_ball_grid():
    b = board(); b['edge'] = [-0.025, -0.03, 50, 30]          # balls at 10.0 + k * 0.8: half a cell off
    c = compile_config(cfg(), b)
    x0, y0 = c['window'][:2]
    assert x0 <= -0.025 and y0 <= -0.03 and x0 > -0.08 and y0 > -0.08
    for p in b['pads']:
        assert abs((p['x'] - x0) / 0.05 - round((p['x'] - x0) / 0.05)) < 1e-6
        assert abs((p['y'] - y0) / 0.05 - round((p['y'] - y0) / 0.05)) < 1e-6
    assert compile_config(cfg(align_grid=False), b)['window'][:2] == [-0.025, -0.03]


def test_fab_via_and_via_in_pad(tmp_path):
    import json
    from pcbroute.config import apply_fab, _fab_checks
    pro = tmp_path / 'p.kicad_pro'
    pro.write_text(json.dumps({'net_settings': {'classes': [{'name': 'Default', 'via_diameter': 0.45, 'via_drill': 0.25}]}}))
    c = apply_fab({'project': str(pro)})
    assert c['via'] == [0.45, 0.25] and c['via_in_pad_ok'] and not c.get('passive_via_in_pad')
    c = apply_fab({'project': str(pro), 'fab': {'via': [0.3, 0.15], 'via_in_pad': 'all'}})
    assert c['via'] == [0.3, 0.15] and c['passive_via_in_pad']
    c = apply_fab({'fab': {'via_in_pad': False}})
    assert c['via'] == [0.35, 0.2] and not c['via_in_pad_ok']
    import pytest
    with pytest.raises(ValueError):
        apply_fab({'via': [0.35, 0.2], 'fab': {'via': [0.3, 0.15]}})
    with pytest.raises(ValueError):
        apply_fab({'passive_via_in_pad': True, 'fab': {'via_in_pad': 'none'}})
    cfg = {'fab': {'min_drill': 0.2, 'min_track': 0.1, 'via_in_pad': 'none'}, 'neckdown': [{'refs': 'U1', 'width': 0.08}],
           'parts': {'U1': {'escape': {'via_in_pad': True}}}}
    msgs = [m for _, m in _fab_checks(cfg, dict(apply_fab(dict(cfg, via=[0.3, 0.15]))))]
    assert any('min_drill' in m for m in msgs) and any('min_track' in m for m in msgs) and any('dogbones only' in m for m in msgs)


def test_escapes_respect_fab_gate():
    from pcbroute.pins import Escapes

    class M:
        G = 0.05; via_dia = 0.35; via_in_pad_ok = False

    class C:
        pitch = 0.8; pads = {'A1': {'x': 1.0, 'y': 1.0}}; polys = {}

        def centre(self):
            return (0.0, 0.0)

    e = Escapes(M(), C(), {'via_in_pad': True, 'dogbone': 'diag'})
    assert (1.0, 1.0) not in e.candidates('A1')
    M.via_in_pad_ok = True
    assert e.candidates('A1')[0] == (1.0, 1.0)


def test_local_stage_comes_before_the_buses_and_takes_the_finish_pairs():
    c = compile_config(cfg(finish={'pairs': 'auto'}), board())
    names = [s['name'] for s in c['stages']]
    assert names.index('local') < names.index('d')
    st = {s['name']: s for s in c['stages']}['local']
    assert st['nets']['local'] == 8.0 and set(st['nets']['local_exclude_refs']) == {'U1', 'U2'}
    assert st['lock'] is False and st['pairs'] == 'auto'
    assert 'local' not in [s['name'] for s in compile_config(cfg(local=False), board())['stages']]
    assert compile_config(cfg(local={'span': 5}), board())['stages'][0]['nets']['local'] == 5


def test_check_names_a_via_below_the_projects_own_rules(tmp_path):
    """a 0.15 mm drill with the project's minimum through hole at 0.2: KiCad's DRC flags every routed via"""
    import json, os
    from pcbroute.config import _project_checks
    pro = tmp_path / 'b.kicad_pro'
    pro.write_text(json.dumps({'board': {'design_settings': {'rules': {'min_through_hole_diameter': 0.2, 'min_via_diameter': 0.3,
                                                                       'min_via_annular_width': 0.05}}}}))
    probs = _project_checks({'project': str(pro)}, {'via': [0.3, 0.15]})
    assert len(probs) == 1 and probs[0][0] == 'error' and 'min_through_hole_diameter' in probs[0][1]
    assert _project_checks({'project': str(pro)}, {'via': [0.35, 0.2]}) == []


def test_explain_says_when_the_local_stage_was_added_without_asking():
    # issue #5: the local stage comes in by default; explain (and plan, and the run log) say so and how to turn
    # it off. A config that sets "local", or brings its own stages, gets no note (and no added stage).
    from pcbroute.config import explain, implicit_local
    note = implicit_local(cfg())
    assert note and '"local": false' in note and '8 mm' in note
    assert 'note: ' + note in explain(cfg(), board())
    for c in (cfg(local=False), cfg(local='auto'), cfg(local={'span': 5})):
        assert implicit_local(c) is None and note not in explain(c, board())
    own = {'board': 'x.kicad_pcb', 'layers': {'signal': ['F.Cu', 'B.Cu']},
           'stages': [{'name': 'fix', 'nets': {'match': ['^D']}, 'layers': ['F.Cu', 'B.Cu']}]}
    assert implicit_local(own) is None
    assert [s['name'] for s in compile_config(dict(own), board())['stages']] == ['fix']
