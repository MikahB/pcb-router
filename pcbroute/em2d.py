# em2d.py : a quasi-static 2D finite-difference field solver for track cross-sections, to check the closed-form
# models of emodel.py (it is far too slow for the routing loop: about a second per cross-section).
#
# Laplace's equation with a permittivity per cell on a uniform grid: a grounded plane at y = 0, optionally one
# on top, the box sides grounded far enough away. Each conductor in turn at 1 V, the others at 0 V, gives a
# column of the Maxwell capacitance matrix C (F/m), once with the dielectrics and once in air (C0). Then
#   L = mu0 eps0 C0^-1   Z0 = 1 / (c sqrt(C11 C0_11))   er_eff = C11 / C0_11
# and the coupling ratios Lm/L = L12 / L11, Cm/C = -C12 / C11.
import numpy as np, scipy.sparse as sp, scipy.sparse.linalg as spl

EPS0 = 8.8541878128e-12
C0 = 299792458.0


def cmatrix(layers, traces, top_plane, dx=0.005, side=1.0, air=0.9, mask=None):
    """layers: [(thickness, er)] from the lower plane (y = 0) up. traces: [(x0, w, y0, t)] (mm).
    top_plane: a grounded plane on top of the layers, else air of height `air` over them.
    mask: (thickness over the substrate and over each trace, er): solder mask on the top surface.
    -> (C, C_air): (n, n) Maxwell capacitance matrices, F/m"""
    # the cell size divides the first dielectric exactly: a trace on it must not float on a sliver of air
    # (at 5 um over h = 0.0764 that sliver made Z0 12 % high). Other interfaces snap to within dx / 2
    h0 = layers[0][0]
    dx = h0 / max(1, int(round(h0 / dx)))
    # x = 0 (the first trace's left edge) on a node; the other edges snap to within dx / 2
    xmin = -dx * int(round((side - min(t[0] for t in traces)) / dx))
    xmax = max(t[0] + t[1] for t in traces) + side
    H = sum(l[0] for l in layers) + (0 if top_plane else air)
    nx = int(round((xmax - xmin) / dx)) + 1
    ny = int(round(H / dx)) + 1
    X = xmin + np.arange(nx) * dx
    Y = np.arange(ny) * dx
    xc = xmin + (np.arange(nx - 1) + 0.5) * dx
    yc = (np.arange(ny - 1) + 0.5) * dx
    idx = np.arange(ny * nx).reshape(ny, nx)
    ytop = sum(l[0] for l in layers)
    cond = []
    for x0, w, y0, t in traces:
        cond.append(np.outer((Y >= y0 - 1e-9) & (Y <= y0 + t + 1e-9), (X >= x0 - 1e-9) & (X <= x0 + w + 1e-9)).ravel())
    fixed = np.zeros((ny, nx), bool)
    fixed[0, :] = fixed[-1, :] = True
    fixed[:, 0] = fixed[:, -1] = True
    fixed = fixed.ravel().copy()
    for m in cond:
        fixed |= m

    def system(with_diel):
        eps = np.ones((ny - 1, nx - 1))
        if with_diel:
            y = 0.0
            for th, er in layers:
                eps[(yc > y) & (yc < y + th), :] = er
                y += th
            if mask and not top_plane:
                tm, mer = mask
                eps[(yc > ytop) & (yc < ytop + tm), :] = mer
                for x0, w, y0, t in traces:
                    if y0 + t >= ytop - 1e-9:
                        eps[np.ix_((yc > y0) & (yc < y0 + t + tm), (xc > x0 - tm) & (xc < x0 + w + tm))] = mer
        ep = np.pad(eps, 1, mode='edge')
        wh = 0.5 * (ep[:-1, 1:-1] + ep[1:, 1:-1])
        wv = 0.5 * (ep[1:-1, :-1] + ep[1:-1, 1:])
        r = np.concatenate([idx[:, :-1].ravel(), idx[:, 1:].ravel(), idx[:-1, :].ravel(), idx[1:, :].ravel()])
        c = np.concatenate([idx[:, 1:].ravel(), idx[:, :-1].ravel(), idx[1:, :].ravel(), idx[:-1, :].ravel()])
        w_ = np.concatenate([wh.ravel(), wh.ravel(), wv.ravel(), wv.ravel()])
        A = sp.csr_matrix((-w_, (r, c)), shape=(ny * nx,) * 2)
        A = (A - sp.diags(np.asarray(A.sum(axis=1)).ravel())).tocsr()
        free = ~fixed
        lu = spl.splu(A[free][:, free].tocsc())
        n = len(traces); Cm = np.zeros((n, n))
        for k in range(n):
            v = np.zeros(ny * nx); v[cond[k]] = 1.0
            v[free] = lu.solve(-(A[free][:, fixed] @ v[fixed]))
            q = A @ v
            for j in range(n):
                Cm[j, k] = EPS0 * q[cond[j]].sum()
        return Cm
    return system(True), system(False)


def lines(C, Ca):
    """(Z0 of line 0, er_eff, Lm/L, Cm/C) from the matrices of two lines (one: Lm, Cm 0)"""
    z = float(1 / (C0 * np.sqrt(C[0, 0] * Ca[0, 0]))); ee = float(C[0, 0] / Ca[0, 0])
    if len(C) == 1:
        return z, ee, 0.0, 0.0
    L = (1 / C0 ** 2) * np.linalg.inv(Ca)
    return z, ee, float(L[0, 1] / L[0, 0]), float(-C[0, 1] / C[0, 0])


def microstrip(w, h, er, t=0.035, mask=None, gap=None, **kw):
    """(Z0, er_eff, Lm/L, Cm/C) of a microstrip (and of a second one `gap` mm edge to edge away)"""
    tr = [(0.0, w, h, t)] + ([(w + gap, w, h, t)] if gap is not None else [])
    return lines(*cmatrix([(h, er)], tr, False, mask=mask, **kw))


def stripline(w, h1, h2, er1, er2=None, t=0.0152, gap=None, **kw):
    """offset stripline: h1 dielectric below the track (er1), h2 above it (er2; the track sits in er1)"""
    er2 = er1 if er2 is None else er2
    tr = [(0.0, w, h1, t)] + ([(w + gap, w, h1, t)] if gap is not None else [])
    return lines(*cmatrix([(h1 + t, er1), (h2, er2)], tr, True, **kw))
