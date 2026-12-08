"""sealed pads (neck.sealed_parts): a fine-pitch part whose pads a track of the net class can't leave on the
router's grid, found from the pad geometry, with the neck-down width that frees them"""
import json
from pcbroute.neck import sealed_parts, sealed_advice, compile_regions


def _pad(ref, n, net, x, y, w, h):
    return ({'ref': ref, 'n': n, 'net': net, 'x': x, 'y': y, 'side': 'F', 'th': False, 'layers': ['F.Cu'], 'fn': '', 'type': ''},
            {'k': 'poly', 'pts': [[x - w / 2, y - h / 2], [x + w / 2, y - h / 2], [x + w / 2, y + h / 2], [x - w / 2, y + h / 2]],
             'net': net, 'ref': '%s.%s' % (ref, n)})


def setup(tmp_path, pitch=0.4, min_track=0.2):
    # a row of 0.2 x 0.8 mm pads (a QFN side), net class 0.2 mm track and 0.2 mm clearance: at 0.4 mm pitch a
    # track on a pad's axis is exactly the clearance away from the next pads, no room for the grid's margin
    pro = {'net_settings': {'classes': [{'name': 'Default', 'clearance': 0.2, 'track_width': 0.2}], 'netclass_patterns': []},
           'board': {'design_settings': {'rules': {'min_clearance': 0.2, 'min_track_width': min_track}}}}
    (tmp_path / 'b.kicad_pro').write_text(json.dumps(pro))
    items = [_pad('U1', str(k + 1), 'S%d' % k, 4.0 + pitch * k, 7.0, 0.2, 0.8) for k in range(7)]
    items += [_pad('R%d' % k, '1', 'S%d' % k, 2.0 + 1.0 * k, 2.0, 0.6, 0.6) for k in range(7)]
    b = {'layers': ['F.Cu', 'B.Cu'], 'pads': [p for p, _ in items], 'shapes': {'F.Cu': [s for _, s in items], 'B.Cu': []},
         'footprints': [{'ref': 'U1', 'side': 'F', 'crtyd': [3.5, 6.3, 7.0, 7.7]}]}
    return {'project': str(tmp_path / 'b.kicad_pro')}, b


def test_a_fine_pitch_row_is_sealed_and_a_neckdown_frees_it(tmp_path):
    cfg, b = setup(tmp_path)
    s = sealed_parts(cfg, b)
    assert list(s) == ['U1'] and s['U1']['pads'] == ['2', '3', '4', '5', '6'], s     # the end pads have room outside
    # room on the axis 0.3 mm, less the clearance 0.2, the margin 0.01 and half a grid cell 0.0125: 0.155 mm
    assert abs(s['U1']['max_width'] - 0.155) < 1e-9
    (lvl, msg), = sealed_advice(cfg, b)
    assert lvl == 'warn' and '"refs": "U1", "width": 0.155, "clearance": 0.2' in msg and 'minimum track width' in msg
    cfg['neckdown'] = [{'refs': 'U1', 'width': 0.15, 'clearance': 0.2}]
    cfg['neck_regions'] = compile_regions(cfg, b)
    assert sealed_parts(cfg, b) == {}


def test_a_wider_pitch_is_not_sealed(tmp_path):
    cfg, b = setup(tmp_path, pitch=0.5)
    assert sealed_parts(cfg, b) == {}


def test_two_pads_of_one_number_count_once(tmp_path):
    # an RF connector: the signal pad is a stem inside the ground pad plus a bar that leaves it, two pads of
    # number 2; the stem alone is sealed, the bar is not, so the part is not reported
    cfg, b = setup(tmp_path, pitch=0.5)
    items = [_pad('J1', '2', 'RF', 10.0, 10.3, 0.3, 0.6), _pad('J1', '2', 'RF', 10.0, 9.9, 1.4, 0.3),
             _pad('J1', '1', 'GND', 9.6, 10.6, 0.3, 0.9), _pad('J1', '1', 'GND', 10.4, 10.6, 0.3, 0.9),
             _pad('C1', '1', 'RF', 12.0, 8.0, 0.6, 0.6)]
    for p, s in items:
        b['pads'].append(p); b['shapes']['F.Cu'].append(s)
    assert sealed_parts(cfg, b) == {}
