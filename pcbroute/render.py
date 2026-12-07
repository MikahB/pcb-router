# render.py : PNG per routing layer: board copper in grey, routed copper in colour
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MPoly, Circle
from .check import new_shapes

COL = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#17becf', '#bcbd22']


def render(board, results, layers, window, out, skip=None, title=''):
    x0, y0, x1, y1 = window
    fig, axs = plt.subplots(1, len(layers), figsize=(4.5 * len(layers) * (x1 - x0) / max(1, (y1 - y0)) * 1.6 + 2, 12))
    if len(layers) == 1:
        axs = [axs]
    def inwin(x, y):
        return x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1
    for ax, L in zip(axs, layers):
        for s in board['shapes'][L]:
            if skip and skip(s, L):
                continue
            if s['k'] == 'poly':
                if not any(inwin(x, y) for x, y in s['pts']):
                    continue
                ax.add_patch(MPoly(s['pts'], closed=True, fc='#cccccc', ec='#aaaaaa', lw=0.3))
            elif s['k'] == 'circ' and s.get('ref') == 'via':
                if inwin(s['x'], s['y']):
                    ax.add_patch(Circle((s['x'], s['y']), s['r'], fc='#cccccc', ec='none'))
            elif s['k'] == 'seg':
                if inwin(*s['a']) or inwin(*s['b']):
                    ax.plot([s['a'][0], s['b'][0]], [s['a'][1], s['b'][1]], color='#bbbbbb', lw=max(0.4, s['r'] * 2 * 72 / 25.4 * 2.2), solid_capstyle='round')
        for k, res in enumerate(results):
            nets = sorted(res['segs'])
            ns = new_shapes([res], board['layers'])[L]
            for s in ns:
                c = COL[nets.index(s['net']) % len(COL)] if s['net'] in nets else COL[k % len(COL)]
                if s['k'] == 'seg':
                    ax.plot([s['a'][0], s['b'][0]], [s['a'][1], s['b'][1]], color=c, lw=1.2, solid_capstyle='round')
                elif s.get('ref') == 'via':
                    ax.add_patch(Circle((s['x'], s['y']), 0.175, fc='none', ec=c, lw=0.8))
        ax.set_xlim(x0, x1); ax.set_ylim(y1, y0); ax.set_aspect('equal'); ax.set_title(L)
        ax.tick_params(labelsize=6)
    if title:
        fig.suptitle(title)
    fig.tight_layout(); fig.savefig(out, dpi=110); plt.close(fig)
