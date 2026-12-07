# A small real KiCad board with the defects a routed card is left with, built with KiCad (bench/kicad_build.py):
# the finish phase's code paths (KiCad DRC, islands, plain-pass trials) run on it as they do on a real design.
#
# 4 layers: F.Cu and B.Cu signal, In1.Cu a GND plane, In2.Cu a +3V3 plane. Left as a real board is left:
# - C2/C3: a pair of decaps joined by an F.Cu GND track (C2.2 - C3.1), with no via to the plane (a piece of a zone net cut off)
# - U1.3/C1.1: +3V3 pads without a via to their plane (a power net, which the finish's net filters drop)
# - SIG: J1.1 has an F.Cu track that stops halfway; a B.Cu leg of SIG with a via at one end runs straight under
#   U1.1 (a track of another layer over the pad: not joined) and its via sits beside the pad (not joined either)
import importlib.util, json, os

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location('bench_' + name, os.path.join(HERE, '..', 'bench', name + '.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def chip(ref, x, y, nets, pitch=1.27, w=0.6, h=1.5, gap=4.0):
    """an SO-like part: pads 1.. down the left side, then up the right"""
    n = len(nets) // 2; pads = []
    for k in range(len(nets)):
        col = 0 if k < n else 1
        row = k if k < n else len(nets) - 1 - k
        pads.append({'n': str(k + 1), 'x': -gap / 2 if col == 0 else gap / 2, 'y': (row - (n - 1) / 2) * pitch,      # relative
                     'w': h, 'h': w, 'round': True})
    return {'ref': ref, 'x': x, 'y': y, 'fixed': True, 'custom': pads, 'crtyd': [x - gap / 2 - 1, y - n * pitch / 2 - 0.5, x + gap / 2 + 1, y + n * pitch / 2 + 0.5],
            'pads': {str(k + 1): {'net': nets[k]} for k in range(len(nets)) if nets[k]}}


def two(ref, x, y, a, b, rot=False):
    """a 0603-like two-pad part, pads 1.6 mm apart (along y when rot)"""
    p = [(-0.8, 0), (0.8, 0)] if not rot else [(0, -0.8), (0, 0.8)]       # relative to the part
    pads = [{'n': str(k + 1), 'x': px, 'y': py, 'w': 0.9, 'h': 0.9, 'round': True} for k, (px, py) in enumerate(p)]
    return {'ref': ref, 'x': x, 'y': y, 'fixed': True, 'custom': pads, 'crtyd': [x - 1.4, y - 1.4, x + 1.4, y + 1.4] if rot else [x - 1.5, y - 0.7, x + 1.5, y + 0.7],
            'pads': {'1': {'net': a}, '2': {'net': b}}}


W, H = 30.0, 20.0
U1 = (10.0, 10.0)
PIN1 = (U1[0] - 2.0, U1[1] - 1.5 * 1.27)        # U1.1 (SIG)


def spec():
    fps = [chip('U1', U1[0], U1[1], ['SIG', 'GND', '+3V3', 'N4', 'N5', 'N6', 'N7', 'N8']),
           two('J1', 24.0, 5.0, 'SIG', 'GND'),
           two('C1', 10.0, 15.5, '+3V3', 'GND'),
           two('C2', 21.0, 14.0, 'N9', 'GND'),
           two('C3', 25.0, 14.0, 'GND', 'N10')]
    x1, y1 = PIN1
    tracks = [{'layer': 'F.Cu', 'net': 'SIG', 'a': [23.2, 5.0], 'b': [17.0, 5.0], 'w': 0.2},          # J1.1 halfway
              {'layer': 'B.Cu', 'net': 'SIG', 'a': [x1 - 0.7, y1 - 0.75], 'b': [x1 - 0.7, y1], 'w': 0.2},
              {'layer': 'B.Cu', 'net': 'SIG', 'a': [x1 - 0.7, y1], 'b': [x1 + 0.9, y1], 'w': 0.2},     # under U1.1
              {'layer': 'F.Cu', 'net': 'GND', 'a': [21.8, 14.0], 'b': [24.2, 14.0], 'w': 0.3}]         # C2.2 - C3.1
    vias = [{'x': x1 - 0.7, 'y': y1 - 0.75, 'net': 'SIG'},               # the leg's via, 1 mm from U1.1's centre, clear of its pad
            {'x': 14.5, 'y': 9.0, 'net': 'GND'}, {'x': 5.0, 'y': 15.0, 'net': 'GND'},      # the plane's vias
            {'x': 14.5, 'y': 12.0, 'net': '+3V3'}]
    box = lambda x0, y0, x1, y1: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    zones = [{'layer': 'In1.Cu', 'net': 'GND', 'pts': box(0.5, 0.5, W - 0.5, H - 0.5), 'name': 'GND plane'},
             {'layer': 'In2.Cu', 'net': '+3V3', 'pts': box(0.5, 0.5, W - 0.5, H - 0.5), 'name': '+3V3 plane'}]
    return {'layers': 4, 'outline': box(0, 0, W, H), 'edge': [0, 0, W, H], 'footprints': fps, 'zones': zones, 'vias': vias,
            'tracks': tracks, 'rules': {'clearance': 0.15, 'hole_clearance': 0.2, 'hole_to_hole': 0.25, 'edge_clearance': 0.5, 'min_track': 0.1}}


def build(out):
    """writes board.kicad_pcb, board.kicad_pro and route.json in out; returns the route.json path"""
    import subprocess
    mb = _load('make_board')
    os.makedirs(out, exist_ok=True)
    json.dump(spec(), open(os.path.join(out, 'build.json'), 'w'), indent=0)
    r = subprocess.run([mb.KICAD_PYTHON, os.path.join(HERE, '..', 'bench', 'kicad_build.py'), os.path.join(out, 'build.json'),
                        os.path.join(out, 'board.kicad_pcb')], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stdout + r.stderr)
    mb.project(os.path.join(out, 'board.kicad_pro'))
    cfg = {'board': 'board.kicad_pcb', 'project': 'board.kicad_pro', 'out': 'route-out',
           'layers': {'signal': ['F.Cu', 'B.Cu']}, 'finish': {'rounds': 1}}
    p = os.path.join(out, 'route.json'); json.dump(cfg, open(p, 'w'), indent=1)
    return p
