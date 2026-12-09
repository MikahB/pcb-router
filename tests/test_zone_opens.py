# Two pours of one net that nothing joins (issue #9): KiCad reports them zone to zone after the refill. That is a
# real open: it counts with the others, the report names the zones under "Not finished", and the island pass
# tries a via where the pours overlap on different layers.
import json
import os
import subprocess

import pytest

from pcbroute import drc as D
from pcbroute import quality as Q
from pcbroute import summary
from tests.test_example import kicad_ok

needs_kicad = pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')


def it(desc, x=1.0, y=2.0):
    return {'description': desc, 'pos': {'x': x, 'y': y}}


def test_zone_items_with_and_without_a_name():
    # KiCad 10 writes no quotes for a zone without a name, and lists every layer of a multi-layer zone
    a = D.item(it('Zone [+3V3] on F.Cu, priority 0'))
    assert (a['k'], a['net'], a['layer'], a['name']) == ('zone', '+3V3', 'F.Cu', '')
    b = D.item(it("Zone 'hub' [/USB/+3V3] on B.Cu, priority 2"))
    assert (b['k'], b['net'], b['layer'], b['name']) == ('zone', '/USB/+3V3', 'B.Cu', 'hub')
    c = D.item(it('Zone [GND] on F.Cu, B.Cu and In1.Cu, priority 0'))
    assert (c['k'], c['net'], c['layer'], c['layers']) == ('zone', 'GND', 'F.Cu', 'F.Cu, B.Cu and In1.Cu')
    assert D.zone_text(b) == "zone 'hub' on B.Cu (corner 1.00, 2.00)"
    # the other kinds as before
    assert D.item(it('Pad 1 [A] of U1 on F.Cu'))['k'] == 'pad'
    assert D.item(it('Track [C] on F.Cu, length 5.0000 mm'))['layer'] == 'F.Cu'


def raw(*entries):
    return {'unconnected': [{'net': n, 'items': [D.item(it(x)) for x in xs]} for n, xs in entries], 'violations': {}}


def test_zone_to_zone_counts_as_an_open():
    d = D.counts(raw(('+3V3', ["Zone 'hub' [+3V3] on F.Cu, priority 0", 'Zone [+3V3] on B.Cu, priority 0']),
                     ('SIG', ['Pad 1 [SIG] of U1 on F.Cu', 'Pad 2 [SIG] of U2 on F.Cu']),
                     ('GND', ['Zone [GND] on F.Cu, priority 0', 'Pad 3 [GND] of U1 on F.Cu'])))
    assert d['unconnected'] == 3 and d['unconnected_real'] == 3 and d['unconnected_zone'] == 1
    # a pad, track or via end: what the finish rounds route; the pours: what the island pass joins
    assert d['unconnected_nets'] == ['GND', 'SIG'] and d['zone_open_nets'] == ['+3V3']
    assert d['zone_opens'] == [{'net': '+3V3', 'zones': ["zone 'hub' on F.Cu (corner 1.00, 2.00)", 'zone on B.Cu (corner 1.00, 2.00)']}]
    from pcbroute.__main__ import routable, round_better, plain_better
    assert routable(d) == 2
    # a trial that closes SIG but splits a pour is a trade, not progress
    d = dict(d, violations={})
    split = dict(d, unconnected=3, unconnected_real=3, unconnected_zone=2)
    assert not round_better(split, d) and not plain_better(d, split)
    joined = dict(d, unconnected=2, unconnected_real=2, unconnected_zone=0)
    assert round_better(joined, d) and plain_better(d, joined)


def test_report_lists_the_pours_under_not_finished():
    from pcbroute.__main__ import report_md
    zo = [{'net': '/pwr/+3V3', 'zones': ["zone 'hub' on F.Cu (corner 1.00, 2.00)", 'zone on B.Cu (corner 18.00, 5.00)']}]
    d = {'unconnected': 1, 'unconnected_real': 1, 'unconnected_zone': 1, 'unconnected_nets': [], 'zone_open_nets': ['/pwr/+3V3'],
         'zone_opens': zo, 'violations': {}, 'ours': {}, 'pre': {}}
    rep = {'board': 'b.kicad_pcb', 'final': 'out/routed.kicad_pcb', 'unconnected_before': 5, 'stages': [],
           'rounds': [{'board': 'out/routed_0.kicad_pcb', 'drc': d, 'dangling': []}]}
    md = report_md(rep)
    assert '## Not finished' in md and "- +3V3: zone 'hub' on F.Cu (corner 1.00, 2.00) - zone on B.Cu" in md
    assert 'unconnected 1 (1 zone-to-zone)' in md and 'pours not joined (zone to zone): +3V3' in md
    L = summary.summary_lines(rep)
    assert any('1 unconnected (1 of them zone to zone' in x for x in L)
    assert any(x.startswith('Not finished:') for x in L)
    g = Q.gate(d, {'drc_gate': {'unconnected': True}})
    assert not g['passed'] and any('1 unconnected (+3V3)' in x for x in g['open'])


BOARD = r'''
import pcbnew, sys
M = pcbnew.FromMM
V = lambda x, y: pcbnew.VECTOR2I(M(x), M(y))
b = pcbnew.BOARD(); b.SetCopperLayerCount(2)
p33 = pcbnew.NETINFO_ITEM(b, '+3V3'); b.Add(p33)
for x0, y0, x1, y1 in [(0, 0, 40, 0), (40, 0, 40, 40), (40, 40, 0, 40), (0, 40, 0, 0)]:
    s = pcbnew.PCB_SHAPE(b); s.SetShape(pcbnew.SHAPE_T_SEGMENT); s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(M(0.1))
    s.SetStart(V(x0, y0)); s.SetEnd(V(x1, y1)); b.Add(s)
def part(ref, x, y, bottom):
    fp = pcbnew.FOOTPRINT(b); fp.SetFPID(pcbnew.LIB_ID('t', ref)); fp.SetReference(ref); fp.SetValue('x')
    p = pcbnew.PAD(fp); p.SetNumber('1'); p.SetShape(pcbnew.PAD_SHAPE_RECT); p.SetSize(pcbnew.F_Cu, V(1.5, 1.5))
    p.SetAttribute(pcbnew.PAD_ATTRIB_SMD); p.SetLayerSet(pcbnew.PAD.SMDMask())
    fp.Add(p); fp.SetPosition(V(x, y))
    if bottom:
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    b.Add(fp); p.SetNet(p33)
part('U1', 5, 20, False)        # the hub pour's part, on top
part('U2', 35, 20, True)        # the LDO pour's part, on the bottom
def zone(layer, x0, x1, name):
    z = pcbnew.ZONE(b); z.SetZoneName(name); z.SetLayer(layer); z.SetNet(p33); z.SetMinThickness(M(0.2))
    ol = z.Outline(); ol.NewOutline()
    for x, y in [(x0, 5), (x1, 5), (x1, 35), (x0, 35)]:
        ol.Append(M(x), M(y))
    b.Add(z)
zone(pcbnew.F_Cu, 1, 22, 'hub')     # the two pours overlap from x 18 to 22, on different layers
zone(pcbnew.B_Cu, 18, 39, '')
pcbnew.SaveBoard(sys.argv[1], b)
'''


@needs_kicad
def test_two_pours_are_joined_by_a_via_where_they_overlap(tmp_path):
    from pcbroute import kicad
    from pcbroute import __main__ as m
    board = tmp_path / 'pours.kicad_pcb'
    subprocess.run([kicad.python(), '-c', BOARD, str(board)], capture_output=True, text=True, check=True)
    pro = tmp_path / 'pours.kicad_pro'
    pro.write_text('{}')
    out = tmp_path / 'out'
    out.mkdir()
    cfg = {'out': str(out), 'project': str(pro), 'via': [0.6, 0.3], 'stages': [], 'finish': {}}
    d = m.drc_summary(cfg, str(board), [])
    assert d['unconnected'] == 1 and d['unconnected_zone'] == 1 and d['unconnected_real'] == 1, d['zone_opens']
    assert d['zone_open_nets'] == ['+3V3'] and d['unconnected_nets'] == []
    ps = m.islands(cfg, str(board), ['+3V3'], {'+3V3'})
    assert len(ps) == 1 and ps[0]['vias'], ps
    v = ps[0]['vias'][0]
    assert 18 < v['x'] < 22 and sorted(v['layers']) == ['B.Cu', 'F.Cu']
    report = {'stages': [], 'rounds': []}
    added = []
    cur, d2 = m.pour_via_trial(cfg, None, str(board), d, added, report, ps[0], 't')
    assert cur != str(board) and d2['unconnected'] == 0, d2
    assert [a['k'] for a in added] == ['via'] and report['rounds'][-1]['drc'] is d2
