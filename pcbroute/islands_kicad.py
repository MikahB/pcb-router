# islands_kicad.py board.kicad_pcb out.json [net ...] : the pieces of a zone net that are cut off from the rest
# (KiCad python). KiCad's DRC reports such a piece as "zone - zone" with the zone's first corner as the
# position, which says nothing about where it is. Here every zone island, pad, track and via of the net is
# grouped by what touches what; the group with the most pour (then the most pads) is the net's main body, and each other group
# that holds a pad, a via or a track becomes a pair: its item nearest the main body, and the main body's item
# nearest to it, in the shape of drc.item(), so the plain pass can route it end to end. A bare fill region
# (a piece of pour with nothing of the net on it) becomes a pair too, its side given as points inside the fill.
# Each pair also carries points inside the main body's fill near the piece ('fill' items, grp 'm'): a route
# may end anywhere in the net's pour, not only on the one item named (KiCadRoutingTools' plane region joins).
# Also importable (groups()): cleanup_kicad's stitching uses the same grouping.
import sys, os, json, math
import pcbnew

T = pcbnew.ToMM


def islands(b, netname):
    out = []        # (layer, unit polyset)
    for z in b.Zones():
        if z.GetNetname() != netname or z.GetIsRuleArea():
            continue
        for L in z.GetLayerSet().CuStack():
            fp = z.GetFilledPolysList(L)
            for i in range(fp.OutlineCount()):
                out.append((L, fp.UnitSet(i)))
    return out


def groups(b, netname, tracks=None, pads=None):
    """(isl, mine, groups, main): isl [(layer, polyset)], mine [item], groups [[index]] (index < len(isl): an
    island, else mine[index - len(isl)]), main: the group with the most pour, then the most pads"""
    cn = b.GetConnectivity()
    tracks = tracks if tracks is not None else list(b.GetTracks())
    pads = pads if pads is not None else [p for f in b.GetFootprints() for p in f.Pads()]
    isl = islands(b, netname)
    mine = [t for t in tracks if t.GetNetname() == netname] + [p for p in pads if p.GetNetname() == netname]
    n0 = len(isl); par = list(range(n0 + len(mine)))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]; a = par[a]
        return a
    idx = {it.m_Uuid.AsString(): n0 + k for k, it in enumerate(mine)}
    for k, it in enumerate(mine):
        for o in cn.GetConnectedItems(it):
            j = idx.get(o.m_Uuid.AsString())
            if j is not None:
                par[find(n0 + k)] = find(j)
        is_via = it.Type() == pcbnew.PCB_VIA_T
        if it.GetClass() == 'PAD' or is_via:
            sz = it.GetWidth(pcbnew.F_Cu) if is_via else min(it.GetSize(pcbnew.F_Cu).x, it.GetSize(pcbnew.F_Cu).y)
            pts = [(it.GetPosition(), sz // 2)]
        else:
            pts = [(it.GetStart(), it.GetWidth() // 2), (it.GetEnd(), it.GetWidth() // 2)]
        for j, (L, u) in enumerate(isl):
            if it.IsOnLayer(L) and any(u.Collide(q, r) for q, r in pts):
                par[find(n0 + k)] = find(j)
    gs = {}
    for j in range(n0 + len(mine)):
        gs.setdefault(find(j), []).append(j)
    gs = list(gs.values())
    npad = lambda g: sum(1 for j in g if j >= n0 and mine[j - n0].GetClass() == 'PAD')
    # the main body is the one with the most pour (a plane is the rest of the net even before its pads reach
    # it: a rail whose pads are all still off it), then the most pads (a net without zones)
    area = lambda g: round(sum(isl[j][1].Area() for j in g if j < n0) / 1e12, 1)     # mm2
    main = max(gs, key=lambda g: (area(g), npad(g), len(g))) if gs else []
    return isl, mine, gs, main


def item(it, netname):
    """drc.item()'s shape for a pad, via or track (a track: the end nearest its middle is fine for a terminal)"""
    p = it.GetPosition()
    if it.GetClass() == 'PAD':
        ls = [it.GetBoard().GetLayerName(L) for L in it.GetLayerSet().CuStack()]
        return {'k': 'pad', 'n': it.GetNumber(), 'net': netname, 'ref': it.GetParentFootprint().GetReference(),
                'layer': ls[0] if ls else '', 'x': T(p.x), 'y': T(p.y)}
    if it.Type() == pcbnew.PCB_VIA_T:
        return {'k': 'via', 'net': netname, 'x': T(p.x), 'y': T(p.y)}
    return {'k': 'track', 'net': netname, 'layer': it.GetLayerName(), 'x': T(it.GetStart().x), 'y': T(it.GetStart().y)}


def points(it):
    if it.GetClass() == 'PAD' or it.Type() == pcbnew.PCB_VIA_T:
        return [it.GetPosition()]
    return [it.GetStart(), it.GetEnd()]


FILL_IN = 0.2       # mm: a fill point lies this far inside the fill (a track end there overlaps the pour)
FILL_STEP = 0.3     # mm between fill points
FILL_NEAR = 6.0     # mm: main-body fill points within this of the piece
FILL_MAX = 120      # points per side


def fill_points(b, L, u, near=None, R=FILL_NEAR, cap=FILL_MAX):
    """points inside the filled region u (unit polyset) on layer L, at least FILL_IN from its edge, on a
    FILL_STEP grid; with near (a list of VECTOR2I): only within R of one of them, nearest first"""
    c = pcbnew.SHAPE_POLY_SET(u)
    c.Deflate(pcbnew.FromMM(FILL_IN), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, pcbnew.FromMM(0.005))
    if c.OutlineCount() == 0:
        return []
    bb = c.BBox(); s = pcbnew.FromMM(FILL_STEP); r = pcbnew.FromMM(R)
    x0, y0, x1, y1 = bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom()
    if near:
        x0 = max(x0, min(q.x for q in near) - r); x1 = min(x1, max(q.x for q in near) + r)
        y0 = max(y0, min(q.y for q in near) - r); y1 = min(y1, max(q.y for q in near) + r)
    out = []
    y = y0 - (y0 % s)
    while y <= y1:
        x = x0 - (x0 % s)
        while x <= x1:
            v = pcbnew.VECTOR2I(int(x), int(y))
            d = min(math.hypot(x - q.x, y - q.y) for q in near) if near else 0
            if d <= r and c.Contains(v):
                out.append((d, v))
            x += s
        y += s
    out.sort(key=lambda e: (e[0], e[1].x, e[1].y))
    name = b.GetLayerName(L)
    return [{'k': 'fill', 'layer': name, 'x': T(v.x), 'y': T(v.y), 'd': round(T(int(d)), 3)} for d, v in out[:cap]]


if __name__ == '__main__':
    b = pcbnew.LoadBoard(sys.argv[1])
    pcbnew.ZONE_FILLER(b).Fill(b.Zones()); b.BuildConnectivity()
    want = sys.argv[3:] or sorted({z.GetNetname() for z in b.Zones() if z.GetNetname() and not z.GetIsRuleArea()})
    tracks = list(b.GetTracks()); pads = [p for f in b.GetFootprints() for p in f.Pads()]
    out = []
    for netname in want:
        isl, mine, gs, main = groups(b, netname, tracks, pads)
        n0 = len(isl)
        body = [mine[j - n0] for j in main if j >= n0]
        bfill = [isl[j] for j in main if j < n0]
        if not body:
            continue
        for g in gs:
            if g is main:
                continue
            its = [mine[j - n0] for j in g if j >= n0]
            if its:
                best = None
                for a in its:
                    for pa in points(a):
                        for c in body:
                            for pc in points(c):
                                dd = math.hypot(pa.x - pc.x, pa.y - pc.y)
                                if best is None or dd < best[0]:
                                    best = (dd, a, c)
                _, a, c = best
                near = [q for x in its for q in points(x)]
                side = [item(a, netname)]
            else:
                # a bare fill region: its points nearest the main body stand for it
                own = [isl[j] for j in g]
                anchors = [q for x in body for q in points(x)]
                pts = []
                for L, u in own:
                    pts += fill_points(b, L, u, anchors, R=1e9, cap=40)
                if not pts:
                    continue
                vv = [pcbnew.VECTOR2I(pcbnew.FromMM(p['x']), pcbnew.FromMM(p['y'])) for p in pts]
                best = None
                for v in vv:
                    for c in body:
                        for pc in points(c):
                            dd = math.hypot(v.x - pc.x, v.y - pc.y)
                            if best is None or dd < best[0]:
                                best = (dd, v, c)
                _, a, c = best
                near = vv[:10]
                side = [dict(p, net=netname, grp='p') for p in pts]
            mf = []
            for L, u in bfill:
                mf += fill_points(b, L, u, near)
            mf.sort(key=lambda p: (p['d'], p['layer'], p['x'], p['y']))
            mf = [dict(p, net=netname, grp='m') for p in mf[:3 * FILL_MAX]]     # all layers: the caller keeps its own
            out.append({'net': netname, 'items': side + [dict(item(c, netname), main=True)] + mf,
                        'dist': round(T(best[0]), 3),
                        'pads': sorted('%s.%s' % (x.GetParentFootprint().GetReference(), x.GetNumber()) for x in its if x.GetClass() == 'PAD')})
    json.dump(out, open(sys.argv[2], 'w'))
    print('cut-off pieces %d' % len(out))
    sys.stdout.flush(); os._exit(0)
