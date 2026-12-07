# The pin-name library: every file loads and validates, families are recognised from pin functions, and the
# merge order library -> user folder -> config folder -> inline "pins" holds.
import glob, json, os
import pytest
from pcbroute import library, detect
from pcbroute.pairs import find_pairs
from pcbroute.config import check_config, compile_config
from tests.test_basics import bga
from tests.test_config import board, cfg

LIB = os.path.join(os.path.dirname(library.__file__), 'library')

# pin functions as KiCad's own FPGA symbols name them (FPGA_*.kicad_sym)
SAMPLES = {
    'xilinx': ['IO_L1P_T0_34', 'IO_L12P_T1_MRCC_34', 'IO_L3N_T0_DQS_EMCCLK_14', 'IO_L29N_GCLK2_2', 'VCCO_34', 'VCCINT', 'GND'],
    'lattice-ice40': ['IOL_2A', 'IOT_198_GBIN0', 'IOB_103_CBSEL0', 'IOR_114', 'VCCIO_0', 'VCCPLL0', 'GND'],
    'lattice-ecp5': ['PL11A', 'PR20D', 'PT4B', 'PB9A', 'VCCIO7', 'VCCAUX', 'GND'],
    'intel-max10': ['PIN_10', 'PIN_26/CLK0n', 'PIN_27/CLK0p', 'PIN_112/VREFB7N0', 'VCCIO1A', 'VCCA1', 'GND'],
    'efinix-trion': ['GPIOL_24_CLK0', 'GPIOR_80', 'GPIOB_RXN00', 'GPIOL_74_PLLIN0', 'VCCIO1A', 'VCCA_TL', 'GND'],
    'colognechip-gatemate': ['IO_WA_A0', 'CFG_MD0/IO_WA_A0', 'CLK0/IO_SB_A8', 'IO_NB_B3', 'VDD_WA', 'VDD', 'GND'],
}


def pads(fns, ref='U1'):
    return [{'ref': ref, 'n': str(k), 'fn': f, 'net': 'N%d' % k} for k, f in enumerate(fns)]


def test_every_library_file_loads_and_validates():
    files = sorted(glob.glob(os.path.join(LIB, '*.json')))
    assert len(files) >= 6
    names = set()
    for f in files:
        e = json.load(open(f))
        assert library.validate(e, f) == []
        assert e['name'] not in names, 'two files named %s' % e['name']
        names.add(e['name'])
    assert library.load()['problems'] == []


@pytest.mark.parametrize('name', sorted(SAMPLES))
def test_family_recognised_from_its_pin_names(name):
    e = library.family_of(pads(SAMPLES[name]))
    assert e is not None and e['name'] == name
    r = library.pin_rules('U1', pads(SAMPLES[name]))
    assert any(__import__('re').search('|'.join(r['power']), f) for f in ('VCCO_34', 'VCCIO_0', 'VCCIO7', 'VCCIO1A', 'VDD_WA'))


def test_bank_and_clock_patterns():
    x = library.get()['families']['xilinx']
    assert detect.banks({'pads': pads(SAMPLES['xilinx'])}, 'U1') == {'34': ['0', '1'], '14': ['2'], '2': ['3']}
    assert library.bank_regex(x['bank'], '34') == '^IO_.*_34$'
    g = library.get()['families']['colognechip-gatemate']
    assert library.bank_regex(g['bank'], 'WA') == '(?:^|/)IO_WA_[AB]\\d+'
    assert detect.banks({'pads': pads(SAMPLES['colognechip-gatemate'])}, 'U1') == {'WA': ['0', '1'], 'SB': ['2'], 'NB': ['3']}
    assert detect.banks({'pads': pads(SAMPLES['lattice-ecp5'])}, 'U1') == {}       # no bank in the name


def test_inline_pins_win(tmp_path):
    c = {'pins': {'bank': r'^P([LR])\d+[A-D]$', 'clock': 'PCLK'}, 'parts': {'U1': {'pins': {'clock': 'GPLL'}}}}
    r = library.pin_rules('U1', pads(SAMPLES['lattice-ecp5']), c)
    assert r['family'] == 'lattice-ecp5' and r['bank'] == r'^P([LR])\d+[A-D]$' and r['clock'] == 'GPLL'
    assert detect.banks({'pads': pads(SAMPLES['lattice-ecp5'])}, 'U1', cfg=c) == {'L': ['0'], 'R': ['1']}
    assert library.pin_rules('U9', pads(SAMPLES['lattice-ecp5'], 'U9'), c)['clock'] == 'PCLK'


def test_user_and_config_folders_replace_by_name(tmp_path, monkeypatch):
    user = tmp_path / 'user'; user.mkdir()
    own = tmp_path / 'own'; own.mkdir()
    x = json.load(open(os.path.join(LIB, 'xilinx.json')))
    json.dump(dict(x, clock='USERCLK'), open(user / 'xilinx.json', 'w'))
    monkeypatch.setenv('PCB_ROUTER_LIBRARY', str(user))
    library._cache.clear()
    assert library.pin_rules('U1', pads(SAMPLES['xilinx']))['clock'] == 'USERCLK'
    json.dump(dict(x, clock='CFGCLK'), open(own / 'x.json', 'w'))
    assert library.pin_rules('U1', pads(SAMPLES['xilinx']), {'library': str(own)})['clock'] == 'CFGCLK'
    json.dump(dict(x, bank='^IO_.*'), open(own / 'bad.json', 'w'))          # no group: refused, reported
    lib = library.load({'library': str(own)})
    assert any('needs a group' in p for p in lib['problems'])
    library._cache.clear()


def test_footprint_defaults_and_override():
    assert library.footprint('Package_BGA:Xilinx_CPG236', 'U1')['escape']['via_in_pad'] is True
    assert library.footprint('Package_BGA:Xilinx_CSG325', 'U1')['pitch'] == 0.8
    c = {'parts': {'U1': {'footprint': {'escape': {'via_in_pad': True}}}}}
    assert library.footprint('Package_BGA:Xilinx_CSG325', 'U1', c)['escape']['via_in_pad'] is True
    c = {'parts': {'U1': {'footprint': 'Xilinx_CPG23[68]$'}}}
    assert library.footprint(None, 'U1', c)['pitch'] == 0.5
    b = board(); b['footprints'] = [{'ref': 'U1', 'fpid': 'Package_BGA:Xilinx_CPG236'}]
    esc = {x['ref']: x['escape'] for x in detect.bgas(b)}
    assert esc['U1']['via_in_pad'] is True and esc['U2']['via_in_pad'] is False


def test_fpga_power_pins_make_power_nets_but_a_sensor_vdd_does_not():
    fpga = bga('U1', 6, 0.8, net=lambda i, j: 'S%d%d' % (i, j))
    for k, p in enumerate(fpga):
        p['fn'] = 'IO_L%dP_T0_34' % k
    fpga[0]['fn'] = 'VCCINT'; fpga[0]['net'] = 'RAIL_CORE'
    sensor = [{'ref': 'U5', 'n': '1', 'fn': 'VDD', 'net': 'SENSOR_PWR'}, {'ref': 'U5', 'n': '2', 'fn': 'SDA', 'net': 'SDA'}]
    nets = library.power_pin_nets({'pads': fpga + sensor})
    assert nets == {'RAIL_CORE'}


def test_check_reports_bad_pins_overrides():
    msgs = ' | '.join(m for l, m in check_config(cfg(pins={'family': 'nope', 'bank': '^IO_.*'}), board()))
    assert "family 'nope' is not in the pin-name library" in msgs and 'needs a group' in msgs


def test_names_are_settable():
    assert find_pairs(['A_P', 'A_N', 'B+', 'B-', 'CP', 'CN'], 'auto') == [('A_P', 'A_N'), ('B+', 'B-')]
    assert find_pairs(['A_P', 'A_N', 'CDP', 'CDN'], 'auto', [['DP', 'DN']]) == [('CDP', 'CDN')]
    # a bus through a series part with another prefix
    b = board()
    for p in b['pads']:
        if p['ref'] == 'U2' and p['net'] == 'D0':
            p['net'] = 'D0_far'
    b['pads'] += [{'ref': 'RN1', 'n': '1', 'net': 'D0', 'x': 20, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''},
                  {'ref': 'RN1', 'n': '2', 'net': 'D0_far', 'x': 21, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''}]
    assert 'D0_far' not in detect.bus_nets(b, 'U1', 'U2')
    assert 'D0_far' in detect.bus_nets(b, 'U1', 'U2', r'^(R|RN)\d')
    c = compile_config(cfg(series_refs=r'^(R|RN)\d'), b)
    st = {s['name']: s for s in c['stages']}
    assert any('D0_far' in m for m in st['d']['nets']['match'])


def test_a_power_pin_net_without_a_zone_is_routed_as_a_signal():
    """a net on an FPGA power pin with no zone to land on (a filtered VCCADC: ferrite + decap) is not a power
    net: nothing would connect it (no plane via, no signal route). With a zone it is power (on a test board a filtered VCCADC was never routed)"""
    from pcbroute import nets
    fpga = bga('U1', 6, 0.8, net=lambda i, j: 'S%d%d' % (i, j))
    for k, p in enumerate(fpga):
        p['fn'] = 'IO_L%dP_T0_34' % k
    fpga[0]['fn'] = 'VCCADC_0'; fpga[0]['net'] = 'Net-(U1-VCCADC_0)'
    fpga[1]['fn'] = 'VCCINT'; fpga[1]['net'] = 'RAIL_CORE'
    b = {'pads': fpga, 'layers': ['F.Cu', 'In1.Cu', 'B.Cu'],
         'zones': [{'net': 'RAIL_CORE', 'layers': ['In1.Cu'], 'pts': []}]}
    saved = set(nets._planes)
    try:
        nets._planes.clear()
        nets.configure(None, b)
        assert nets.is_power('RAIL_CORE')
        assert not nets.is_power('Net-(U1-VCCADC_0)')
    finally:
        nets._planes.clear(); nets._planes.update(saved)
