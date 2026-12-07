# components.py : connected components of a net's free space, to skip searches that cannot succeed
#
# Whether a search without walls of other nets (pres below the router's hard_at) finds a path depends on
# the net's masks and terminals only, not on the costs. PathFinder routes the same net in the same box pass
# after pass, and a box that walls the net in costs a full failing A* every time (it expands everything it
# can reach). The components of the box's free space are computed once per mask and then answer
# "can S reach T at all" from a lookup per terminal cell.
#
# The components are of an undirected graph that contains every move the A* can make (and a few more):
# a planar step a -> b needs b free and the fine point between free; here a and b are joined when the
# point between is free and a or b is. A via joins the layers at a via cell. So different components
# mean no path for sure; the same component means maybe (the A* decides).
import numpy as np
from numba import njit

DJ = np.array([0, 1, 1, 1], np.int64)      # E, SE, S, SW: each undirected neighbour pair once
DI = np.array([1, 1, 0, -1], np.int64)


@njit(cache=True)
def _find(P, a):
    r = a
    while P[r] != r:
        r = P[r]
    while P[a] != r:            # path compression
        n = P[a]; P[a] = r; a = n
    return r


@njit(cache=True)
def _union(P, a, b):
    ra = _find(P, a); rb = _find(P, b)
    if ra != rb:
        if ra < rb:
            P[rb] = ra
        else:
            P[ra] = rb


@njit(cache=True)
def labels(FB, VM, usevia, nl, NY, NX):
    """component label (a representative cell index) of every cell (nl, NY, NX), int32"""
    N = nl * NY * NX
    P = np.arange(N).astype(np.int32)
    for L in range(nl):
        for j in range(NY):
            for i in range(NX):
                a = (L * NY + j) * NX + i
                fa = FB[L, 2 * j, 2 * i] != 0
                for k in range(4):
                    jj = j + DJ[k]; ii = i + DI[k]
                    if jj >= NY or ii < 0 or ii >= NX:
                        continue
                    if FB[L, 2 * j + DJ[k], 2 * i + DI[k]] == 0:
                        continue
                    if fa or FB[L, 2 * jj, 2 * ii] != 0:
                        _union(P, a, (L * NY + jj) * NX + ii)
    if usevia:
        for j in range(NY):
            for i in range(NX):
                if VM[j, i]:
                    for L in range(1, nl):
                        _union(P, j * NX + i, (L * NY + j) * NX + i)
    out = np.empty(N, np.int32)
    for a in range(N):
        out[a] = _find(P, a)
    return out.reshape((nl, NY, NX))


def connected(lab, S, T):
    """any source cell in the component of any target cell (S, T: (n, 3) cells of lab's grid)"""
    a = lab[S[:, 0], S[:, 1], S[:, 2]]
    b = lab[T[:, 0], T[:, 1], T[:, 2]]
    return bool(np.isin(a, b).any())
