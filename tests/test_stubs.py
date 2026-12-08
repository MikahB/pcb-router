# Track hygiene on a finished board (pcbroute/stubs.py) on synthetic facts, no KiCad: stubs that run into the copper
# pour and stop (C13 on the SDR card: GND tracks from a via ending in the GND pour), tracks that end beside a BGA
# pad, leftover short segments, collinear runs.
from pcbroute import stubs

from tests.test_layoutrules import facts, pad, rect, zone


def seg(net, a, b, w=0.2, layer='F.Cu', id=None):
    return {'net': net, 'layer': layer, 'a': list(a), 'b': list(b), 'w': w, 'id': id or 'id-%s-%s-%s' % (net, a, b)}


def via(net, x, y, r=0.3, id=None):
    return {'net': net, 'x': x, 'y': y, 'r': r, 'id': id or 'via-%s-%s' % (x, y)}


def c13_board():
    """C13 (100n, GND / +3V3): pad 2 to a GND via, and from the via two GND tracks that end in the GND pour"""
    f = facts(zones=[zone('GND', 'F.Cu', 0, 0, 8, 10), zone('GND', 'B.Cu', 0, 0, 20, 10)])
    # the pour has a hole around C13's +3V3 pad (pad 1 at 6, 5)
    f['pads'] = [pad('C13', '2', 'GND', 5.0, 5.0, s=0.25), pad('C13', '1', '+3V3', 6.0, 5.0, s=0.25),
                 pad('U1', 'L17', '/FLASH_D1', 15.0, 5.0, s=0.2), pad('U2', '1', '/FLASH_D1', 18.0, 8.0, s=0.2),
                 pad('J1', '1', 'GND', 12.0, 2.0, s=0.3)]
    f['vias'] = [via('GND', 4.0, 5.0)]
    f['tracks'] = [seg('GND', (5.0, 5.0), (4.0, 5.0), id='keep'),                  # pad to via
                   seg('GND', (4.0, 5.0), (3.33, 5.0), id='stub-left'),            # 0.67 mm into the pour
                   seg('GND', (4.0, 5.0), (4.0, 4.6), id='stub-up-1'),             # 0.40 mm up, in two pieces
                   seg('GND', (4.0, 4.6), (4.0, 4.58), id='stub-up-2'),
                   seg('GND', (12.0, 2.0), (7.0, 2.0), id='only-way'),             # J1 (outside the F.Cu pour) reaches it here
                   seg('/FLASH_D1', (18.0, 8.0), (18.0, 5.0), id='d1-a'),         # to U1 L17, ending beside the ball
                   seg('/FLASH_D1', (18.0, 5.0), (17.0, 5.0), id='d1-b'),         # (in line with the next: merged)
                   seg('/FLASH_D1', (17.0, 5.0), (15.21, 5.0), id='d1-c'),
                   seg('/FLASH_D1', (16.0, 5.0), (16.0, 5.15), w=0.1, id='leftover'),  # a 0.15 mm leftover off the run
                   seg('/FLASH_D1', (15.0, 5.0), (15.05, 5.0), w=0.1, id='in-pad')]    # wholly on the ball, from its centre
    return f


def test_pour_stubs_go_and_the_pad_to_via_track_stays():
    r = stubs.plan(c13_board())
    assert {'stub-left', 'stub-up-1', 'stub-up-2'} <= set(r['remove'])
    assert 'keep' not in r['remove']
    assert {s['why'] for s in r['stubs'] if s['net'] == 'GND'} == {'pour'}
    # J1's only way to the pour is that track: it stays, and the report says the pad wants a via
    assert 'only-way' not in r['remove'] and [k['net'] for k in r['kept']] == ['GND']


def test_end_beside_a_ball_is_extended_to_its_centre_and_runs_merged():
    r = stubs.plan(c13_board())
    sn = [s for s in r['snapped'] if s['net'] == '/FLASH_D1']
    assert len(sn) == 1 and sn[0]['pad'] == 'U1.L17' and abs(sn[0]['off'] - 0.21) < 1e-6
    assert any(t['a'] == [15.21, 5.0] and t['b'] == [15.0, 5.0] for t in r['add'])
    assert 'leftover' in r['remove'] and any(x['why'] == 'open' for x in r['stubs'] if x['net'] == '/FLASH_D1')
    assert 'in-pad' not in r['remove']                       # it starts at the ball's centre: kept
    assert {'d1-b', 'd1-c'} <= set(r['remove'])              # in line, nothing at the joint: one segment
    assert any(m['net'] == '/FLASH_D1' and sorted([tuple(m['a']), tuple(m['b'])]) == [(15.21, 5.0), (18.0, 5.0)]
               for m in r['merged'])
    assert 'd1-a' not in r['remove']                         # a corner, not a straight joint


def test_nothing_to_do_on_a_clean_board():
    f = facts()
    f['pads'] = [pad('R1', '1', 'A', 2, 2), pad('R2', '1', 'A', 6, 2)]
    f['tracks'] = [seg('A', (2, 2), (4, 2)), seg('A', (4, 2), (6, 4)), seg('A', (6, 4), (6, 2))]
    r = stubs.plan(f)
    assert not r['remove'] and not r['add']


def test_off_by_config():
    r = stubs.plan(c13_board(), {'finish': {'stubs': {'pour': False, 'snap': False, 'short': False, 'merge': False}}})
    assert not r['remove'] and not r['add']


def test_short_piece_wholly_on_a_pad_goes():
    f = facts()
    f['pads'] = [pad('R1', '1', 'A', 2, 2, s=0.4), pad('R2', '1', 'A', 6, 2)]
    f['tracks'] = [seg('A', (2, 2), (6, 2), id='run'), seg('A', (1.85, 2.1), (2.0, 2.15), w=0.1, id='crumb')]
    r = stubs.plan(f)
    assert r['remove'] == ['crumb'] and r['short'][0]['why'] == 'short'


def test_locked_stubs_stay_unless_asked():
    f = c13_board()
    for t in f['tracks']:
        if t['id'] == 'stub-left':
            t['locked'] = True
    r = stubs.plan(f)
    assert 'stub-left' not in r['remove'] and {'stub-up-1', 'stub-up-2'} <= set(r['remove'])
    assert 'stub-left' in stubs.plan(f, locked=True)['remove']
    assert 'stub-left' in stubs.plan(f, locked=lambda t: t['id'] == 'stub-left')['remove']


def test_a_net_routed_to_a_length_keeps_its_ends_and_pieces():
    # FLASH_D1 as a differential pair half (or an RF line): its dead stub still goes, but its end is not moved to
    # the ball's centre and its runs are not merged, so the length it was routed to stays
    r = stubs.plan(c13_board(), keep_length={'/FLASH_D1': 'differential pair'})
    assert not [s for s in r['snapped'] if s['net'] == '/FLASH_D1']
    assert not [m for m in r['merged'] if m['net'] == '/FLASH_D1']
    assert 'leftover' in r['remove']                         # the dead stub still goes
    assert {'d1-b', 'd1-c'}.isdisjoint(r['remove'])
