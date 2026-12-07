# The config's "zones" and "cleanup": defaults, what `check` says, and (with KiCad) the working copy itself.
import json, os, shutil, subprocess
import pytest
from pcbroute import zones, kicad
from pcbroute.config import check_config
from tests.test_config import board, cfg

HERE = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(os.path.dirname(HERE), 'examples', 'fpga-adc')
SQ = lambda x0, y0, x1, y1: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def zboard():
    b = board()
    b['zones'] = [{'layers': ['In1.Cu'], 'net': 'GND', 'name': 'GND', 'pts': [SQ(0, 0, 50, 30)], 'priority': 0},
                  {'layers': ['In1.Cu'], 'net': 'D1', 'name': 'D1 island', 'pts': [SQ(0, 0, 3, 3)], 'priority': 1}]
    b['pads'][0]['net'] = 'GND'
    return b


def test_default_priority_is_above_the_zones_it_overlaps():
    b = zboard()
    z = zones.resolve({'zones': [{'net': 'D1', 'layer': 'In1.Cu', 'poly': SQ(1, 1, 6, 6)}]}, b)[0]
    assert z['priority'] == 1 and z['template'] == 'existing' and z['name'].startswith(zones.PREFIX)   # GND is 0
    z = zones.resolve({'zones': [{'net': 'D2', 'layer': 'In1.Cu', 'poly': SQ(1, 1, 6, 6)}]}, b)[0]
    assert z['priority'] == 2                                                                          # D1's island is 1
    z = zones.resolve({'zones': [{'net': 'D2', 'layer': 'In1.Cu', 'poly': SQ(1, 1, 6, 6), 'priority': 7}]}, b)[0]
    assert z['priority'] == 7


def test_check_reports_zone_problems():
    b = zboard()
    c = cfg(zones=[{'net': 'NOPE', 'layer': 'In1.Cu', 'poly': SQ(1, 1, 2, 2)},
                   {'net': 'D1', 'layer': 'In9.Cu', 'poly': SQ(1, 1, 2, 2)},
                   {'net': 'D2', 'layer': 'In1.Cu', 'poly': SQ(40, 20, 45, 25)},                  # nothing of D2 there
                   {'net': 'D3', 'layer': 'In1.Cu', 'poly': SQ(0, 0, 3, 3), 'priority': 1, 'template': 'none'},
                   {'net': 'D1', 'layer': 'In1.Cu', 'poly': SQ(0, 0, 4, 4)}])                    # extends D1's island
    msgs = check_config(c, b)
    text = ' | '.join('%s %s' % lm for lm in msgs)
    assert 'error zones[0] (NOPE on In1.Cu): no net NOPE' in text
    assert 'error zones[1] (D1 on In9.Cu): no copper layer In9.Cu' in text
    assert 'error zones[2] (D2 on In1.Cu): no zone of D2 on In1.Cu to copy' in text
    assert 'zones[2] (D2 on In1.Cu): touches no pad, via or zone of D2 and holds no pad of it' in text
    assert "zones[3] (D3 on In1.Cu): overlaps D1's zone 'D1 island' at the same priority 1" in text
    assert 'zones[4]' not in text


def test_schema_takes_zones():
    c = cfg(zones=[{'net': 'D1', 'layer': 'In1.Cu', 'poly': SQ(0, 0, 4, 4), 'template': 'nonsense'}])
    assert any('schema' in m and 'zones' in m for l, m in check_config(c, zboard()))


def kicad_ok():
    p = kicad.python()
    return bool(p and os.path.exists(p) and subprocess.run([p, '-c', 'import pcbnew'], capture_output=True).returncode == 0)


ADD_VIAS = '''
import sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); net = b.GetNetsByName()['+1V8']
for x in (5.0, 5.35):          # 0.35 mm apart: closer than hole-to-hole
    v = pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(int(x * 1e6), int(63.9e6))); v.SetDrill(int(0.2e6)); v.SetWidth(int(0.35e6))
    v.SetIsFree(True); b.Add(v); v.SetNet(net)     # free: KiCad keeps the net of a via with no track
b.Save(sys.argv[2])
'''


@pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')
def test_zoned_board_on_the_example(tmp_path):
    src = str(tmp_path / 'board.kicad_pcb')
    s = tmp_path / 'add.py'; s.write_text(ADD_VIAS)
    subprocess.run([kicad.python(), str(s), os.path.join(EX, 'board.kicad_pcb'), src], check=True, capture_output=True)
    shutil.copy(os.path.join(EX, 'board.kicad_pro'), tmp_path / 'board.kicad_pro')
    before = open(src, 'rb').read()
    c = {'board': src, 'project': str(tmp_path / 'board.kicad_pro'), 'out': str(tmp_path / 'out'),
         'zones': [{'net': '+1V8', 'layer': 'In4.Cu', 'poly': SQ(3.6, 63.0, 7.2, 64.8)}]}
    os.makedirs(c['out'])
    zs = zones.resolve(c, {'zones': [{'layers': ['In4.Cu'], 'net': '+1V0', 'name': 'x', 'pts': [SQ(3, 51, 19, 67)], 'priority': 1}],
                           'pads': [], 'layers': ['In4.Cu']})
    assert zs[0]['priority'] == 2
    out = zones.apply(c, src, str(tmp_path / 'out' / 'work.kicad_pcb'), zs, kicad.python(), log=lambda *a: None)
    assert out['errors'] == []
    z = out['zones'][0]
    assert z['priority'] == 2 and z['islands'] >= 1 and z['filled_mm2'] > 3
    assert len(out['dropped_vias']) == 1                       # one of the two close vias, neither has a track
    assert open(src, 'rb').read() == before                    # the input board is not written
    zb = open(tmp_path / 'out' / 'work.kicad_pcb').read()
    assert '"pcb-router zone 0 +1V8"' in zb or 'pcb-router zone 0 +1V8' in zb
    # prepare(): built once, then reused while the board and the zones stay the same
    c2 = dict(c); calls = []
    zones.prepare(c2, lambda p: {'zones': [], 'pads': [], 'layers': ['In4.Cu']}, kicad.python(), log=calls.append)
    assert c2['board'].endswith('work.kicad_pcb') and c2['input_board'] == src and calls
    c3 = dict(c); calls = []
    zones.prepare(c3, lambda p: {'zones': [], 'pads': [], 'layers': ['In4.Cu']}, kicad.python(), log=calls.append)
    assert calls == []


def test_a_zone_overlapping_its_nets_zone_is_not_isolated():
    # the new zone reaches 0.2 mm into an existing zone of its net (and one touching it edge to edge): no warning,
    # also when the existing zone has the name the entry would get
    b = zboard()
    b['zones'].append({'layers': ['In2.Cu'], 'net': 'D3', 'name': 'strip', 'pts': [SQ(10, 10, 20.2, 12)], 'priority': 1})
    b['zones'].append({'layers': ['In2.Cu'], 'net': 'D4', 'name': 'pcb-router zone 1 D4', 'pts': [SQ(10, 20, 20, 22)], 'priority': 1})
    c = cfg(zones=[{'net': 'D3', 'layer': 'In2.Cu', 'poly': SQ(20, 10, 26, 16)},
                   {'net': 'D4', 'layer': 'In2.Cu', 'poly': SQ(20, 20, 26, 26)},
                   {'net': 'D3', 'layer': 'In2.Cu', 'poly': SQ(30, 10, 32, 12)}])          # this one is apart
    text = ' | '.join(m for l, m in check_config(c, b))
    assert 'zones[0]' not in text and 'zones[1]' not in text
    assert 'zones[2] (D3 on In2.Cu): touches no pad, via or zone of D3' in text
    # a zoned board read back: the added zone itself is not counted as the net's existing zone
    b['zones'].append({'layers': ['In2.Cu'], 'net': 'D3', 'name': 'pcb-router zone 2 D3', 'pts': [SQ(30, 10, 32, 12)], 'priority': 2})
    assert 'zones[2] (D3 on In2.Cu): touches no pad' in ' | '.join(m for l, m in check_config(c, b))


VIAS = '''
import sys, json, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); nets = b.GetNetsByName()
for net, x, y, track in json.loads(sys.argv[3]):
    v = pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(int(x * 1e6), int(y * 1e6))); v.SetDrill(int(0.2e6)); v.SetWidth(int(0.35e6))
    v.SetIsFree(not track); b.Add(v); v.SetNet(nets[net])
    if track:
        t = pcbnew.PCB_TRACK(b); t.SetStart(v.GetPosition()); t.SetEnd(pcbnew.VECTOR2I(int(x * 1e6), int((y + 1) * 1e6)))
        t.SetWidth(int(0.1e6)); t.SetLayer(pcbnew.B_Cu); b.Add(t); t.SetNet(nets[net])
b.Save(sys.argv[2])
'''


@pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')
def test_cleanup_drops_duplicate_vias_without_zones(tmp_path):
    src = str(tmp_path / 'board.kicad_pcb')
    s = tmp_path / 'vias.py'; s.write_text(VIAS)
    vias = [['+3V3', 10.0, 40.0, False], ['+3V3', 10.3, 40.0, True],        # the one without a track goes
            ['+1V8', 14.0, 40.0, False], ['+1V8', 14.3, 40.0, False],       # neither has one: the first stays
            ['+1V2', 18.0, 40.0, True], ['+1V2', 18.3, 40.0, True],         # both have tracks: both stay, reported
            ['+1V0', 6.0, 40.0, False], ['+1V0', 6.8, 40.0, False]]         # far enough apart
    subprocess.run([kicad.python(), str(s), os.path.join(EX, 'board.kicad_pcb'), src, json.dumps(vias)], check=True, capture_output=True)
    shutil.copy(os.path.join(EX, 'board.kicad_pro'), tmp_path / 'board.kicad_pro')
    before = open(src, 'rb').read()
    c = {'board': src, 'project': str(tmp_path / 'board.kicad_pro'), 'out': str(tmp_path / 'out')}
    os.makedirs(c['out'])
    no = lambda p: {'zones': [], 'pads': [], 'layers': []}
    r = zones.prepare(dict(c), no, kicad.python(), log=lambda *a: None)
    got = sorted((v['net'], round(v['x'], 2)) for v in r['dropped_vias'])
    assert got == [('+1V8', 14.3), ('+3V3', 10.0)], got
    assert [v['net'] for v in r['close_vias_kept']] == ['+1V2']
    c2 = dict(c); zones.prepare(c2, no, kicad.python(), log=lambda *a: None)
    assert c2['board'].endswith('work.kicad_pcb') and open(src, 'rb').read() == before
    assert zones.prepare(dict(c, cleanup={'duplicate_vias': False}), no, kicad.python(), log=lambda *a: None) is None
    # report.md shows it
    from pcbroute.__main__ import working_copy_md
    md = '\n'.join(working_copy_md({'input_board': src, 'working_copy': r}))
    assert 'dropped a +3V3 via at 10.000, 40.000' in md and 'kept two +1V2 vias' in md


def test_a_zone_apart_from_its_nets_zone():
    # an extension drawn 0.4 mm short of the net's strip (the strip narrows below its top): isolated, and the
    # warning says how far; with a pad of the net inside (an outer-layer pad: the planes stage gives it a via) it is not
    b = zboard()
    b['zones'].append({'layers': ['In2.Cu'], 'net': 'D3', 'name': 'left strip', 'priority': 3,
                       'pts': [[[39.4, 0], [41, 0], [41, 4], [41.6, 4], [41.6, 6], [41, 6], [41, 28], [39.4, 28]]]})
    c = cfg(zones=[{'net': 'D3', 'layer': 'In2.Cu', 'poly': SQ(41.4, 18, 47, 24)}])
    text = ' | '.join(m for l, m in check_config(c, b))
    assert "touches no pad, via or zone of D3 and holds no pad of it" in text and "'left strip', is 0.40 mm away" in text
    b['pads'].append({'ref': 'R1', 'n': '1', 'net': 'D3', 'x': 44, 'y': 20, 'side': 'B', 'th': False, 'layers': ['B.Cu'], 'fn': ''})
    assert 'zones[0]' not in ' | '.join(m for l, m in check_config(c, b))
