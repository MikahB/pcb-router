# kicad_build.py build.json out.kicad_pcb : build a board from a generated spec (run with KiCad's python).
# Footprints come from KiCad's own libraries or are made from a pad list; a part whose courtyard would
# overlap one already placed on the same side is nudged, or left out. Free vias (`vias`) are added as given.
# Zones are filled at the end.
import pcbnew, sys, os, json, math

spec = json.load(open(sys.argv[1])); out = sys.argv[2]
M = 1e6
FP = os.environ.get('KICAD_FOOTPRINTS', '/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints')


def V(x, y):
    return pcbnew.VECTOR2I(int(round(x * M)), int(round(y * M)))


b = pcbnew.BOARD()
b.SetCopperLayerCount(spec['layers'])
ds = b.GetDesignSettings()
r = spec.get('rules', {})
ds.m_MinClearance = int(r.get('clearance', 0.1) * M)
ds.m_HoleClearance = int(r.get('hole_clearance', 0.2) * M)
ds.m_HoleToHoleMin = int(r.get('hole_to_hole', 0.25) * M)
ds.m_CopperEdgeClearance = int(r.get('edge_clearance', 0.5) * M)
ds.m_TrackMinWidth = int(r.get('min_track', 0.09) * M)

nets = {}


def net(n):
    if not n:
        return None
    if n not in nets:
        ni = pcbnew.NETINFO_ITEM(b, n); b.Add(ni); nets[n] = ni
    return nets[n]


# outline
pts = spec['outline']
for k in range(len(pts)):
    s = pcbnew.PCB_SHAPE(b); s.SetShape(pcbnew.SHAPE_T_SEGMENT); s.SetLayer(pcbnew.Edge_Cuts)
    s.SetStart(V(*pts[k])); s.SetEnd(V(*pts[(k + 1) % len(pts)])); s.SetWidth(int(0.05 * M)); b.Add(s)

placed = {'F': [], 'B': []}


def crtyd(fp, side):
    try:
        cs = fp.GetCourtyard(pcbnew.B_CrtYd if side == 'B' else pcbnew.F_CrtYd)
        if cs.OutlineCount():
            bb = cs.BBox()
            return [bb.GetLeft() / M, bb.GetTop() / M, bb.GetRight() / M, bb.GetBottom() / M]
    except Exception:
        pass
    bb = fp.GetBoundingBox(False)
    return [bb.GetLeft() / M, bb.GetTop() / M, bb.GetRight() / M, bb.GetBottom() / M]


def overlaps(bx, side, ignore=()):
    for ref, o in placed[side]:
        if ref in ignore:
            continue
        if bx[0] < o[2] and o[0] < bx[2] and bx[1] < o[3] and o[1] < bx[3]:
            return True
    x0, y0, x1, y1 = spec['edge']
    m = spec.get('part_edge', 0.3)
    return bx[0] < x0 + m or bx[1] < y0 + m or bx[2] > x1 - m or bx[3] > y1 - m


def custom(c):
    fp = pcbnew.FOOTPRINT(b)
    for pd in c['custom']:
        p = pcbnew.PAD(fp)
        p.SetNumber(pd['n'])
        p.SetShape(pcbnew.PAD_SHAPE_ROUNDRECT if pd.get('round', True) else pcbnew.PAD_SHAPE_RECTANGLE)
        p.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        if pd.get('back'):
            ls = pcbnew.LSET()
            for L in (pcbnew.B_Cu, pcbnew.B_Mask, pcbnew.B_Paste):
                ls.AddLayer(L)
            p.SetLayerSet(ls)
        else:
            p.SetLayerSet(p.SMDMask())
        p.SetSize(V(pd['w'], pd['h']))
        p.SetPosition(V(pd['x'], pd['y']))
        fp.Add(p)
    w = c.get('crtyd')
    if w:
        for k in range(4):
            a = [(w[0], w[1]), (w[2], w[1]), (w[2], w[3]), (w[0], w[3])]
            s = pcbnew.PCB_SHAPE(fp); s.SetShape(pcbnew.SHAPE_T_SEGMENT)
            s.SetLayer(pcbnew.B_CrtYd if all(pd.get('back') for pd in c['custom']) else pcbnew.F_CrtYd)
            s.SetStart(V(*a[k])); s.SetEnd(V(*a[(k + 1) % 4])); s.SetWidth(int(0.05 * M)); fp.Add(s)
    return fp


skipped = []
for c in spec['footprints']:
    if 'custom' in c:
        fp = custom(c)
    else:
        fp = pcbnew.FootprintLoad(os.path.join(FP, c['lib'] + '.pretty'), c['name'])
        if fp is None:
            skipped.append(c['ref'] + ' (no footprint %s:%s)' % (c['lib'], c['name'])); continue
    fp.SetReference(c['ref'])
    b.Add(fp)
    fp.SetPosition(V(c['x'], c['y']))
    if c.get('side', 'F') == 'B' and 'custom' not in c:       # custom pads carry their own side ('back')
        fp.Flip(V(c['x'], c['y']), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    fp.SetOrientationDegrees(c.get('rot', 0))
    side = c.get('side', 'F')
    ok = False
    tries = [(0, 0)] if c.get('fixed') else [(0, 0)] + [(rr * math.cos(a * math.pi / 4), rr * math.sin(a * math.pi / 4))
                                                       for rr in (0.4, 0.8, 1.2, 1.8, 2.5) for a in range(8)]
    for dx, dy in tries:
        fp.SetPosition(V(c['x'] + dx, c['y'] + dy))
        bx = crtyd(fp, side)
        if c.get('fixed') or not overlaps(bx, side):
            ok = True; break
    if not ok:
        b.Remove(fp); skipped.append(c['ref']); continue
    placed[side].append((c['ref'], bx))
    pads = c.get('pads', {})
    for p in fp.Pads():
        d = pads.get(p.GetNumber())
        if d:
            if d.get('net'):
                p.SetNet(net(d['net']))
            if d.get('fn'):
                p.SetPinFunction(d['fn'])
    if c.get('locked'):
        fp.SetLocked(True)

for v in spec.get('vias', []):          # free through vias (plane vias, stitching) placed with the parts
    via = pcbnew.PCB_VIA(b); via.SetPosition(V(v['x'], v['y'])); via.SetWidth(int(v.get('dia', 0.35) * M))
    via.SetDrill(int(v.get('drill', 0.2) * M)); via.SetNet(net(v['net'])); b.Add(via)

for t in spec.get('tracks', []):        # free tracks (an already routed bit of a board)
    tr = pcbnew.PCB_TRACK(b); tr.SetStart(V(*t['a'])); tr.SetEnd(V(*t['b'])); tr.SetWidth(int(t.get('w', 0.15) * M))
    tr.SetLayer(b.GetLayerID(t['layer'])); tr.SetNet(net(t['net'])); b.Add(tr)

for z in spec.get('zones', []):
    zn = pcbnew.ZONE(b)
    zn.SetLayer(b.GetLayerID(z['layer']))
    ol = zn.Outline(); ol.NewOutline()
    for x, y in z['pts']:
        ol.Append(int(x * M), int(y * M))
    if z.get('net'):
        zn.SetNet(net(z['net']))
    zn.SetZoneName(z.get('name', ''))
    zn.SetAssignedPriority(z.get('priority', 0))
    zn.SetLocalClearance(int(z.get('clearance', 0.2) * M))
    zn.SetMinThickness(int(0.15 * M))
    zn.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL if z['layer'] in ('F.Cu', 'B.Cu') else pcbnew.ZONE_CONNECTION_FULL)
    b.Add(zn)

pcbnew.ZONE_FILLER(b).Fill(b.Zones())
b.Save(out)
json.dump({'skipped': skipped, 'nets': len(nets), 'footprints': len(list(b.Footprints()))},
          open(os.path.splitext(out)[0] + '.build.json', 'w'), indent=1)
print('built', out, 'footprints', len(list(b.Footprints())), 'skipped', len(skipped))
sys.stdout.flush(); os._exit(0)
