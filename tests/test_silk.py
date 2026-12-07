# Silkscreen placement (pcbroute/silk.py) on synthetic facts, no KiCad: reference texts off the board or over pads
# moved, labels of user-facing parts shown, texts with no room hidden, silkscreen lines cut back from pads.
from pcbroute import silk

from tests.test_layoutrules import facts, pad
from tests.test_quality import fp, text


def ref_text(x, y, visible=True, h=1.0, side='F', layer=None):
    return {'side': side if layer is None else None, 'layer': layer or 'F.SilkS', 'visible': visible, 'h': h,
            'stroke': 0.15, 'angle': 0, 'x': x, 'y': y, 'bbox': [x - 0.9, y - 0.6, x + 0.9, y + 0.6]}


def board():
    f = facts()                                  # 20 x 10 mm
    f['footprints'] = [fp('U3', 3, 5, s=1.0, ref_text=ref_text(-1.0, 5)),            # its reference is off the board
                       fp('C7', 10, 5, s=0.5, ref_text=ref_text(12, 5)),             # over R6's pad
                       fp('R6', 12, 5, s=0.5, ref_text=ref_text(12, 3.5, visible=False)),
                       fp('J8', 16, 5, s=1.0, value='U.FL', ref_text=ref_text(16, 5, visible=False, layer='F.Fab'))]
    f['silk'] = [text('U3', 'U3', -1.0, 5), text('C7', 'C7', 12, 5)]
    f['pads'] = [dict(pad('R6', '1', 'A', 12, 5, s=0.3), mask=[['F', [11.65, 4.65, 12.35, 5.35]]])]
    f['silk_shapes'] = [{'ref': 'R6', 'side': 'F', 'k': 'seg', 'a': [11.0, 5.0], 'b': [13.0, 5.0], 'w': 0.12, 'id': 'line1'}]
    return f


def test_texts_moved_onto_the_board_and_off_pads():
    r = silk.plan(board())
    mv = {m['ref']: m for m in r['moves']}
    assert set(mv) == {'U3', 'C7'}
    assert 0.2 < mv['U3']['x'] - 0.0 and abs(mv['U3']['x'] - 3) < 3          # next to U3, on the board
    assert abs(mv['C7']['x'] - 10) < 3 and not (11.5 < mv['C7']['x'] < 12.5 and 4.5 < mv['C7']['y'] < 5.5)


def test_user_facing_part_gets_its_label_on_the_silkscreen():
    r = silk.plan(board())
    sh = {m['ref']: m for m in r['shown']}
    assert 'J8' in sh and sh['J8']['layer'] == 'F.SilkS' and sh['J8']['visible']
    assert 'R6' not in sh                        # not user-facing: its hidden reference stays hidden


def test_no_room_hides_a_plain_part_and_lists_a_user_facing_one():
    f = board()
    f['outline'] = [[[[0, 0], [20, 0], [20, 10], [0, 10]]]]
    f['silk_shapes'] += [{'ref': None, 'side': 'F', 'k': 'box', 'bbox': [0, 0, 20, 10], 'w': 0.1, 'id': 'logo'}]   # no room anywhere
    r = silk.plan(f)
    assert {m['ref'] for m in r['hidden']} == {'U3', 'C7'}
    assert [m['ref'] for m in r['no_room']] == ['J8']


def test_lines_cut_back_from_mask_openings():
    r = silk.plan(board())
    c = {x['id']: x for x in r['clip']}
    assert set(c) == {'line1'}
    assert len(c['line1']['pieces']) == 2                     # the two halves outside R6's opening
    for a, b in c['line1']['pieces']:
        assert max(a[0], b[0]) <= 11.65 - 0.06 + 1e-6 or min(a[0], b[0]) >= 12.35 + 0.06 - 1e-6
