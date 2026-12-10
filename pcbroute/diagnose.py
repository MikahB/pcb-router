# diagnose.py : why is a net still unconnected after the last round? Each net is tried again on the
# final board, step by step, and the first step that lets it through names the reason:
#   routes alone      -> it lost to congestion (more iterations or seeds, or route it in a stage of its own)
#   + loose copper    -> copper of other nets is in the way: copper this run added (when the input board is
#                        known), or loose copper without a board id (unblock may rip it)
#   + small parts     -> parts in the way that could not move (no room, or not movable)
#   sealed pad        -> nothing helps because a pad of the net has no room to leave it with the net's width and
#                        clearance: the pads around it are too close (a fine-pitch part; `neckdown` frees it)
#   nothing helps     -> walled in by protected or locked copper, large parts, zones or its own layer/via limits
#   excluded          -> not tried: finish.nets.exclude leaves it to the user
# A net of a differential pair whose P and N swap sides between the ends is named first (pair crossover): routed as
# two nets they must cross, so one of them is boxed in by the other whatever else moves.
# One PNG per net shows its pieces, the path found and what is in the way.
import os
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MPoly, Circle
from .stage import Ctx, log
from .unblock import prep, soft_costs, blockers, path_points, shape_bbox

LCOL = ['#c0392b', '#2980b9', '#27ae60', '#8e44ad', '#d35400', '#16a085', '#7f8c8d', '#2c3e50']


def _route(ctx, net):
    prep(ctx)
    return ctx.r.route_net(net, ctx.terms(net), 0.0)


def _short(n):
    return n.split('/')[-1] or n


def input_copper_ids(board_json):
    """ids of the tracks, vias and holes on the board the run started from (its extracted json)"""
    import json
    try:
        b = json.load(open(board_json))
    except (OSError, ValueError, TypeError):
        return None
    return sorted({sh['id'] for L, ss in b.get('shapes', {}).items() for sh in ss if sh['k'] != 'poly' and sh.get('id')})


def sealed_pads(ctx, net, terms):
    """pads of net that a track of the net's width and clearance can't leave in ctx: from the pad, the free cells
    (8-connected, on any of its layers) never reach past the pad's own copper. Returns ['REF.N', ...]"""
    import numpy as np
    from scipy.ndimage import label
    r = ctx.r; m = ctx.m; G = m.FG
    fb = r.fb(net)
    polys = {}
    for L, ss in ctx.board['shapes'].items():
        for s in ss:
            if s['k'] == 'poly' and s.get('net') == net and s.get('ref'):
                polys.setdefault(s['ref'], []).append(s)
    pads = [q for q in ctx.board['pads'] if q['net'] == net]
    out = []
    for t in terms:
        pts = [(L, x, y) for (L, x, y) in t if L in r.layers]
        if not pts or not pads:
            continue
        L0, x0, y0 = pts[0]
        p = min(pads, key=lambda q: (q['x'] - x0) ** 2 + (q['y'] - y0) ** 2)
        xs = [x for _, x, _ in pts]; ys = [y for _, _, y in pts]
        for s in polys.get('%s.%s' % (p['ref'], p['n']), []):
            xs += [v[0] for v in s['pts']]; ys += [v[1] for v in s['pts']]
        bx0, by0, bx1, by1 = min(xs) - 2 * G, min(ys) - 2 * G, max(xs) + 2 * G, max(ys) + 2 * G
        (j0, i0), (j1, i1) = m.fi(bx0, by0), m.fi(bx1, by1)
        pad_ = 6         # cells of room around the pad's box: reaching any of them means the track gets out
        J0, I0 = max(0, j0 - pad_), max(0, i0 - pad_)
        J1, I1 = min(fb.shape[1] - 1, j1 + pad_), min(fb.shape[2] - 1, i1 + pad_)
        leaves = False
        for L, x, y in pts:
            li = r.layers.index(L)
            win = fb[li, J0:J1 + 1, I0:I1 + 1]
            lab, _ = label(win, structure=np.ones((3, 3), bool))
            j, i = m.fi(x, y)
            if not (J0 <= j <= J1 and I0 <= i <= I1) or not lab[j - J0, i - I0]:
                continue
            jj, ii = np.nonzero(lab == lab[j - J0, i - I0])
            jj = jj + J0; ii = ii + I0
            if ((jj < j0) | (jj > j1) | (ii < i0) | (ii > i1)).any():
                leaves = True; break
        if not leaves:
            out.append('%s.%s' % (p['ref'], p['n']))
    return out


def _pair_cross(cfg, ctx, n):
    """(P, N) when n is a net of a differential pair (by the pair suffixes) whose P and N swap sides between the
    ends, else None"""
    from .pairs import mate, crosses
    m = mate(n, cfg.get('pair_suffixes'))
    if not m or not all(ctx.pads.get(x) for x in m):
        return None
    return m if crosses(ctx.pads[m[0]], ctx.pads[m[1]]) else None


def diagnose(cfg, st, nets, out_dir, max_nets=40, lg=log, input_board_json=None):
    """cfg / st: the finish config and stage on the final board. input_board_json: the extracted board the run
    started from; with it, the copper the run added counts as loose (else it carries board ids by now and would
    look like the board's own). Returns a list of {net, reason, detail, blockers, image}"""
    os.makedirs(out_dir, exist_ok=True)
    left, nets = excluded(st, nets)
    if not nets:
        return left
    st = dict(st, nets={'unconnected': True, 'only': list(nets)}, rip_stage_nets=False, groups=[])
    base = Ctx(cfg, st, [])
    ids = input_copper_ids(input_board_json) if input_board_json else None
    rcfg = cfg if ids is None else dict(cfg, input_copper_ids=ids)
    out = []
    rel = {}

    def relaxed(mode):          # built once for all nets (they don't depend on the net)
        if mode not in rel:
            c = Ctx(rcfg, dict(st, fanout=None), [], relax=mode); prep(c); soft_costs(c)
            rel[mode] = c
        return rel[mode]
    for n in base.nets[:max_nets]:
        T = base.terms(n)
        rec = {'net': n, 'pieces': len(T), 'blockers': [], 'image': None}
        if len(T) < 2:
            rec.update(reason='no pieces', detail='fewer than two pieces inside the routing window (pads outside the window or on layers that are not routed)')
            out.append(rec); continue
        p = _route(base, n); ctx = base
        pc = _pair_cross(cfg, base, n) if p is None else None
        if pc:
            P, N = pc
            rec.update(reason='pair crossover', pair=[P, N],
                       detail='%s and %s swap sides between the ends: two tracks side by side cannot join them '
                       'without crossing, so one of them is boxed in by the other. Swap P and N at one end in the '
                       'schematic; a link with lane polarity inversion (PCIe, USB 3, SATA) allows it at the AC caps '
                       'or the connector. Or route the pair by hand with a via crossover' % (_short(P), _short(N)))
        elif p is not None:
            rec.update(reason='congestion', detail='routes alone on the final board: it lost to other nets. More iterations or seeds, or a stage of its own, will finish it')
        else:
            rx = relaxed('copper')
            p = rx.r.route_net(n, rx.terms(n), 0.0)
            if p is not None:
                bl = blockers(rx, n, p, kinds=('trk', 'via')); ctx = rx
                nets_in_way = sorted({s['net'] for L, s in bl})
                rec.update(reason='copper', detail=('walled in by copper this run added for other nets: ' if ids is not None else
                                                    'walled in by loose copper of other nets, which unblock may rip: ') +
                           ', '.join(_short(x) for x in nets_in_way) + '. Another finish round, or `rip` in the config, frees it',
                           blockers=[_item(L, s) for L, s in bl])
            else:
                rp = relaxed('parts')
                p = rp.r.route_net(n, rp.terms(n), 0.0)
                if p is not None:
                    bl = blockers(rp, n, p, kinds=('trk', 'via', 'poly')); ctx = rp
                    refs = sorted({s['ref'].split('.')[0] for L, s in bl if s['k'] == 'poly' and s.get('ref')})
                    rec.update(reason='parts', detail='needs room where these parts sit: ' + (', '.join(refs) or '?') +
                               '. Add them to "movable", raise "move_max", or move them by hand', blockers=[_item(L, s) for L, s in bl])
                else:
                    sp = sealed_pads(rp, n, rp.terms(n))
                    if sp:
                        refs = sorted({x.rsplit('.', 1)[0] for x in sp})
                        rec.update(reason='sealed pad', sealed=sp,
                                   detail='%s: no room to leave the pad with width %.3g mm and clearance %.3g mm, the pads '
                                   'around it are too close. A `neckdown` rule for %s (a narrower track and clearance inside '
                                   'the part) frees it' % (', '.join(sp), rp.r.netw.get(n, rp.R.width(n)), rp.R.clearance(n),
                                                           ', '.join(refs)))
                    else:
                        rec.update(reason='enclosed', detail='no path even without loose copper and small parts: protected or locked copper, '
                                   'large parts, zone keep-outs, or the net\'s layer and via limits wall it in')
        rec['image'] = _png(ctx, n, T, p, rec, out_dir)
        lg('  diagnose %s: %s' % (_short(n), rec['reason']))
        out.append(rec)
    # power and ground: per pad, the first step that fails on the way to its plane
    for n in nets:
        if n in base.nets:
            continue
        rec = power_pads(base, n, st.get('fanout') or {})
        out.append(rec)
        lg('  diagnose %s: %s (%d pads)' % (_short(n), rec['reason'], rec['pieces']))
    return out + left


def excluded(st, nets):
    """(records, the other nets): the nets the finish stage's nets.exclude leaves out are not tried (the user
    routes them by hand); each gets the reason `excluded` instead of a routing reason"""
    import re
    ex = (st.get('nets') or {}).get('exclude', [])
    left = [n for n in nets if any(re.search(x, n) for x in ex)]
    return ([{'net': n, 'reason': 'excluded', 'pieces': 0, 'blockers': [], 'image': None,
              'detail': 'left out of the finish by `finish.nets.exclude` in the config: route it by hand'} for n in left],
            [n for n in nets if n not in left])


def power_pads(ctx, net, fo):
    """why the pads of a power net don't reach the plane: per pad one of
    no plane (no zone of the net on an inner layer), plane too far (no spot of the plane within
    new_via_reach), blocked (spots in the plane near the pad, each taken: by what), no route (legal
    spots exist but the pad can't reach one alone)"""
    import math
    from .model import OTHER
    padby = {(p['ref'], p['n']): p for p in ctx.board['pads']}
    pads = []
    for u in ctx.board.get('unconnected', []):
        if u['net'] != net:
            continue
        for it in u['items']:
            if it['k'] == 'pad' and (it['ref'], it['n']) in padby and padby[(it['ref'], it['n'])] not in pads:
                pads.append(padby[(it['ref'], it['n'])])
    reach = fo.get('new_via_reach', 8.0); inset = fo.get('inset', 0.3)
    acc = ctx.in_plane(net, inset); m = ctx.m; G = m.G
    per = []; kinds = {}
    for p in pads:
        pn = '%s.%s' % (p['ref'], p['n'])
        if net not in ctx.plane_zones():
            per.append({'pad': pn, 'reason': 'no plane', 'detail': 'no zone of %s on an inner layer' % _short(net)}); continue
        spots = []
        r = 0.4
        while r <= reach and len(spots) < 12:
            k = max(8, int(2 * math.pi * r / 0.3))
            for i in range(k):
                a = 2 * math.pi * i / k
                x = round((p['x'] + r * math.cos(a)) / G) * G; y = round((p['y'] + r * math.sin(a)) / G) * G
                if acc(x, y):
                    spots.append((x, y))
            r += 0.3
        if not spots:
            per.append({'pad': pn, 'reason': 'plane too far', 'detail': 'no spot inside the %s plane within %.1f mm' % (_short(net), reach)})
            continue
        legal = [v for v in spots if m.via_ok(v[0], v[1], net)]
        if not legal:
            what = {}
            for x, y in spots[:12]:
                j, i = m.fi(x, y)
                for L in m.layers + [OTHER]:
                    D1, N1, D2, N2 = m.F[L]
                    if D1[j, i] < m.via_dia / 2 + max(m.R.clearance(net), 0.1) + 0.05 and N1[j, i] < len(m.nets) and m.nets[N1[j, i]] != net:
                        k2 = '%s on %s' % (_short(m.nets[N1[j, i]]) or 'no-net copper', L)
                        what[k2] = what.get(k2, 0) + 1
            top = ', '.join(k for k, v in sorted(what.items(), key=lambda kv: -kv[1])[:3]) or 'edge or via keep-out'
            per.append({'pad': pn, 'reason': 'blocked', 'detail': 'the nearest spots in the plane are taken: %s' % top})
            continue
        ctx.r.set_net(net, fo.get('route_width', 0.15), ctx.layers, True)
        t = [(L, p['x'], p['y']) for L in p['layers'] if L in ctx.layers]
        if t and ctx.r.route_net(net, [[(L, x, y) for (x, y) in legal[:6] for L in ctx.layers], t], 0.0) is not None:
            per.append({'pad': pn, 'reason': 'congestion', 'detail': 'a via fits at (%.2f, %.2f) and the pad reaches it alone' % legal[0]})
        else:
            per.append({'pad': pn, 'reason': 'no route', 'detail': 'legal spots in the plane exist (e.g. %.2f, %.2f) but the pad cannot reach one' % legal[0]})
    for q in per:
        kinds[q['reason']] = kinds.get(q['reason'], 0) + 1
    main = max(kinds, key=kinds.get) if kinds else 'plane'
    advice = {'no plane': 'add a zone of the net on an inner layer (or an island under the part)',
              'plane too far': 'extend the plane under the pads, or raise `fanout.new_via_reach`',
              'blocked': 'give the pads room (`movable`, `move_max`), co-place decaps on the via spots, or move the blocking copper',
              'no route': 'the way to the plane is walled in: another finish round with rips, or `fanout.route_vias`',
              'congestion': 'another finish round will connect them'}
    detail = '%s: ' % ', '.join('%d %s' % (v, k) for k, v in kinds.items()) + '; '.join(
        '%s %s (%s)' % (q['pad'], q['reason'], q['detail']) for q in per[:12]) + (' ...' if len(per) > 12 else '') + \
        '. ' + advice.get(main, '')
    return {'net': net, 'reason': 'plane: ' + main if kinds else 'plane', 'pieces': len(pads), 'blockers': [], 'image': None,
            'detail': detail, 'pads': per}


def _esc(s):
    import re
    return re.escape(s)


def _item(L, s):
    d = {'layer': L, 'net': s.get('net'), 'kind': 'pad' if s['k'] == 'poly' else s.get('ref')}
    if s['k'] == 'poly':
        d['ref'] = s.get('ref')
    bb = shape_bbox(s)
    d['at'] = [round((bb[0] + bb[2]) / 2, 3), round((bb[1] + bb[3]) / 2, 3)]
    return d


def _png(ctx, net, T, cells, rec, out_dir):
    xs = [t[1] for tt in T for t in tt]; ys = [t[2] for tt in T for t in tt]
    pts = []
    if cells is not None:
        pts, vias = path_points(ctx, cells)
        xs += [p[1] for p in pts]; ys += [p[2] for p in pts]
    pad = 1.5
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    fig, ax = plt.subplots(figsize=(7, 7 * (y1 - y0) / max(0.1, x1 - x0) + 0.6))
    b = ctx.board
    layers = list(ctx.r.layers)
    for k, L in enumerate(layers):
        c = LCOL[k % len(LCOL)]
        for s in b['shapes'].get(L, []):
            bb = shape_bbox(s)
            if bb[2] < x0 or bb[0] > x1 or bb[3] < y0 or bb[1] > y1:
                continue
            own = s.get('net') == net
            a = 0.55 if own else 0.18
            if s['k'] == 'poly':
                ax.add_patch(MPoly(s['pts'], closed=True, fc=c if own else '#999999', ec=c, lw=0.3, alpha=a))
            elif s['k'] == 'circ':
                ax.add_patch(Circle((s['x'], s['y']), s['r'], fc=c if own else '#999999', ec='none', alpha=a))
            elif s['k'] == 'seg':
                ax.plot([s['a'][0], s['b'][0]], [s['a'][1], s['b'][1]], color=c if own else '#999999', alpha=a,
                        lw=max(0.5, s['r'] * 2 * 72 / 25.4 * 7 / max(0.1, (x1 - x0) / 25.4)), solid_capstyle='round')
    # path found by the relaxed search, per layer
    for k in range(1, len(pts)):
        L, xa, ya = pts[k - 1]; L2, xb, yb = pts[k]
        if L == L2:
            ax.plot([xa, xb], [ya, yb], color=LCOL[layers.index(L) % len(LCOL)], lw=1.6)
    for bl in rec['blockers']:
        ax.add_patch(Circle(tuple(bl['at']), 0.25, fc='none', ec='red', lw=1.5))
    for tt in T:
        for L, x, y in tt[:1]:
            ax.plot([x], [y], 'k+', ms=8)
    ax.set_xlim(x0, x1); ax.set_ylim(y1, y0); ax.set_aspect('equal'); ax.tick_params(labelsize=6)
    ax.set_title('%s: %s' % (_short(net), rec['reason']), fontsize=9)
    ax.legend(handles=[plt.Line2D([], [], color=LCOL[k % len(LCOL)], lw=2, label=L) for k, L in enumerate(layers)], fontsize=6, loc='upper right')
    fn = os.path.join(out_dir, 'diag_%s.png' % ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in _short(net)))
    fig.tight_layout(); fig.savefig(fn, dpi=110); plt.close(fig)
    return fn
