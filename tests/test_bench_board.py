# bench/make_board.py: the `hotspots` variant builds, and its hotspot parts are on the board (needs KiCad; no routing)
import importlib.util, json, os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location('bench_' + name, os.path.join(HERE, '..', 'bench', name + '.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


mb = _load('make_board')
run = _load('run')

pytestmark = pytest.mark.skipif(not (os.path.exists(mb.KICAD_PYTHON) and os.path.isdir(mb.SYMBOLS)), reason='needs KiCad')


def test_hotspots_board(tmp_path):
    p = dict(mb.DEFAULTS); p.update(run.VARIANTS['hotspots'])
    mb.make(p, str(tmp_path))
    spec = json.load(open(tmp_path / 'build.json'))
    built = json.load(open(tmp_path / 'board.build.json'))
    fps = {f['ref']: f for f in spec['footprints']}
    # every hotspot part made it onto the board (nothing nudged off)
    must = ['U3', 'RC1', 'RC2', 'RC3', 'T6', 'CR1', 'CR2', 'CR3', 'J13', 'X2', 'U20', 'U21'] + ['TP%d' % k for k in range(20, 28)]
    assert not set(must) & set(built['skipped'])
    assert fps['U3']['side'] == 'B' and fps['U3']['x'] > p['width'] / 2 + 7.5        # beside U1's last column
    # the series resistors take the config nets: FPGA side renamed *_R
    u1 = fps['U1']['pads']
    assert {d['net'] for d in u1.values() if (d['net'] or '').startswith('FLASH_') and d['net'].endswith('_R')} == \
        {'FLASH_CLK_R', 'FLASH_MOSI_R', 'FLASH_MISO_R'}
    # the fenced pair on U2's inner balls, the picket and fence vias, the LDO islands
    assert {d['net'] for d in fps['U2']['pads'].values()} >= {'RF_P5D_P', 'RF_P5D_N', '+1V5'}
    assert len(spec['vias']) == p['strip_vias'] + 3 + 4
    assert any(z['name'].startswith('PWR +1V5') for z in spec['zones']) and any(z['net'] == '+2V5' for z in spec['zones'])
    assert len(spec['outline']) > 4                                                 # the edge-card notches
    cfg = json.load(open(tmp_path / 'route.json'))
    assert cfg['layers']['signal'] == ['F.Cu', 'In2.Cu', 'In5.Cu', 'B.Cu']
