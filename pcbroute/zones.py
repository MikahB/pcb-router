# zones.py : the config's "zones": copper zones (power islands, plane extensions) added to a working copy of the
# board before anything else, so the planes stage and the routing see them. The input board is never written.
#
#   "zones": [{"net": "+1V8", "layer": "In4.Cu", "poly": [[x, y], ...],      mm, board coordinates
#              "priority": 3,                    default: one above the other nets' zones it overlaps on that layer
#              "template": "existing",           copy the net's largest zone on that layer (its clearance, thermal
#                                                relief, minimum width); "none": a new zone with KiCad's defaults
#              "clearance": 0.2, "min_width": 0.15, "name": "...", "drop_close_vias": true}]
#
# "cleanup": {"duplicate_vias": true} (the default) drops same-net vias closer than hole-to-hole that the input
# board already has (left by an earlier tool), keeping the one with tracks.
#
# resolve() fills in the defaults, problems() is what `check` says about them, prepare() writes the working copy
# <out>/work.kicad_pcb (once per input board + zones + cleanup) and points cfg['board'] at it when it differs
# from the input.
import hashlib, json, os, shutil, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = 'pcb-router zone'


TOL = 0.02          # mm: outlines this close count as touching (KiCad's fill joins same-net zones that touch)


def _poly(pts):
    from shapely.geometry import Polygon
    p = Polygon(pts)
    return p if p.is_valid else p.buffer(0)


def _area(pts, tol=TOL):
    """a zone outline as an area, grown by tol; an outline shapely finds invalid (self-touching, arcs cut into
    segments) keeps its boundary, so it is never lost"""
    from shapely.geometry import LineString
    p = _poly(pts)
    edge = LineString(list(pts) + [pts[0]]).buffer(tol)
    return edge.union(p.buffer(tol)) if not p.is_empty else edge


def _bbox(pts):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def name_of(z, k):
    return z.get('name') or '%s %d %s' % (PREFIX, k, z['net'])


def others(board, zs):
    """the board's own zones: the ones these entries add (a zoned board read back: same name, same layer and
    the entry's outline) left out. A zone of the input board that happens to have an entry's name stays."""
    def ours(o):
        for k, z in enumerate(zs):
            if o.get('name') == name_of(z, k) and z.get('layer') in o.get('layers', []) and o.get('pts') and \
                    len(z.get('poly') or []) >= 3 and \
                    all(abs(a - b) < 0.01 for a, b in zip(_bbox(o['pts'][0]), _bbox(z['poly']))):
                return True
        return False
    return [z for z in board.get('zones', []) if not ours(z)]


def resolve(cfg, board):
    """the config's zones with every value set"""
    zs = cfg.get('zones') or []
    out = []
    own = others(board, zs)
    for k, z in enumerate(zs):
        z = dict(z)
        z['name'] = name_of(z, k)
        z.setdefault('template', 'existing')
        z.setdefault('drop_close_vias', True)
        if z.get('priority') is None:
            try:
                p = _poly(z['poly'])
                over = [o.get('priority', 0) for o in own if z['layer'] in o['layers'] and o['net'] != z['net']
                        and any(_poly(r).intersects(p) for r in o['pts'] if len(r) >= 3)]
            except Exception:
                over = []
            z['priority'] = (max(over) + 1) if over else 1
        out.append(z)
    return out


def problems(cfg, board):
    """(level, message) for the zones: errors for what can't be built, warnings for isolated copper and
    overlaps with another net's zone at the same priority"""
    zs = cfg.get('zones') or []
    if not zs:
        return []
    out = []
    nets = {p['net'] for p in board['pads'] if p.get('net')} | {z['net'] for z in board.get('zones', [])}
    own = others(board, zs)
    for k, z in enumerate(resolve(cfg, board)):
        w = 'zones[%d] (%s on %s)' % (k, z.get('net'), z.get('layer'))
        if z.get('layer') not in board['layers']:
            out.append(('error', '%s: no copper layer %s (%s)' % (w, z.get('layer'), ', '.join(board['layers'])))); continue
        if z.get('net') not in nets:
            out.append(('error', '%s: no net %s on the board' % (w, z.get('net')))); continue
        if len(z.get('poly') or []) < 3:
            out.append(('error', '%s: poly needs 3 points or more' % w)); continue
        if z['template'] == 'existing' and not any(o['net'] == z['net'] and z['layer'] in o['layers'] for o in own):
            out.append(('error', '%s: no zone of %s on %s to copy; "template": "none" makes a new one' % (w, z['net'], z['layer'])))
        from shapely.geometry import Point
        p = _poly(z['poly'])
        if p.is_empty or p.area < 1e-6:
            out.append(('error', '%s: the outline has no area' % w)); continue
        L = z['layer']
        # a pad of the net inside the outline, on any layer: on this layer it touches, on another the planes stage
        # gives it a via down to the zone
        touch = any(pd['net'] == z['net'] and p.intersects(Point(pd['x'], pd['y'])) for pd in board['pads'])
        touch = touch or any(s['k'] == 'circ' and s.get('ref') == 'via' and s.get('net') == z['net'] and p.intersects(Point(s['x'], s['y']))
                             for s in board.get('shapes', {}).get(L, []))
        pt = p.buffer(TOL)
        touch = touch or any(o['net'] == z['net'] and L in o['layers'] and any(_area(r).intersects(pt) for r in o['pts'] if len(r) >= 3)
                             for o in own)
        if not touch:
            near = [(_poly(r).distance(p), o.get('name') or '(no name)') for o in own if o['net'] == z['net'] and L in o['layers']
                    for r in o['pts'] if len(r) >= 3]
            hint = ("; the nearest %s zone on %s, '%s', is %.2f mm away" % ((z['net'], L) + min(near)[::-1])) if near else ''
            out.append(('warn', '%s: touches no pad, via or zone of %s and holds no pad of it: it would be isolated copper '
                                '(KiCad removes or flags it)%s' % (w, z['net'], hint)))
        for o in own:
            if L in o['layers'] and o['net'] != z['net'] and o.get('priority', 0) == z['priority'] and \
                    any(_poly(r).intersects(p) and _poly(r).intersection(p).area > 1e-3 for r in o['pts'] if len(r) >= 3):
                out.append(('warn', "%s: overlaps %s's zone %r at the same priority %d: which one fills there is up to KiCad; "
                                    'set "priority"' % (w, o['net'], o.get('name', ''), z['priority'])))
    return out


def cleanup_of(cfg):
    c = dict(cfg.get('cleanup') or {})
    c.setdefault('duplicate_vias', True)
    return c


def rf_pads_of(cfg):
    """layout_rules.pads.fix (default true once layout_rules is set): the working copy connects the ground pads of
    RF parts (a pad on an RF-class net) solid to the zones, where the pad and its footprint inherit the zone's setting.
    -> {'classes': regex, 'ground': regex} or None"""
    if not cfg.get('layout_rules'):
        return None
    from . import layoutrules
    S = layoutrules.settings(cfg)
    if S is None or not S['pads'] or not S['pads'].get('fix', True) or S['pads'].get('want', 'solid') != 'solid':
        return None
    c = S['pads'].get('classes') or [S['rf_classes']]
    c = [c] if isinstance(c, str) else list(c)
    return {'classes': '|'.join('(?:%s)' % x for x in c), 'ground': S['ground']}


def _stamp(cfg, src, zs):
    h = hashlib.sha1(open(src, 'rb').read())
    h.update(json.dumps([zs, cleanup_of(cfg), rf_pads_of(cfg)], sort_keys=True).encode())
    h.update(open(os.path.join(HERE, 'zones_kicad.py'), 'rb').read())
    return h.hexdigest()


def apply(cfg, src, dst, zs, kpy, log=print):
    """write src + zones + cleanup -> dst (KiCad python); the report, or exits"""
    import sys
    spec = os.path.join(cfg['out'], 'work.json')
    rep = os.path.join(cfg['out'], 'work-report.json')
    json.dump({'zones': zs, 'cleanup': cleanup_of(cfg), 'rf_pads': rf_pads_of(cfg)}, open(spec, 'w'), indent=1)
    for p in (rep, dst):
        if os.path.exists(p):
            os.remove(p)
    r = subprocess.run([kpy, os.path.join(HERE, 'zones_kicad.py'), src, dst, spec, rep], capture_output=True, text=True)
    if not os.path.exists(dst) or not os.path.exists(rep):
        sys.exit('working copy of the board failed (zones, cleanup): ' + (r.stderr or r.stdout)[-2000:])
    out = json.load(open(rep))
    for e in out['errors']:
        log('zones: ' + e)
    for z in out['zones']:
        log('zones: %s on %s, priority %d: %.1f mm2 filled in %d piece%s' % (
            z['net'], z['layer'], z['priority'], z['filled_mm2'], z['islands'], '' if z['islands'] == 1 else 's'))
    for v in out['dropped_vias']:
        log('%s: dropped a %s via at %.3f, %.3f (closer than hole-to-hole to another of its net, no track)' % (
            'cleanup' if v.get('zone') is None else 'zones', v['net'], v['x'], v['y']))
    if out.get('rf_pads_solid'):
        log('layout rules: %d ground pads of RF parts set to connect solid (%s)' % (
            len(out['rf_pads_solid']), ', '.join(sorted({p.split('.')[0] for p in out['rf_pads_solid']}))))
    for v in out.get('close_vias_kept', []):
        log('cleanup: two %s vias at %.3f, %.3f and %.3f, %.3f are closer than hole-to-hole, both have tracks: kept' % (
            v['net'], v['a'][0], v['a'][1], v['b'][0], v['b'][1]))
    # the project (and design rules) next to the zoned board, for the DRC
    for ext in ('.kicad_pro', '.kicad_dru'):
        s = os.path.splitext(cfg['project'])[0] + ext
        if os.path.exists(s):
            shutil.copy(s, os.path.splitext(dst)[0] + ext)
    return out


def prepare(cfg, board_json_of, kpy, log=print, force=False):
    """the working copy <out>/work.kicad_pcb: the input board with the config's zones and the cleanup, built when
    the board, the zones or the cleanup changed. When it differs from the input (zones, or vias dropped) the run
    works on it (cfg['board']; cfg['input_board'] keeps the original). board_json_of(path): the board json of a
    board (to resolve the default priorities). Returns the report, or None when there is nothing to do."""
    zs_cfg = cfg.get('zones') or []
    if not zs_cfg and not any(cleanup_of(cfg).values()) and not rf_pads_of(cfg):
        return None
    src = cfg.get('input_board') or cfg['board']
    cfg['input_board'] = src
    dst = os.path.join(cfg['out'], 'work.kicad_pcb')
    zs = resolve(cfg, board_json_of(src)) if zs_cfg else []
    stamp = _stamp(cfg, src, zs)
    sp = os.path.join(cfg['out'], 'work.stamp')
    rep = os.path.join(cfg['out'], 'work-report.json')
    if force or not (os.path.exists(dst) and os.path.exists(sp) and open(sp).read() == stamp and os.path.exists(rep)):
        if zs:
            log('zones: %d zone%s added to a copy of the board -> %s' % (len(zs), '' if len(zs) == 1 else 's', dst))
        out = apply(cfg, src, dst, zs, kpy, log)
        open(sp, 'w').write(stamp)
    else:
        out = json.load(open(rep))
    out['changed'] = bool(out['zones'] or out['dropped_vias'] or out.get('rf_pads_solid'))
    if out['changed']:
        cfg['board'] = dst
    return out


def render(board, report, path):
    """a PNG per layer with new zones: the board's zones as outlines, the new zones' fill in colour, the pads
    of their nets"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon as MP, Circle
    layers = sorted({z['layer'] for z in report['zones']})
    if not layers:
        return None
    o = board.get('outline') or []
    o = o[0] if o and isinstance(o[0][0], list) else o
    xs = [p[0] for p in o] or [p['x'] for p in board['pads']]; ys = [p[1] for p in o] or [p['y'] for p in board['pads']]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    fig, axs = plt.subplots(1, len(layers), figsize=(min(16, 4.5 * len(layers) * max(0.3, w / max(h, 1)) + 1), 8), squeeze=False)
    cols = ['#e08a1e', '#2e9e3e', '#c8323c', '#3c5ac8', '#9a6ad0', '#2aa198']
    for ax, L in zip(axs[0], layers):
        if o:
            ax.add_patch(MP(o, closed=True, fc='#fbfaf5', ec='#555', lw=0.8))
        mine = [z for z in report['zones'] if z['layer'] == L]
        names = {z['name'] for z in mine}
        for z in board.get('zones', []):
            if L in z['layers'] and z.get('name') not in names:
                for r in z['pts']:
                    ax.add_patch(MP(r, closed=True, fc='none', ec='#999', lw=0.6, ls='--'))
        for i, z in enumerate(mine):
            c = cols[i % len(cols)]
            for r in z['filled']:
                ax.add_patch(MP(r, closed=True, fc=c, ec=c, alpha=0.55, lw=0.5))
            for p in board['pads']:
                if p['net'] == z['net']:
                    ax.add_patch(Circle((p['x'], p['y']), 0.18, fc=c, ec='black', lw=0.3))
            ax.plot([], [], color=c, lw=6, label='%s (prio %d)' % (z['net'], z['priority']))
        ax.set_xlim(min(xs) - 1, max(xs) + 1); ax.set_ylim(max(ys) + 1, min(ys) - 1); ax.set_aspect('equal')
        ax.set_title(L); ax.legend(fontsize=7, loc='lower right'); ax.tick_params(labelsize=6)
    fig.tight_layout(); fig.savefig(path, dpi=110); plt.close(fig)
    return path
