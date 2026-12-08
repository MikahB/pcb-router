# straighten.py : fewer, straighter track segments on a routed board (pcb-router straighten, MCP straighten, and
# finish.straighten after the cleanup). The router's tracks follow its grid: octilinear, but stair-stepped, with
# many short pieces. Per net and layer, a run of track between two fixed points (a pad, a via, a branch, a point
# where another track of the net ends on it, a width change) is replaced by the fewest 0/45/90 degree segments that
# keep it no longer and pass the router's exact clearance check (net classes, holes, the board edge) and the rule
# areas that forbid tracks. Pads and vias never move.
#
# 90 degree corners left inside a run are then chamfered: the corner is cut back along both pieces (up to
# `chamfer_max`, 1 mm, and half of each piece) and joined by one 45 degree piece, when that piece passes the same
# checks. `"chamfer": false` keeps the 90 degree corners.
#
# Inside a neck-down region a run is straightened only within the region's box (with the region's clearance), and
# a piece that reaches into a region from outside stays. Left alone: locked tracks (unless asked) and arcs;
# differential pairs (`pairs: "auto"` names, and the pairs of the config), nets of an `impedance`
# rule, nets of an RF net class (layout_rules.rf_classes; `"rf": true` straightens them too), and the nets of
# `exclude` (regexes: controlled impedance, length-matched groups).
#
# plan() is pure: board json (extract.py) in, the tracks to remove and add out. The board edit and the DRC check
# (a net that gets less connected or adds a violation is rolled back) are in boardedit.straighten.
import math
import re

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from .check import Checker, core
from .neck import cap as neck_cap

SNAP = 4                 # decimals of a node's coordinates (0.1 um): KiCad's own endpoints are on a nm grid
TOL = 1e-4               # mm: octilinear within this
TRIES = 60               # far ends tried per step of a run
DEFAULTS = {'chamfer': True, 'chamfer_max': 1.0, 'rf': False, 'exclude': []}


def options(cfg):
    """finish.straighten as a dict with the defaults (true, or a missing key: the defaults)"""
    st = ((cfg or {}).get('finish') or {}).get('straighten')
    return dict(DEFAULTS, **(st if isinstance(st, dict) else {}))


def _k(p):
    return (round(p[0], SNAP), round(p[1], SNAP))


def octilinear(a, b):
    dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
    return dx < TOL or dy < TOL or abs(dx - dy) < TOL


def _dir(a, b):
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    return ((b[0] - a[0]) / L, (b[1] - a[1]) / L) if L > 1e-12 else None


def turn_ok(u, v):
    """a turn of at most 90 degrees (no acute corner)"""
    return u is None or v is None or u[0] * v[0] + u[1] * v[1] >= -1e-9


def plen(pts):
    return sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts, pts[1:]))


def connections(p, q):
    """the 0/45/90 degree paths from p to q: one segment, or a diagonal and a straight piece in either order"""
    if octilinear(p, q):
        return [[p, q]]
    dx, dy = q[0] - p[0], q[1] - p[1]
    m = min(abs(dx), abs(dy))
    d = (math.copysign(m, dx), math.copysign(m, dy))
    a = (p[0] + d[0], p[1] + d[1]); b = (q[0] - d[0], q[1] - d[1])
    return [[p, _k(a), q], [p, _k(b), q]]


# --- the runs ------------------------------------------------------------------------------------------------------

def _inbox(box, p, m=1e-6):
    return box[0] - m <= p[0] <= box[2] + m and box[1] - m <= p[1] <= box[3] + m


def region_of(boxes, a, b, r):
    """the index of the neck-down box a piece of track lies in wholly, None when its copper is clear of every box,
    else 'cross'"""
    if not boxes:
        return None
    for i, bx in enumerate(boxes):
        if _inbox(bx, a) and _inbox(bx, b):
            return i
    g = LineString([a, b]).buffer(r) if tuple(a) != tuple(b) else Point(a).buffer(r)
    for x0, y0, x1, y1 in boxes:
        if g.intersects(Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])):
            return 'cross'
    return None


def runs(board, nets_ok, regions=(), locked=False):
    """{(net, layer): [run]}: a run is {'ids': [track ids], 'pts': [points], 'w': width}, between fixed points,
    two segments or more. locked: True (locked tracks too), False, or a function of the track"""
    lk = locked if callable(locked) else (lambda s: bool(locked))
    by = {}
    for L, ss in board['shapes'].items():
        for s in ss:
            if s['k'] == 'seg' and s.get('ref') == 'trk' and s['net'] and nets_ok(s['net']):
                by.setdefault((s['net'], L), []).append(dict(s, layer=L))
    pads, vias = {}, {}
    for L, ss in board['shapes'].items():
        for s in ss:
            if s['k'] == 'poly' and s['net']:
                pads.setdefault((s['net'], L), []).append(Polygon(s['pts']).buffer(1e-3))
            elif s['k'] == 'circ' and s.get('ref') == 'via' and s['net']:
                vias.setdefault((s['net'], L), []).append((s['x'], s['y'], s['r']))
    boxes = [r['box'] for r in regions or []]
    out = {}
    for key, segs in by.items():
        segs = [s for s in segs if tuple(s['a']) != tuple(s['b'])]
        ends = {}
        for i, s in enumerate(segs):
            for p in (s['a'], s['b']):
                ends.setdefault(_k(p), []).append(i)
        pinned = set(i for i, s in enumerate(segs) if (s.get('locked') and not lk(s)) or s.get('arc') or not s.get('id'))
        # a neck-down region: a piece wholly inside one region's box is straightened within it (its rule: the
        # region's clearance); a piece whose copper reaches into a region from outside stays
        zone = {}
        for i, s in enumerate(segs):
            zone[i] = region_of(boxes, s['a'], s['b'], s['r'])
            if zone[i] == 'cross':
                pinned.add(i)
        fixed = set()
        for k, ids in ends.items():
            if len(ids) != 2 or segs[ids[0]]['r'] != segs[ids[1]]['r'] or zone[ids[0]] != zone[ids[1]]:
                fixed.add(k)
        P = pads.get(key, []); V = vias.get(key, [])
        at_item = set()
        for k in ends:
            pt = Point(k)
            if any(g.contains(pt) for g in P) or any(math.hypot(k[0] - x, k[1] - y) <= r + 1e-6 for x, y, r in V):
                fixed.add(k); at_item.add(k)
        # a loose track end (not at a pad or via: one of a branch), a via or a pad on the inside of another track (a
        # T without a shared point): both stay. A node of two is a chain's own joint (short pieces lie within each
        # other's width there), not a T
        lines = [LineString([s['a'], s['b']]) for s in segs]
        for k, ids in ends.items():
            if len(ids) != 1 or k in at_item:
                continue
            pt = Point(k)
            for j, s in enumerate(segs):
                if j not in ids and lines[j].distance(pt) <= s['r'] + 1e-6:
                    pinned.add(j); fixed.add(k)
        for x, y, r in V:
            pt = Point(x, y)
            for j, s in enumerate(segs):
                if lines[j].distance(pt) <= s['r'] and all(math.hypot(p[0] - x, p[1] - y) > r + 1e-6 for p in (s['a'], s['b'])):
                    pinned.add(j)           # a via on the inside of the track
        for g in P:
            for j, s in enumerate(segs):
                if lines[j].intersects(g) and not any(g.contains(Point(_k(p))) for p in (s['a'], s['b'])):
                    pinned.add(j)
        for j in pinned:
            fixed.add(_k(segs[j]['a'])); fixed.add(_k(segs[j]['b']))
        # walk from every fixed end along nodes of two
        seen = set(); rs = []
        for start in fixed:
            for i0 in ends.get(start, []):
                if i0 in seen or i0 in pinned:
                    continue
                ids, pts, cur, i = [], [start], start, i0
                while True:
                    seen.add(i); ids.append(i)
                    s = segs[i]
                    nxt = _k(s['b']) if _k(s['a']) == cur else _k(s['a'])
                    pts.append(nxt); cur = nxt
                    if cur in fixed:
                        break
                    i = next(j for j in ends[cur] if j != i)
                    if i in seen:
                        break
                if len(ids) >= 2 and cur in fixed:
                    rs.append({'ids': [segs[j]['id'] for j in ids], 'pts': pts, 'w': segs[ids[0]]['r'] * 2,
                               'box': None if zone[ids[0]] is None else boxes[zone[ids[0]]]})
        if rs:
            out[key] = rs
    return out


# --- the plan ------------------------------------------------------------------------------------------------------

def excluded(board, cfg, rules=None):
    """nets left alone: pairs, impedance rules, RF net classes, exclude regexes"""
    from .pairs import find_pairs
    st = (cfg or {}).get('finish') or {}
    opt = options(cfg)
    nets = sorted({s['net'] for ss in board['shapes'].values() for s in ss if s.get('net')})
    out = {}
    specs = ['auto'] + [x.get('pairs') for x in [st] + list((cfg or {}).get('stages') or []) if isinstance(x, dict) and x.get('pairs')]
    for sp in specs:
        for p, n in find_pairs(nets, sp, (cfg or {}).get('pair_suffixes')):
            out[p] = out[n] = 'differential pair'
    for r in (cfg or {}).get('impedance') or []:
        for n in nets:
            if re.search(r.get('nets', '^$'), n):
                out.setdefault(n, 'impedance rule')
    netclass = getattr(rules, 'netclass', None)
    if netclass and not opt.get('rf'):
        from .layoutrules import RF_CLASSES
        rf = re.compile(((cfg or {}).get('layout_rules') or {}).get('rf_classes') or RF_CLASSES)
        for n in nets:
            if rf.fullmatch(netclass(n) or ''):
                out.setdefault(n, 'RF net class')
    for rx in opt.get('exclude') or []:
        for n in nets:
            if re.search(rx, n):
                out.setdefault(n, 'exclude')
    return out


def _keepouts(board):
    k = {}
    for z in board.get('keepouts') or []:
        if z.get('notracks'):
            for pts in z['pts']:
                if len(pts) >= 3:
                    for L in z['layers']:
                        k.setdefault(L, []).append(Polygon(pts).buffer(0))
    return {L: (gs, STRtree(gs)) for L, gs in k.items()}


def plan(board, rules, cfg=None, nets=None, skip_nets=(), locked=False, ref_areas=None):
    """{'remove': [track ids], 'add': [{'net', 'layer', 'a', 'b', 'w'}], 'nets': {net: {...}}, 'excluded': {net: why}}"""
    regions = getattr(rules, 'neck', None) or []
    ex = excluded(board, cfg, rules)
    opt = options(cfg)
    if isinstance(nets, str):
        want = lambda n: re.search(nets, n) is not None
    else:
        want = (lambda n: n in nets) if nets else (lambda n: True)
    ok = lambda n: want(n) and n not in ex and n not in skip_nets
    R = runs(board, ok, regions, locked)
    C = Checker(board, rules, lambda s, L: False)
    areas = _layout_areas(board, rules, cfg, sorted({n for n, L in R}), sorted({L for n, L in R}))
    ko = _keepouts(board)
    added = {}            # layer -> (shapes, cores) planned for other nets: obstacles for the next ones
    tree = {}
    out = {'remove': [], 'add': [], 'nets': {}, 'excluded': {n: w for n, w in ex.items() if want(n)}}

    def fixed_index():
        return {L: (fs, fc, tree[L]) for L, (fs, fc) in added.items() if fs}

    boxes = [r['box'] for r in regions]

    def off_rules(net, L, pts):
        """the track length of pts inside each of the net's layout-rule areas on L (keep-out regions, no reference
        plane, the fence strip)"""
        out = []
        for lays, G in areas.get(net, ()):
            if L in lays:
                out.append(sum(LineString([p, q]).intersection(G).length for p, q in zip(pts, pts[1:]) if p != q))
        ok = (ref_areas or {}).get(net, {}).get(L, False)
        if ok is not False:     # the track length with no plane fill next to it (all of it when there is none)
            tot = sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts, pts[1:]))
            out.append(tot if ok is None else tot - sum(LineString([p, q]).intersection(ok).length
                                                        for p, q in zip(pts, pts[1:]) if p != q))
        return out

    def bad(net, L, pts, w, fx, box, before=None):
        if before is not None and any(a > b + 1e-3 for a, b in zip(off_rules(net, L, pts), before)):
            return True             # further into a keep-out or off its reference plane than the run was
        for p, q in zip(pts, pts[1:]):
            z = region_of(boxes, p, q, w / 2)
            if (box is None and z is not None) or (box is not None and (z is None or z == 'cross' or boxes[z] != box)):
                return True         # in or out of a neck-down region as the run was
        sh = [{'k': 'seg', 'a': list(p), 'b': list(q), 'r': w / 2, 'net': net, 'item': ('s', net, i)}
              for i, (p, q) in enumerate(zip(pts, pts[1:]))]
        for x in sh:
            c = neck_cap(regions, x['a'], x['b'])
            if c is not None:
                x['nc'] = c
        if L in ko:
            gs, t = ko[L]
            for s in sh:
                g = LineString([s['a'], s['b']]).buffer(s['r'])
                if any(gs[int(j)].intersects(g) for j in t.query(g)):
                    return True
        return bool(C.check({L: sh}, fixed=fx))

    for (net, L) in sorted(R):
        fx = fixed_index()
        new_segs = []; gone = []; before = after = corners = 0; lb = la = 0.0
        for run in R[(net, L)]:
            pts = run['pts']; n = len(pts) - 1; w = run['w']
            was = off_rules(net, L, pts) if net in areas or net in (ref_areas or {}) else None
            res = [pts[0]]; i = 0; prev = None
            while i < n:
                took = False
                for j in range(n, i + 1, -1)[:TRIES]:
                    for c in connections(pts[i], pts[j]):
                        if plen(c) > plen(pts[i:j + 1]) + 1e-6:
                            continue
                        ds = [_dir(p, q) for p, q in zip(c, c[1:])]
                        if any(d is None for d in ds) or not turn_ok(prev, ds[0]):
                            continue
                        if j < n and not turn_ok(ds[-1], _dir(pts[j], pts[j + 1])):
                            continue        # the original next piece must still follow without an acute corner
                        if len(c) - 1 >= j - i:
                            continue        # no fewer segments
                        if bad(net, L, c, w, fx, run['box'], was):
                            continue
                        res += c[1:]; prev = ds[-1]; i = j; took = True
                        break
                    if took:
                        break
                if not took:
                    res.append(pts[i + 1]); prev = _dir(pts[i], pts[i + 1]); i += 1
            cut = 0
            if opt.get('chamfer'):
                # a 45 degree piece stays out of the net's layout-rule areas altogether
                res, cut = chamfer(res, w, lambda c: not bad(net, L, c, w, fx, run['box']) and
                                   not any(x > 1e-3 for x in off_rules(net, L, c)), opt.get('chamfer_max', 1.0))
            if len(res) - 1 < n or cut:
                gone += run['ids']; before += n; after += len(res) - 1; corners += cut
                lb += plen(pts); la += plen(res)
                new_segs += [{'net': net, 'layer': L, 'a': list(p), 'b': list(q), 'w': w} for p, q in zip(res, res[1:])]
        if new_segs:
            out['remove'] += gone; out['add'] += new_segs
            r = out['nets'].setdefault(net, {'segments_before': 0, 'segments_after': 0, 'length_before': 0.0, 'length_after': 0.0,
                                             'chamfered': 0, 'layers': []})
            r['segments_before'] += before; r['segments_after'] += after; r['chamfered'] += corners
            r['length_before'] = round(r['length_before'] + lb, 3); r['length_after'] = round(r['length_after'] + la, 3)
            r['layers'].append(L)
            fs, fc = added.setdefault(L, ([], []))
            for k, s in enumerate(new_segs):
                sh = {'k': 'seg', 'a': s['a'], 'b': s['b'], 'r': s['w'] / 2, 'net': net, 'item': ('n', net, L, k)}
                c = neck_cap(regions, s['a'], s['b'])
                if c is not None:
                    sh['nc'] = c
                fs.append(sh); fc.append(core(sh))
            tree[L] = STRtree([c[0] for c in fc])
    return out


def _layout_areas(board, rules, cfg, nets, layers):
    """{net: [(layers, geometry)]}: the router's own layout-rule areas for the net (layoutrules.router_rules:
    keep-out regions, the area with no reference plane, the fence strip), which a straighter path may not enter
    further than the run did. Empty without layout_rules or a netclass"""
    netclass = getattr(rules, 'netclass', None)
    if not netclass or not (cfg or {}).get('layout_rules'):
        return {}
    from .layoutrules import router_rules
    try:
        rr = router_rules(cfg, board, netclass, nets, layers)
    except Exception:
        return {}
    return {n: [(tuple(lays), G) for lays, G, cost in v] for n, v in rr.items()}


def chamfer(pts, w, ok, cmax=1.0):
    """(points, corners cut): every 90 degree corner inside pts (not at its ends) cut back along both pieces and
    joined by one 45 degree piece, when ok([p, q]) passes for that piece. A cut takes at most cmax and half of
    each piece (two cuts on one piece never cross), and the new piece is at least w long. The first and the last
    piece of the run end at a fixed point (a pad, a via, a branch) that nothing else cuts: when half of it is too
    short for a cut, the cut may take all of it, so a short jog out of a pad becomes one 45 degree piece."""
    pts = [tuple(p) for p in pts]
    lens = [math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts, pts[1:])]
    out = [pts[0]]; cut = 0
    last = len(lens) - 1
    for k in range(1, len(pts) - 1):
        b = pts[k]
        u, v = _dir(pts[k - 1], b), _dir(b, pts[k + 1])
        if u is None or v is None or abs(u[0] * v[0] + u[1] * v[1]) > 1e-6:
            out.append(b); continue
        leg = min(cmax, lens[k - 1] / 2, lens[k] / 2)
        whole = False
        if leg * math.sqrt(2) < w - 1e-9:
            # too short for a cut of half a piece: a short first or last piece may go whole
            cap_u = lens[k - 1] if k - 1 == 0 else lens[k - 1] / 2
            cap_v = lens[k] if k == last else lens[k] / 2
            full = min(cmax, cap_u, cap_v)
            if (k - 1 == 0 and full >= lens[0] - 1e-9) or (k == last and full >= lens[last] - 1e-9):
                leg, whole = full, True
        while (leg * math.sqrt(2) >= w - 1e-9 or whole) and leg > 1e-3:
            du = (round(u[0] * leg, SNAP), round(u[1] * leg, SNAP))     # offsets rounded, not the points: a cut
            dv = (round(v[0] * leg, SNAP), round(v[1] * leg, SNAP))     # between two diagonals stays exactly straight
            p = _k((b[0] - du[0], b[1] - du[1])); q = _k((b[0] + dv[0], b[1] + dv[1]))
            if octilinear(p, q) and ok([p, q]):
                out += [p, q]; cut += 1
                break
            leg /= 2; whole = False
        else:
            out.append(b)
    out.append(pts[-1])
    res = [out[0]]              # two half-length cuts on one piece meet: no zero-length piece between them
    for p in out[1:]:
        if math.hypot(p[0] - res[-1][0], p[1] - res[-1][1]) > 1e-6:
            res.append(p)
    return res, cut


def stats(board):
    """segments, vias and track length of the board json; 90 degree corners that show (not on a via or a pad of
    the net)"""
    segs = [dict(s, layer=L) for L, ss in board['shapes'].items() for s in ss if s['k'] == 'seg' and s.get('ref') == 'trk']
    vias = {(round(s['x'], 4), round(s['y'], 4)) for ss in board['shapes'].values() for s in ss if s.get('ref') == 'via'}
    short = sum(1 for s in segs if math.hypot(s['b'][0] - s['a'][0], s['b'][1] - s['a'][1]) < 0.1)
    other = sum(1 for s in segs if not octilinear(s['a'], s['b']))
    return {'corners_90': corners90(segs, board), 'segments': len(segs), 'vias': len(vias), 'length_mm': round(sum(plen([s['a'], s['b']]) for s in segs), 1),
            'shorter_than_0.1mm': short, 'off_angle': other}


def corners90(segs, board=None):
    """joints where exactly two track segments of one net, layer and width meet at 90 degrees; with the board, not
    the ones on a via or inside a pad of the net (they don't show and hold no acid trap)"""
    hide = {}
    if board:
        for L, ss in board['shapes'].items():
            for s in ss:
                if s['k'] == 'poly' and s.get('net'):
                    hide.setdefault((s['net'], L), []).append(Polygon(s['pts']).buffer(1e-3))
                elif s['k'] == 'circ' and s.get('ref') == 'via' and s.get('net'):
                    hide.setdefault((s['net'], L), []).append(Point(s['x'], s['y']).buffer(s['r'] + 1e-6))
    ends = {}
    for s in segs:
        L = (s.get('layer'), round(s.get('r', 0), 4))
        for p, o in ((s['a'], s['b']), (s['b'], s['a'])):
            ends.setdefault((s['net'], L, _k(p)), []).append((s, o))
    n = 0
    for (net, L, p), xs in ends.items():
        if len(xs) == 2:
            u, v = _dir(p, xs[0][1]), _dir(p, xs[1][1])
            if u and v and abs(u[0] * v[0] + u[1] * v[1]) < 1e-3:
                if any(g.contains(Point(p)) for g in hide.get((net, L[0]), ())):
                    continue
                n += 1
    return n
