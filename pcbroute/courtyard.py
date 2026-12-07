# courtyard.py : parts whose courtyards overlap on the input board (a placement error KiCad's DRC reports) are
# nudged apart before routing. Of each overlapping pair the part that moves is an unlocked one with no copper
# on its pads yet, fewest pads first. It takes the smallest offset (a grid search up to max_move; a two-pad
# part may also turn by 90 degrees, the way a person tucks a resistor in upright) that clears every courtyard
# on its side, stays on the board and keeps the clearance to all other copper. The moves join cfg['moves'],
# so every stage routes around the part where it ends up, and the report lists them.
import copy, math, re

FP = re.compile(r'^Footprint (\S+)')


def pairs(items):
    """[(refA, refB)] of KiCad's courtyards_overlap violations (the 'items' of drc.drc)"""
    out = []
    for v in items:
        if v.get('type') != 'courtyards_overlap':
            continue
        refs = [m.group(1) for m in (FP.match(i.get('description', '')) for i in v.get('items', [])) if m]
        if len(refs) == 2:
            out.append(tuple(refs))
    return out


def _bb(s):
    if s['k'] == 'poly':
        xs = [p[0] for p in s['pts']]; ys = [p[1] for p in s['pts']]
        return [min(xs), min(ys), max(xs), max(ys)]
    if s['k'] == 'circ':
        return [s['x'] - s['r'], s['y'] - s['r'], s['x'] + s['r'], s['y'] + s['r']]
    r = s.get('r', 0.0)
    return [min(s['a'][0], s['b'][0]) - r, min(s['a'][1], s['b'][1]) - r, max(s['a'][0], s['b'][0]) + r, max(s['a'][1], s['b'][1]) + r]


def _hit(a, b, gap=0.0):
    return a[0] - gap < b[2] and b[0] - gap < a[2] and a[1] - gap < b[3] and b[1] - gap < a[3]


def _pt_rect(x, y, r):
    dx = max(r[0] - x, 0.0, x - r[2]); dy = max(r[1] - y, 0.0, y - r[3])
    return math.hypot(dx, dy)


def _pt_seg(px, py, a, b):
    ax, ay = a; bx, by = b; dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _gap(r, s):
    """distance from the box r (a pad) to the copper shape s"""
    if s['k'] == 'circ':
        return _pt_rect(s['x'], s['y'], r) - s['r']
    if s['k'] == 'seg':
        a, b = s['a'], s['b']
        # the segment crosses the box: sample it (short pieces near pads), else the closest of ends and corners
        n = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / 0.02))
        d = min(_pt_rect(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n, r) for k in range(n + 1))
        d = min([d] + [_pt_seg(x, y, a, b) for x, y in ((r[0], r[1]), (r[2], r[1]), (r[0], r[3]), (r[2], r[3]))])
        return d - s.get('r', 0.0)
    q = _bb(s)
    return math.hypot(max(q[0] - r[2], 0.0, r[0] - q[2]), max(q[1] - r[3], 0.0, r[1] - q[3]))


def _own(s, ref):
    r = s.get('ref', '') if s['k'] == 'poly' else s.get('id', '')
    return r.startswith(ref + '.')


def _inside(x, y, pts):
    c = False
    for i in range(len(pts)):
        (x1, y1), (x2, y2) = pts[i], pts[i - 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _on_board(box, outlines):
    """the box lies inside the board outline (its corners inside, no outline corner inside it: a notch)"""
    if not outlines:
        return True
    corners = [(box[0], box[1]), (box[2], box[1]), (box[0], box[3]), (box[2], box[3])]
    for o in outlines:
        if all(_inside(x, y, o) for x, y in corners) and \
                not any(box[0] < x < box[2] and box[1] < y < box[3] for x, y in o):
            return True
    return False


def moves(board, overlaps, clearance=0.1, margin=0.02, max_move=1.0, step=0.05, rotate=True, clear=None, gap=0.0):
    """[{'ref', 'dx', 'dy', 'rot', 'why': 'courtyard'}]: one move per overlapping pair that can be fixed this way.
    clear(net) -> the net's clearance (the larger of the two nets counts); else `clearance` for every net.
    gap: the spacing between courtyards to aim for (layout_rules courtyard.min_gap); where no move within max_move
    leaves that much room, the part only clears the courtyards"""
    from .stage import move_part
    fps = {f['ref']: f for f in board['footprints']}
    npads = {}
    for p in board['pads']:
        npads[p['ref']] = npads.get(p['ref'], 0) + 1
    o = board.get('outline') or []
    outlines = o if o and isinstance(o[0][0], list) else ([o] if o else [])
    cl = (lambda n: max(clearance, clear(n) if n else 0.0)) if clear else (lambda n: clearance)
    boxes = {r: list(f['crtyd']) for r, f in fps.items() if f.get('crtyd')}
    flagged = {frozenset(p) for p in overlaps}
    out, done = [], set()

    def shapes_of(ref):
        return [(L, s) for L, shp in board['shapes'].items() for s in shp if _own(s, ref)]

    def bare(ref):
        """no track or via of the part's nets on its pads yet (moving it would leave them behind)"""
        for L, s in shapes_of(ref):
            if s['k'] != 'poly':
                continue
            b = _bb(s)
            for t in board['shapes'].get(L, []):
                if t['k'] != 'poly' and t.get('net') == s.get('net') and not _own(t, ref) and _hit(b, _bb(t)):
                    return False
        return True

    def search(ref, gap=0.0):
        f = fps[ref]; c0 = boxes[ref]
        near = {r for r, bx in boxes.items() if r != ref and _hit(c0, bx) and frozenset((r, ref)) not in flagged}
        reach = max_move + 1.0
        area = [c0[0] - reach, c0[1] - reach, c0[2] + reach, c0[3] + reach]
        others = [bx for r, bx in boxes.items() if r != ref and r not in near and fps[r]['side'] == f['side'] and _hit(area, bx)]
        copper = {}
        for L, shp in board['shapes'].items():
            for s in shp:
                if not _own(s, ref):
                    if _hit(area, _bb(s)):
                        copper.setdefault(L, []).append(s)
        rots = [0] + ([90, 270] if rotate and npads.get(ref, 0) == 2 else [])
        best = None
        for rot in rots:
            sub = {'pads': [dict(p) for p in board['pads'] if p['ref'] == ref], 'footprints': [dict(f)],
                   'shapes': {L: [copy.deepcopy(s) for s in shp if _own(s, ref)] for L, shp in board['shapes'].items()}}
            move_part(sub, ref, 0, 0, rot)
            c = sub['footprints'][0]['crtyd']
            pads = [(L, _bb(s), s.get('net')) for L, shp in sub['shapes'].items() for s in shp]
            n = int(round(max_move / step))
            for i in range(-n, n + 1):
                for j in range(-n, n + 1):
                    dx, dy = i * step, j * step
                    d = math.hypot(dx, dy) + (0.5 if rot else 0.0)      # a turn counts as half a millimetre of shift
                    if (dx or dy or rot) == 0 or d > max_move + 0.5 or (best and d >= best[0]):
                        continue
                    c2 = [c[0] + dx, c[1] + dy, c[2] + dx, c[3] + dy]
                    if not _on_board(c2, outlines):
                        continue
                    if any(_hit(c2, bx, gap) for bx in others):
                        continue
                    if any(t.get('net') != pn and _hit([b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy], _bb(t), max(cl(pn), cl(t.get('net')))) and
                           _gap([b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy], t) < max(cl(pn), cl(t.get('net')))
                           for L, b, pn in pads for t in copper.get(L, [])):
                        continue
                    best = (d, dx, dy, rot)
        return best

    for a, b in overlaps:
        if a in done or b in done or a not in boxes or b not in boxes:
            continue
        cand = [r for r in (a, b) if not fps[r].get('locked') and bare(r)]
        cand.sort(key=lambda r: (npads.get(r, 0), (boxes[r][2] - boxes[r][0]) * (boxes[r][3] - boxes[r][1])))
        for r in cand:
            best = (search(r, gap) if gap else None) or search(r)
            if best:
                _, dx, dy, rot = best
                out.append({'ref': r, 'dx': round(dx, 4), 'dy': round(dy, 4), 'rot': rot, 'why': 'courtyard'})
                done.add(r)
                move_part(board, r, dx, dy, rot)
                fps[r] = next(f for f in board['footprints'] if f['ref'] == r); boxes[r] = list(fps[r]['crtyd'])
                break
    return out
