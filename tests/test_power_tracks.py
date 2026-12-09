# A power net by name with no zone anywhere is routed as a track (pcbroute/nets.py)
from pcbroute import nets, detect


def pad(ref, n, net, x):
    return {'ref': ref, 'n': n, 'net': net, 'x': x, 'y': 0, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': ''}


def board(zones):
    return {'layers': ['F.Cu', 'B.Cu'], 'pads': [pad('U1', '1', '+1V2', 0), pad('C1', '1', '+1V2', 2),
                                                 pad('U1', '2', 'GND', 1), pad('C1', '2', 'GND', 3),
                                                 pad('U1', '3', 'A', 4), pad('U2', '1', 'A', 8)],
            'zones': zones}


GND_POUR = [{'net': 'GND', 'layers': ['B.Cu'], 'pts': [[[0, 0], [10, 0], [10, 5]]]}]


def test_unzoned_rail_is_a_track_net():
    try:
        nets.configure(None, board(GND_POUR))
        assert nets.is_power('GND')                 # has a pour to land on
        assert not nets.is_power('+1V2')            # nothing to land a via on: routed like a signal
        assert nets.is_supply('+1V2')               # still a supply for part and bus detection
        assert not nets.is_power('A')
    finally:
        nets.learn({'pads': [], 'zones': []})


def test_board_without_zones_keeps_the_patterns():
    try:
        nets.configure(None, board([]))
        assert nets.is_power('GND') and nets.is_power('+1V2')
    finally:
        nets.learn({'pads': [], 'zones': []})


def test_power_nets_in_the_config_stay_power():
    try:
        nets.configure([r'^\+1V2$'], board(GND_POUR))
        assert nets.is_power('+1V2')
    finally:
        nets._extra = []
        nets.learn({'pads': [], 'zones': []})


def test_unzoned_rail_is_not_a_bus_net():
    try:
        b = board(GND_POUR)
        b['pads'] += [pad('U2', '2', '+1V2', 9)]
        assert detect.bus_nets(b, 'U1', 'U2') == ['A']
    finally:
        nets.learn({'pads': [], 'zones': []})


def test_signal_nets_route_a_zoned_rail_as_a_track():
    try:
        nets.configure(None, board(GND_POUR + [{'net': '+1V2', 'layers': ['F.Cu'], 'pts': [[[0, 0], [1, 0], [1, 1]]]}]),
                       [r'^\+1V2$', '^GND$'])
        assert not nets.is_power('+1V2')            # has a pour, but the config says track
        assert not nets.is_power('GND')
        assert nets.is_supply('+1V2')               # still not a bus net
        assert nets.is_power('')                    # no-connect stays out
    finally:
        nets.configure(None, None, [])
        nets.learn({'pads': [], 'zones': []})
