# zones_kicad.py : the working copy of the board, in KiCad's python: the config's zones (power islands, plane
# extensions) added and the input cleaned up.
#   python zones_kicad.py src.kicad_pcb dst.kicad_pcb work.json report.json
# work.json: {"zones": [{net, layer, poly [[x, y] mm ...], priority, template: "existing"|"none", name,
#             clearance?, min_width?, drop_close_vias?, pad_connection?}], "cleanup": {"duplicate_vias": true},
#             "rf_pads": {classes, ground} | null} with every value resolved (pcbroute/zones.py does that).
# rf_pads (layout_rules.pads): ground pads of RF parts (a part with a pad on a net of those classes) whose pad and
# footprint inherit the zone connection are set to connect solid (no thermal relief).
# Per zone: a copy of the net's largest zone on that layer (same settings) or a new zone, with the new outline
# and priority; then same-net vias inside it that are closer than the hole-to-hole minimum and have no track
# are dropped (the new copper made them redundant); then every zone is refilled and the board saved as dst.
# cleanup.duplicate_vias: anywhere on the board, of two same-net vias closer than hole-to-hole, the one no track
# reaches is dropped (the first if neither has a track; both stay, reported, if both have tracks).
# The report lists per zone what was done, the filled outlines, and the vias dropped.
import json, sys
import pcbnew

src, dst, spec, rep = sys.argv[1:5]
b = pcbnew.LoadBoard(src)
M = 1e6
W = json.load(open(spec))
Z = W.get('zones', [])
CLEAN = W.get('cleanup', {})
out = {'zones': [], 'dropped_vias': [], 'close_vias_kept': [], 'errors': [], 'rf_pads_solid': []}
CONN = {'solid': pcbnew.ZONE_CONNECTION_FULL, 'thermal': pcbnew.ZONE_CONNECTION_THERMAL, 'none': pcbnew.ZONE_CONNECTION_NONE}
h2h = b.GetDesignSettings().m_HoleToHoleMin / M


def area(z):
    return abs(z.Outline().Area()) if z.Outline().OutlineCount() else 0


def dup(z):
    try:
        d = z.Duplicate(False)          # KiCad 10: Duplicate(addToParentGroup)
    except TypeError:
        d = z.Duplicate()
    return d.Cast() if hasattr(d, 'Cast') else d


def inside(poly, x, y):
    n = len(poly); c = False; j = n - 1
    for i in range(n):
        xi, yi = poly[i]; xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


new = []
for k, s in enumerate(Z):
    lid = b.GetLayerID(s['layer'])
    nets = b.GetNetsByName()
    net = nets[s['net']] if nets.has_key(s['net']) else None
    if lid < 0 or net is None:
        out['errors'].append('zone %d: %s' % (k, 'no layer %s' % s['layer'] if lid < 0 else 'no net %s' % s['net'])); continue
    z = None
    if s.get('template', 'existing') == 'existing':
        own = [x for x in b.Zones() if not x.GetIsRuleArea() and x.GetNetname() == s['net'] and x.IsOnLayer(lid)]
        if not own:
            out['errors'].append('zone %d: no zone of %s on %s to copy (template "none" makes a new one)' % (k, s['net'], s['layer']))
            continue
        z = dup(max(own, key=area))
    else:
        z = pcbnew.ZONE(b)
        z.SetNet(net)
    z.SetLayer(lid)
    z.Outline().RemoveAllContours()
    z.Outline().NewOutline()
    for x, y in s['poly']:
        z.Outline().Append(pcbnew.VECTOR2I(int(round(x * M)), int(round(y * M))))
    z.SetAssignedPriority(int(s['priority']))
    z.SetZoneName(s['name'])
    if s.get('clearance') is not None:
        z.SetLocalClearance(int(round(s['clearance'] * M)))
    if s.get('min_width') is not None:
        z.SetMinThickness(int(round(s['min_width'] * M)))
    if s.get('pad_connection') in CONN:
        z.SetPadConnection(CONN[s['pad_connection']])
    b.Add(z)
    new.append((k, s, z))

# same-net vias in a new zone closer than hole-to-hole: drop the ones no track reaches (keep the first of a pair)
tracks = {}
for t in b.GetTracks():
    if t.GetClass() != 'PCB_VIA':
        for p in (t.GetStart(), t.GetEnd()):
            tracks.setdefault(t.GetNetname(), set()).add((p.x, p.y))
vias = [t for t in b.GetTracks() if t.GetClass() == 'PCB_VIA']
gone = set()
for k, s, z in new:
    if not s.get('drop_close_vias', True):
        continue
    mine = [v for v in vias if v.GetNetname() == s['net'] and inside(s['poly'], v.GetPosition().x / M, v.GetPosition().y / M)]
    mine.sort(key=lambda v: (v.GetPosition().x, v.GetPosition().y))
    for i, a in enumerate(mine):
        if id(a) in gone:
            continue
        for c in mine[i + 1:]:
            if id(c) in gone:
                continue
            pa, pc = a.GetPosition(), c.GetPosition()
            d = ((pa.x - pc.x) ** 2 + (pa.y - pc.y) ** 2) ** 0.5 / M - (a.GetDrillValue() + c.GetDrillValue()) / M / 2
            if d >= h2h:
                continue
            free = [v for v in (c, a) if (v.GetPosition().x, v.GetPosition().y) not in tracks.get(s['net'], set())]
            if free:
                v = free[0]; gone.add(id(v))
                out['dropped_vias'].append({'net': s['net'], 'x': v.GetPosition().x / M, 'y': v.GetPosition().y / M, 'zone': k})


def key(p):
    return (round(p.x / 1000), round(p.y / 1000))      # 1 um


if CLEAN.get('duplicate_vias', True):
    ends = {n: {key(pcbnew.VECTOR2I(x, y)) for x, y in ps} for n, ps in tracks.items()}
    bynet = {}
    for v in vias:
        if id(v) not in gone:
            bynet.setdefault(v.GetNetname(), []).append(v)
    for n, vs in bynet.items():
        if not n:
            continue
        vs.sort(key=lambda v: (v.GetPosition().x, v.GetPosition().y))
        for i, a in enumerate(vs):
            if id(a) in gone:
                continue
            for c in vs[i + 1:]:
                if id(c) in gone or id(a) in gone:
                    continue
                pa, pc = a.GetPosition(), c.GetPosition()
                if abs(pa.x - pc.x) > 2 * M:
                    break
                d = ((pa.x - pc.x) ** 2 + (pa.y - pc.y) ** 2) ** 0.5 / M - (a.GetDrillValue() + c.GetDrillValue()) / M / 2
                if d >= h2h - 1e-6:
                    continue
                ta, tc = key(pa) in ends.get(n, ()), key(pc) in ends.get(n, ())
                if ta and tc:
                    out['close_vias_kept'].append({'net': n, 'a': [pa.x / M, pa.y / M], 'b': [pc.x / M, pc.y / M], 'gap': round(d, 3)})
                    continue
                v = c if ta or not tc else a          # keep the one with tracks, else the first
                gone.add(id(v))
                out['dropped_vias'].append({'net': n, 'x': v.GetPosition().x / M, 'y': v.GetPosition().y / M, 'zone': None,
                                            'gap': round(d, 3), 'kept': [(a if v is c else c).GetPosition().x / M,
                                                                         (a if v is c else c).GetPosition().y / M]})

for v in vias:
    if id(v) in gone:
        b.Remove(v)

RF = W.get('rf_pads')
if RF:
    import re
    cls_re, gnd_re = re.compile(RF['classes']), re.compile(RF['ground'])
    ns = b.GetDesignSettings().m_NetSettings

    def is_rf(n):
        try:
            return bool(n) and bool(cls_re.fullmatch(ns.GetEffectiveNetClass(n).GetName()))
        except Exception:
            return False
    for f in b.GetFootprints():
        pads = list(f.Pads())
        if not any(is_rf(p.GetNetname()) for p in pads) or f.GetLocalZoneConnection() != pcbnew.ZONE_CONNECTION_INHERITED:
            continue
        for p in pads:
            if not gnd_re.search(p.GetNetname() or '') or p.GetLocalZoneConnection() != pcbnew.ZONE_CONNECTION_INHERITED:
                continue
            # per layer of the pad, the zone of its net that holds it (the highest priority): KiCad uses its setting
            zs = []
            for L in p.GetLayerSet().CuStack():
                at = [z for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetCode() == p.GetNetCode() and z.IsOnLayer(L)
                      and z.Outline().Contains(p.GetPosition())]
                if at:
                    zs.append(max(at, key=lambda z: z.GetAssignedPriority()))
            if not zs or all(z.GetPadConnection() == pcbnew.ZONE_CONNECTION_FULL for z in zs):
                continue                # no zone there, or solid already
            p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
            out['rf_pads_solid'].append('%s.%s' % (f.GetReference(), p.GetNumber()))

pcbnew.ZONE_FILLER(b).Fill(b.Zones())
for k, s, z in new:
    lid = b.GetLayerID(s['layer'])
    f = z.GetFilledPolysList(lid)
    polys = []
    for i in range(f.OutlineCount()):
        o = f.Outline(i)
        polys.append([[o.CPoint(j).x / M, o.CPoint(j).y / M] for j in range(o.PointCount())])
    out['zones'].append({'k': k, 'name': s['name'], 'net': s['net'], 'layer': s['layer'], 'priority': z.GetAssignedPriority(),
                         'filled_mm2': round(f.Area() / M / M, 2) if f.OutlineCount() else 0.0, 'islands': f.OutlineCount(),
                         'filled': polys})
b.Save(dst)
json.dump(out, open(rep, 'w'))
print('zones %d added, %d vias dropped, %d errors' % (len(new), len(out['dropped_vias']), len(out['errors'])))
