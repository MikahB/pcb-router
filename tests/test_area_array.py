# Area-array detection (detect.area_array / detect.bgas): BGAs, checkerboards and staggered dual-row parts
# (aQFN) are area arrays; QFN, QFP, modules, connectors and headers are not. The config's parts.<ref>.area_array
# overrides it, and `check` warns about escape rules no area-array part takes.
import itertools
from pcbroute import detect
from pcbroute.config import check_config


def pad(ref, n, x, y, net=None, th=False):
    return {'ref': ref, 'n': str(n), 'net': net if net is not None else '%s_%s' % (ref, n), 'x': x, 'y': y,
            'side': 'F', 'th': th, 'layers': ['F.Cu'], 'fn': '', 'type': ''}


def part(ref, pts, x0=0.0, y0=0.0, th=False):
    return [pad(ref, k + 1, x0 + x, y0 + y, th=th) for k, (x, y) in enumerate(pts)]


# nRF52840 QIAA aQFN-73, 7x7 mm, 0.5 mm pitch: an outer row of balls on the 3.25 mm lines and an inner row on
# the 2.75 mm lines, a quarter pitch off (staggered), a few balls missing on each side, and the 4.85 mm exposed
# pad. Ball positions per line as in the package land pattern (offsets along the line, mm); the corner balls
# sit on an outer and an inner line both.
AQFN_OUTER = {
    'L': [-2.75, -2.25, -1.75, -1.25, -0.75, -0.25, 0.25, 0.75, 1.25],
    'R': [-2.75, -2.25, -1.75, -1.25, -0.75, -0.25, 0.25, 0.75, 1.25, 1.75, 2.25, 2.75],
    'T': [-2.75, -1.75, -0.75, -0.25, 0.25, 0.75, 1.25, 1.75, 2.25, 2.75],
    'B': [-2.75, -2.25, -1.25, -0.75, -0.25, 0.25, 0.75, 1.25, 1.75],
}
AQFN_INNER = {
    'L': [-3.25, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.25],
    'R': [-3.25, -2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0],
    'T': [-3.25, -2.0, -1.5, -1.0, 0.5, 1.0, 1.5, 2.0, 3.25],
    'B': [-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0, 2.5, 3.25],
}


def aqfn73():
    pts = set()
    for rows, r in ((AQFN_OUTER, 3.25), (AQFN_INNER, 2.75)):
        pts |= {(-r, t) for t in rows['L']} | {(r, t) for t in rows['R']}
        pts |= {(t, -r) for t in rows['T']} | {(t, r) for t in rows['B']}
    return sorted(pts) + [(0.0, 0.0)]          # and the exposed pad


def qfn(n_side, pitch, c, ep=True, ep_grid=0, ep_pitch=0.0):
    """a QFN / QFP: n_side pads per side at pitch, pad centers on the +-c lines; the exposed pad as one pad or
    an ep_grid x ep_grid field of copper pads"""
    t = [(k - (n_side - 1) / 2) * pitch for k in range(n_side)]
    pts = [(-c, v) for v in t] + [(v, c) for v in t] + [(c, -v) for v in t] + [(-v, -c) for v in t]
    if ep_grid:
        h = (ep_grid - 1) / 2
        pts += [((i - h) * ep_pitch, (j - h) * ep_pitch) for i in range(ep_grid) for j in range(ep_grid)]
    elif ep:
        pts.append((0.0, 0.0))
    return pts


def grid(n, pitch, keep=lambda i, j: True):
    return [(i * pitch, j * pitch) for i in range(n) for j in range(n) if keep(i, j)]


def two_rows(n, pitch, y_gap, stagger=0.0):
    return [(k * pitch, 0.0) for k in range(n)] + [(k * pitch + stagger, y_gap) for k in range(n)]


def board_of(*parts):
    pads = [p for ps in parts for p in ps]
    # every pad's net also lands on a test point, so the pins count as signals
    pads += [pad('TP%d' % k, 1, 100 + k, 100, net=p['net']) for k, p in enumerate(list(pads))]
    return {'pads': pads, 'layers': ['F.Cu', 'B.Cu'], 'edge': [0, 0, 200, 200], 'zones': [], 'shapes': {}}


def found(*parts, cfg=None):
    return {x['ref']: x for x in detect.bgas(board_of(*parts), cfg=cfg)}


def test_aqfn73_is_an_area_array():
    pts = aqfn73()
    assert len(pts) == 74                   # 73 balls and the exposed pad
    a = detect.area_array(part('U6', pts))
    assert a is not None
    pitch, nx, ny, fill = a
    assert abs(pitch - 0.5) < 1e-6 and fill < 0.45        # the fill alone rejected it (issue #8)
    ps = part('U6', pts, 20, 20); ps[-1]['net'] = 'GND'
    u = found(ps)['U6']
    # the inner row is ring 2 and needs escapes (its corner balls sit on the outer lines: ring 1)
    assert u['signal_pins_per_ring'] == {1: 40, 2: 33}
    assert u['needs_escape'] and u['escape']['via_in_pad'] and 'checkerboard' not in u


def test_checkerboards_are_area_arrays():
    # half the cells of a 0.5 mm grid filled in a checkerboard: the nearest balls are on the diagonal
    pts = grid(12, 0.5, lambda i, j: (i + j) % 2 == 0)
    u = found(part('U1', pts, 20, 20))['U1']
    assert abs(u['pitch'] - 0.5 * 2 ** 0.5) < 1e-3 and u.get('checkerboard')
    assert u['deepest_signal_ring'] == 6          # rows 0.5 mm apart: 12 rows, 6 rings
    # the same grid at 0.5 mm along the diagonal (a 0.5 mm grid turned 45 degrees)
    pts = grid(14, 0.5 / 2 ** 0.5, lambda i, j: (i + j) % 2 == 0)
    u = found(part('U2', pts, 20, 20))['U2']
    assert abs(u['pitch'] - 0.5) < 1e-6 and u['deepest_signal_ring'] == 7


def test_bga_with_two_rows_and_an_empty_center():
    # 20x20 at 0.8 mm with only the outer two rows: fill 0.36, found by its second row
    pts = grid(20, 0.8, lambda i, j: min(i, j, 19 - i, 19 - j) < 2)
    a = detect.area_array(part('U1', pts))
    assert a is not None and a[3] < 0.45
    assert found(part('U1', pts, 20, 20))['U1']['deepest_signal_ring'] == 2


def test_full_bga_still_found():
    u = found(part('U1', grid(10, 0.8), 20, 20))['U1']
    assert abs(u['pitch'] - 0.8) < 1e-6 and u['cols'] == 10 and u['deepest_signal_ring'] == 5
    assert 'checkerboard' not in u


def test_perimeter_parts_connectors_headers_are_not_area_arrays():
    parts = {
        'QFN48': qfn(12, 0.5, 3.45),                                  # 7x7 mm QFN-48 with its exposed pad
        'QFN64': qfn(16, 0.5, 4.45),                                  # 9x9 mm QFN-64
        'QFN56S': qfn(14, 0.4, 3.45, ep_grid=3, ep_pitch=1.7),         # 7x7 mm, 0.4 mm, exposed pad as 3x3 pads
        'QFN32': qfn(8, 0.5, 2.45, ep_grid=2, ep_pitch=1.6),           # 5x5 mm, exposed pad split in four
        'LQFP100': qfn(25, 0.5, 7.7, ep=False),                       # 14x14 mm LQFP-100
        'LQFP144': qfn(36, 0.5, 10.65, ep=False),                     # 20x20 mm LQFP-144
        'TSSOP20': two_rows(10, 0.65, 5.8),
        'B2B60': two_rows(30, 0.4, 2.2) + [(-1.0, -0.6), (12.6, -0.6), (-1.0, 2.8), (12.6, 2.8)],   # board-to-board, 4 tabs
        'USBC': two_rows(12, 0.5, 1.0, stagger=0.25) + [(-1.5, 0.5), (7.0, 0.5)],     # mid-mount, staggered rows
        'HDR2X25': two_rows(25, 1.27, 1.27),                          # 2x25 SMD header, 1.27 mm
        'FPC40': [(k * 0.5, 0.0) for k in range(40)] + [(-1.5, 2.0), (21.0, 2.0)],
    }
    # an ESP32-type module: castellated pads at 1.27 mm on three sides, a 3x3 ground field in the middle
    mod = [(0.0, 1.0 + k * 1.27) for k in range(14)] + [(18.0, 1.0 + k * 1.27) for k in range(14)]
    mod += [(2.6 + k * 1.27, 18.5) for k in range(10)]
    mod += [(7.6 + i * 1.4, 7.0 + j * 1.4) for i in range(3) for j in range(3)]
    parts['MOD1'] = mod
    refs = {}
    for k, (name, pts) in enumerate(sorted(parts.items())):
        ref = 'U%d' % (k + 10)
        refs[ref] = name
        assert detect.area_array(part(ref, pts)) is None, name
    got = found(*[part(r, parts[n], 30 * (k % 5), 30 * (k // 5)) for k, (r, n) in enumerate(sorted(refs.items()))])
    assert not got, [refs[r] for r in got]
    # through-hole headers never count, whatever their grid
    th = [(i * 2.54, j * 2.54) for i, j in itertools.product(range(20), range(4))]
    assert detect.area_array(part('J1', th, th=True)) is None


def test_config_override_both_ways():
    q = part('U2', qfn(12, 0.5, 3.45), 50, 50)
    b = part('U1', grid(10, 0.8), 20, 20)
    assert set(found(q, b)) == {'U1'}
    cfg = {'parts': {'U2': {'area_array': True}, 'U1': {'area_array': False}}}
    got = found(q, b, cfg=cfg)
    assert set(got) == {'U2'} and abs(got['U2']['pitch'] - 0.5) < 1e-6


def _cfg(**kw):
    return dict({'board': 'b.kicad_pcb', 'layers': {'signal': ['F.Cu', 'B.Cu']}, 'local': False, 'planes': False}, **kw)


def _warns(cfg, board):
    return [m for lvl, m in check_config(cfg, board) if lvl == 'warn']


def test_check_warns_about_escapes_no_area_array_takes():
    brd = board_of(part('U1', grid(10, 0.8), 20, 20), part('U2', qfn(12, 0.5, 3.45), 50, 50),
                   part('U6', aqfn73(), 80, 80))
    # the aQFN is found: its escape is used, no warning
    w = _warns(_cfg(parts={'U6': {'escape': {'via_in_pad': True}}}), brd)
    assert not [m for m in w if 'area array' in m], w
    # a QFN's escape, in no bus: unused
    w = _warns(_cfg(parts={'U2': {'escape': {'via_in_pad': False}}}), brd)
    assert any('part U2' in m and 'area_array' in m for m in w), w
    # with the override it is an area array: no warning
    w = _warns(_cfg(parts={'U2': {'escape': {'via_in_pad': False}, 'area_array': True}}), brd)
    assert not [m for m in w if 'area array' in m], w


def test_check_warns_about_stage_escapes():
    brd = board_of(part('U1', grid(10, 0.8), 20, 20), part('U2', qfn(12, 0.5, 3.45), 50, 50))
    st = {'name': 's1', 'nets': {'match': ['^U1_']}, 'groups': [], 'layers': ['F.Cu', 'B.Cu'], 'vias': 'all',
          'reserve': [], 'init': ['keep'], 'seeds': [1], 'iters': 5,
          'escapes': [{'refs': '^U1$', 'via_in_pad': False, 'dogbone': 'diag'},
                      {'refs': '^U2$', 'via_in_pad': False, 'dogbone': 'diag'},
                      {'refs': '^U9$', 'via_in_pad': False, 'dogbone': 'diag'},
                      {'refs': r'^(R|C)\d', 'via_in_pad': False, 'dogbone': 'radial'}]}
    w = _warns(_cfg(stages=[st]), brd)
    assert any("'^U2$' matches U2, none of them detected as an area array" in m for m in w), w
    assert any("'^U9$' matches no part" in m for m in w), w
    assert not any("'^U1$'" in m or 'radial' in m or r'(R|C)' in m for m in w), w


def _turn(pts, deg):
    a = deg * 3.141592653589793 / 180
    import math
    return [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)) for x, y in pts]


def test_parts_placed_at_45_degrees():
    # a QFN-24 (4x4 mm) turned 45 degrees: its pads are not a second row of the board-axis box
    q = _turn(qfn(6, 0.5, 1.95), 45)
    assert detect.area_array(part('U7', q)) is None
    # the aQFN turned 45 degrees is still found
    assert detect.area_array(part('U6', _turn(aqfn73(), 45))) is not None
