# Copper and assembly hygiene (pcbroute/hygiene.py), the PCIe pair checks and the reference-plane options, on synthetic
# facts: no KiCad needed. Each answers a point of a third review of an RF board: pours broken into slivers held by one
# via, vias in the pads of passives, vias close to pads of other nets, T-junctions and acid traps, PCIe pairs with no
# return vias, signal layers next to a split power plane, and an assembler's DFM list.
from pcbroute import hygiene as HY, layoutrules as LR

from tests.test_layoutrules import facts, pad, rect, trk, zone, LAYERS
from tests.test_quality import fp, only

OFF = dict(fence=False, pads=False, silk=False, courtyard=False, mating=False, widths=False, diff_pairs=False,
           slivers=False, via_in_pad=False, via_pad=False, geometry=False, assembly=False)


def run(f, cfg=None, **kw):
    r = dict(OFF); r.update(kw)
    return LR.check(f, dict(cfg or {}, layout_rules=r))


def via(net, x, y, r=0.15):
    return {'net': net, 'x': x, 'y': y, 'r': r}


def ring(x0, y0, x1, y1):
    return rect(x0, y0, x1, y1)


# --- pour slivers ----------------------------------------------------------------------------------------------------

def test_pour_slivers_and_pieces_on_one_via():
    z = zone('GND', 'B.Cu', 0, 0, 10, 10)
    z['fill'] = [ring(0, 0, 10, 5),            # the main pour: a pad and two vias
                 ring(12, 0, 12.8, 0.8),       # 0.64 mm2, one via: a sliver
                 ring(14, 0, 14.2, 4),         # 0.8 mm2 and 0.2 mm wide: a thin sliver with no via
                 ring(16, 0, 18, 2)]           # 4 mm2 on one via: stitch it
    f = facts(zones=[z], vias=[via('GND', 2, 2), via('GND', 4, 2), via('GND', 12.4, 0.4), via('GND', 17, 1)],
              pads=[pad('C1', '2', 'GND', 1, 1, layers=('B.Cu',))])
    res = run(f, slivers={})
    rec = res['slivers']['layers']['GND B.Cu']
    assert rec == {'pieces': 4, 'small': 2, 'single': 1}
    t = [x['text'] for x in only(res, 'slivers')]
    assert any('0.64 mm2' in x and 'held by 1 via' in x for x in t)
    assert any('nowhere 0.30 mm wide' in x and 'held by nothing' in x for x in t)
    assert any('4.0 mm2' in x and 'stitch it' in x for x in t)
    res = run(f, slivers={'min_area': 0.5, 'min_width': 0.1, 'min_vias': 1})
    assert res['slivers']['layers']['GND B.Cu'] == {'pieces': 4, 'small': 0, 'single': 0}


# --- vias in pads ----------------------------------------------------------------------------------------------------

def bga_and_passives():
    pads = [pad('U1', '%s%d' % (r, c), 'GND' if (r, c) == ('A', 1) else 'S%s%d' % (r, c), 10 + c * 0.8, 3 + i * 0.8, s=0.2)
            for i, r in enumerate('ABC') for c in range(1, 5)]
    pads += [pad('U2', str(k), 'N%d' % k, 2 + 0.5 * k, 8, s=0.15) for k in range(1, 9)] + [pad('U2', '9', 'GND', 4, 6.5, s=0.8)]
    pads += [pad('C1', '1', '+3V3', 2, 2, s=0.3), pad('C1', '2', 'GND', 3, 2, s=0.3)]
    pads += [pad('J1', '1', 'RF_IN', 6, 2, s=0.3), pad('J1', '2', 'GND', 7, 2, s=0.3)]
    vias = [via('GND', 10.8, 3), via('SB2', 11.6, 3.8),          # BGA balls
            via('GND', 4, 6.5),                                    # U2's exposed pad
            via('+3V3', 2, 2), via('GND', 3, 2),                   # C1: both pads
            via('GND', 7, 2)]                                       # J1's ground pad (an RF part)
    return facts(pads=pads, vias=vias, footprints=[fp('U1', 12, 4, fpid='Package_BGA:BGA-12'), fp('U2', 4, 7), fp('C1', 2.5, 2),
                                                   fp('J1', 6.5, 2)], netclass={'RF_IN': 'RF'})


def test_via_in_pad_only_where_needed():
    res = run(bga_and_passives(), via_in_pad={})
    v = res['via_in_pad']
    assert v['total'] == 6 and v['ok'] == {'BGA ball': 2, 'exposed pad': 1, 'RF ground pad': 1}
    assert v['bad'] == {'C1': ['1 (+3V3)', '2 (GND)']}
    t = [x['text'] for x in only(res, 'via_in_pad')]
    assert any(x.startswith('C1: a via in pad 1 (+3V3), 2 (GND): use a short dog-bone') for x in t)
    assert any('filled and capped' in x for x in t)          # no fab profile


def test_via_in_pad_fab_profile_by_house_and_layers():
    f = bga_and_passives()
    f['layers'] = ['F.Cu', 'In1.Cu', 'In2.Cu', 'In3.Cu', 'In4.Cu', 'B.Cu']
    six = run(f, {'fab': {'house': 'JLC'}}, via_in_pad={})
    assert six['via_in_pad']['filled'] is True
    assert not any('filled and capped' in x['text'] for x in only(six, 'via_in_pad'))
    f['layers'] = LAYERS                                          # 4 layers: a paid option at JLC
    four = run(f, {'fab': {'house': 'jlc'}}, via_in_pad={})
    fl = [x for x in only(four, 'via_in_pad') if 'filled and capped' in x['text']]
    assert fl and 'from 6 layers' in fl[0]['text'] and fl[0]['impact'] == 'blocks manufacture'
    assert run(f, {'fab': {'filled_vias': True}}, via_in_pad={})['via_in_pad']['filled'] is True
    assert run(f, {'fab': {'house': 'other'}}, via_in_pad={})['via_in_pad']['filled'] is None
    ok = run(f, {'fab': {'house': 'jlc'}}, via_in_pad={'allow_refs': ['C1']})
    assert ok['via_in_pad']['bad'] == {}


# --- via to pad margin -----------------------------------------------------------------------------------------------

def test_via_to_pad_preferred_gap():
    f = facts(pads=[pad('J4', '4', 'NC', 5, 5, s=0.2), pad('U8', '4', 'PG', 8, 5, s=0.2), pad('R1', '1', 'A', 2, 2, s=0.2)],
              vias=[via('+3V3', 5.465, 5),          # 0.115 from J4.4
                    via('ADJ', 8.48, 5),            # 0.13 from U8.4
                    via('B', 2.6, 2),               # 0.25: fine
                    via('A', 2.0, 2.0)])            # its own net's pad
    res = run(f, via_pad={})
    assert [(x['pad'], x['gap']) for x in res['via_pad']] == [('J4.4', 0.115), ('U8.4', 0.13)]
    fl = only(res, 'via_pad')
    assert fl[0]['impact'] == 'assembly risk' and fl[1]['impact'] == 'review'
    assert run(f, via_pad={'gap': 0.12})['via_pad'] == [{'gap': 0.115, 'via': [5.465, 5], 'via_net': '+3V3', 'pad': 'J4.4',
                                                          'pad_net': 'NC'}]


# --- geometry --------------------------------------------------------------------------------------------------------

def test_geometry_counts_each_kind():
    f = facts(tracks=[trk('A', 'F.Cu', (0, 5), (10, 5)), trk('A', 'F.Cu', (5, 5), (5, 8)),     # a T in the middle of a segment
                      trk('B', 'F.Cu', (0, 1), (3, 1)), trk('B', 'F.Cu', (3, 1), (6, 1)),       # collinear: one would do
                      trk('C', 'F.Cu', (0, 3), (4, 3)), trk('C', 'F.Cu', (4, 3), (1, 3.8)),     # an acid trap (and an odd angle)
                      trk('D', 'In1.Cu', (10, 1), (13, 2))],                                    # 18.4 degrees
              pads=[pad('R1', '1', 'B', 0, 1), pad('R1', '2', 'B', 6, 1)])
    f['tracks'].append(dict(trk('E', 'B.Cu', (1, 1), (2, 2)), arc=True, id='arc1'))
    res = run(f, geometry={})
    assert res['geometry'] == {'t_junction': 1, 'angle': 2, 'arc': 1, 'acute': 1, 'collinear': 1}
    kinds = {x['kind']: x['text'] for x in only(res, 'geometry')}
    assert set(kinds) == {'t_junction', 'angle', 'arc', 'acute', 'collinear'}
    assert 'acid traps' in kinds['acute'] and kinds['t_junction'].endswith(': A')
    # a T at a via is a branch, not a T-junction
    f['vias'] = [via('A', 5, 5)]
    assert run(f, geometry={})['geometry']['t_junction'] == 0


# --- PCIe pairs ------------------------------------------------------------------------------------------------------

def pcie(gnd_vias=True, n_via=True):
    f = facts(netclass={'TX_P': 'PCIE', 'TX_N': 'PCIE'}, class_widths={'PCIE': {'track': 0.1, 'dp_width': 0.2, 'dp_gap': 0.2}})
    f['tracks'] = [trk('TX_P', 'F.Cu', (2, 5.0), (10, 5.0), w=0.2), trk('TX_N', 'F.Cu', (2, 5.4), (10, 5.4), w=0.2),
                   trk('TX_P', 'B.Cu', (10, 5.0), (16, 5.0), w=0.2), trk('TX_N', 'B.Cu', (10, 5.4), (16, 5.4), w=0.2)]
    f['vias'] = [via('TX_P', 10, 5.0)] + ([via('TX_N', 10, 5.4)] if n_via else []) + \
        ([via('GND', 10.0, 4.3), via('GND', 10.0, 6.1)] if gnd_vias else [])
    return f


def test_pcie_return_vias_and_symmetry():
    ok = run(pcie(), diff_pairs={})
    assert not only(ok, 'diff_pairs') and ok['diff_pairs'][0]['vias'] == [1, 1] and ok['diff_pairs'][0]['no_return_via'] == 0
    t = [x['text'] for x in only(run(pcie(gnd_vias=False), diff_pairs={}), 'diff_pairs')]
    assert any('2 of its 2 signal vias have no ground return via within 1.0 mm' in x for x in t)
    t = [x['text'] for x in only(run(pcie(n_via=False), diff_pairs={}), 'diff_pairs')]
    assert any('not symmetric: 1 and 0 vias' in x for x in t)


def test_pcie_fan_out_keeps_the_gap():
    # AC caps side by side at x=6: P keeps the gap into its pad, N swings 1 mm out and back
    f = pcie()
    f['pads'] = [pad('C1', '1', 'TX_P', 6, 5.0), pad('C2', '1', 'TX_N', 6, 5.4)]
    assert not [x for x in only(run(f, diff_pairs={}), 'diff_pairs') if 'fan-out' in x['text']]
    f['tracks'][1] = trk('TX_N', 'F.Cu', (2, 5.4), (5.5, 5.4), w=0.2)
    f['tracks'] += [trk('TX_N', 'F.Cu', (5.5, 5.4), (5.5, 6.4), w=0.2), trk('TX_N', 'F.Cu', (5.5, 6.4), (6.5, 6.4), w=0.2),
                    trk('TX_N', 'F.Cu', (6.5, 6.4), (6.5, 5.4), w=0.2), trk('TX_N', 'F.Cu', (6.5, 5.4), (10, 5.4), w=0.2)]
    res = run(f, diff_pairs={'length_tol': 5, 'max_uncoupled': 10})
    t = [x['text'] for x in only(res, 'diff_pairs') if 'fan-out' in x['text']]
    assert t and 'C1/C2' in t[0] and 'break out symmetrically' in t[0]


# --- reference plane: prefer ground, keep off split planes -------------------------------------------------------------

def stack6():
    """F.Cu / In1 GND / In2 signal / In3 split +1V8 | +3V3 / In4 signal / B.Cu, In4 between the split and solid B.Cu GND"""
    layers = ['F.Cu', 'In1.Cu', 'In2.Cu', 'In3.Cu', 'In4.Cu', 'B.Cu']
    return facts(layers=layers, netclass={'/D0': 'AD_DATA', '/D1': 'AD_DATA'},
                 zones=[zone('GND', 'In1.Cu', 0, 0, 20, 10), zone('+1V8', 'In3.Cu', 0, 0, 10, 10),
                        zone('+3V3', 'In3.Cu', 10.2, 0, 20, 10), zone('GND', 'B.Cu', 0, 0, 20, 10)],
                 tracks=[trk('/D0', 'In4.Cu', (2, 5), (8, 5)), trk('/D1', 'In2.Cu', (2, 7), (8, 7))])


def test_reference_keeps_classes_off_split_plane_neighbours():
    f = stack6()
    base = {'classes': ['AD_DATA'], 'mode': 'require'}
    res = run(f, reference=[base])
    assert not [x for x in res['reference'] if x['kind'] == 'split_neighbour']
    res = run(f, reference=[dict(base, avoid_split=True)])
    sp = [x for x in res['reference'] if x['kind'] == 'split_neighbour']
    assert len(sp) == 2 and {x['layer'] for x in sp} == {'In2.Cu', 'In4.Cu'}
    assert 'In3.Cu is a split plane (+1V8 | +3V3)' in sp[0]['text']
    assert all(x['severity'] == 'error' for x in only(res, 'reference') if 'split plane' in x['text'])


def test_reference_prefers_ground_over_a_power_plane():
    f = stack6()
    f['zones'] = [z for z in f['zones'] if z['layer'] != 'B.Cu']        # In4 now has only the split plane next to it
    rule = {'classes': ['AD_DATA'], 'plane_nets': ['GND', r'^\+'], 'prefer_ground': True}
    res = run(f, reference=[rule])
    ng = [x for x in res['reference'] if x['kind'] == 'not_ground']
    assert [x['net'] for x in ng] == ['/D0'] and ng[0]['over'] == ['+1V8']
    assert 'In2.Cu' in ng[0]['text']                                  # In2 has GND (In1) next to it


def test_router_rules_keep_a_class_off_split_neighbours():
    f = stack6()
    board = {'layers': f['layers'], 'outline': f['outline'], 'pads': [], 'footprints': [], 'shapes': {},
             'zones': [{'net': z['net'], 'layers': [z['layer']], 'pts': z['outline'][0], 'priority': 0} for z in f['zones']]}
    cfg = {'layout_rules': dict(OFF, reference=[{'classes': ['AD_DATA'], 'mode': 'require', 'avoid_split': True}])}
    rr = LR.router_rules(cfg, board, lambda n: f['netclass'].get(n, 'Default'), ['/D0', 'X'], ['F.Cu', 'In2.Cu', 'In4.Cu'])
    hard = {L for Ls, g, c in rr['/D0'] if c is None and g.area > 150 for L in Ls}
    assert hard == {'In2.Cu', 'In4.Cu'} and 'X' not in rr


# --- the DFM report --------------------------------------------------------------------------------------------------

def test_dfm_report_ranks_what_an_assembler_flags():
    f = bga_and_passives()
    f['footprints'] += [fp('FID1', 1, 9, fpid='Fiducial:Fiducial_1mm'), fp('U9', 15, 9, crtyd=False)]
    f['footprints'][-1]['crtyd'] = []
    f['pads'] += [dict(pad('U9', '1', 'X', 15, 9, s=1.2), paste={'side': 'F', 'area': 5.0})]
    f['pads'] += [pad('R5', '1', 'Y', 17.3, 9, s=0.2)]             # 0.9 mm away: fine
    f['vias'] += [via('Z', 15.0, 7.5)]                              # U9's pad edge at 7.8: 0.15 - via r... 0.15 gap
    res = HY.dfm(f, {'fab': {'house': 'jlc'}})
    t = {k: [x['text'] for x in v] for k, v in res['groups'].items()}
    assert any('top side: 1 fiducial' in x for x in t['assembly risk'])
    assert any('U9.1: one paste opening over' in x for x in t['assembly risk'])
    assert any('U9 has no courtyard' in x for x in t['assembly risk'])
    assert any(x.startswith('C1: a via in pad') for x in t['assembly risk'])
    assert any('filled and capped' in x for x in t['blocks manufacture'])          # 4 layers at JLC
    lines = '\n'.join(HY.dfm_lines(res))
    assert lines.startswith('Assembly DFM: blocks manufacture 1, assembly risk')
    assert 'Fiducials: top 1' in lines and 'Vias in pads: 6' in lines
