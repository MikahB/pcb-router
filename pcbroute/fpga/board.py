# board.py : the FPGA's pads on a .kicad_pcb (ball -> net and pin function), read straight from the file (no
# KiCad needed), and which footprint is the FPGA of a package.
import os

from ..sexpr import parse


def unquote(t):
    return t if isinstance(t, str) else ''


def _fn(fn, ball):
    """the pin function without the ball KiCad's Xilinx symbols append ('IO_L12P_T1_MRCC_34_P4')"""
    return fn[:-len(ball) - 1] if fn.endswith('_' + ball) else fn


def footprints(path):
    """[{'ref', 'pads': {ball: {'net', 'fn'}}}] of every footprint on the board"""
    with open(os.path.expanduser(path), encoding='utf-8') as f:
        root = parse(f.read())
    out = []
    for fp in root.find('footprint'):
        ref = None
        for pr in fp.find('property'):
            if len(pr) > 2 and unquote(pr[1]) == 'Reference':
                ref = unquote(pr[2])
        for t in fp.find('fp_text'):
            if ref is None and len(t) > 2 and t[1] == 'reference':
                ref = unquote(t[2])
        pads = {}
        for pd in fp.find('pad'):
            if len(pd) < 2:
                continue
            n = unquote(pd[1])
            if not n:
                continue
            net = pd.one('net')
            nm = unquote(net[-1]) if net is not None and len(net) > 1 else ''
            fnn = pd.one('pinfunction')
            pads[n] = {'net': nm, 'fn': _fn(unquote(fnn[1]), n) if fnn is not None and len(fnn) > 1 else ''}
        out.append({'ref': ref, 'pads': pads})
    return out


def fpga_pads(path, pkg, ref=None):
    """(ref, {ball: {'net', 'fn'}}) of the footprint that is the package's FPGA (or ref)"""
    fps = footprints(path)
    if ref:
        hit = [f for f in fps if f['ref'] == ref]
        if not hit:
            raise ValueError('%s: no part %s on the board' % (path, ref))
        f = hit[0]
        miss = set(pkg.pins) - set(f['pads'])
        if len(miss) > len(pkg.pins) // 10:
            raise ValueError('%s has %d pads; %d of the %d balls of %s are not among them: is it the FPGA?'
                             % (ref, len(f['pads']), len(miss), len(pkg.pins), pkg.device))
        return ref, f['pads']
    balls = set(pkg.pins)
    cands = [f for f in fps if f['pads'] and len(balls & set(f['pads'])) >= 0.9 * len(balls)
             and len(f['pads']) <= 1.1 * len(balls)]
    if not cands:
        raise ValueError('%s: no footprint with the %d balls of %s; give the part (--ref)' % (path, len(balls), pkg.device))
    if len(cands) > 1:
        raise ValueError('%s: %s all have the balls of %s; give the part (--ref)' % (path, ', '.join(f['ref'] for f in cands), pkg.device))
    return cands[0]['ref'], cands[0]['pads']
