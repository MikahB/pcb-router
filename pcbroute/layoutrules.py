# layoutrules.py : layout rules for mixed-signal and RF boards, per net class and region (route.json "layout_rules").
#
# Five rules, each a check of a board (pcb-router layout-check, MCP layout_check, report.md "Layout rules") and,
# where a router can act on it, a constraint on the routing:
#   regions     keep-out regions only some net classes may enter (an RF end, an analog corner). Routing: the other
#               nets don't enter. Check: copper, vias, zone fills and parts of other nets inside.
#   reference   single-ended fast nets (an LVCMOS data port) want solid ground next to them. Routing ("require"):
#               those nets keep to the area of each layer that has ground on an adjacent layer; ("prefer") that
#               area is cheaper. Check: every stretch of their tracks with no ground fill on either adjacent layer:
#               where it is, what is there instead (a split power plane, a gap), a stitching cap to suggest.
#   fence       RF lines want a row of ground vias along each side. Check: the length of RF track with no ground via
#               close by. pcb-router fence writes a copy of the board with the fence vias added (fence.py).
#   groups      sets of parts that must stay apart (TX and RX baluns): copper of two sets closer than min_gap, with no
#               ground via between them.
#   pads        ground pads of RF parts connect solid to the ground zones, not through thermal reliefs.
# Placement and routing hygiene (silk, courtyard, mating, widths, diff_pairs) are in quality.py, on the same facts.
# A board reaches the checks as the facts edit_kicad.py layout_facts writes (zones filled); the routing side
# (masks) works from the extract (zone outlines). Everything here is plain python (no pcbnew): the tests use it.
import fnmatch
import math
import re

import numpy as np

GROUND = r'(^|/)(GND|AGND|DGND|PGND|SGND|GNDA|GNDD|GNDPWR|VSS|VSSA|EARTH)[^/]*$'
RF_CLASSES = r'(?i)(.*_)?RF(_.*)?'           # RF, RF_50, RF_DIFF, LORA_RF ... (a full match on the class name)
ZC = {-1: 'inherited', 0: 'none', 1: 'thermal', 2: 'solid', 3: 'thermal (THT only)'}

DEFAULTS = {
    'rf_classes': RF_CLASSES,
    'ground': GROUND,
    'regions': [],
    'reference': [],
    'fence': {'pitch': 1.0, 'reach': 1.0, 'min_len': 1.0, 'skip_parts': True},
    'groups': {'sets': {}, 'min_gap': 5.0, 'via_reach': 0.6},
    'pads': {'want': 'solid'},
}
from .quality import DEFAULTS as _QD           # silk, courtyard, mating, widths, diff_pairs (quality.py)
from .hygiene import DEFAULTS as _HD           # slivers, via_in_pad, via_pad, geometry, assembly (hygiene.py)
DEFAULTS.update(_QD)
DEFAULTS.update(_HD)
MERGED = ('fence', 'groups', 'pads') + tuple(_QD) + tuple(_HD)
REGION = {'layers': None, 'allow_classes': None, 'allow_nets': None, 'mode': 'keepout', 'min_area': 0.25, 'cost': 20.0}
REFERENCE = {'classes': [], 'nets': [], 'plane_nets': None, 'mode': 'require', 'skip_parts': [], 'skip_margin': 1.0,
             'own_margin': 0.6, 'step': 0.1, 'min_run': 0.5, 'cost': 20.0, 'prefer_ground': False, 'avoid_split': False,
             'split_share': 0.05}


def settings(cfg=None):
    """the layout_rules of a config with the defaults filled in; None when they are off"""
    c = (cfg or {}).get('layout_rules', {})
    if c is False or (isinstance(c, dict) and c.get('enabled') is False):
        return None
    c = c if isinstance(c, dict) else {}
    S = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    for k, v in c.items():
        if k in MERGED:
            S[k] = False if v is False else dict(DEFAULTS[k], **(v if isinstance(v, dict) else {}))
        elif k != 'enabled':
            S[k] = v
    S['regions'] = [dict(REGION, **r) for r in S.get('regions') or []]
    S['reference'] = [dict(REFERENCE, **r) for r in S.get('reference') or []]
    return S


def enabled(cfg):
    return settings(cfg) is not None


def _short(n):
    return n.split('/')[-1] or n


def _list(v):
    return [v] if isinstance(v, str) else list(v or [])


class Sel:
    """which nets a rule means: netclass names (a regex full match, or a KiCad-style wildcard) and net regexes"""

    def __init__(self, classes=(), nets=(), S=None):
        self.cls = [re.compile(fnmatch.translate(c) if any(ch in c for ch in '*?') and not c.startswith('(') else c)
                    for c in _list(classes)]
        self.nets = [re.compile(x) for x in _list(nets)]
        self.empty = not self.cls and not self.nets

    def __call__(self, net, cls):
        return bool(net) and (any(r.fullmatch(cls or '') for r in self.cls) or any(r.search(net) for r in self.nets))


def rf_sel(S):
    return Sel([S['rf_classes']], [])


def region_allowed(S, r):
    """the nets a region lets in: its allow_classes (default the RF classes), allow_nets (default ground)"""
    ac = r['allow_classes'] if r['allow_classes'] is not None else [S['rf_classes']]
    an = r['allow_nets'] if r['allow_nets'] is not None else [S['ground']]
    return Sel(ac, an)


# --- geometry -----------------------------------------------------------------------------------------------------

def _shp():
    import shapely
    from shapely.geometry import Polygon, LineString, Point, box as sbox
    from shapely.ops import unary_union
    return shapely, Polygon, LineString, Point, sbox, unary_union


def rings_poly(rings):
    """[[outline, hole ...], ...] or [outline, ...] (plain outlines, as the extract has them) -> a shapely geometry"""
    shapely, Polygon, _, _, _, unary_union = _shp()
    ps = []
    for r in rings or []:
        if r and isinstance(r[0][0], (int, float)):
            ps.append(Polygon(r).buffer(0))
        elif r:
            ps.append(Polygon(r[0], [h for h in r[1:] if len(h) >= 3]).buffer(0))
    return unary_union(ps) if ps else Polygon()


def region_geom(r, rule_areas):
    """a region's shape: poly, box, or the KiCad rule area of that name (rule_areas: [{name, pts}])"""
    _, Polygon, _, _, sbox, unary_union = _shp()
    if r.get('poly'):
        return Polygon(r['poly']).buffer(0)
    if r.get('box'):
        return sbox(*r['box'])
    if r.get('rule_area'):
        hits = [a for a in rule_areas if a.get('name') == r['rule_area']]
        if not hits:
            raise ValueError('layout_rules region %s: no rule area named %r on the board' % (r.get('name', '?'), r['rule_area']))
        return unary_union([rings_poly(a['pts']) for a in hits])
    raise ValueError('layout_rules region %s: give poly, box or rule_area' % r.get('name', '?'))


def neighbours(layers, L):
    i = layers.index(L)
    return [layers[j] for j in (i - 1, i + 1) if 0 <= j < len(layers)]


def plane_nets(S, rule):
    return rule['plane_nets'] if rule.get('plane_nets') is not None else [S['ground']]


# --- the checks ---------------------------------------------------------------------------------------------------

def check(facts, cfg=None):
    """facts: edit_kicad.py layout_facts. -> {'flags': [...], 'regions': [...], 'reference': [...], 'fence': [...],
    'groups': [...], 'pads': [...], 'settings': ...}; every flag {'rule', 'severity', 'text', 'at': [x, y]}"""
    S = settings(cfg)
    out = {'flags': [], 'regions': [], 'reference': [], 'fence': [], 'groups': [], 'pads': []}
    if S is None:
        return out
    out['settings'] = {k: S[k] for k in ('rf_classes', 'ground')}
    nc = facts.get('netclass', {})
    cls = lambda n: nc.get(n, 'Default')
    for r in S['regions']:
        check_region(facts, S, r, cls, out)
    for rule in S['reference']:
        check_reference(facts, S, rule, cls, out)
    if S['fence']:
        check_fence(facts, S, cls, out)
    if S['groups'] and S['groups'].get('sets'):
        check_groups(facts, S, cls, out)
    if S['pads']:
        check_pads(facts, S, cls, out)
    from . import quality, hygiene
    quality.check(facts, S, cls, out)
    S['fab'] = (cfg or {}).get('fab') or {}
    hygiene.check(facts, S, cls, out)
    for f in out['flags']:
        f['impact'] = quality.impact(f)
    return out


def _flag(out, rule, sev, text, at=None, **kw):
    f = {'rule': rule, 'severity': sev, 'text': text}
    if at is not None:
        f['at'] = [round(at[0], 2), round(at[1], 2)]
    f.update(kw)
    out['flags'].append(f)


def check_region(facts, S, r, cls, out):
    shapely, Polygon, LineString, Point, sbox, unary_union = _shp()
    name = r.get('name', 'region')
    G = region_geom(r, facts.get('rule_areas', []))
    ok = region_allowed(S, r)
    gnd = re.compile(S['ground'])
    layers = r['layers'] or facts['layers']
    tr, vi, zo, parts = {}, {}, {}, {}
    for t in facts['tracks']:
        if t['layer'] not in layers or not t['net'] or ok(t['net'], cls(t['net'])):
            continue
        ln = LineString([t['a'], t['b']]) if t['a'] != t['b'] else Point(t['a'])
        if not ln.intersects(G):
            continue
        part = ln.intersection(G)
        k = (t['net'], t['layer'])
        e = tr.setdefault(k, [0.0, None])
        e[0] += part.length
        if e[1] is None:
            c = part.representative_point(); e[1] = (c.x, c.y)
    for v in facts['vias']:
        if v['net'] and not ok(v['net'], cls(v['net'])) and G.contains(Point(v['x'], v['y'])):
            vi.setdefault(v['net'], []).append((v['x'], v['y']))
    for z in facts['zones']:
        if z['layer'] not in layers or not z['net'] or ok(z['net'], cls(z['net'])):
            continue
        a = rings_poly(z['fill']).intersection(G)
        if a.area >= r['min_area']:
            c = a.representative_point()
            k = (z['net'], z['layer'])
            if k not in zo or zo[k][0] < a.area:
                zo[k] = (a.area, (c.x, c.y))
    for f in facts['footprints']:
        pads = [p for p in facts['pads'] if p['ref'] == f['ref'] and p['net']]
        bad = sorted({_short(p['net']) for p in pads if not ok(p['net'], cls(p['net'])) and not gnd.search(p['net'])
                      and not p['net'].startswith('unconnected-')})
        if bad and G.contains(Point(f['x'], f['y'])):
            parts[f['ref']] = (bad, (f['x'], f['y']))
    rec = {'name': name, 'tracks': [], 'vias': [], 'zones': [], 'parts': []}
    for (n, L), (ln, at) in sorted(tr.items(), key=lambda kv: -kv[1][0]):
        rec['tracks'].append({'net': n, 'class': cls(n), 'layer': L, 'mm': round(ln, 2), 'at': [round(at[0], 2), round(at[1], 2)]})
        _flag(out, 'region', 'error', '%s (class %s) runs %.1f mm on %s inside %s' % (_short(n), cls(n), ln, L, name), at,
              net=n, layer=L, region=name)
    for n, vs in sorted(vi.items()):
        rec['vias'].append({'net': n, 'class': cls(n), 'count': len(vs)})
        _flag(out, 'region', 'error', '%d via(s) of %s (class %s) inside %s' % (len(vs), _short(n), cls(n), name), vs[0],
              net=n, region=name)
    for (n, L), (a, at) in sorted(zo.items(), key=lambda kv: -kv[1][0]):
        rec['zones'].append({'net': n, 'class': cls(n), 'layer': L, 'mm2': round(a, 2)})
        _flag(out, 'region', 'error', '%s fill (class %s) covers %.1f mm2 of %s on %s' % (_short(n), cls(n), a, name, L), at,
              net=n, layer=L, region=name)
    for ref, (bad, at) in sorted(parts.items()):
        rec['parts'].append({'ref': ref, 'nets': bad})
        _flag(out, 'region', 'warning', 'part %s sits inside %s with nets the region does not allow (%s): its copper has '
              'to enter. Move it out, or allow its nets' % (ref, name, ', '.join(bad[:4])), at, region=name)
    out['regions'].append(rec)


class _Fills:
    """the filled copper of each layer per net, for point lookups"""

    def __init__(self, facts):
        self.by = {}
        for z in facts['zones']:
            self.by.setdefault(z['layer'], {}).setdefault(z['net'], []).append(rings_poly(z['fill']))
        shapely, _, _, _, _, unary_union = _shp()
        for L, d in self.by.items():
            for n in d:
                d[n] = unary_union(d[n]); shapely.prepare(d[n])

    def nets_at(self, L, x, y):
        """for arrays x, y: the list of nets filled at each point on layer L"""
        import shapely
        res = [[] for _ in range(len(x))]
        for n, g in self.by.get(L, {}).items():
            hit = shapely.contains_xy(g, x, y)
            for k in np.nonzero(hit)[0]:
                res[k].append(n)
        return res


def _skip_boxes(facts, refs, margin):
    rx = [re.compile(r) for r in _list(refs)]
    return [[f['bbox'][0] - margin, f['bbox'][1] - margin, f['bbox'][2] + margin, f['bbox'][3] + margin]
            for f in facts['footprints'] if any(r.fullmatch(f['ref']) for r in rx)]


def check_reference(facts, S, rule, cls, out):
    """single-ended fast nets over their reference plane: stretches with no plane fill on the adjacent layers
    (need 'either': none on both sides; 'both': not on both), and every place a track crosses the edge of a fill on
    an adjacent layer (a split between two rails, or the edge of a pour): an error where the other adjacent layer has
    no ground there to carry the return current, a warning where it has"""
    sel = Sel(rule['classes'], rule['nets'])
    if sel.empty:
        raise ValueError('layout_rules reference: give classes or nets')
    planes = [re.compile(p) for p in plane_nets(S, rule)]
    isplane = lambda n: any(p.search(n) for p in planes)
    both = rule.get('need', 'either') == 'both'
    fills = _Fills(facts)
    layers = facts['layers']
    skip = _skip_boxes(facts, rule['skip_parts'], rule['skip_margin'])
    step = rule['step']
    sev = 'error' if rule['mode'] == 'require' else 'warning'
    tracks = [t for t in facts['tracks'] if sel(t['net'], cls(t['net']))]
    # the net's own vias and pads: a track that enters one crosses its antipad on the planes next to it, which is no
    # break in the return path
    own = {}
    for v in facts['vias']:
        own.setdefault(v['net'], []).append((v['x'], v['y']))
    for p in facts['pads']:
        own.setdefault(p['net'], []).append((p['x'], p['y']))
    own = {n: np.array(v, float) for n, v in own.items()}
    gnd = re.compile(S['ground'])
    split = split_layers(fill_areas(facts), rings_poly(facts.get('outline')).area or 1.0, rule['split_share']) \
        if rule.get('avoid_split') else {}
    not_gnd, on_split = {}, {}
    per_layer, per_net, runs, cross = {}, {}, [], []
    for t in tracks:
        (ax, ay), (bx, by) = t['a'], t['b']
        ln = math.hypot(bx - ax, by - ay)
        k = max(1, int(math.ceil(ln / step)))
        u = (np.arange(k) + 0.5) / k
        x = ax + (bx - ax) * u; y = ay + (by - ay) * u
        keep = np.ones(k, bool)
        for b in skip:
            keep &= ~((x >= b[0]) & (x <= b[2]) & (y >= b[1]) & (y <= b[3]))
        o = own.get(t['net'])
        if o is not None and len(o) and rule['own_margin'] > 0:
            near = ((x[:, None] - o[None, :, 0]) ** 2 + (y[:, None] - o[None, :, 1]) ** 2).min(axis=1)
            keep &= near > rule['own_margin'] ** 2
        if not keep.any():
            continue
        idx = np.nonzero(keep)[0]
        x, y = x[keep], y[keep]
        nb = neighbours(layers, t['layer'])
        sp = [L for L in nb if L in split]
        if sp:
            r = on_split.setdefault((t['net'], t['layer']), [0.0, sp, (float(x[0]), float(y[0]))]); r[0] += ln * len(x) / k
        found = {L: fills.nets_at(L, x, y) for L in nb}
        gnd_at = {L: np.array([any(isplane(n) for n in found[L][i]) for i in range(len(x))]) for L in nb}
        if both:
            ref = np.logical_and.reduce([gnd_at[L] for L in nb])
        else:
            ref = np.logical_or.reduce([gnd_at[L] for L in nb])
        d = ln / k
        if rule.get('prefer_ground'):
            g_at = np.logical_or.reduce([np.array([any(gnd.search(n) for n in found[L][i]) for i in range(len(x))]) for L in nb])
            ng = ref & ~g_at
            if ng.any():
                i0 = int(np.nonzero(ng)[0][0])
                r = not_gnd.setdefault((t['net'], t['layer']), [0.0, set(), (float(x[i0]), float(y[i0]))])
                r[0] += d * float(ng.sum())
                r[1].update(_short(n) for L in nb for i in np.nonzero(ng)[0] for n in found[L][i])
        nbad = float((~ref).sum())
        pl = per_layer.setdefault(t['layer'], [0.0, 0.0]); pl[0] += d * len(x); pl[1] += d * nbad
        pn = per_net.setdefault(t['net'], [0.0, 0.0]); pn[0] += d * len(x); pn[1] += d * nbad
        i = 0
        while i < len(x):
            if ref[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(x) and not ref[j + 1] and idx[j + 1] == idx[j] + 1:
                j += 1
            m = (i + j) // 2
            runs.append({'net': t['net'], 'layer': t['layer'], 'mm': d * (j - i + 1), 'at': (float(x[m]), float(y[m])),
                         'from': (float(x[i]), float(y[i])), 'to': (float(x[j]), float(y[j])),
                         'there': {L: sorted(_short(n) for n in found[L][m]) for L in nb}})
            i = j + 1
        # fill edges crossed on an adjacent layer
        for L in nb:
            dom = [(sorted(found[L][i]) or [None])[0] for i in range(len(x))]
            for i in range(1, len(x)):
                if dom[i] != dom[i - 1] and idx[i] == idx[i - 1] + 1:
                    others = [M for M in nb if M != L]
                    held = any(gnd_at[M][i] and gnd_at[M][i - 1] for M in others)
                    cross.append({'net': t['net'], 'layer': t['layer'], 'plane': L, 'nets': (dom[i - 1], dom[i]),
                                  'at': (float((x[i] + x[i - 1]) / 2), float((y[i] + y[i - 1]) / 2)), 'held': held,
                                  'other': others})
    # stretches that continue over segment joints count as one
    merged = []
    for r in runs:
        p = next((q for q in merged if q['net'] == r['net'] and q['layer'] == r['layer']
                  and min(math.dist(q['to'], r['from']), math.dist(q['from'], r['to'])) <= 2 * step), None)
        if p:
            p['mm'] += r['mm']; p['to'] = r['to'] if math.dist(p['to'], r['from']) <= 2 * step else p['to']
            continue
        merged.append(dict(r))
    for r in merged:
        if r['mm'] < rule['min_run']:
            continue
        others = sorted({n for L, ns in r['there'].items() for n in ns if not isplane(n)})
        if others:
            what = 'over %s (%s), not ground' % (', '.join(others), ', '.join(L for L, ns in r['there'].items()
                                                                             if any(not isplane(n) for n in ns)))
            fix = 'route it over ground, or put a stitching cap GND-%s (100 nF) next to it' % others[0]
        else:
            what = 'with no ground on %s' % ' / '.join(r['there'])
            fix = 'route it over ground, or fill the gap in the plane'
        text = '%s on %s: %.1f mm %s, near (%.2f, %.2f); %s' % (_short(r['net']), r['layer'], r['mm'], what, r['at'][0], r['at'][1], fix)
        out['reference'].append({'kind': 'unreferenced', 'net': r['net'], 'layer': r['layer'], 'mm': round(r['mm'], 2),
                                 'at': [round(r['at'][0], 2), round(r['at'][1], 2)], 'over': others, 'text': text})
        _flag(out, 'reference', sev, text, r['at'], net=r['net'], layer=r['layer'])
    seen = []
    for c in cross:
        if any(s['net'] == c['net'] and s['plane'] == c['plane'] and math.dist(s['at'], c['at']) < 0.5 for s in seen):
            continue          # one crossing seen by two segments (a corner)
        seen.append(c)
        a, b = (_short(n) if n else 'no copper' for n in c['nets'])
        rails = [_short(n) for n in c['nets'] if n and not isplane(n)]
        if c['held']:
            tail = 'the ground on %s carries the return current across' % '/'.join(c['other'])
        elif rails:
            tail = 'no ground on the other side: route around the split, or put a stitching cap GND-%s (100 nF) at the crossing' % rails[0]
        else:
            tail = 'no ground on the other side: route around the edge of the plane'
        text = '%s on %s crosses a plane edge on %s (%s | %s) at (%.2f, %.2f): %s' % (
            _short(c['net']), c['layer'], c['plane'], a, b, c['at'][0], c['at'][1], tail)
        out['reference'].append({'kind': 'crossing', 'net': c['net'], 'layer': c['layer'], 'plane': c['plane'], 'between': [a, b],
                                 'at': [round(c['at'][0], 2), round(c['at'][1], 2)], 'held': c['held'], 'text': text})
        if not c['held']:           # held crossings are listed, not flagged
            _flag(out, 'reference', sev, text, c['at'], net=c['net'], layer=c['layer'])
    gl = ground_layers(facts, S)
    good = sorted(L for L, g in gl.items() if g and L not in split and L not in [M for K in split for M in neighbours(layers, K)])
    for (n, L), (mm, over, at) in sorted(not_gnd.items()):
        if mm < rule['min_run']:
            continue
        text = '%s on %s: %.1f mm referenced to %s only, not ground: route it next to solid ground (%s)' % (
            _short(n), L, mm, ', '.join(sorted(over)), ', '.join(good) or 'no layer has solid ground next to it')
        out['reference'].append({'kind': 'not_ground', 'net': n, 'layer': L, 'mm': round(mm, 2), 'over': sorted(over), 'text': text})
        _flag(out, 'reference', 'warning', text, at, net=n, layer=L)
    for (n, L), (mm, sp, at) in sorted(on_split.items()):
        text = '%s on %s (%.1f mm): its neighbour %s is a split plane (%s); keep this class off %s: route on %s' % (
            _short(n), L, mm, '/'.join(sp), '; '.join(' | '.join(_short(x) for x in split[M]) for M in sp), L,
            ', '.join(good) or 'a layer next to solid ground')
        out['reference'].append({'kind': 'split_neighbour', 'net': n, 'layer': L, 'mm': round(mm, 2), 'split': sp, 'text': text})
        _flag(out, 'reference', sev, text, at, net=n, layer=L)
    out.setdefault('reference_layers', {})
    for L, (tot, bad) in per_layer.items():
        out['reference_layers'][L] = {'mm': round(tot, 1), 'unreferenced_mm': round(bad, 1), 'pct': round(100 * bad / tot, 1) if tot else 0.0}
    out['reference_nets'] = {n: {'mm': round(t, 1), 'unreferenced_mm': round(b, 1)} for n, (t, b) in per_net.items()}
    out['reference_ground_layers'] = ground_layers(facts, S, rule)


def split_layers(areas, board_area, share=0.05):
    """{layer: [nets]} of the layers that are split planes: two or more nets whose pours each cover at least share
    of the board. areas: {layer: {net: area}}"""
    out = {}
    for L, d in areas.items():
        big = sorted(n for n, a in d.items() if a >= share * board_area)
        if len(big) >= 2:
            out[L] = big
    return out


def fill_areas(facts):
    """{layer: {net: filled area}} from the facts (the zones as filled)"""
    out = {}
    for z in facts['zones']:
        d = out.setdefault(z['layer'], {})
        d[z['net']] = d.get(z['net'], 0.0) + rings_poly(z['fill']).area
    return out


def ground_layers(facts, S, rule=None, share=0.8):
    """signal layers with a ground plane on an adjacent layer: a neighbour whose ground fill covers at least share of the
    board. The layers a reference rule should route on"""
    planes = [re.compile(p) for p in (plane_nets(S, rule) if rule else [S['ground']])]
    board = rings_poly(facts.get('outline')).area or 1.0
    cover = {}
    for z in facts['zones']:
        if any(p.search(z['net']) for p in planes):
            cover[z['layer']] = cover.get(z['layer'], 0.0) + rings_poly(z['fill']).area
    solid = {L for L, a in cover.items() if a >= share * board}
    return {L: sorted(set(neighbours(facts['layers'], L)) & solid) for L in facts['layers'] if L not in solid}


def _part_boxes(facts):
    return {f['ref']: f['bbox'] for f in facts['footprints']}


def check_fence(facts, S, cls, out):
    """RF track length with no ground via within reach (from the track's edge), outside the RF parts' own outlines"""
    import shapely
    F = S['fence']
    sel = Sel(F.get('classes') or [S['rf_classes']], F.get('nets') or [])
    gnd = re.compile(F.get('net') or S['ground'])
    gv = [(v['x'], v['y']) for v in facts['vias'] if gnd.search(v['net'] or '')]
    gv += [(p['x'], p['y']) for p in facts['pads'] if p['through'] and gnd.search(p['net'] or '')]
    G = np.array(gv, float).reshape(-1, 2)
    boxes = []
    if F.get('skip_parts', True):
        rf_refs = {p['ref'] for p in facts['pads'] if p['net'] and sel(p['net'], cls(p['net']))}
        boxes = [b for r, b in _part_boxes(facts).items() if r in rf_refs]
    per = {}
    step = F['pitch'] / 2
    for t in facts['tracks']:
        if not sel(t['net'], cls(t['net'])):
            continue
        (ax, ay), (bx, by) = t['a'], t['b']
        ln = math.hypot(bx - ax, by - ay)
        k = max(1, int(math.ceil(ln / step)))
        u = (np.arange(k) + 0.5) / k
        x = ax + (bx - ax) * u; y = ay + (by - ay) * u
        keep = np.ones(k, bool)
        for b in boxes:
            keep &= ~((x >= b[0]) & (x <= b[2]) & (y >= b[1]) & (y <= b[3]))
        x, y = x[keep], y[keep]
        if not len(x):
            continue
        reach = F['reach'] + t['w'] / 2
        if len(G):
            d = np.sqrt(((x[:, None] - G[None, :, 0]) ** 2 + (y[:, None] - G[None, :, 1]) ** 2).min(axis=1))
            bare = d > reach
        else:
            bare = np.ones(len(x), bool)
        e = per.setdefault(t['net'], {'mm': 0.0, 'bare_mm': 0.0, 'layers': set(), 'at': None})
        e['mm'] += ln / k * len(x); e['bare_mm'] += ln / k * float(bare.sum()); e['layers'].add(t['layer'])
        if bare.any() and e['at'] is None:
            i = int(np.nonzero(bare)[0][0]); e['at'] = (float(x[i]), float(y[i]))
    for n, e in sorted(per.items()):
        rec = {'net': n, 'class': cls(n), 'mm': round(e['mm'], 2), 'bare_mm': round(e['bare_mm'], 2), 'layers': sorted(e['layers'])}
        out['fence'].append(rec)
        if e['bare_mm'] >= F['min_len']:
            _flag(out, 'fence', 'error', '%s (class %s): %.1f of %.1f mm of track has no ground via within %.1f mm (fence pitch '
                  '%.1f mm): pcb-router fence adds them' % (_short(n), cls(n), e['bare_mm'], e['mm'], F['reach'], F['pitch']),
                  e['at'], net=n)


def check_groups(facts, S, cls, out):
    shapely, Polygon, LineString, Point, sbox, unary_union = _shp()
    from shapely.ops import nearest_points
    Gc = S['groups']
    gnd = re.compile(S['ground'])
    geo = {}
    for name, g in Gc['sets'].items():
        rx = [re.compile(r) for r in _list(g.get('refs'))]
        nx = Sel(g.get('classes') or [], g.get('nets') or [])
        items = []
        for p in facts['pads']:
            if any(r.fullmatch(p['ref']) for r in rx) and not gnd.search(p['net'] or ''):
                items.append(sbox(*p['bbox']))
        for t in facts['tracks']:
            if not nx.empty and nx(t['net'], cls(t['net'])):
                items.append(LineString([t['a'], t['b']]).buffer(t['w'] / 2) if t['a'] != t['b'] else Point(t['a']).buffer(t['w'] / 2))
        geo[name] = unary_union(items)
    vias = [Point(v['x'], v['y']) for v in facts['vias'] if gnd.search(v['net'] or '')]
    names = sorted(geo)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if geo[a].is_empty or geo[b].is_empty:
                continue
            gap = geo[a].distance(geo[b])
            pa, pb = nearest_points(geo[a], geo[b])
            mid = ((pa.x + pb.x) / 2, (pa.y + pb.y) / 2)
            # ground vias in the strip between the two sets, near the closest approach
            strip = LineString([pa, pb]).buffer(max(Gc['via_reach'], gap / 2))
            nv = sum(1 for v in vias if strip.contains(v)) if gap > 0 else 0
            rec = {'a': a, 'b': b, 'gap_mm': round(gap, 2), 'at': [round(mid[0], 2), round(mid[1], 2)], 'ground_vias_between': nv,
                   'min_gap': Gc['min_gap']}
            out['groups'].append(rec)
            if gap < Gc['min_gap']:
                _flag(out, 'groups', 'error' if nv == 0 else 'warning',
                      '%s and %s are %.1f mm apart at (%.1f, %.1f) (minimum %.1f mm); %s' % (
                          a, b, gap, mid[0], mid[1], Gc['min_gap'],
                          'nothing between them: move them apart or put a ground via fence (or a shield wall) in the gap' if nv == 0
                          else '%d ground via(s) between them: check that they form a fence across the whole gap' % nv), mid)


def effective_connection(pad, fp_conn, zone_conn):
    """KiCad's rule: the pad's own setting, else its footprint's, else the zone's"""
    for v in (pad, fp_conn):
        if v is not None and v >= 0:
            return v
    return zone_conn


def _holds(z, x, y):
    if '_g' not in z:
        z['_g'] = rings_poly(z['outline'])
    from shapely.geometry import Point
    return z['_g'].covers(Point(x, y))


def check_pads(facts, S, cls, out):
    want = {'solid': 2, 'thermal': 1}.get(S['pads'].get('want', 'solid'), 2)
    sel = Sel(S['pads'].get('classes') or [S['rf_classes']], S['pads'].get('nets') or [])
    gnd = re.compile(S['ground'])
    rf_refs = {p['ref'] for p in facts['pads'] if p['net'] and sel(p['net'], cls(p['net']))}
    fpc = {f['ref']: f.get('zone_connection', -1) for f in facts['footprints']}
    zones = {}
    for z in facts['zones']:
        zones.setdefault((z['net'], z['layer']), []).append(z)
    bad = {}
    n = 0
    for p in facts['pads']:
        if p['ref'] not in rf_refs or not gnd.search(p['net'] or ''):
            continue
        # per layer, the zone of the pad's net that holds it (the highest priority): KiCad uses its setting
        zs = []
        for L in p['layers']:
            at = [z for z in zones.get((p['net'], L), []) if _holds(z, p['x'], p['y'])]
            if at:
                zs.append(max(at, key=lambda z: z['priority']))
        if not zs:
            continue
        n += 1
        es = {effective_connection(p.get('zone_connection', -1), fpc.get(p['ref'], -1), z['pad_connection']) for z in zs}
        e = next((x for x in sorted(es) if x != want), want)
        if e != want:
            bad.setdefault(p['ref'], []).append((p['n'], ZC.get(e, str(e))))
    out['pads'] = {'checked': n, 'parts': sorted(rf_refs), 'bad': {r: v for r, v in sorted(bad.items())}}
    for r, v in sorted(bad.items()):
        _flag(out, 'pads', 'error', 'RF part %s: ground pad(s) %s connect %s, not %s: set the footprint\'s zone connection to solid' % (
            r, ', '.join(p for p, _ in v), v[0][1], ZC[want]), ref=r)


def report_lines(res, max_lines=40):
    """the Layout rules section of report.md / the CLI"""
    fl = sorted(res['flags'], key=lambda f: (f['severity'] != 'error', f['rule']))
    L = []
    cnt = {}
    for f in fl:
        cnt[f['rule']] = cnt.get(f['rule'], 0) + 1
    L.append('Layout rules: %s.' % (', '.join('%s %d' % kv for kv in sorted(cnt.items())) if cnt else 'nothing flagged'))
    if res.get('reference_layers'):
        L.append('Reference plane, per layer (track of the reference nets with no ground fill next to it): ' + ', '.join(
            '%s %.1f/%.1f mm (%.0f %%)' % (k, v['unreferenced_mm'], v['mm'], v['pct']) for k, v in sorted(res['reference_layers'].items())))
    cr = [x for x in res.get('reference', []) if x.get('kind') == 'crossing']
    if cr:
        L.append('Plane edges crossed by the reference nets on an adjacent layer: %d, %d of them with ground on the other '
                 'side (listed in --json, not flagged).' % (len(cr), sum(1 for x in cr if x['held'])))
    if res.get('reference_ground_layers') is not None:
        good = [k for k, v in res['reference_ground_layers'].items() if v]
        L.append('Signal layers next to a solid ground plane: %s' % (', '.join('%s (%s)' % (k, '/'.join(res['reference_ground_layers'][k])) for k in good) or 'none'))
    if isinstance(res.get('pads'), dict) and res['pads'].get('checked'):
        L.append('RF ground pads checked: %d on %d parts, %d part(s) not solid.' % (res['pads']['checked'], len(res['pads']['parts']), len(res['pads']['bad'])))
    sk = res.get('silk')
    if sk:
        L.append('Silkscreen: %d texts, %d off the board edge, %d over mask openings, %d over other silkscreen, %d too small; '
                 'unlabelled user-facing parts: %s' % (sk['texts'], sk['cropped'], sk['over_mask'], sk.get('overlap', 0), sk['small'],
                                                       ', '.join(sk['unlabelled']) or 'none'))
    cy = res.get('courtyard')
    if cy:
        L.append('Courtyards: %d overlap(s)%s%s' % (len(cy['overlaps']), ', %d closer than the minimum gap' % len(cy['close'])
                                                     if cy['close'] else '', ', %d part(s) without one' % len(cy['missing'])
                                                     if cy['missing'] else ''))
    mt = res.get('mating')
    if mt and mt['connectors']:
        L.append('Mating clearance around %s: %d tall part(s) too close, %d of unknown height' % (
            ', '.join(mt['connectors']), len(mt['tall']), len(mt['unknown'])))
    if res.get('diff_pairs'):
        L.append('Diff pairs: %d checked; skew (mm) / uncoupled (mm): %s' % (len(res['diff_pairs']), ', '.join(
            '%s %.2f/%.1f' % (_short(x['p']).rstrip('_P+'), x['skew'], x['uncoupled']) for x in res['diff_pairs'][:12])))
    sl = res.get('slivers')
    if sl and sl.get('layers'):
        bad = {k: v for k, v in sl['layers'].items() if v['small'] or v['single']}
        L.append('Pour pieces: %s' % (', '.join('%s %d (%d small, %d on one via)' % (k, v['pieces'], v['small'], v['single'])
                                                for k, v in sorted(bad.items())) or 'none too small'))
    vp = res.get('via_in_pad')
    if vp:
        L.append('Vias in pads: %d (%s); %d part(s) where a dog-bone would do; fab: %s' % (
            vp['total'], ', '.join('%s %d' % kv for kv in sorted(vp['ok'].items())) or 'none needed', len(vp['bad']), vp.get('fab', '-')))
    if res.get('via_pad') is not None:
        L.append('Vias closer than the preferred gap to a pad of another net: %d' % len(res['via_pad']))
    if res.get('geometry'):
        L.append('Track geometry: %s' % ', '.join('%s %d' % kv for kv in res['geometry'].items()))
    from .quality import IMPACTS, IMPACT_NAMES, impact
    by = {k: [f for f in fl if impact(f) == k] for k in IMPACTS}
    L.append('By impact: %s.' % ', '.join('%s %d' % (IMPACT_NAMES[k].lower(), len(v)) for k, v in by.items()))
    left = max_lines
    for k in IMPACTS:
        if not by[k]:
            continue
        L += ['', '%s (%d):' % (IMPACT_NAMES[k], len(by[k]))]
        n = max(min(len(by[k]), left), min(len(by[k]), 10))
        for f in by[k][:n]:
            L.append('- %s[%s] %s' % ('' if f['severity'] == 'error' else '(warning) ', f['rule'], f['text']))
        if len(by[k]) > n:
            L.append('- ... %d more (pcb-router layout-check --json)' % (len(by[k]) - n))
        left = max(0, left - n)
    return L


# --- the routing side ----------------------------------------------------------------------------------------------
# From the extract (board.json: zone outlines, rule areas, pads, copper per layer), what each net of a stage may not
# use (hard) or pays extra for (soft), per layer: [(layers, geometry, cost or None)]. Router.set_net_rules turns the
# geometries into grid masks (shared by nets with the same rules).

def _board_zone_geoms(board, layer):
    """[(net, priority, geometry)] of the copper zones on a layer (their outlines)"""
    return [(z['net'], z.get('priority', 0), rings_poly(z['pts'])) for z in board.get('zones', []) if layer in z['layers']]


def referenced_area(board, layer, planes):
    """the part of a layer's area with a plane-net zone (by outline, less higher-priority zones of other nets) on it"""
    _, _, _, _, _, unary_union = _shp()
    zs = _board_zone_geoms(board, layer)
    out = []
    for n, pr, g in zs:
        if any(p.search(n) for p in planes):
            over = [h for m, q, h in zs if q > pr and not any(p.search(m) for p in planes)]
            out.append(g.difference(unary_union(over)) if over else g)
    return unary_union(out) if out else None


def reference_areas(facts, cfg, netclass, nets):
    """{net: {layer: geometry}}: for each net of a reference rule (require or prefer), the area of each layer that
    has plane fill next to it (either adjacent layer, or both with need "both"), from the zone fills of facts as
    check_reference sees them. A tidy-up step that moves a track compares how much of it lies outside"""
    S = settings(cfg)
    if S is None or not facts.get('zones'):
        return {}
    _, _, _, _, _, unary_union = _shp()
    stack = facts['layers']
    fills = {}
    for z in facts['zones']:
        fills.setdefault(z['layer'], []).append((z['net'], rings_poly(z['fill'])))
    out = {}
    for rule in S['reference']:
        if rule['mode'] not in ('require', 'prefer'):
            continue
        sel = Sel(rule['classes'], rule['nets'])
        mine = [n for n in nets if sel(n, netclass(n))]
        if not mine:
            continue
        planes = [re.compile(p) for p in plane_nets(S, rule)]
        ok = {}
        for L in stack:
            refs = []
            for M in neighbours(stack, L):
                gs = [g for n, g in fills.get(M, []) if any(p.search(n) for p in planes)]
                refs.append(unary_union(gs) if gs else None)
            if rule.get('need', 'either') == 'both':
                g = None if any(r is None for r in refs) or not refs else refs[0]
                for r in refs[1:]:
                    g = g.intersection(r) if g is not None else None
            else:
                rs = [r for r in refs if r is not None]
                g = unary_union(rs) if rs else None
            ok[L] = g
        for n in mine:
            out.setdefault(n, ok)
    return out


def router_rules(cfg, board, netclass, nets, layers, width=None):
    """{net: [(layers, geometry, cost)]}: cost None for a hard keep-out. netclass(net) -> class name, width(net) -> its
    track width (the areas grow by half of it, so the copper keeps out, not only the centreline). layers: the
    stage's routing layers; board['layers']: the whole stack"""
    grown = {}

    def grow(G, n):
        h = round((width(n) if width else 0.1) / 2 + 0.01, 3)
        k = (id(G), h)
        if k not in grown:
            grown[k] = (G, G.buffer(h, 8))      # G kept alive: its id stays unique while the cache lives
        return grown[k][1]
    S = settings(cfg)
    if S is None:
        return {}
    _, Polygon, LineString, Point, sbox, unary_union = _shp()
    stack = board['layers']
    pads_of = {}
    for p in board.get('pads', []):
        pads_of.setdefault(p['net'], []).append((p['x'], p['y']))
    gnd = re.compile(S['ground'])
    out = {}
    rule_areas = [{'name': k.get('name'), 'pts': k['pts']} for k in board.get('keepouts', [])]
    for r in S['regions']:
        G = region_geom(r, rule_areas)
        ok = region_allowed(S, r)
        lays = [L for L in (r['layers'] or layers) if L in layers]
        hard = r['mode'] == 'keepout'
        for n in nets:
            if ok(n, netclass(n)):
                continue
            # a net with a pad inside has to go in (layout-check names the part): it pays for every cell instead, so
            # it takes the shortest way to that pad and runs nowhere else in the region
            inside = any(G.contains(Point(x, y)) for x, y in pads_of.get(n, []))
            out.setdefault(n, []).append((tuple(lays), grow(G, n), r['cost'] if inside or not hard else None))
    outline = rings_poly(board.get('outline'))
    for rule in S['reference']:
        if rule['mode'] not in ('require', 'prefer'):
            continue
        sel = Sel(rule['classes'], rule['nets'])
        mine = [n for n in nets if sel(n, netclass(n))]
        if not mine:
            continue
        planes = [re.compile(p) for p in plane_nets(S, rule)]
        skip = unary_union([sbox(*b) for b in _skip_boxes({'footprints': [
            {'ref': f['ref'], 'bbox': f['crtyd'] or [f['x'] - 0.5, f['y'] - 0.5, f['x'] + 0.5, f['y'] + 0.5]}
            for f in board.get('footprints', [])]}, rule['skip_parts'], rule['skip_margin'])] or [Polygon()])
        bad = {}
        for L in layers:
            refs = [referenced_area(board, M, planes) for M in neighbours(stack, L)]
            refs = [g for g in refs if g is not None]
            if rule.get('need', 'either') == 'both':
                ok_area = refs[0] if len(refs) == len(neighbours(stack, L)) and refs else None
                for g in refs[1:]:
                    ok_area = ok_area.intersection(g)
            else:
                ok_area = unary_union(refs) if refs else None
            area = outline if ok_area is None else outline.difference(ok_area)
            bad[L] = area.difference(skip)
        cost = None if rule['mode'] == 'require' else rule['cost']
        avoid = []
        if rule.get('avoid_split'):
            areas = {}
            for z in board.get('zones', []):
                for M in z['layers']:
                    d = areas.setdefault(M, {}); d[z['net']] = d.get(z['net'], 0.0) + rings_poly(z['pts']).area
            sp = split_layers(areas, outline.area or 1.0, rule['split_share'])
            avoid = [L for L in layers if any(M in sp for M in neighbours(stack, L))]
            if len(avoid) >= len(layers):
                avoid = []            # every layer has a split neighbour: nothing to prefer
        gbad = {}
        if rule.get('prefer_ground'):
            gp = [gnd]
            for L in layers:
                refs = [referenced_area(board, M, gp) for M in neighbours(stack, L)]
                refs = [g for g in refs if g is not None]
                gbad[L] = (outline.difference(unary_union(refs)) if refs else outline).difference(bad[L]).difference(skip)
        for n in mine:
            own = unary_union([Point(x, y).buffer(max(rule['own_margin'], 0.5) + 0.5) for x, y in pads_of.get(n, [])] or [Polygon()])
            for L in avoid:             # (the net's own pads keep their way out)
                out.setdefault(n, []).append(((L,), outline.difference(own), cost))
            for L, g in gbad.items():
                g = grow(g, n).difference(own)
                if not g.is_empty:
                    out.setdefault(n, []).append(((L,), g, rule['cost']))
            for L in layers:
                g = grow(bad[L], n).difference(own)
                if not g.is_empty:
                    out.setdefault(n, []).append(((L,), g, cost))
    F = S['fence']
    if F and F.get('reserve', True):
        # room for the fence: other nets keep out of a strip along the RF copper already on the board, on every layer
        # (the fence vias go through all of them)
        sel = Sel(F.get('classes') or [S['rf_classes']], F.get('nets') or [])
        via = (cfg or {}).get('via') or [0.35, 0.2]
        gap = F.get('gap', 0.25)
        strips = []
        for L in stack:
            for s in board['shapes'].get(L, []):
                if s['k'] == 'seg' and sel(s['net'], netclass(s['net'])):
                    strips.append(LineString([s['a'], s['b']]).buffer(s['r'] + gap + via[0] + 0.1)
                                  if s['a'] != s['b'] else Point(s['a']).buffer(s['r'] + gap + via[0] + 0.1))
        if strips:
            G = unary_union(strips)
            for n in nets:
                if sel(n, netclass(n)) or gnd.search(n):
                    continue
                inside = any(G.contains(Point(x, y)) for x, y in pads_of.get(n, []))
                out.setdefault(n, []).append((tuple(layers), G, F.get('cost', 20.0) if inside else None))
    return out
