# detect.py : recognise what a board needs: area-array parts (BGA) and how deep their signal pins sit,
# buses between two parts (direct or through series parts), and swappable I/O banks (FPGA).
import math, re, collections
import numpy as np

SERIES = r'^(R|FB|L)\d'                # 2-pin series parts a bus may pass through (config: series_refs)
CONNECTOR = r'^(J|P|CN|TP|X)\d'        # connectors and test points (config: connector_refs)
PASSIVE = r'^(R|C|L|FB|D|LED|TP)\d'    # never a bus end (config: passive_refs)


from .nets import is_supply as power_net, learn as _learn     # a supply with no zone is still not a bus net
from . import library


def pads_by_ref(board):
    out = collections.defaultdict(list)
    for p in board['pads']:
        out[p['ref']].append(p)
    return out


def area_array(pads, min_pads=16, max_pitch=1.3, force=False):
    """grid fit of a part's SMD pads: (pitch, nx, ny, fill) or None. An area array either fills at least
    0.45 of its pitch grid (a BGA, also a checkerboard: its pitch is the diagonal), or has a second row of pads
    one row in from its outline on 3 sides or 4 (a staggered dual-row part like the aQFN, a BGA with an empty
    center). force: a grid fit for any part with 2 SMD pads or more (the config's parts.<ref>.area_array)"""
    smd = [p for p in pads if not p['th']]
    if len(smd) < (2 if force else min_pads):
        return None
    xy = np.array([(p['x'], p['y']) for p in smd])
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1]); d[d < 1e-6] = 9e9
    pitch = float(np.median(d.min(axis=1)))
    if not force and (pitch > max_pitch or pitch < 0.3):
        return None
    nx = len(np.unique(np.round(xy[:, 0] / (pitch / 4))))
    ny = len(np.unique(np.round(xy[:, 1] / (pitch / 4))))
    span = (np.ptp(xy[:, 0]) / pitch + 1) * (np.ptp(xy[:, 1]) / pitch + 1)
    fill = len(smd) / max(span, 1)
    if force:
        return pitch, nx, ny, fill
    if nx < 4 or ny < 4:
        return None         # one or two lines of pads: a connector, a header, an SOIC
    if fill < 0.45 and not two_rows_deep(xy, pitch):
        return None         # QFN/QFP rows (one line of pads per side) do not fill the area
    return pitch, nx, ny, fill


def two_rows_deep(xy, pitch, share=0.5, min_pads=8):
    """a second row of pads about one pitch in from the outline, with at least `share` as many pads as the
    outer row and on at least 3 of the 4 sides: a staggered dual-row part (aQFN) or a BGA with few rows.
    A QFN or QFP has one row per side; its exposed pad and a module's center pads sit deeper. Measured in the
    part's own frame: the pads turned so their nearest neighbors lie along the axes (a part placed at 45 degrees)"""
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1]); d[d < 1e-6] = 9e9
    v = xy[d.argmin(axis=1)] - xy
    a4 = 4 * np.arctan2(v[:, 1], v[:, 0])           # directions modulo 90 degrees
    t = -np.arctan2(np.sin(a4).sum(), np.cos(a4).sum()) / 4
    if abs(t) > 1e-3:
        c, s_ = np.cos(t), np.sin(t)
        xy = xy @ np.array([[c, s_], [-s_, c]])
    x0, y0 = xy.min(axis=0); x1, y1 = xy.max(axis=0)
    edge = np.stack([xy[:, 0] - x0, x1 - xy[:, 0], xy[:, 1] - y0, y1 - xy[:, 1]], axis=1)
    depth = edge.min(axis=1)
    outer = depth < 0.25 * pitch
    second = (depth >= 0.5 * pitch) & (depth <= 1.25 * pitch)
    if second.sum() < max(min_pads, share * outer.sum()):
        return False
    sides = {int(k) for k in edge[second].argmin(axis=1)}
    return len(sides) >= 3


def row_pitch(pads):
    """the step from one row of pads to the next: the pitch, or for a checkerboard (nearest pads on the
    diagonal) the pitch over sqrt 2"""
    xy = np.array([(p['x'], p['y']) for p in pads])
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1]); d[d < 1e-6] = 9e9
    k = d.argmin(axis=1)
    v = np.abs(xy[k] - xy)
    lo, hi = v.min(axis=1), v.max(axis=1)
    diag = np.median(lo / np.maximum(hi, 1e-9)) > 0.8
    return float(np.median(hi)) if diag else float(np.median(d.min(axis=1))), bool(diag)


def ring(p, bbox, pitch):
    x0, y0, x1, y1 = bbox
    return int(round(min(p['x'] - x0, x1 - p['x'], p['y'] - y0, y1 - p['y']) / pitch)) + 1


def bgas(board, min_pads=16, cfg=None):
    """area-array parts with escape needs: [{ref, pitch, rings, signal pins per ring, recommended escape}].
    The escape: by pitch, then the footprint's entry in the pin-name library, then the part's escape in cfg"""
    _learn(board)
    fpid = {f['ref']: f.get('fpid') for f in board.get('footprints', [])}
    byref = pads_by_ref(board); npads = collections.Counter(p['net'] for p in board['pads'])
    out = []
    parts = (cfg or {}).get('parts') or {}
    for ref, ps in sorted(byref.items()):
        force = (parts.get(ref) or {}).get('area_array')
        if force is False:
            continue
        a = area_array(ps, min_pads, force=force is True)
        if not a:
            continue
        pitch, nx, ny, fill = a
        smd = [p for p in ps if not p['th']]
        rp, stag = row_pitch(smd)
        bb = (min(p['x'] for p in smd), min(p['y'] for p in smd), max(p['x'] for p in smd), max(p['y'] for p in smd))
        per = collections.Counter()
        for p in smd:
            if not power_net(p['net']) and npads[p['net']] > 1:
                per[ring(p, bb, rp)] += 1
        deep = max(per) if per else 0
        esc = {'via_in_pad': pitch <= 0.65, 'dogbone': 'diag', 'min_ring': 2}
        fp = library.footprint(fpid.get(ref), ref, cfg)
        esc.update((fp or {}).get('escape') or {})
        pe = (((cfg or {}).get('parts') or {}).get(ref) or {}).get('escape') or {}
        esc.update({k: v for k, v in pe.items() if k in ('via_in_pad', 'dogbone')})
        out.append({'ref': ref, 'pitch': round(pitch, 3), 'cols': nx, 'rows': ny, 'side': smd[0]['side'],
                    'signal_pins_per_ring': dict(sorted(per.items())), 'deepest_signal_ring': deep,
                    'needs_escape': deep >= 2, 'footprint': fpid.get(ref), **({'checkerboard': True} if stag else {}),
                    'family': library.pin_rules(ref, ps, cfg)['family'], 'escape': esc})
    return out


def series_map(board, series=SERIES):
    """2-pin series parts: ref -> (net a, net b)"""
    out = {}
    for ref, ps in pads_by_ref(board).items():
        if re.match(series, ref) and len(ps) == 2 and not any(power_net(p['net']) for p in ps):
            out[ref] = (ps[0]['net'], ps[1]['net'])
    return out


def net_parts(board):
    out = collections.defaultdict(set)
    for p in board['pads']:
        if p['net']:
            out[p['net']].add(p['ref'])
    return out


def bus_nets(board, a, b, series=SERIES):
    """nets from part a to part b, directly or through one series part (both nets of the series part)"""
    _learn(board)
    np_ = net_parts(board); sm = series_map(board, series)
    out = set()
    for n, refs in np_.items():
        if power_net(n):
            continue
        if a in refs and b in refs:
            out.add(n)
    for ref, (n1, n2) in sm.items():
        for x, y in ((n1, n2), (n2, n1)):
            if a in np_[x] and b in np_[y]:
                out |= {x, y}
    return sorted(out)


def buses(board, min_nets=6, series=SERIES, passive=PASSIVE):
    """pairs of non-passive parts joined by many signal nets: [{a, b, nets}] (largest first)"""
    _learn(board)
    sm = series_map(board, series); np_ = net_parts(board)
    passive = re.compile(passive)
    cnt = collections.Counter()
    for n, refs in np_.items():
        if power_net(n):
            continue
        act = sorted(r for r in refs if not passive.match(r))
        for i in range(len(act)):
            for j in range(i + 1, len(act)):
                cnt[(act[i], act[j])] += 1
    for ref, (n1, n2) in sm.items():
        for x, y in ((n1, n2),):
            for ra in np_[x]:
                for rb in np_[y]:
                    if ra != rb and not passive.match(ra) and not passive.match(rb):
                        cnt[tuple(sorted((ra, rb)))] += 1
    out = []
    for (a, b), k in cnt.most_common():
        if k >= min_nets:
            out.append({'a': a, 'b': b, 'nets': bus_nets(board, a, b, series)})
    return out


def banks(board, ref, pat=None, cfg=None):
    """swappable I/O banks of a part from its pin functions: {bank: [pins]}. pat: regex whose group 1 is the
    bank; default from the pin-name library (the part's family) and the config's pins"""
    if pat is None:
        pat = library.pin_rules(ref, [p for p in board['pads'] if p['ref'] == ref], cfg)['bank']
        if not pat:
            return {}
    out = collections.defaultdict(list)
    for p in board['pads']:
        if p['ref'] == ref:
            m = re.search(pat, p.get('fn') or '')
            if m:
                out[m.group(1)].append(p['n'])
    return dict(out)


def facts(board, bank_pat=None, cfg=None):
    """what a person or an LLM needs to write the config: the copper layers, the BGAs with their banks
    (pin, pin function, current net), the buses, and per BGA which other parts its signal nets reach"""
    cfg = cfg or {}
    np_ = net_parts(board); sm = series_map(board, cfg.get('series_refs', SERIES))
    out = {'copper_layers': board['layers'], 'bgas': [], 'buses': []}
    for b in bgas(board, cfg=cfg):
        ref = b['ref']
        pins = [p for p in board['pads'] if p['ref'] == ref]
        rules = library.pin_rules(ref, pins, cfg)
        pat = bank_pat or rules['bank']
        bk = {}
        for p in pins:
            m = re.search(pat, p.get('fn') or '') if pat else None
            if m:
                bk.setdefault(m.group(1), []).append({'pin': p['n'], 'fn': p['fn'], 'net': p['net']})
        peers = collections.Counter()
        for p in pins:
            if power_net(p['net']):
                continue
            for r in np_[p['net']] - {ref}:
                peers[r] += 1
        out['bgas'].append(dict(b, banks=bk, bank_pattern=pat, clock_pattern=rules['clock'],
                                reaches={r: k for r, k in peers.most_common(25)}))
    for x in buses(board, series=cfg.get('series_refs', SERIES), passive=cfg.get('passive_refs', PASSIVE)):
        out['buses'].append({'between': [x['a'], x['b']], 'nets': x['nets']})
    return out


def plane_layers(board, cover=0.4):
    """inner copper layers that are planes: zones with a net cover at least `cover` of the board"""
    x0, y0, x1, y1 = board['edge']; area = max((x1 - x0) * (y1 - y0), 1e-9)
    tot = {}
    for z in board.get('zones', []):
        if not z.get('net'):
            continue
        for pts in z['pts']:
            a = abs(sum(pts[k][0] * pts[k - 1][1] - pts[k - 1][0] * pts[k][1] for k in range(len(pts)))) / 2
            for L in z['layers']:
                tot[L] = tot.get(L, 0.0) + a
    return [L for L in board['layers'][1:-1] if tot.get(L, 0.0) >= cover * area]


def plan(board, inner=None, cfg=None):
    """a starter intent config: a bus per pair of parts with many nets (at least one a BGA), the banks
    the bus uses on the side with I/O banks flexible, clock nets only on clock-capable pins"""
    _learn(board)
    cfg0 = cfg or {}
    bg = {b['ref']: b for b in bgas(board, cfg=cfg0)}
    cu = board['layers']
    if not inner:       # inner signal layers: the ones that are not planes
        pl = set(plane_layers(board))
        inner = [L for L in cu[1:-1] if L not in pl] or cu[1:-1]
    cfg = {'version': 1, 'layers': {'signal': [cu[0]] + list(inner) + [cu[-1]], 'bus': list(inner)}, 'via': [0.35, 0.2],
           'parts': {}, 'buses': [], 'fanout': 'auto', 'finish': {'rounds': 3}}
    used = set()
    for bus in buses(board, series=cfg0.get('series_refs', SERIES), passive=cfg0.get('passive_refs', PASSIVE)):
        a, b = bus['a'], bus['b']
        if (a not in bg and b not in bg) or {a, b} & used:
            continue
        used |= {a, b}
        name = 'bus_%s_%s' % (a, b)
        cfg['buses'].append({'name': name, 'between': [a, b]})
        for r in (a, b):
            if r in bg:
                cfg['parts'].setdefault(r, {'escape': {'via_in_pad': bg[r]['escape']['via_in_pad'], 'dogbone': 'diag'}})
        side = next((r for r in (a, b) if banks(board, r, cfg=cfg0)), None)
        if side:
            bnets = set(bus['nets'])
            rules = library.pin_rules(side, [p for p in board['pads'] if p['ref'] == side], cfg0)
            bre = re.compile(rules['bank'])
            used_banks = sorted({bre.search(p['fn']).group(1) for p in board['pads']
                                 if p['ref'] == side and p['net'] in bnets and bre.search(p.get('fn') or '')})
            for bk in used_banks:
                cfg['parts'][side].setdefault('flexible', []).append(
                    {'name': '%s_bank%s' % (side, bk), 'pins': library.bank_regex(rules['bank'], bk), 'nets': ['bus:' + name],
                     'fixed': [], 'allow': {'CLK': rules['clock']} if rules['clock'] else {}})
    for r in bg:
        cfg['parts'].setdefault(r, {'escape': {'via_in_pad': bg[r]['escape']['via_in_pad'], 'dogbone': 'diag'}})
    return cfg
