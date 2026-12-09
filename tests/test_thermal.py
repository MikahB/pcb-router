# A thermal relief our copper starved is ours (pcbroute/drc.py attribute), and a plain pass that starves one is
# not kept (pcbroute/__main__.py plain_better)
from pcbroute.drc import attribute, pad_outlines


def starved(pad, x, y, layer='B.Cu'):
    return {'type': 'starved_thermal', 'severity': 'error',
            'description': 'Thermal relief connection to zone incomplete (layer %s; zone min spoke count 2; actual 1)' % layer,
            'items': [{'description': 'Zone [GND] on F.Cu and B.Cu, priority 0', 'pos': {'x': 0, 'y': 0}},
                      {'description': pad, 'pos': {'x': x, 'y': y}}]}


def test_our_via_next_to_the_pad_starves_it():
    v = starved('Pad 2 [GND] of R3 on B.Cu', 10, 10)
    near = [{'k': 'via', 'net': 'CC1', 'x': 10.8, 'y': 10, 'stage': 'finish_1'}]
    far = [{'k': 'via', 'net': 'CC1', 'x': 13, 'y': 10, 'stage': 'finish_1'}]
    a = attribute([v], near)
    assert a['ours'] == {'starved_thermal': 1} and a['ours_list'][0]['net'] == 'CC1'
    assert attribute([v], far)['pre'] == {'starved_thermal': 1}


def test_copper_of_the_pads_own_net_does_not_starve_it():
    v = starved('Pad 2 [GND] of R3 on B.Cu', 10, 10)
    a = attribute([v], [{'k': 'seg', 'net': 'GND', 'layer': 'B.Cu', 'a': [10, 10], 'b': [12, 10], 'w': 0.3}])
    assert a['pre'] == {'starved_thermal': 1}


def test_a_track_on_another_layer_does_not_starve_it():
    v = starved('Pad 2 [GND] of R3 on B.Cu', 10, 10)
    a = attribute([v], [{'k': 'seg', 'net': 'D_P', 'layer': 'F.Cu', 'a': [9, 10.5], 'b': [11, 10.5], 'w': 0.2}])
    assert a['pre'] == {'starved_thermal': 1}


def test_a_large_through_hole_pad_is_measured_from_its_outline():
    # a 1.2 x 3 mm shield pad and a track 0.3 mm past its end: 1.9 mm from the pad's centre, so only the outline
    # tells that it cuts the spokes
    pts = [[9.4, 8.5], [10.6, 8.5], [10.6, 11.5], [9.4, 11.5]]
    board = {'shapes': {'B.Cu': [{'k': 'poly', 'pts': pts, 'net': 'GND', 'ref': 'J1.S1'}]}}
    v = starved('PTH pad S1 [GND] of J1', 10, 10)
    trk = [{'k': 'seg', 'net': 'D_P', 'layer': 'B.Cu', 'a': [9, 11.9], 'b': [11, 11.9], 'w': 0.2}]
    assert attribute([v], trk)['pre'] == {'starved_thermal': 1}         # 1.9 mm from the centre
    a = attribute([v], trk, pads=pad_outlines(board))                   # 0.3 mm from the pad's edge
    assert a['ours'] == {'starved_thermal': 1}


def test_a_plain_pass_that_starves_a_thermal_is_not_kept():
    from pcbroute.__main__ import plain_better
    d = {'unconnected_real': 10, 'violations': {'starved_thermal': 2}}
    assert plain_better(d, {'unconnected_real': 9, 'violations': {'starved_thermal': 2}})
    assert not plain_better(d, {'unconnected_real': 9, 'violations': {'starved_thermal': 3}})
