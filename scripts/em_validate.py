"""The closed-form electrical models (pcbroute/emodel.py) against the 2D field solver (pcbroute/em2d.py): prints
the markdown tables of docs/electrical.md. Takes a few minutes (the solver runs at 2.5-5 um cells in a 3 mm box).

    python scripts/em_validate.py
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from pcbroute import em2d, emodel as E          # noqa: E402

MASK = (0.02, 3.8)
BOX = dict(dx=0.0051, side=3.0, air=2.5)


def pct(a, b):
    return '%+.1f %%' % (100 * (a - b) / b)


def main():
    print('Impedance (ohm): closed form vs solver')
    print()
    print('| line | w | h (mm) | er | mask | closed form | solver | error |')
    print('|---|---|---|---|---|---|---|---|')
    for w, h, er, m in [(0.13, 0.0764, 3.91, None), (0.2, 0.1164, 4.16, None), (0.3, 0.2, 4.4, None), (0.15, 0.1, 4.3, None),
                        (0.13, 0.0764, 3.91, MASK), (0.2, 0.1164, 4.16, MASK), (0.3, 0.2, 4.4, MASK), (0.15, 0.1, 4.3, MASK)]:
        z = E.microstrip(w, h, er, 0.035, m)[0]; zs = em2d.microstrip(w, h, er, 0.035, mask=m, dx=0.0025)[0]
        print('| microstrip | %.2f | %.4f | %.2f | %s | %.1f | %.1f | %s |' % (w, h, er, '20 um' if m else '-', z, zs, pct(z, zs)))
    for w, h1, h2, e1, e2 in [(0.1, 0.075, 0.1088, 3.99, 4.16), (0.1, 0.1, 0.1, 4.3, 4.3), (0.15, 0.2, 0.3, 4.3, 4.3)]:
        z = E.stripline(w, h1, h2, e1, e2)[0]; zs = em2d.stripline(w, h1, h2, e1, e2, dx=0.0025)[0]
        print('| stripline | %.2f | %.4f / %.4f | %.2f / %.2f | - | %.1f | %.1f | %s |' % (w, h1, h2, e1, e2, z, zs, pct(z, zs)))
    print()
    print('Coupling of two equal tracks: NEXT = (Lm/L + Cm/C) / 4 and the FEXT factor (Cm/C - Lm/L) / 2')
    print()
    print('| line | w | h | gap (mm) | mask | NEXT cf | NEXT solver | error | FEXT cf | FEXT solver | error |')
    print('|---|---|---|---|---|---|---|---|---|---|---|')
    for w, h, er, m in [(0.13, 0.0764, 3.91, None), (0.13, 0.0764, 3.91, MASK), (0.2, 0.1164, 4.16, MASK), (0.15, 0.2, 4.4, MASK)]:
        for gap in (0.1, 0.2, 0.4, 0.8):
            ln = E.Line('F.Cu', 'In1.Cu', None, h, 0, er, er, 0.035, m)
            kl, kc = ln.coupling(w, w + gap)
            _, _, skl, skc = em2d.microstrip(w, h, er, 0.035, mask=m, gap=gap, **BOX)
            n, ns = (kl + kc) / 4, (skl + skc) / 4; f, fs = (kc - kl) / 2, (skc - skl) / 2
            print('| microstrip | %.2f | %.4f | %.1f | %s | %.4f | %.4f | %s | %.4f | %.4f | %s |' % (
                w, h, gap, '20 um' if m else '-', n, ns, pct(n, ns), f, fs, pct(f, fs)))
    for w, h1, h2, er in [(0.1, 0.075, 0.1088, 4.0), (0.15, 0.2, 0.3, 4.3)]:
        for gap in (0.1, 0.2, 0.4):
            ln = E.Line('In2.Cu', 'In1.Cu', 'In3.Cu', h1, h2, er, er, 0.0152)
            kl, kc = ln.coupling(w, w + gap)
            _, _, skl, skc = em2d.stripline(w, h1, h2, er, er, gap=gap, dx=0.0025, side=1.5)
            n, ns = (kl + kc) / 4, (skl + skc) / 4
            print('| stripline | %.2f | %.4f / %.4f | %.1f | - | %.5f | %.5f | %s | 0 | %.5f | - |' % (w, h1, h2, gap, n, ns, pct(n, ns), (skc - skl) / 2))


if __name__ == '__main__':
    main()
