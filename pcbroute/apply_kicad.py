# apply_kicad.py in.kicad_pcb out.kicad_pcb apply.json : write pcbroute results into a board (KiCad python)
# apply.json: {"moves": [{ref, dx, dy, rot}], "assign": {ref: {net: pin}},
#              "rip": [{"nets": [regex], "region": [..]} | {"items": [{k: seg, layer, a, b} | {k: via, x, y}]}],
#              "existing": {"nets": [..], "locked_nets": [..], "honor_locked": true} (route.json rip_existing),
#              "results": [stage result, ...], "via": [dia, drill],
#              "refill": true, "dangling": true (drop added items KiCad would call dangling after the refill),
#              "report": path (writes {"added": [item + stage], "dangling": [removed item + pads it reached]})}
import pcbnew, sys, os, json, re

b = pcbnew.LoadBoard(sys.argv[1]); A = json.load(open(sys.argv[3]))
F = pcbnew.FromMM; T = pcbnew.ToMM
V = lambda x, y: pcbnew.VECTOR2I(F(x), F(y))
nets = b.GetNetsByName()


def net(name):
    global nets
    if not nets.has_key(name):
        b.Add(pcbnew.NETINFO_ITEM(b, name)); nets = b.GetNetsByName()
    return nets[name]


q = lambda v: round(v * 1000)
# 0. rip (before the moves: item positions are those of the original board)
rules = [([re.compile(x) for x in r['nets']], r.get('region')) for r in A.get('rip', []) if 'nets' in r]
segs = set(); vias = set()
for r in A.get('rip', []):
    for it in r.get('items', []):
        if it['k'] == 'seg':
            segs.add((it['layer'],) + tuple(sorted(((q(it['a'][0]), q(it['a'][1])), (q(it['b'][0]), q(it['b'][1]))))))
        else:
            vias.add((q(it['x']), q(it['y'])))
rm = []
# rip_existing (ripup.apply_spec): the board's tracks go only for these nets, locked copper stays; without it a
# rip rule takes every track and via it matches
EX = A.get('existing')
for t in b.GetTracks():
    n = t.GetNetname()
    if EX is not None:
        if (EX.get('honor_locked', True) and t.IsLocked()) or n in EX.get('locked_nets', ()):
            continue
        if t.GetClass() != 'PCB_VIA' and n not in EX.get('nets', ()):
            continue
    if t.GetClass() == 'PCB_VIA':
        if (q(T(t.GetPosition().x)), q(T(t.GetPosition().y))) in vias:
            rm.append(t); continue
    else:
        k = (b.GetLayerName(t.GetLayer()),) + tuple(sorted(((q(T(t.GetStart().x)), q(T(t.GetStart().y))), (q(T(t.GetEnd().x)), q(T(t.GetEnd().y))))))
        if k in segs:
            rm.append(t); continue
    for res, reg in rules:
        if not any(r.search(n) for r in res):
            continue
        if reg:
            pts = [(T(t.GetStart().x), T(t.GetStart().y)), (T(t.GetEnd().x), T(t.GetEnd().y))]
            if not any(reg[0] <= x <= reg[2] and reg[1] <= y <= reg[3] for x, y in pts):
                continue
        rm.append(t); break
ripped_nets = {t.GetNetname() for t in rm}
for t in rm:
    b.Remove(t)
print('ripped', len(rm))
# 1. part moves
for mv in A.get('moves', []):
    fp = b.FindFootprintByReference(mv['ref'])
    if mv.get('rot'):
        fp.Rotate(fp.GetPosition(), pcbnew.EDA_ANGLE(float(mv['rot']), pcbnew.DEGREES_T))
    fp.Move(V(mv['dx'], mv['dy']))
print('moved', len(A.get('moves', [])))
# 2. pin swaps
ch = 0
for ref, amap in A.get('assign', {}).items():
    fp = b.FindFootprintByReference(ref)
    pin2net = {p: n for n, p in amap.items()}
    for p in fp.Pads():
        n = p.GetNumber()
        if n in pin2net and p.GetNetname() != pin2net[n]:
            p.SetNet(net(pin2net[n])); ch += 1
        elif n not in pin2net and p.GetNetname() in amap:
            p.SetNet(net('unconnected-(%s-Pad%s)' % (ref, n))); ch += 1
print('pads renamed', ch)
# 3. add copper (every item added is remembered with its stage: the dangling check and the DRC attribution)
dia, drill = A.get('via', [0.35, 0.2])
NECK = A.get('neck', [])
L = {n: b.GetLayerID(n) for n in [b.GetLayerName(l) for l in b.GetEnabledLayers().CuStack()]}
nt = nv = 0
have = set()
added = []          # (item, record)


# a track the board already has (same net, layer, ends, width) is not added twice: two copies of a piece keep
# each other "connected" when the rest goes, and the dangling checks never see them
segkey = lambda layer, n, a, c, w: (layer, n, q(w)) + tuple(sorted(((q(a[0]), q(a[1])), (q(c[0]), q(c[1])))))
on_board = {segkey(t.GetLayerName(), t.GetNetname(), (T(t.GetStart().x), T(t.GetStart().y)), (T(t.GetEnd().x), T(t.GetEnd().y)),
                   T(t.GetWidth())) for t in b.GetTracks() if t.Type() != pcbnew.PCB_VIA_T}
vnet = {(round(T(t.GetPosition().x), 3), round(T(t.GetPosition().y), 3)): t.GetNetname() for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T}
have |= set(vnet)


def track(a, c, w, layer, n, lock, stage, kind):
    k = segkey(layer, n, a, c, w)
    if k in on_board:
        return
    on_board.add(k)
    t = pcbnew.PCB_TRACK(b); t.SetStart(V(*a)); t.SetEnd(V(*c)); t.SetWidth(F(w)); t.SetLayer(L[layer]); t.SetNet(net(n))
    t.SetLocked(lock); b.Add(t)
    added.append((t, {'k': kind, 'net': n, 'layer': layer, 'a': list(a), 'b': list(c), 'w': w, 'stage': stage}))


for res in A['results']:
    lock = res.get('lock', False); stage = res.get('stage', '')
    for n, ss in res['segs'].items():
        for l, a, c in ss:
            w = res.get('wl', {}).get(n, {}).get(l) or res['w'].get(n, 0.1)
            m = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
            for r in NECK:          # neck-down regions (see neck.py): the piece is at most the region's width
                if r['box'][0] <= m[0] <= r['box'][2] and r['box'][1] <= m[1] <= r['box'][3]:
                    w = min(w, r['w'])
            track(a, c, w, l, n, lock, stage, 'seg'); nt += 1
    for s in res['stubs']:
        track(s['a'], s['b'], s['w'], s['layer'], s['net'], lock, stage, 'stub'); nt += 1
    for n, vs in res['vias'].items():
        for x, y in vs:
            k = (round(x, 3), round(y, 3))
            if k in have:
                if vnet.get(k, n) != n:
                    print('error: via of %s at %.3f, %.3f not written: the board has a via of %s there' % (n, x, y, vnet[k]))
                continue
            have.add(k); vnet[k] = n
            v = pcbnew.PCB_VIA(b); v.SetPosition(V(x, y)); v.SetWidth(F(dia)); v.SetDrill(F(drill)); v.SetNet(net(n))
            v.SetViaType(pcbnew.VIATYPE_THROUGH); v.SetLocked(lock); b.Add(v); nv += 1
            added.append((v, {'k': 'via', 'net': n, 'x': x, 'y': y, 'stage': stage}))
print('tracks', nt, 'vias', nv)


def pads_of(it):
    """pads the item reaches (directly or through copper of its net that stays)"""
    try:
        return sorted({'%s.%s' % (p.GetParentFootprint().GetReference(), p.GetNumber())
                       for p in b.GetConnectivity().GetConnectedPads(it)})
    except Exception:
        return []


# 4. refill, then drop what we added that KiCad would call dangling: a via connected on fewer than two layers
#    (zones count) or a track with an end on nothing. Only items of this run, never the board's own copper.
removed = []
GRAVE = []
if A.get('refill', True):
    filler = pcbnew.ZONE_FILLER(b)
    filler.Fill(b.Zones())
    if A.get('dangling', True):
        # also the copper a rip cut loose: tracks and vias of the ripped nets that now end on nothing, but only
        # what this run wrote in an earlier round ("ours"). The board's own copper stays: a cut trunk of the
        # input board is reported as track end to pad and routed again, never peeled away link by link.
        have = {it.m_Uuid.AsString() for it, _ in added}
        okey = lambda r: (r['net'], 'via', q(r['x']), q(r['y'])) if r['k'] == 'via' else \
            (r['net'], r['layer']) + tuple(sorted(((q(r['a'][0]), q(r['a'][1])), (q(r['b'][0]), q(r['b'][1])))))
        ours = {okey(r) for r in A.get('ours', [])}
        for t in list(b.GetTracks()):
            if t.GetNetname() in ripped_nets and t.m_Uuid.AsString() not in have:
                k = 'via' if t.Type() == pcbnew.PCB_VIA_T else 'seg'
                rec = {'k': k, 'net': t.GetNetname(), 'stage': 'ripped-net'}
                if k == 'via':
                    rec.update(x=T(t.GetPosition().x), y=T(t.GetPosition().y))
                else:
                    rec.update(layer=t.GetLayerName(), a=[T(t.GetStart().x), T(t.GetStart().y)], b=[T(t.GetEnd().x), T(t.GetEnd().y)])
                if okey(rec) in ours:
                    added.append((t, rec))
        for rnd in range(20):
            b.BuildConnectivity(); cn = b.GetConnectivity()
            gone = []
            for it, rec in added:
                try:
                    dang = cn.TestTrackEndpointDangling(it, False)
                except TypeError:
                    dang = cn.TestTrackEndpointDangling(it)
                if dang:
                    gone.append((it, rec))
            if not gone:
                break
            for it, rec in gone:
                removed.append(dict(rec, pads=pads_of(it)))
            ids = {id(r) for _, r in gone}
            for it, rec in gone:
                b.Remove(it)
                GRAVE.append(it)        # a removed item freed while KiCad still knows it breaks the bindings
            added = [(it, rec) for it, rec in added if id(rec) not in ids]
            filler.Fill(b.Zones())      # the planes flow back where the items were
        print('dangling removed %d (vias %d, tracks %d)' % (len(removed), sum(1 for r in removed if r['k'] == 'via'),
                                                          sum(1 for r in removed if r['k'] != 'via')))
if A.get('report'):
    json.dump({'added': [r for _, r in added if r.get('stage') != 'ripped-net'], 'dangling': removed}, open(A['report'], 'w'))
# neck-down regions that reach past the courtyard (neckdown margin): a named rule area with no keep-outs, which
# the custom rule (neck.dru) refers to. Written once; a board that has it keeps it.
names = {z.GetZoneName() for z in b.Zones()}
for r in NECK:
    if not r.get('area') or r['area'] in names:
        continue
    z = pcbnew.ZONE(b); z.SetIsRuleArea(True); z.SetZoneName(r['area'])
    for f in (z.SetDoNotAllowTracks, z.SetDoNotAllowVias, z.SetDoNotAllowPads, z.SetDoNotAllowFootprints, z.SetDoNotAllowZoneFills):
        f(False)
    z.SetLayerSet(pcbnew.LSET.AllCuMask(b.GetCopperLayerCount()))
    x0, y0, x1, y1 = r['box']
    o = z.Outline(); o.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        o.Append(F(x), F(y))
    b.Add(z); names.add(r['area'])
b.Save(sys.argv[2]); sys.stdout.flush(); os._exit(0)
