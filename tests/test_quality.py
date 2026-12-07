# The placement and routing-hygiene layout rules (pcbroute/quality.py) on synthetic facts: no KiCad needed.
# Each answers a finding of a second review of an RF board: silkscreen off the edge and over pads, courtyards that
# overlap, tall parts next to a U.FL connector, tracks of many widths on one net, diff pairs not coupled or not
# length matched, and a routed board handed over with KiCad DRC errors.
import os

import pytest

from pcbroute import courtyard, layoutrules as LR, quality as Q

from tests.test_layoutrules import facts, pad, rect, trk


def fp(ref, x, y, s=0.5, side='F', value='', fpid='', crtyd=True, **kw):
    f = {'ref': ref, 'value': value, 'fpid': fpid, 'side': side, 'x': x, 'y': y, 'bbox': [x - s, y - s, x + s, y + s],
         'zone_connection': -1, 'crtyd': rect(x - s, y - s, x + s, y + s) if crtyd else [], 'models': [], 'fields': {}}
    f.update(kw)
    return f


def text(ref, txt, x, y, w=1.0, h=1.0, side='F', kind='reference', stroke=0.15):
    return {'ref': ref, 'side': side, 'text': txt, 'h': h, 'stroke': stroke, 'x': x, 'y': y,
            'bbox': [x - w / 2, y - h / 2, x + w / 2, y + h / 2], 'kind': kind}


def only(res, rule):
    return [f for f in res['flags'] if f['rule'] == rule]


def run(f, **kw):
    off = dict(fence=False, pads=False, silk=False, courtyard=False, mating=False, widths=False, diff_pairs=False)
    off.update(kw)
    return LR.check(f, {'layout_rules': off})


# --- silkscreen ------------------------------------------------------------------------------------------------------

def test_silk_off_the_edge_over_pads_and_too_small():
    f = facts(footprints=[fp('R1', 5, 5), fp('C1', 8, 5)])
    f['pads'] = [dict(pad('C1', '1', 'A', 8, 5, s=0.3), mask=[['F', [7.6, 4.6, 8.4, 5.4]]])]
    f['silk'] = [text('R1', 'R1', 5, 6.5),                           # fine
                 text('U9', 'U9', 19.8, 5),                          # half over the right edge (board is 20 wide)
                 text(None, 'LOGO', 30, 5, kind='board'),            # off the board
                 text('X1', 'X1', 8, 5.2),                           # over C1's mask opening
                 text('R2', 'R2', 3, 3, h=0.5, stroke=0.1)]          # too small
    res = run(f, silk={})
    t = [x['text'] for x in only(res, 'silk')]
    assert any('U9' in x and 'cropped' in x for x in t)
    assert any('LOGO' in x and 'off the board' in x for x in t)
    assert any('X1' in x and 'C1.1' in x for x in t)
    assert any('R2' in x and 'minimum' in x for x in t)
    assert not any('"R1"' in x for x in t)
    assert res['silk']['cropped'] == 2 and res['silk']['over_mask'] == 1 and res['silk']['small'] == 1


def test_user_facing_parts_need_a_label():
    f = facts(footprints=[fp('J1', 5, 5), fp('D3', 10, 5, fpid='LED_SMD:LED_0603'), fp('SW1', 15, 5), fp('R1', 3, 3)])
    f['silk'] = [text('J1', 'J1', 5, 6.5), text(None, 'RESET', 15, 7, w=3, kind='board')]
    res = run(f, silk={})
    assert res['silk']['unlabelled'] == ['D3']             # J1 shows its reference, SW1 has a text next to it
    assert run(f, silk={'skip_refs': ['^D3$']})['silk']['unlabelled'] == []
