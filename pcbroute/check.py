# check.py : exact (shapely) clearance check of routed copper against the board and each other
#
# Distances are taken between the exact cores of the shapes (a point, a centreline or a pad polygon) less
# the radii, so no circle is approximated by a polygon. Rules (KiCad's names):
#   clearance          copper to copper of another net (the larger netclass clearance of the two)
#   hole_clearance     a drill hole to copper of another net
#   hole_to_hole       drill hole to drill hole, every net (the same net too)
#   edge_clearance     copper to the board outline
# A new via exactly on a hole of its own net (an old via, a pad hole, or a second copy) is a duplicate:
# rule 'dup', the via can simply go.
from shapely.geometry import LineString, Point, Polygon, MultiLineString
from shapely.strtree import STRtree

EPS = 1e-6           # float noise: a distance that meets the rule to 1 nm passes (KiCad works in nm, with its own epsilon)
REACH = 1.6         # largest rule plus the largest radius of board copper (mm): further apart is never compared


def geo(s):
    if s['k'] == 'circ':
        return Point(s['x'], s['y']).buffer(s['r'], 24)
    if s['k'] == 'seg':
        if s['a'] == s['b']:
            return Point(s['a']).buffer(s['r'], 16)
        return LineString([s['a'], s['b']]).buffer(s['r'], 12)
    return Polygon(s['pts']).buffer(0)


def core(s):
    """(geometry, radius): the copper is every point within radius of the geometry"""
    if s['k'] == 'circ':
        return Point(s['x'], s['y']), s['r']
    if s['k'] == 'seg':
        if tuple(s['a']) == tuple(s['b']):
            return Point(s['a']), s['r']
        return LineString([s['a'], s['b']]), s['r']
    return Polygon(s['pts']).buffer(0), 0.0


from .neck import width as neck_width, cap as neck_cap


def new_shapes(results, layers_all, via=None, start=0, neck=None):
    """copper of stage results per layer; every shape carries 'item': (result index, kind, net, index), the
    result index counted from start"""
    dia, drill = via or (0.35, 0.2)
    out = {L: [] for L in layers_all}
    for ri, res in enumerate(results, start):
        for n, segs in res['segs'].items():
            for k, (L, a, b) in enumerate(segs):
                w = res.get('wl', {}).get(n, {}).get(L) or res['w'].get(n, 0.1)
                sh = {'k': 'seg', 'a': list(a), 'b': list(b), 'r': neck_width(neck, a, b, w) / 2, 'net': n, 'item': (ri, 'seg', n, k)}
                nc = neck_cap(neck, a, b)
                if nc is not None:
                    sh['nc'] = nc
                out[L].append(sh)
        for n, vs in res['vias'].items():
            for k, (x, y) in enumerate(vs):
                vc = neck_cap(neck, (x, y), (x, y))      # a via in a neck-down region keeps the region's clearance
                for L in layers_all:
                    vs_ = {'k': 'circ', 'x': x, 'y': y, 'r': dia / 2, 'net': n, 'ref': 'via', 'item': (ri, 'via', n, k)}
                    if vc is not None:
                        vs_['nc'] = vc
                    out[L].append(vs_)
                    out[L].append({'k': 'circ', 'x': x, 'y': y, 'r': drill / 2, 'net': n, 'ref': 'hole', 'item': (ri, 'via', n, k)})
        for k, s in enumerate(res['stubs']):
            out[s['layer']].append({'k': 'seg', 'a': s['a'], 'b': s['b'], 'r': s['w'] / 2, 'net': s['net'],
                                    'item': (ri, 'stub', s['net'], k)})
    return out


def _inwin(s, window, m=2.0):
    x0, y0, x1, y1 = window
    if s['k'] == 'circ':
        return x0 - m <= s['x'] <= x1 + m and y0 - m <= s['y'] <= y1 + m
    if s['k'] == 'seg':
        return any(x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m for x, y in (s['a'], s['b']))
    xs = [p[0] for p in s['pts']]; ys = [p[1] for p in s['pts']]
    return max(xs) >= x0 - m and min(xs) <= x1 + m and max(ys) >= y0 - m and min(ys) <= y1 + m


class Checker:
    """the board copper (less ripped shapes, near the window) indexed once; check() takes new copper"""

    def __init__(self, board, rules, skip, window=None):
        self.R = rules; self.layers = board['layers']; self.hole_layer = self.layers[0]
        self.old = {}; self.oc = {}; self.ot = {}
        for L in self.layers:
            old = [s for s in board['shapes'][L] if not skip(s, L)]
            if window:
                old = [s for s in old if _inwin(s, window)]
            self.old[L] = old
            self.oc[L] = [core(s) for s in old]
            self.ot[L] = STRtree([c[0] for c in self.oc[L]]) if old else None
        # pads with their own clearance ask for more than the largest netclass rule: look that much further
        self.reach = REACH + max([s.get('cl') or 0.0 for L in self.layers for s in self.old[L]] + [0.0])
        rings = [LineString(list(p) + [p[0]]) for p in board.get('outline') or [] if len(p) > 2]
        self.edge = MultiLineString(rings) if rings else None

    def need(self, s, o, L):
        """(rule, distance) the pair must keep, or None"""
        sh, oh = s.get('ref') == 'hole', o.get('ref') == 'hole'
        if sh and oh:
            if L != self.hole_layer:
                return None             # holes go through every layer: compare them once
            if s['net'] == o['net'] and s['net'] and abs(s['x'] - o['x']) < 1e-3 and abs(s['y'] - o['y']) < 1e-3:
                return ('dup', 0.0)
            return ('hole_to_hole', self.R.hole_to_hole)
        if s['net'] == o['net'] and s['net']:
            return None
        if sh or oh:
            return ('hole_clearance', self.R.hole_clearance)
        c = max(self.R.clearance(s['net']), self.R.clearance(o['net']))
        for x in (s, o):            # a necked piece of track: the region's clearance (KiCad: the custom rule)
            if x.get('nc') is not None:
                c = min(c, x['nc'])
        # a pad's own clearance ('cl'): KiCad's DRC takes an item's local clearance before custom rules (the
        # neck-down region's does not lower it), the larger of the pair's
        own = max(s.get('cl') or 0.0, o.get('cl') or 0.0)
        return ('clearance', max(c, own))

    @staticmethod
    def index(shapes):
        """{layer: (shapes, cores, tree)} of new copper used as an obstacle (check's fixed)"""
        out = {}
        for L, fs in shapes.items():
            fc = [core(s) for s in fs]
            out[L] = (fs, fc, STRtree([c[0] for c in fc]) if fs else None)
        return out

    def check(self, new, fixed=None, exclude=()):
        """new, fixed: {layer: [shape]} (shapes from new_shapes) or fixed from index(). Every pair with a shape of
        new is checked against the board, fixed and new itself; fixed is copper written before (earlier stages),
        an obstacle like the board (shapes of fixed whose item is in exclude are left out). Returns
        [{'rule', 'layer', 'net', 'other', 'kind', 'from', 'd', 'need', 'x', 'y', 'items'}]: items are the
        'item' keys of the new shapes involved (one, or two for a pair inside new)."""
        fixed = fixed or {}
        if fixed and not isinstance(next(iter(fixed.values())), tuple):
            fixed = self.index(fixed)
        errs = []
        for L in self.layers:
            ns = new.get(L) or []
            if not ns:
                continue
            nc = [core(s) for s in ns]; nt = STRtree([c[0] for c in nc])
            fs, fc, ft = fixed.get(L) or ([], [], None)
            srcs = [(self.ot[L], self.old[L], self.oc[L], 'old'), (ft, fs, fc, 'fixed'), (nt, ns, nc, 'new')]
            for k, s in enumerate(ns):
                g, r = nc[k]
                for tree, lst, cs, kind in srcs:
                    if tree is None:
                        continue
                    for idx in tree.query(g, predicate='dwithin', distance=r + self.reach):
                        idx = int(idx)
                        if kind == 'new' and (idx <= k or ns[idx]['item'] == s['item']):
                            continue
                        o = lst[idx]
                        if kind == 'fixed' and exclude and o['item'] in exclude:
                            continue
                        rule = self.need(s, o, L)
                        if rule is None:
                            continue
                        og, orr = cs[idx]
                        d = g.distance(og) - r - orr
                        if rule[0] == 'dup' or d < rule[1] - EPS:
                            errs.append({'rule': rule[0], 'layer': L, 'net': s['net'], 'other': o['net'],
                                         'kind': 'new' if kind == 'new' else o.get('ref', 'new'), 'from': kind,
                                         'd': round(d, 4), 'need': rule[1], 'x': round(g.centroid.x, 3),
                                         'y': round(g.centroid.y, 3),
                                         'o_at': [o['x'], o['y']] if o['k'] == 'circ' else None,
                                         'items': [s['item']] + ([o['item']] if kind == 'new' else [])})
            if self.edge is not None:
                for k, s in enumerate(ns):
                    if s.get('ref') == 'hole':
                        continue
                    g, r = nc[k]
                    d = g.distance(self.edge) - r
                    if d < self.R.edge_clearance - EPS:
                        errs.append({'rule': 'edge_clearance', 'layer': L, 'net': s['net'], 'other': 'EDGE', 'kind': 'edge',
                                     'from': 'edge', 'd': round(d, 4), 'need': self.R.edge_clearance,
                                     'x': round(g.centroid.x, 3), 'y': round(g.centroid.y, 3), 'items': [s['item']]})
        return errs


def split(new, ri):
    """the shapes of result ri, and those of the results before it"""
    mine = {L: [s for s in ss if s['item'][0] == ri] for L, ss in new.items()}
    before = {L: [s for s in ss if s['item'][0] < ri] for L, ss in new.items()}
    return mine, before


def violations(board, rules, results, skip, via=(0.35, 0.2), window=None):
    """every violation of the copper in results (each result checked against the board and the earlier ones)"""
    C = Checker(board, rules, skip, window)
    new = new_shapes(results, board['layers'], via, neck=getattr(rules, 'neck', None))
    errs = []
    for ri in range(len(results)):
        errs += C.check(*split(new, ri))
    return errs


def check(board, rules, results, skip, via=(0.35, 0.2), window=None):
    """returns list of (rule, layer, net, other net, other kind, distance, required, x, y)"""
    return [(e['rule'], e['layer'], e['net'], e['other'], e['kind'], round(e['d'], 3), e['need'], e['x'], e['y'])
            for e in violations(board, rules, results, skip, via, window)]


# ---- legalize: make a stage result pass the check before it is written --------------------------------
STEPS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


def _near(p, q, tol=1e-4):
    return abs(p[0] - q[0]) < tol and abs(p[1] - q[1]) < tol


def _pieces(res, net):
    """the copper of net in res: [(kind, index, layer or None, a, b)] (a via is a point on every layer)"""
    out = [('seg', k, L, tuple(a), tuple(b)) for k, (L, a, b) in enumerate(res['segs'].get(net, []))]
    out += [('stub', k, s['layer'], tuple(s['a']), tuple(s['b'])) for k, s in enumerate(res['stubs']) if s['net'] == net]
    out += [('via', k, None, (x, y), (x, y)) for k, (x, y) in enumerate(res['vias'].get(net, []))]
    return out


def components(C, res, net, tol=1e-4):
    """groups of the pieces of net in res that are connected: through each other or through board copper of the
    net (a pad, a track, a via). Returns [set of (kind, index)]."""
    P = _pieces(res, net)
    geo_ = [Point(a) if a == b else LineString([a, b]) for _, _, _, a, b in P]
    par = list(range(len(P))); extra = {}

    def find(i):
        while par[i] != i:
            par[i] = par[par[i]]; i = par[i]
        return i

    def union(i, j):
        par[find(i)] = find(j)
    if P:
        tree = STRtree(geo_)
        for i, (k, _, L, a, b) in enumerate(P):
            for j in tree.query(geo_[i], predicate='dwithin', distance=tol):
                j = int(j)
                if j <= i:
                    continue
                Lj = P[j][2]
                if L is not None and Lj is not None and L != Lj:
                    continue
                # pieces join where an end of one lies on the other (a T is a join too)
                ends_i = [Point(a), Point(b)]; ends_j = [Point(P[j][3]), Point(P[j][4])]
                if any(e.distance(geo_[j]) < tol for e in ends_i) or any(e.distance(geo_[i]) < tol for e in ends_j):
                    union(i, j)
        # through board copper of the net
        for i, (k, _, L, a, b) in enumerate(P):
            for Lq in ([L] if L is not None else C.layers):
                tr = C.ot.get(Lq)
                if tr is None:
                    continue
                for e in {a, b}:
                    for j in tr.query(Point(e), predicate='dwithin', distance=tol):
                        o = C.old[Lq][int(j)]
                        if o['net'] != net or o.get('ref') == 'hole':
                            continue
                        if o['k'] == 'circ':
                            key = ('via', round(o['x'], 4), round(o['y'], 4))
                        elif o['k'] == 'poly':
                            key = ('pad', o.get('ref'))
                        else:
                            key = ('trk', Lq, int(j))
                        if key in extra:
                            union(i, extra[key])
                        else:
                            extra[key] = i
    groups = {}
    for i, (k, idx, _, _, _) in enumerate(P):
        groups.setdefault(find(i), set()).add((k, idx))
    return list(groups.values())


def _remove(res, gone):
    """drop pieces {(kind, net, index)} from res"""
    for n in list(res['segs']):
        res['segs'][n] = [s for k, s in enumerate(res['segs'][n]) if ('seg', n, k) not in gone]
    for n in list(res['vias']):
        res['vias'][n] = [v for k, v in enumerate(res['vias'][n]) if ('via', n, k) not in gone]
    res['stubs'] = [s for k, s in enumerate(res['stubs']) if ('stub', s['net'], k) not in gone]


def _attached(res, net, v):
    """the ends at via position v: [(list, index, end)] to move with it"""
    out = []
    for k, sg in enumerate(res['segs'].get(net, [])):
        for e in (1, 2):
            if _near(sg[e], v):
                out.append(('seg', k, e))
    for k, s in enumerate(res['stubs']):
        if s['net'] == net:
            for e in ('a', 'b'):
                if _near(s[e], v):
                    out.append(('stub', k, e))
    return out


def _move(res, net, vk, att, x, y):
    res['vias'][net][vk] = [x, y]
    for kind, k, e in att:
        if kind == 'seg':
            sg = list(res['segs'][net][k]); sg[e] = [x, y]; res['segs'][net][k] = sg
        else:
            res['stubs'][k][e] = [x, y]


def legalize(C, results, ri, via=(0.35, 0.2), step=0.025, log=print, rounds=60):
    """make results[ri] pass the exact check against the board (C) and results[:ri]: a violating via moves by
    one fine cell (step) if that clears it, else the piece of copper goes with everything connected to it.
    A net that loses copper is listed in 'failed'; one that loses all of it leaves the result. Changes results[ri]
    in place; returns {'dropped': [{net, rule, at, pieces}], 'nudged': [...], 'left': violations not cleared}."""
    res = results[ri]
    layers = C.layers
    rep = {'dropped': [], 'nudged': [], 'dups': 0, 'left': []}
    tried = set()
    errs = []
    for rnd in range(rounds):
        new = new_shapes(results[:ri + 1], layers, via, neck=getattr(C.R, 'neck', None))
        mine, before = split(new, ri)
        errs = C.check(mine, before)
        if not errs:
            break
        gone = set()
        # duplicated vias (on a hole of their own net) simply go
        for e in errs:
            if e['rule'] == 'dup':
                its = sorted(i for i in e['items'] if i[0] == ri)
                it = its[-1]
                gone.add((it[1], it[2], it[3]))
        if gone:
            rep['dups'] += len(gone)
            _remove(res, gone); continue
        # the piece to act on per violation: a via if there is one (it may move), else the piece of the net
        # with less copper in this result
        size = {n: len(res['segs'].get(n, [])) + len(res['vias'].get(n, [])) for n in set(res['segs']) | set(res['vias'])}
        target = {}
        for e in errs:
            its = [i for i in e['items'] if i[0] == ri]
            vs = [i for i in its if i[1] == 'via']
            it = vs[0] if vs else min(its, key=lambda i: size.get(i[2], 0))
            target.setdefault(it, []).append(e)
        fixed = None; moved_at = []
        drop = {}
        for it, es in target.items():
            e = es[0]
            _, kind, net, k = it
            if kind == 'via':
                v = tuple(res['vias'][net][k])
                if (net, round(v[0], 4), round(v[1], 4)) not in tried and not any(_near(v, m, 1.0) for m in moved_at):
                    tried.add((net, round(v[0], 4), round(v[1], 4)))
                    if fixed is None:
                        fixed = C.index({L: before[L] + mine[L] for L in layers})
                    att = _attached(res, net, v)
                    keys = {it} | {(ri, a, net, b) for a, b, _ in att}
                    ok = None
                    cands = [(round(v[0] + dx * step, 6), round(v[1] + dy * step, 6)) for dx, dy in STEPS]
                    for e2 in es:
                        if e2['rule'] == 'hole_to_hole' and e2['other'] == net and e2.get('o_at'):
                            # too close to a via of its own net: merge into it (the copy then goes as a duplicate)
                            cands.append(tuple(e2['o_at']))
                    for x, y in cands:
                        _move(res, net, k, att, x, y)
                        cand = {L: [s for s in ss if s['item'] in keys] for L, ss in new_shapes([res], layers, via, ri, neck=getattr(C.R, 'neck', None)).items()}
                        if not [x_ for x_ in C.check(cand, fixed, exclude=keys) if x_['rule'] != 'dup']:
                            ok = (x, y); break
                    if ok:
                        rep['nudged'].append({'net': net, 'from': list(v), 'to': list(ok), 'rule': e['rule']})
                        moved_at.append(ok); tried.add((net, round(ok[0], 4), round(ok[1], 4)))
                        continue
                    _move(res, net, k, att, v[0], v[1])
                elif any(_near(v, m, 1.0) for m in moved_at):
                    continue                # next round, after the move nearby
            drop.setdefault(net, []).append((kind, k, e))
        for net, its in drop.items():
            comps = components(C, res, net)
            for kind, k, e in its:
                for c in comps:
                    if (kind, k) in c:
                        new_gone = {(a, net, b) for a, b in c}
                        if not new_gone <= gone:
                            rep['dropped'].append({'net': net, 'rule': e['rule'], 'other': e['other'], 'at': [e['x'], e['y']],
                                                   'd': e['d'], 'need': e['need'], 'pieces': len(c), 'layer': e.get('layer'),
                                                   'kind': e.get('kind'), 'from': e.get('from'), 'item': kind})
                        gone |= new_gone
        if gone:
            _remove(res, gone)
    else:
        errs = C.check(*split(new_shapes(results[:ri + 1], layers, via, neck=getattr(C.R, 'neck', None)), ri))
    if errs:
        # still not clean after all rounds: every net with a violation goes whole
        bad = {i[2] for e in errs for i in e['items'] if i[0] == ri}
        for n in sorted(bad):
            P = _pieces(res, n)
            rep['dropped'].append({'net': n, 'rule': 'unresolved', 'other': '', 'at': [0, 0], 'd': 0, 'need': 0, 'pieces': len(P)})
        _remove(res, {(k, n, i) for n in bad for k, i, _, _, _ in _pieces(res, n)})
        errs = C.check(*split(new_shapes(results[:ri + 1], layers, via, neck=getattr(C.R, 'neck', None)), ri))
    rep['left'] = errs
    # bookkeeping: zero-length pieces (a via merged into another) go; nets without copper leave the result;
    # nets that lost copper count as failed
    for n in list(res['segs']):
        res['segs'][n] = [sg for sg in res['segs'][n] if not _near(sg[1], sg[2], 1e-6)]
    res['stubs'] = [st for st in res['stubs'] if not _near(st['a'], st['b'], 1e-6)]
    lost = {d['net'] for d in rep['dropped']}
    for n in list(res['segs']):
        if not res['segs'][n] and not res['vias'].get(n):
            del res['segs'][n]
            res.get('w', {}).pop(n, None); res.get('wl', {}).pop(n, None)
            if n in res.get('lengths', {}):
                res['length'] = res.get('length', 0) - res['lengths'].pop(n)
    for n in list(res['vias']):
        if not res['vias'][n]:
            del res['vias'][n]
    nets = set(res.get('nets', []))
    for n in sorted(lost):
        if n in nets and n not in res['failed']:
            res['failed'].append(n)
    res['nvias'] = sum(len(v) for v in res['vias'].values())
    res['legalized'] = {'dropped': rep['dropped'], 'nudged': rep['nudged'], 'dups': rep['dups'], 'left': len(errs)}
    for d in rep['dropped']:
        log('  legalize: dropped %d pieces of %s (%s to %s %.3f < %.3f at %.2f, %.2f%s)' % (
            d['pieces'], d['net'], d['rule'], d['other'] or '-', d['d'], d['need'], d['at'][0], d['at'][1],
            '; %s %s against %s %s' % (d.get('layer') or '', d.get('item') or '', d.get('kind') or '', d.get('from') or '')
            if d.get('layer') else ''))
    if rep['nudged'] or rep['dups']:
        log('  legalize: moved %d vias (a fine cell, or into a via of their net), removed %d duplicate vias' % (len(rep['nudged']), rep['dups']))
    return rep
