# make_images.py : README pictures of a routed board, from a run's output folder.
#
#   python scripts/make_images.py <route-out> <name> [--to docs/images] [--svg]
#
# Writes <name>-before.png (pads and the ratsnest of what was unconnected, bus nets in red),
# <name>-after.png (all copper the board has after routing, coloured by layer), <name>-bus.png (the bus
# between its two parts, close up, every other net in grey) and, with --svg, <name>-bus.svg (KiCad's own
# rendering of the bus layers, `kicad-cli pcb export svg`). Reads board.json, board_final.json (else the latest
# board_<n>.json, for a run still in its finish rounds) and compiled.json of the run; the input board is not needed. `make images` regenerates the README set.
import argparse, json, os, re, subprocess, sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.patches import Polygon, Circle

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LAYER_COL = {'F.Cu': '#c8323c', 'B.Cu': '#3c5ac8', 'In1.Cu': '#c8a032', 'In2.Cu': '#e08a1e', 'In3.Cu': '#9a6ad0',
             'In4.Cu': '#2aa198', 'In5.Cu': '#2e9e3e', 'In6.Cu': '#b04aa8'}
PAD = '#b8b8b8'
DIM = '#d6d6d6'
DPI = 110


def load(out, name):
    p = os.path.join(out, name)
    return json.load(open(p)) if os.path.exists(p) else None


class View:
    """board coordinates (mm, y down) to the picture; a tall board is turned on its side"""
    def __init__(self, box, turn):
        self.x0, self.y0, self.x1, self.y1 = box
        self.turn = turn

    def p(self, x, y):
        return (y, self.x1 - (x - self.x0)) if self.turn else (x, -y)

    def lims(self, ax, m=0.5):
        a, b = self.p(self.x0, self.y0), self.p(self.x1, self.y1)
        ax.set_xlim(min(a[0], b[0]) - m, max(a[0], b[0]) + m)
        ax.set_ylim(min(a[1], b[1]) - m, max(a[1], b[1]) + m)
        ax.set_aspect('equal'); ax.axis('off')

    def size(self, width_in):
        w, h = self.x1 - self.x0, self.y1 - self.y0
        if self.turn:
            w, h = h, w
        return width_in, max(1.5, width_in * h / w)


def inside(box, x, y, m=0.0):
    return box[0] - m <= x <= box[2] + m and box[1] - m <= y <= box[3] + m


def pads_patches(board, v, box):
    out = []
    for L in ('F.Cu', 'B.Cu'):
        for s in board['shapes'].get(L, []):
            if s.get('ref') in ('trk', 'via'):
                continue
            if s['k'] == 'poly' and any(inside(box, x, y, 1) for x, y in s['pts']):
                out.append(Polygon([v.p(x, y) for x, y in s['pts']], closed=True))
            elif s['k'] == 'circ' and inside(box, s['x'], s['y'], 1):
                out.append(Circle(v.p(s['x'], s['y']), s['r']))
    return out


def outline(ax, board, v, box):
    o = ring(board)
    if o:
        pts = [v.p(x, y) for x, y in o if inside(box, x, y, 0.01)]
        if len(pts) == len(o):
            ax.add_patch(Polygon(pts, closed=True, fc='#fbfaf5', ec='#555555', lw=0.8, zorder=0))


def tracks(board, layer, v, box, keep=None):
    segs, vias = [], []
    for s in board['shapes'].get(layer, []):
        if keep and not keep(s.get('net', '')):
            continue
        if s['k'] == 'seg' and s.get('ref') == 'trk' and (inside(box, *s['a'], 0.5) or inside(box, *s['b'], 0.5)):
            segs.append((v.p(*s['a']), v.p(*s['b']), s['r']))
        elif s['k'] == 'circ' and s.get('ref') == 'via' and inside(box, s['x'], s['y'], 0.5):
            vias.append((v.p(s['x'], s['y']), s['r']))
    return segs, vias


def lw_mm(ax, fig, mm):
    """a line width in points that is `mm` wide on the board in this picture"""
    x0, x1 = ax.get_xlim()
    return max(0.3, mm * ax.get_window_extent().width / (x1 - x0) * 72 / fig.dpi)


def draw_tracks(ax, fig, board, layers, v, box, keep=None, colour=None, alpha=1.0, z=2):
    for L in layers:
        segs, vias = tracks(board, L, v, box, keep)
        if not segs:
            continue
        c = colour or LAYER_COL.get(L, '#444444')
        for w in sorted({r for _, _, r in segs}):
            ax.add_collection(LineCollection([(a, b) for a, b, r in segs if r == w], colors=c, alpha=alpha,
                                             linewidths=lw_mm(ax, fig, 2 * w), capstyle='round', zorder=z))


def draw_vias(ax, board, v, box, keep=None, colour='#333333', z=3):
    seen = set(); cs = []
    for L in board['layers']:
        for (x, y), r in tracks(board, L, v, box, keep)[1]:
            if (round(x, 3), round(y, 3)) not in seen:
                seen.add((round(x, 3), round(y, 3))); cs.append(Circle((x, y), max(r, 0.15)))
    ax.add_collection(PatchCollection(cs, fc='white', ec=colour, lw=0.5, zorder=z))


def fig_for(v, width_in):
    fig = plt.figure(figsize=v.size(width_in), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1]); v.lims(ax)
    return fig, ax


def legend(ax, layers, extra=()):
    from matplotlib.lines import Line2D
    h = [Line2D([], [], color=LAYER_COL.get(L, '#444'), lw=3, label=L) for L in layers] + list(extra)
    ax.legend(handles=h, loc='lower right', fontsize=7, frameon=True, framealpha=0.9)


def save(fig, path):
    fig.savefig(path, dpi=DPI, facecolor='white'); plt.close(fig)
    print('%s  %d KB' % (path, os.path.getsize(path) // 1024))


def before(b, cfg, bus, path, width_in):
    box = bbox(b); v = View(box, turn=(box[3] - box[1]) > 1.3 * (box[2] - box[0]))
    fig, ax = fig_for(v, width_in)
    outline(ax, b, v, box)
    ax.add_collection(PatchCollection(pads_patches(b, v, box), fc=PAD, ec='none', zorder=1))
    rat, ratbus = [], []
    for u in b.get('unconnected', []):
        it = u['items']
        if len(it) == 2 and 'zone' not in (it[0]['k'], it[1]['k']):     # a zone's position is its corner
            (ratbus if bus(u['net']) else rat).append((v.p(it[0]['x'], it[0]['y']), v.p(it[1]['x'], it[1]['y'])))
    ax.add_collection(LineCollection(rat, colors='#4a6fa5', linewidths=0.5, alpha=0.8, zorder=2))
    ax.add_collection(LineCollection(ratbus, colors='#d62728', linewidths=0.7, zorder=3))
    from matplotlib.lines import Line2D
    ax.legend(handles=[Line2D([], [], color='#d62728', lw=2, label='bus (unrouted)'),
                       Line2D([], [], color='#4a6fa5', lw=2, label='other nets (unrouted)')],
              loc='lower right', fontsize=7, framealpha=0.9)
    save(fig, path)


def after(b, layers, path, width_in):
    box = bbox(b); v = View(box, turn=(box[3] - box[1]) > 1.3 * (box[2] - box[0]))
    fig, ax = fig_for(v, width_in)
    outline(ax, b, v, box)
    ax.add_collection(PatchCollection(pads_patches(b, v, box), fc=PAD, ec='none', zorder=1))
    draw_tracks(ax, fig, b, layers, v, box)
    draw_vias(ax, b, v, box)
    legend(ax, [L for L in layers if tracks(b, L, v, box)[0]])
    save(fig, path)


def bus_view(b, cfg, bus, layers, path, width_in):
    ends = set()
    for x in cfg.get('buses', []):
        ends |= set(x.get('between', []))
    fps = [f for f in b['footprints'] if f['ref'] in ends]
    if len(fps) < 2:
        print('no bus between two parts in this run: %s skipped' % path); return
    xs = [c for f in fps for c in (f['crtyd'][0], f['crtyd'][2])]
    ys = [c for f in fps for c in (f['crtyd'][1], f['crtyd'][3])]
    box = (min(xs) - 1.5, min(ys) - 1.5, max(xs) + 1.5, max(ys) + 1.5)
    v = View(box, turn=(box[3] - box[1]) > (box[2] - box[0]))
    fig, ax = fig_for(v, width_in)
    ax.add_patch(Polygon([v.p(box[0], box[1]), v.p(box[2], box[1]), v.p(box[2], box[3]), v.p(box[0], box[3])],
                         closed=True, fc='#fbfaf5', ec='none', zorder=0))
    ax.add_collection(PatchCollection(pads_patches(b, v, box), fc=PAD, ec='none', zorder=1))
    draw_tracks(ax, fig, b, b['layers'], v, box, keep=lambda n: not bus(n), colour=DIM, z=1.5)
    draw_tracks(ax, fig, b, layers, v, box, keep=bus)
    draw_vias(ax, b, v, box, keep=bus)
    from matplotlib.lines import Line2D
    legend(ax, [L for L in layers if tracks(b, L, v, box, bus)[0]],
           [Line2D([], [], color=DIM, lw=3, label='other nets')])
    save(fig, path)


def kicad_svg(out, cfg, layers, path):
    from pcbroute import kicad
    cli = kicad.cli(cfg)
    pcb = os.path.join(out, 'routed.kicad_pcb')
    if not cli or not os.path.exists(pcb):
        print('no kicad-cli or no routed board: %s skipped' % path); return
    r = subprocess.run([cli, 'pcb', 'export', 'svg', '--layers', ','.join(layers + ['Edge.Cuts']),
                        '--mode-single', '--exclude-drawing-sheet', '--page-size-mode', '2', '--fit-page-to-board',
                        '-o', path, pcb], capture_output=True, text=True)
    if r.returncode:
        print('kicad-cli svg failed: %s' % (r.stderr or r.stdout)); return
    print('%s  %d KB' % (path, os.path.getsize(path) // 1024))


def ring(b):
    o = b.get('outline') or []
    return o[0] if o and isinstance(o[0][0], list) else o     # one ring, or a list of rings


def bbox(b):
    o = ring(b) or [(p['x'], p['y']) for p in b['pads']]
    xs, ys = [p[0] for p in o], [p[1] for p in o]
    return min(xs), min(ys), max(xs), max(ys)


def main():
    ap = argparse.ArgumentParser(description='README pictures of a routed board')
    ap.add_argument('out', help="the run's output folder (route-out)")
    ap.add_argument('name', help='file name prefix')
    ap.add_argument('--to', default='docs/images')
    ap.add_argument('--width', type=float, default=9.0, help='picture width in inches at %d dpi' % DPI)
    ap.add_argument('--svg', action='store_true', help="also KiCad's SVG of the bus layers")
    a = ap.parse_args()
    b0, b1, cfg = load(a.out, 'board.json'), load(a.out, 'board_final.json'), load(a.out, 'compiled.json')
    if b1 is None:      # a run still in its finish rounds: the latest board read back (the stages are on it)
        import glob
        got = sorted(glob.glob(os.path.join(a.out, 'board_[0-9]*.json')), key=lambda p: int(re.findall(r'(\d+)\.json$', p)[0]))
        if got:
            b1 = json.load(open(got[-1])); print('no board_final.json yet: using %s' % os.path.basename(got[-1]))
    if not (b0 and b1 and cfg):
        sys.exit('%s needs board.json, board_final.json and compiled.json: run the router first' % a.out)
    pats = [re.compile('^%s$' % re.escape(n)) for n in cfg.get('bus_nets', [])]
    for s in cfg['stages']:
        if s['name'] in [x.get('name') for x in cfg.get('buses', [])]:
            pats += [re.compile(m) for m in (s.get('nets') or {}).get('match', [])]
    bus = lambda n: any(p.search(n or '') for p in pats)
    L = cfg.get('layers')
    sig = L['signal'] if isinstance(L, dict) else (L or b1['layers'])
    st = [s for s in cfg['stages'] if s['name'] in [x.get('name') for x in cfg.get('buses', [])]]
    cost = st[0].get('layer_cost', {}) if st else {}
    buslayers = [k for k, c in cost.items() if c == min(cost.values())] if cost else sig
    os.makedirs(a.to, exist_ok=True)
    f = lambda k: os.path.join(a.to, '%s-%s' % (a.name, k))
    before(b0, cfg, bus, f('before.png'), a.width)
    after(b1, sig, f('after.png'), a.width)
    bus_view(b1, cfg, bus, sig, f('bus.png'), a.width)
    if a.svg:
        kicad_svg(a.out, cfg, buslayers, f('bus.svg'))


if __name__ == '__main__':
    main()
