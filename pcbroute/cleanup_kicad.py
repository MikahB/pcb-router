# cleanup_kicad.py in.kicad_pcb out.kicad_pcb cleanup.json : the last tidy-up of a routed board (KiCad python)
# cleanup.json: {"remove": [uuid, ...] (the tracks and vias KiCad's DRC calls dangling), "dedupe": true}
# Duplicate tracks (same net, layer, ends and width) are dropped first: two copies of a stub keep each other
# "connected", so neither is ever seen as dangling. Writes {"removed": [{k, net, layer?, a?, b?, x?, y?}],
# "duplicates": n} to cleanup.json's "report" path.
import pcbnew, sys, os, json

b = pcbnew.LoadBoard(sys.argv[1]); A = json.load(open(sys.argv[3]))
T = pcbnew.ToMM


def rec(t):
    if t.Type() == pcbnew.PCB_VIA_T:
        return {'k': 'via', 'net': t.GetNetname(), 'x': T(t.GetPosition().x), 'y': T(t.GetPosition().y)}
    return {'k': 'seg', 'net': t.GetNetname(), 'layer': t.GetLayerName(),
            'a': [T(t.GetStart().x), T(t.GetStart().y)], 'b': [T(t.GetEnd().x), T(t.GetEnd().y)]}


dups = 0
tracks = list(b.GetTracks())        # read once: the board's track list can't be read again after a Remove
drop = []
if A.get('dedupe', True):
    seen = set()
    for t in tracks:
        if t.Type() == pcbnew.PCB_VIA_T:
            k = ('via', t.GetNetCode(), t.GetPosition().x, t.GetPosition().y)
        else:
            e = sorted([(t.GetStart().x, t.GetStart().y), (t.GetEnd().x, t.GetEnd().y)])
            k = ('seg', t.GetNetCode(), t.GetLayer(), t.GetWidth()) + tuple(e)
        if k in seen:
            drop.append(t); dups += 1
        else:
            seen.add(k)
gone = set(A.get('remove', []))
removed = []
dropped = {id(t) for t in drop}
for t in tracks:
    if id(t) not in dropped and t.m_Uuid.AsString() in gone:
        removed.append(rec(t)); drop.append(t)


# A dead-end branch: KiCad's DRC calls only its last segment dangling, so removing that one leaves the next one
# dangling, a pass at a time. Follow it instead: from the freed end of a removed segment, the one segment of the
# same net and layer that ends there goes too, as long as nothing else touches that point (another track, a via,
# a pad, the net's zone fill). Such a chain has a free end, so removing it disconnects nothing. A via stops it (the
# next pass's DRC calls a via left on one layer dangling); a removed via starts it on every layer.
def touching(p, net, layer, skip):
    """(tracks of net on layer through p that are not dropped, anything else there: via, pad or zone fill)"""
    segs, other = [], False
    for t in tracks:
        if id(t) in skip or t.GetNetCode() != net:
            continue
        if t.Type() == pcbnew.PCB_VIA_T:
            if t.HitTest(p) and t.IsOnLayer(layer):
                other = True
        elif t.GetLayer() == layer and t.HitTest(p):
            segs.append(t)
    for f in b.GetFootprints():
        for pd in f.Pads():
            if pd.GetNetCode() == net and pd.IsOnLayer(layer) and pd.HitTest(p):
                other = True
    for z in b.Zones():
        if z.GetNetCode() == net and not z.GetIsRuleArea() and z.IsOnLayer(layer) and z.HitTestFilledArea(layer, p):
            other = True
    return segs, other


TOL = pcbnew.FromMM(0.001)
near = lambda a, c: abs(a.x - c.x) <= TOL and abs(a.y - c.y) <= TOL
skip = {id(t) for t in drop}
work = []           # (point, net, layer): copper there was removed
for t in drop:
    if t.m_Uuid.AsString() not in gone:
        continue                        # a duplicate: its twin is still there
    if t.Type() == pcbnew.PCB_VIA_T:
        work += [(t.GetPosition(), t.GetNetCode(), L) for L in b.GetEnabledLayers().CuStack() if t.IsOnLayer(L)]
    else:
        work += [(t.GetStart(), t.GetNetCode(), t.GetLayer()), (t.GetEnd(), t.GetNetCode(), t.GetLayer())]
while work:
    p, net, layer = work.pop()
    segs, other = touching(p, net, layer, skip)
    if other or len(segs) != 1:
        continue
    s = segs[0]
    if not (near(s.GetStart(), p) or near(s.GetEnd(), p)):
        continue                        # p is on its interior: a T, the branch point stays
    skip.add(id(s)); drop.append(s); removed.append(rec(s))
    work += [(s.GetStart(), net, layer), (s.GetEnd(), net, layer)]

for t in drop:
    b.Remove(t)
filler = pcbnew.ZONE_FILLER(b)
if A.get('refill', True):
    filler.Fill(b.Zones())

# stitching: a zone island cut off from the rest of its net (its pads, tracks and vias reach only that island,
# or nothing) gets a via where it lies over a well-connected fill of the same net on another layer, at a spot
# clear of every other net's copper on all layers. One via per cut-off group per pass, then refill and again.
F = pcbnew.FromMM
V = lambda x, y: pcbnew.VECTOR2I(int(x), int(y))
stitched = []


def stitch_pass(dia, drill, clr):
    b.BuildConnectivity(); cn = b.GetConnectivity()
    vr = dia / 2
    tracks = list(b.GetTracks()); pads = [p for f in b.GetFootprints() for p in f.Pads()]
    added = 0
    for netname in sorted({z.GetNetname() for z in b.Zones() if z.GetNetname() and not z.GetIsRuleArea()}):
        isl = []        # (layer, unit polyset)
        for z in b.Zones():
            if z.GetNetname() != netname or z.GetIsRuleArea():
                continue
            for L in z.GetLayerSet().CuStack():
                fp = z.GetFilledPolysList(L)
                for i in range(fp.OutlineCount()):
                    isl.append((L, fp.UnitSet(i)))
        if len(isl) < 2:
            continue
        mine = [t for t in tracks if t.GetNetname() == netname] + [p for p in pads if p.GetNetname() == netname]
        n0 = len(isl); par = list(range(n0 + len(mine)))

        def find(a):
            while par[a] != a:
                par[a] = par[par[a]]; a = par[a]
            return a

        def union(a, c):
            par[find(a)] = find(c)
        idx = {it.m_Uuid.AsString(): n0 + k for k, it in enumerate(mine)}
        for k, it in enumerate(mine):
            for o in cn.GetConnectedItems(it):
                j = idx.get(o.m_Uuid.AsString())
                if j is not None:
                    union(n0 + k, j)
            is_via = it.Type() == pcbnew.PCB_VIA_T
            if it.GetClass() == 'PAD' or is_via:
                pts = [(it.GetPosition(), (it.GetWidth(pcbnew.F_Cu) if is_via else min(it.GetSize(pcbnew.F_Cu).x, it.GetSize(pcbnew.F_Cu).y)) // 2)]
            else:
                pts = [(it.GetStart(), it.GetWidth() // 2), (it.GetEnd(), it.GetWidth() // 2)]
            for j, (L, u) in enumerate(isl):
                if not it.IsOnLayer(L):
                    continue
                if any(u.Collide(q, r) for q, r in pts):
                    union(n0 + k, j)
        groups = {}
        for j in range(n0 + len(mine)):
            groups.setdefault(find(j), []).append(j)
        npad = lambda g: sum(1 for j in g if j >= n0 and mine[j - n0].GetClass() == 'PAD')
        main = max(groups.values(), key=lambda g: (npad(g), len(g)))
        mainset = set(main)
        for g in groups.values():
            if g is main or not any(j < n0 for j in g):
                continue
            # a spot inside one of this group's islands, over a main-group island on another layer
            done = False
            for j in [j for j in g if j < n0]:
                L, u = isl[j]
                bb = u.BBox(); st = F(0.1)
                cands = []
                x = bb.GetX() + int(vr)
                while x < bb.GetRight() - vr and not done:
                    y = bb.GetY() + int(vr)
                    while y < bb.GetBottom() - vr:
                        q = V(x, y)
                        if u.Contains(q):
                            cands.append(q)
                        y += st
                    x += st
                box = pcbnew.BOX2I(bb.GetPosition(), bb.GetSize()); box.Inflate(F(1))
                near_t = [t for t in tracks if box.Intersects(t.GetBoundingBox())]
                near_p = [p for p in pads if box.Intersects(p.GetBoundingBox())]
                why = [len(cands), 0, 0, 0, 0]
                for q in cands:
                    ring = [V(q.x + dx * vr, q.y + dy * vr) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (.7, .7), (-.7, .7), (.7, -.7), (-.7, -.7))]
                    if not all(u.Contains(r) for r in ring):
                        continue
                    why[1] += 1
                    if not any(isl[m][0] != L and isl[m][1].Contains(q) and all(isl[m][1].Contains(r) for r in ring) for m in mainset if m < n0):
                        continue
                    why[2] += 1
                    bad = False
                    for t in near_t:
                        if t.GetNetname() == netname:
                            if t.Type() == pcbnew.PCB_VIA_T and (t.GetPosition() - q).EuclideanNorm() < vr + t.GetWidth(pcbnew.F_Cu) / 2 + clr:
                                bad = True; break
                            continue
                        if t.Type() == pcbnew.PCB_VIA_T:
                            if (t.GetPosition() - q).EuclideanNorm() < vr + t.GetWidth(pcbnew.F_Cu) / 2 + clr:
                                bad = True; break
                        elif t.GetEffectiveShape(t.GetLayer()).Collide(q, int(vr + clr)):
                            bad = True; break
                    if bad:
                        continue
                    why[3] += 1
                    for p in near_p:
                        if p.GetNetname() != netname and any(p.GetEffectiveShape(Lc).Collide(q, int(vr + clr)) for Lc in p.GetLayerSet().CuStack()):
                            bad = True; break
                        if p.HasHole() and (p.GetPosition() - q).EuclideanNorm() < vr + max(p.GetDrillSize().x, p.GetDrillSize().y) / 2 + clr:
                            bad = True; break
                    if bad:
                        continue
                    v = pcbnew.PCB_VIA(b); v.SetPosition(q); v.SetWidth(int(dia)); v.SetDrill(int(drill))
                    v.SetNet(b.GetNetsByName()[netname]); v.SetViaType(pcbnew.VIATYPE_THROUGH); b.Add(v)
                    stitched.append({'k': 'via', 'net': netname, 'x': pcbnew.ToMM(q.x), 'y': pcbnew.ToMM(q.y), 'layer': b.GetLayerName(L)})
                    tracks.append(v); added += 1; done = True
                    break
                if done:
                    break
                if A.get('debug'):
                    print('  stitch tries %s: candidates %d, via fits in the island %d, over the main net %d, clear of tracks %d' % (b.GetLayerName(L), *why[:4]))
            if not done:
                for j in [j for j in g if j < n0]:
                    L, u = isl[j]; bb = u.BBox()
                    print('stitch: no spot for %s island on %s at %.2f,%.2f-%.2f,%.2f (%.2f mm2, %d items)' % (
                        netname, b.GetLayerName(L), pcbnew.ToMM(bb.GetX()), pcbnew.ToMM(bb.GetY()), pcbnew.ToMM(bb.GetRight()),
                        pcbnew.ToMM(bb.GetBottom()), u.Area() / 1e12, sum(1 for k in g if k >= n0)))
    return added


if A.get('stitch'):
    dia, drill = A.get('via', [0.35, 0.2])
    for _ in range(A.get('stitch_passes', 4)):
        if not stitch_pass(F(dia), F(drill), F(A.get('clearance', 0.15))):
            break
        filler.Fill(b.Zones())
if A.get('report'):
    json.dump({'removed': removed, 'duplicates': dups, 'stitched': stitched}, open(A['report'], 'w'))
print('duplicates %d removed %d stitched %d' % (dups, len(removed), len(stitched)))
b.Save(sys.argv[2]); sys.stdout.flush(); os._exit(0)
