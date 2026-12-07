# FPGA package pinout + XDC readers, the swap-group generator and the pin check (pcbroute/fpga), on a small
# made-up package file in AMD's format (tests/data/fpga/xc7test99pkg.txt) and a board written here.
import json
import os
import subprocess
import sys

import pytest

from pcbroute.fpga.pinout import parse_pinout, read_pinout, UnsupportedPinout
from pcbroute.fpga.xdc import parse_xdc
from pcbroute.fpga.groups import generate, merge
from pcbroute.fpga.check import check
from pcbroute.fpga.board import fpga_pads

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(HERE, 'data', 'fpga', 'xc7test99pkg.txt')


@pytest.fixture(scope='module')
def pkg():
    return read_pinout(PKG)


def by_port(res):
    return {d['port']: d for d in res['decisions']}


# --- package file -------------------------------------------------------------------------------------------

def test_pinout_reads_xilinx_table(pkg):
    assert pkg.vendor == 'xilinx' and pkg.device == 'xc7test99' and pkg.family == '7series'
    p4 = pkg.pins['P4']
    assert (p4.kind, p4.bank, p4.io_type, p4.pair, p4.polarity, p4.clock) == ('io', '34', 'HR', 'L12', 'P', 'MRCC')
    assert pkg.partner('P4').ball == 'P3'
    assert pkg.pins['M5'].vref and not pkg.pins['P4'].vref
    assert pkg.pins['U2'].dqs
    assert pkg.pins['L15'].multi == ['FCS_B'] and pkg.pins['J18'].multi == ['DQS', 'PUDC_B']
    assert pkg.pins['K16'].multi == ['D00', 'MOSI']
    assert pkg.pins['J4'].pair is None and pkg.pins['J4'].bank == '34'          # IO_0_34: unpaired
    assert pkg.pins['D6'].kind == 'gt_refclk' and pkg.pins['B2'].kind == 'gt'
    assert pkg.pins['F12'].kind == 'config' and pkg.pins['L9'].kind == 'adc'
    assert pkg.pins['A1'].kind == 'ground' and pkg.pins['B1'].kind == 'power' and pkg.pins['E1'].kind == 'power'
    assert pkg.pins['AA1'].io_type == 'HP'
    s = pkg.summary()
    assert s['io_banks']['34']['clock_capable'] == ['N2', 'N3', 'P3', 'P4'] and s['io_banks']['34']['vref'] == ['M5']


def test_pinout_unknown_formats():
    with pytest.raises(UnsupportedPinout, match='Intel'):
        parse_pinout('Bank Number\tVREF\tPin Name/Function\tOptional Function(s)\tConfiguration Function\n', 'x.txt')
    with pytest.raises(UnsupportedPinout, match='pkg.txt'):
        parse_pinout('hello\n', 'x.txt')


# --- XDC ----------------------------------------------------------------------------------------------------

XDC = r'''
set_property CONFIG_MODE SPIx4 [current_design]
set_property BITSTREAM.CONFIG.EXTMASTERCCLK_EN DIV-1 [current_design]
set_property -dict {PACKAGE_PIN P4 IOSTANDARD LVCMOS18} [get_ports sys_clk]   ;# MRCC
create_clock -period 10.000 -name sys [get_ports sys_clk]
set_property -dict { PACKAGE_PIN M4  IOSTANDARD LVCMOS18 } [get_ports {data[0]}]; # comment
set_property PACKAGE_PIN N4 [get_ports {data[1]}]
set_property PACKAGE_PIN L5 [get_ports {data[2]}]
set_property IOSTANDARD LVCMOS18 [get_ports {data[*]}]
set_property -dict {PACKAGE_PIN K6 IOSTANDARD LVCMOS18 \
    DRIVE 8 SLEW FAST} [get_ports ctl_a]
set_property -dict {PACKAGE_PIN K16 IOSTANDARD LVCMOS33} [get_ports {flash_d0}]
set_property -dict {PACKAGE_PIN L15 IOSTANDARD LVCMOS33} [get_ports flash_cs_n]
set_property -dict {PACKAGE_PIN U9 IOSTANDARD LVCMOS33} [get_ports led]
set_property -dict {PACKAGE_PIN V9 IOSTANDARD LVCMOS33} [get_ports btn]
set_property PACKAGE_PIN D6 [get_ports refclk_p]
set_property PACKAGE_PIN B2 [get_ports tx_p]
set x 5
'''


def test_xdc_reader():
    c = parse_xdc(XDC, 'x.xdc')
    assert c.design['CONFIG_MODE'] == 'SPIx4'
    assert c.ports['sys_clk'].ball == 'P4' and c.ports['sys_clk'].iostandard == 'LVCMOS18'
    assert c.clocks['sys_clk']['name'] == 'sys' and c.clocks['sys_clk']['period'] == '10.000'
    assert [c.ports['data[%d]' % k].ball for k in range(3)] == ['M4', 'N4', 'L5']
    assert all(c.ports['data[%d]' % k].iostandard == 'LVCMOS18' for k in range(3))     # data[*]
    assert c.ports['ctl_a'].props['DRIVE'] == '8' and c.ports['ctl_a'].props['SLEW'] == 'FAST'
    assert c.ports['ctl_a'].lines['PACKAGE_PIN'] == 10                                  # the statement's first line
    assert c.skipped == [(18, 'set x 5')]


def test_xdc_pairs_and_banks():
    from pcbroute.fpga.xilinx import XilinxRules
    c = parse_xdc('''set_property -dict {PACKAGE_PIN AA1 IOSTANDARD LVDS} [get_ports {lvds_p}]
set_property -dict {PACKAGE_PIN AA2 IOSTANDARD LVDS} [get_ports {lvds_n}]
set_property -dict {PACKAGE_PIN AB1 IOSTANDARD LVDS} [get_ports {clkin}]
set_property -dict {PACKAGE_PIN K6 IOSTANDARD LVCMOS18} [get_ports {D_P}]
set_property INTERNAL_VREF 0.75 [get_iobanks {33 34}]
''')
    assert c.pairs(XilinxRules()) == [('lvds_p', 'lvds_n'), ('clkin', None)]           # D_P: single-ended, no D_N
    assert c.banks == {'33': {'INTERNAL_VREF': '0.75'}, '34': {'INTERNAL_VREF': '0.75'}}


# --- swap groups --------------------------------------------------------------------------------------------

def test_groups_from_xdc_only(pkg):
    r = generate(pkg, parse_xdc(XDC), None, 'U1')
    assert not r['errors']
    d = by_port(r)
    assert d['sys_clk']['decision'] == 'fixed' and 'create_clock sys' in d['sys_clk']['reason']
    assert d['flash_d0']['decision'] == 'fixed' and 'D00/MOSI' in d['flash_d0']['reason']
    assert d['flash_cs_n']['decision'] == 'fixed'
    assert d['refclk_p']['decision'] == 'fixed' and 'transceiver' in d['refclk_p']['reason']
    assert d['tx_p']['decision'] == 'fixed'
    for n in ('data[0]', 'data[1]', 'data[2]', 'ctl_a', 'led', 'btn'):
        assert d[n]['decision'] == 'flexible', n
    g = {x['name']: x for x in r['flexible']}
    assert set(g) == {'bank34', 'bank14'}
    assert g['bank34']['pins'] == '^IO_.*_34$' and g['bank34']['fixed'] == ['P4']
    assert r'(^|/)data\[0\]$' in g['bank34']['nets'] and '(^|/)sys_clk$' in g['bank34']['nets']
    # bank 14: the SPI x4 pins, EMCCLK and PUDC_B stay free of other nets; A01/D17 (BPI only) are ordinary I/O
    assert g['bank14']['fixed'] == ['J15', 'J16', 'J18', 'K16', 'K18', 'L15', 'L17']
    assert {x['ball'] for x in r['reserved']} == {'J15', 'J16', 'J18', 'K18', 'L17'}


def test_groups_vref_pairs_critical_and_standards(pkg):
    x = '''set_property CONFIG_MODE SPIx1 [current_design]
set_property -dict {PACKAGE_PIN M4 IOSTANDARD SSTL15} [get_ports {ddr[0]}]
set_property -dict {PACKAGE_PIN N4 IOSTANDARD SSTL15} [get_ports {ddr[1]}]
set_property -dict {PACKAGE_PIN K6 IOSTANDARD DIFF_SSTL15} [get_ports {dqs_p}]
set_property -dict {PACKAGE_PIN K5 IOSTANDARD DIFF_SSTL15} [get_ports {dqs_n}]
set_property -dict {PACKAGE_PIN L5 IOSTANDARD LVCMOS15} [get_ports {strobe}]
set_property -dict {PACKAGE_PIN U2 IOSTANDARD LVCMOS15} [get_ports {fast_in}]
set_property -dict {PACKAGE_PIN P4 IOSTANDARD LVCMOS15} [get_ports {pll_clk}]
'''
    r = generate(pkg, parse_xdc(x), None, 'U1', critical=['^fast_'])
    assert not r['errors'], r['errors']
    d = by_port(r)
    assert 'differential pair dqs_p/dqs_n' in d['dqs_p']['reason'] and d['dqs_n']['decision'] == 'fixed'
    assert 'timing-critical' in d['fast_in']['reason']
    assert 'named like a clock' in d['pll_clk']['reason']
    assert any('no create_clock for pll_clk' in w for w in r['warnings'])
    g = {x['name']: x for x in r['flexible']}
    # bank 34 holds SSTL15 and LVCMOS15 (both 1.5 V): one group per standard, swaps only among their own pins
    assert set(g) == {'bank34_SSTL15', 'bank34_LVCMOS15'}
    assert g['bank34_SSTL15']['spares'] is False
    assert 'M5' in g['bank34_SSTL15']['fixed']                      # the VREF pin SSTL15 needs
    assert any(r_['ball'] == 'M5' and 'VREF' in r_['reason'] for r_ in r['reserved'])
    # bank 14 in SPI x1: only MOSI/DIN/FCS_B (+ PUDC_B) are kept; D02/D03 are free I/O now
    assert {x['ball'] for x in r['reserved'] if x['bank'] == '14'} == set()        # no port in bank 14: no group there
    # pairs may move, P on P
    r2 = generate(pkg, parse_xdc(x), None, 'U1', pairs='move')
    g2 = {x['name']: x for x in r2['flexible']}
    assert g2['bank34_DIFF_SSTL15']['allow'] == {r'(^|/)dqs_p$': r'_L\d+P_', r'(^|/)dqs_n$': r'_L\d+N_'}


def test_groups_errors(pkg):
    x = '''set_property -dict {PACKAGE_PIN M4 IOSTANDARD LVCMOS33} [get_ports a]
set_property -dict {PACKAGE_PIN N4 IOSTANDARD LVCMOS18} [get_ports b]
set_property -dict {PACKAGE_PIN M5 IOSTANDARD SSTL15} [get_ports c]
set_property -dict {PACKAGE_PIN AA1 IOSTANDARD LVCMOS33} [get_ports d]
set_property -dict {PACKAGE_PIN P3 IOSTANDARD LVCMOS18} [get_ports e]
create_clock -period 5 [get_ports e]
set_property PACKAGE_PIN ZZ9 [get_ports f]
'''
    r = generate(pkg, parse_xdc(x), None, 'U1')
    e = '\n'.join(r['errors'])
    assert 'bank 34 mixes I/O standards of different VCCO' in e
    assert 'c is on VREF pin M5' in e
    assert 'LVCMOS33 needs a high-range (HR) bank' in e
    assert 'P side of a clock-capable pair' in e                      # single-ended clock on MRCC N
    assert 'ZZ9 is not a pin' in e


def test_groups_from_board_and_merge(pkg, tmp_path):
    nets = {'P4': '/top/sys_clk', 'M4': '/top/data[0]', 'N4': '/top/data[1]', 'L5': '/top/data[2]', 'K6': '/ctl_a',
            'K16': '/flash_d0', 'L15': '/flash_cs_n', 'U9': '/led', 'V9': '/btn', 'J18': 'Net-(U7-PUDC)',
            'K5': 'unconnected-(U7-IO_L1N_T0_34-PadK5)', 'D6': 'Net-(U7-MGTREFCLK0P_216)', 'B2': 'Net-(U7-MGTPTXP3_216)'}
    pads = '\n'.join('    (pad "%s" smd circle (at 0 0) (size 0.4 0.4) (layers "F.Cu")%s (pinfunction "%s_%s"))' % (
        b, (' (net "%s")' % nets[b]) if b in nets else '', p.name, b) for b, p in pkg.pins.items())
    board = tmp_path / 'b.kicad_pcb'
    board.write_text('(kicad_pcb (version 20260206)\n  (footprint "R" (property "Reference" "R1") (pad "1" smd rect (net "/x")))\n'
                     '  (footprint "FPGA" (property "Reference" "U7")\n%s\n  )\n)\n' % pads)
    ref, p = fpga_pads(str(board), pkg)
    assert ref == 'U7' and p['P4'] == {'net': '/top/sys_clk', 'fn': 'IO_L12P_T1_MRCC_34'}
    r = generate(pkg, parse_xdc(XDC), p, ref)
    g = {x['name']: x for x in r['flexible']}
    assert r'^/top/data\[0\]$' in g['bank34']['nets'] and '^/ctl_a$' in g['bank34']['nets']
    assert r['not_in_xdc'][0]['ball'] == 'J18'
    cfg = {'parts': {'U7': {'escape': {'via_in_pad': True}, 'flexible': [
        {'name': 'bank34', 'pins': '^IO_.*_34$', 'nets': ['bus:ad'], 'fixed': ['P4', 'K6'], 'escape': {'min_ring': 2}},
        {'name': 'mine', 'pins': '^IO_.*_33$', 'nets': ['x']}]}}}
    new, changes = merge(cfg, r)
    fl = {x['name']: x for x in new['parts']['U7']['flexible']}
    assert fl['bank34']['escape'] == {'min_ring': 2} and fl['bank34']['nets'][0] == 'bus:ad'
    assert 'mine' in fl and new['parts']['U7']['escape'] == {'via_in_pad': True}
    assert fl['bank34']['fixed'] == ['K6', 'P4']                                   # the designer's K6 stays
    assert any('kept fixed from the config' in c and 'K6' in c for c in changes)
    assert by_port(r)['ctl_a']['decision'] == 'fixed' and 'designer' in by_port(r)['ctl_a']['reason']
    new2, changes2 = merge(cfg, generate(pkg, parse_xdc(XDC), p, ref), keep_fixed=False)
    assert {g['name']: g for g in new2['parts']['U7']['flexible']}['bank34']['fixed'] == ['P4'] and 'bank34: no longer fixed K6' in changes2
    assert cfg['parts']['U7']['flexible'][0]['fixed'] == ['P4', 'K6']             # the input is left alone
    # the schema accepts what the generator writes
    import jsonschema
    schema = json.load(open(os.path.join(HERE, '..', 'pcbroute', 'schema', 'route.schema.json')))
    jsonschema.validate({'board': 'b.kicad_pcb', **new}, schema)


# --- pin check ----------------------------------------------------------------------------------------------

def test_check_moves(pkg):
    before = parse_xdc(XDC)
    ok = parse_xdc(XDC.replace('PACKAGE_PIN M4 ', 'PACKAGE_PIN N4X ').replace('PACKAGE_PIN N4 ', 'PACKAGE_PIN M4 ').replace('N4X', 'N4'))
    r = check(pkg, ok, before)
    assert r['ok'], r['errors']
    assert {(m['port'], m['from'], m['to']) for m in r['moved']} == {('data[0]', 'M4', 'N4'), ('data[1]', 'N4', 'M4')}
    bad = parse_xdc(XDC.replace('PACKAGE_PIN P4 ', 'PACKAGE_PIN J4 ').replace('PACKAGE_PIN U9 ', 'PACKAGE_PIN T12 ')
                    .replace('PACKAGE_PIN K6 ', 'PACKAGE_PIN U1 ').replace('PACKAGE_PIN V9 ', 'PACKAGE_PIN J15 ')
                    .replace('PACKAGE_PIN L5 ', 'PACKAGE_PIN T13 '))
    e = '\n'.join(check(pkg, bad, before, fixed={'U2'})['errors'])
    assert 'clock sys_clk on J4: not a clock-capable pin' in e
    assert 'data[2] moved from bank 34 (L5) to bank 14 (T13)' in e
    assert 'btn moved onto configuration pin J15 (D02)' in e
    assert 'needs more than one VCCO' in e                       # data[2] (1.8 V) now in bank 14 (3.3 V)
    pairs = parse_xdc('''set_property -dict {PACKAGE_PIN AA1 IOSTANDARD LVDS} [get_ports {a_p}]
set_property -dict {PACKAGE_PIN AB2 IOSTANDARD LVDS} [get_ports {a_n}]
set_property -dict {PACKAGE_PIN AB1 IOSTANDARD LVDS} [get_ports {b}]
set_property -dict {PACKAGE_PIN AA2 IOSTANDARD LVDS} [get_ports {c}]''')
    e = '\n'.join(check(pkg, pairs)['errors'])
    assert 'pair a_p/a_n split' in e and 'b is differential: its N side AB2 is taken by a_n' in e
    assert 'c is on IO_L1N_T0_33, not a P pin' in e


# --- the commands -------------------------------------------------------------------------------------------

def run(*args):
    return subprocess.run([sys.executable, '-m', 'pcbroute'] + list(args), capture_output=True, text=True,
                          cwd=os.path.join(HERE, '..'))


def test_cli(tmp_path):
    x = tmp_path / 'p.xdc'; x.write_text(XDC)
    r = run('fpga-pins', PKG, '--bank', '34')
    assert r.returncode == 0 and 'bank 34: 13 I/O, HR, clock-capable N2 N3 P3 P4, VREF M5' in r.stdout
    cfg = tmp_path / 'route.json'; cfg.write_text('{"board": "b.kicad_pcb"}')
    r = run('fpga-groups', '--pinout', PKG, '--xdc', str(x), '--write', str(cfg), '--report', str(tmp_path / 'g.md'))
    assert r.returncode == 0, r.stderr
    assert 'group bank34' in r.stdout and 'fixed sys_clk' in r.stdout
    c = json.loads(cfg.read_text())
    assert [g['name'] for g in c['parts']['U1']['flexible']] == ['bank14', 'bank34'] and c['board'] == 'b.kicad_pcb'
    assert '| data[0] | M4 |' in (tmp_path / 'g.md').read_text()
    y = tmp_path / 'q.xdc'; y.write_text(XDC.replace('PACKAGE_PIN P4 ', 'PACKAGE_PIN M5 '))
    r = run('fpga-check', '--pinout', PKG, '--xdc', str(y), '--before', str(x), '--config', str(cfg))
    assert r.returncode == 1 and 'sys_clk moved off fixed pin P4' in r.stdout


def test_sync_pin_check(tmp_path):
    from pcbroute.sync import xdc_pin_check
    ok = XDC.replace('PACKAGE_PIN M4 ', 'PACKAGE_PIN Q ').replace('PACKAGE_PIN N4 ', 'PACKAGE_PIN M4 ').replace('PACKAGE_PIN Q ', 'PACKAGE_PIN N4 ')
    r = xdc_pin_check(PKG, XDC, ok)
    assert r['ok'] and r['moved'] == 2
    r = xdc_pin_check(PKG, XDC, XDC.replace('PACKAGE_PIN P4 ', 'PACKAGE_PIN J4 '))
    assert not r['ok'] and 'clock sys_clk on J4' in r['errors'][0]


def test_mcp_tools(tmp_path):
    import asyncio
    from pcbroute import mcp_server as M
    names = {t.name for t in asyncio.run(M.mcp.list_tools())}
    assert {'fpga_pinout', 'fpga_swap_groups', 'fpga_pin_check'} <= names
    x = tmp_path / 'p.xdc'; x.write_text(XDC)
    assert M.fpga_pinout(PKG, banks=['33'])['pins'][0]['io_type'] == 'HP'
    cfg = tmp_path / 'route.json'
    r = M.fpga_swap_groups(PKG, str(x), write_to=str(cfg))
    assert r['written'] == str(cfg) and json.loads(cfg.read_text())['parts']['U1']['flexible'][0]['name'] == 'bank14'
    y = tmp_path / 'q.xdc'; y.write_text(XDC.replace('PACKAGE_PIN K6 ', 'PACKAGE_PIN K5 '))
    r = M.fpga_pin_check(PKG, str(y), before=str(x), config=str(cfg))
    assert r['ok'] and r['moved'] == [{'port': 'ctl_a', 'from': 'K6', 'to': 'K5', 'bank': '34'}]
