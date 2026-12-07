from pcbroute import courtyard


def pad(ref, n, x, y, net, w=0.5, h=0.5):
    return {'k': 'poly', 'ref': '%s.%s' % (ref, n), 'net': net,
            'pts': [[x - w / 2, y - h / 2], [x + w / 2, y - h / 2], [x + w / 2, y + h / 2], [x - w / 2, y + h / 2]]}


def board():
    # a big connector (locked) and a resistor whose courtyard overlaps it by 0.3 mm on the right
    fps = [{'ref': 'J1', 'x': 10.0, 'y': 10.0, 'rot': 0, 'side': 'F', 'crtyd': [9.0, 9.0, 11.0, 11.0], 'locked': True},
           {'ref': 'R1', 'x': 8.3, 'y': 10.0, 'rot': 0, 'side': 'F', 'crtyd': [7.3, 9.5, 9.3, 10.5], 'locked': False}]
    shapes = {'F.Cu': [pad('J1', 1, 10.0, 10.0, 'A'), pad('R1', 1, 7.8, 10.0, 'B'), pad('R1', 2, 8.8, 10.0, 'C')]}
    pads = [{'ref': 'J1', 'n': '1', 'x': 10.0, 'y': 10.0}, {'ref': 'R1', 'n': '1', 'x': 7.8, 'y': 10.0},
            {'ref': 'R1', 'n': '2', 'x': 8.8, 'y': 10.0}]
    return {'footprints': fps, 'shapes': shapes, 'pads': pads, 'outline': [[0, 0], [20, 0], [20, 20], [0, 20]]}


def test_pairs_reads_kicad_items():
    items = [{'type': 'courtyards_overlap', 'items': [{'description': 'Footprint J1'}, {'description': 'Footprint R1'}]},
             {'type': 'clearance', 'items': []}]
    assert courtyard.pairs(items) == [('J1', 'R1')]


def test_unlocked_part_moves_the_shortest_way_clear():
    mv = courtyard.moves(board(), [('J1', 'R1')])
    assert len(mv) == 1 and mv[0]['ref'] == 'R1' and mv[0]['rot'] == 0
    assert mv[0]['dx'] < 0 and abs(mv[0]['dx']) <= 0.4 and mv[0]['dy'] == 0


def test_part_with_copper_on_its_pads_stays():
    b = board()
    b['shapes']['F.Cu'].append({'k': 'seg', 'a': [7.8, 10.0], 'b': [6.0, 10.0], 'r': 0.05, 'net': 'B', 'ref': 'trk'})
    assert courtyard.moves(b, [('J1', 'R1')]) == []
