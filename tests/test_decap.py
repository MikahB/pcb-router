# The decoupling check (pcbroute/decap.py): values, the copper path and the flags on synthetic boards, then the
# command on the small real board of tests/realboard.py (needs KiCad).
import subprocess
import sys

import pytest

from pcbroute import boardedit as E, decap as D
from tests import realboard
from tests.test_example import kicad_ok


def pad(n, net, x, y, layers=('F.Cu',), type='', w=0.5):
    return {'n': n, 'net': net, 'x': x, 'y': y, 'bbox': [x - w / 2, y - w / 2, x + w / 2, y + w / 2],
            'layers': list(layers), 'type': type, 'fn': ''}


def fp(ref, value, pads, sheet='', side='F'):
    return {'ref': ref, 'value': value, 'sheet': sheet, 'side': side, 'pads': pads}


def cap(ref, value, net, x, y, sheet='', extra=()):
    return fp(ref, value, [pad('1', net, x, y), pad('2', 'GND', x + 1, y)] + list(extra), sheet)


def kinds(res):
    return sorted((f['kind'], f['ref']) for f in res['flags'])


def test_farads():
    assert D.farads('100n') == pytest.approx(100e-9)
    assert D.farads('4u7') == pytest.approx(4.7e-6)
    assert D.farads('10uF 16V') == pytest.approx(10e-6)
    assert D.farads('0.1 µF') == pytest.approx(0.1e-6)
    assert D.farads('22pF') == pytest.approx(22e-12)
    assert D.farads('') is None and D.farads('DNP') is None and D.farads('100') is None


def test_copper_path_counts_length_and_vias():
    a, b = pad('1', 'V', 0, 0), pad('2', 'V', 4, 0, layers=('B.Cu',))
    cu = {'segs': [{'a': [0, 0], 'b': [2, 0], 'layer': 'F.Cu'}, {'a': [2, 0], 'b': [4, 0], 'layer': 'B.Cu'}],
          'vias': [{'x': 2, 'y': 0}]}
    assert D.copper_path(cu, a, b) == (4.0, 1)
    assert D.copper_path({'segs': cu['segs']}, a, b) is None          # no via: not connected
    assert D.copper_path({}, a, b) is None


def test_near_and_far_caps_and_a_bare_pin():
    fps = [fp('U1', 'MCU', [pad('1', 'VDD', 0, 0), pad('2', 'GND', 0, 1), pad('3', 'VDDA', 0, 2)]),
           cap('C1', '100n', 'VDD', 1.5, 0),               # 1.5 mm: fine (no '+' in the supply's name)
           cap('C2', '100n', 'VDDA', 6, 2),                # 6 mm: far, and VDDA has no cap within 3 mm
           cap('C3', '10u', 'VDD', 7, 0)]                  # bulk at 7 mm: fine under 8
    res = D.check({'footprints': fps, 'copper': {}})
    assert kinds(res) == [('cap far', 'C2'), ('pin bare', 'U1.3')]
    assert {c['ref']: c['kind'] for c in res['caps']} == {'C1': 'decoupling', 'C2': 'decoupling', 'C3': 'bulk'}
    assert res['power_pins'] == 2 and not res['pin_types']
    res = D.check({'footprints': fps, 'copper': {}}, {'decap': {'max_mm': 7}})
    assert res['flags'] == []
    res = D.check({'footprints': fps + [cap('C4', '47u', 'VDD', 20, 0)], 'copper': {}})
    assert ('bulk far', 'C4') in kinds(res)
    assert [f['severity'] for f in res['flags'] if f['kind'] == 'bulk far'] == ['warning']
    assert any('Decoupling' not in l and 'C2' in l for l in D.report_lines(res))


def test_unnumbered_paste_pads_and_pin_types():
    # an 0201 cap with two unnumbered paste pads still is a two-pad cap; with pin types only power pins count
    paste = [pad('', '', 1.5, 0), pad('', '', 2.5, 0)]
    fps = [fp('U1', 'LDO', [pad('1', 'VIN', 0, 0, type='power_in'), pad('2', 'GND', 0, 1, type='power_in'),
                            pad('3', 'SIG', 0, 2, type='input')]),
           cap('C1', '100n', 'VIN', 1.5, 0, extra=paste), cap('C2', '100n', 'SIG', 1.5, 2)]
    res = D.check({'footprints': fps, 'copper': {}})
    assert res['pin_types'] and res['power_pins'] == 1
    assert [(c['ref'], c['pin']) for c in res['caps']] == [('C1', 'U1.1'), ('C2', None)]
    assert res['flags'] == []


def test_same_sheet_first_and_the_copper_path():
    fps = [fp('U1', 'A', [pad('1', 'V', 1, 0)], sheet='a.kicad_sch'), fp('U2', 'B', [pad('1', 'V', 2.5, 0)], sheet='b.kicad_sch'),
           cap('C1', '100n', 'V', 0, 0, sheet='b.kicad_sch')]
    cu = {'V': {'segs': [{'a': [0, 0], 'b': [2.5, 0], 'layer': 'F.Cu'}]}}
    c = D.check({'footprints': fps, 'copper': cu})['caps'][0]
    assert c['pin'] == 'U2.1' and c['same_sheet'] and c['path_mm'] == 2.5 and c['vias'] == 0


def test_ldo_mirror_and_choke():
    # C1 (VIN) sits at the output pin and C2 (VOUT) at the input pin; C3 sits at a ferrite on its net
    fps = [fp('U1', 'LDO', [pad('1', 'VIN', 0, 0), pad('2', 'GND', 0, 5), pad('3', 'VOUT', 0, 10)]),
           cap('C1', '1u', 'VIN', 0.8, 10), cap('C2', '1u', 'VOUT', 0.8, 0),
           cap('C4', '1u', 'VIN', 0.8, 0.5), cap('C5', '1u', 'VOUT', 0.8, 10.5),
           fp('FB1', 'BLM', [pad('1', 'VRF', 30, 0), pad('2', 'VIN', 31, 0)]),
           fp('U2', 'RF', [pad('1', 'VRF', 0, 30), pad('2', 'GND', 0, 31)]), cap('C3', '100p', 'VRF', 29, 0.5)]
    res = D.check({'footprints': fps, 'copper': {}}, {'decap': {'at_choke': 'note'}})
    k = kinds(res)
    assert ('mirror', 'C1/C2') in k and ('other pin', 'C1') in k and ('other pin', 'C2') in k
    assert not any(r == 'C3' for _, r in k)
    c3 = [c for c in res['caps'] if c['ref'] == 'C3'][0]
    assert c3['at_choke'] == 'FB1.1' and 'not flagged' in c3['note']
    assert 'At a choke or ferrite' in '\n'.join(D.report_lines(res))
    # the default: a cap at a choke and far from its IC pin is a warning (an RF board's bias-feed cap, or a decap
    # that ended up at the wrong end of the choke)
    res = D.check({'footprints': fps, 'copper': {}})
    w = [f for f in res['flags'] if f['ref'] == 'C3']
    assert [f['kind'] for f in w] == ['cap at choke'] and w[0]['severity'] == 'warning' and 'FB1.1' in w[0]['text']
    assert 'not flagged: C3' not in '\n'.join(D.report_lines(res))


def test_limits_by_supply_and_value():
    # an AD9363-like 1.3 V rail: small caps within 2 mm of the ball, 10 uF bulk as before
    fps = [fp('U2', 'AD9363', [pad('A1', '+1V3_B', 0, 0), pad('A2', 'GND', 0, 1)]),
           cap('C1', '1n', '+1V3_B', 2.5, 0), cap('C2', '100n', '+1V3_B', 0, 2.6), cap('C3', '10u', '+1V3_B', 5, 0),
           cap('C4', '1n', '+3V3', 2.5, 20), fp('U3', 'X', [pad('1', '+3V3', 0, 20)])]
    cfg = {'decap': {'limits': [{'nets': '1V3', 'max_uf': 0.1, 'mm': 2.0}]}}
    k = kinds(D.check({'footprints': fps, 'copper': {}}, cfg))
    assert ('cap far', 'C1') in k and ('cap far', 'C2') in k
    assert not any(r in ('C3', 'C4') for _, r in k)         # bulk: 8 mm; +3V3: the 3 mm default
    assert D.limit_rule(D.settings(cfg), {'net': '+1V3_B', 'f': 1e-9, 'ref': 'C1'})['mm'] == 2.0
    assert D.limit_rule(D.settings(cfg), {'net': '+1V3_B', 'f': 10e-6, 'ref': 'C3'}) is None
    assert D.limit_rule(D.settings(cfg), {'net': '+1V3_B', 'f': None, 'ref': 'C9'}) is None


def test_area_arrays_get_no_pin_check():
    balls = [pad('%s%d' % (r, c), 'VCC' if c == 1 else 'S%s%d' % (r, c), c, ord(r)) for r in 'ABCD' for c in range(1, 5)]
    res = D.check({'footprints': [fp('U1', 'FPGA', balls), cap('C1', '100n', 'VCC', 50, 50)], 'copper': {}})
    assert res['pins'] == [] and kinds(res) == [('cap far', 'C1')]


def test_enabled():
    assert D.enabled({}) and D.enabled({'decap': {'max_mm': 2}})
    assert not D.enabled({'decap': False}) and not D.enabled({'decap': {'enabled': False}})


# --- on a KiCad board --------------------------------------------------------------------------------------------

needs_kicad = pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')


@pytest.fixture(scope='module')
def board(tmp_path_factory):
    out = tmp_path_factory.mktemp('decap')
    realboard.build(str(out))
    return str(out / 'board.kicad_pcb')


@needs_kicad
def test_decap_check_on_a_board(board):
    r = E.decap_check(board)
    assert kinds(r) == [('cap far', 'C1'), ('pin bare', 'U1.3')]
    assert E.decap_check(board, cfg={'decap': {'max_mm': 6}})['flags'] == []
    p = subprocess.run([sys.executable, '-m', 'pcbroute', 'decap-check', board, '--all'], capture_output=True, text=True)
    assert p.returncode == 0 and 'cap C1' in p.stdout and 'U1.3' in p.stdout
    p = subprocess.run([sys.executable, '-m', 'pcbroute', 'decap-check', board, '--max-mm', '6'], capture_output=True, text=True)
    assert 'Every cap is at its pin' in p.stdout
