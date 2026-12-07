import numpy as np
from pcbroute.astar import _astar, _reach


def test_reach_agrees_with_astar():
    rng = np.random.default_rng(1)
    for t in range(60):
        nl, NY, NX = 2, 20, 20
        FB = (rng.random((nl, 2 * NY + 1, 2 * NX + 1)) > 0.25 + 0.01 * t).astype(np.uint8)
        U = (rng.random((nl, NY, NX)) > 0.9).astype(np.int32)
        H = np.zeros((nl, NY, NX)); LF = np.ones(nl); VM = rng.random((NY, NX)) > 0.7
        S = np.array([[0, 1, 1]], np.int64); FB[0, 2, 2] = 1
        tl, tj, ti = np.array([1]), np.array([18]), np.array([18]); FB[1, 36, 36] = 1
        for hard in (False, True):
            p = _astar(FB, U, H, LF, np.ones((nl, 8)), VM, True, 5.0, S, tl, tj, ti, 1.0, 0.1, 1.0, hard)
            assert (len(p) > 0) == _reach(FB, U, VM, True, S, tl, tj, ti, hard)


def test_preferred_direction_moves_vertical_runs_to_the_vertical_layer():
    import types
    from pcbroute.router import Router
    r = types.SimpleNamespace(DM=np.ones((2, 8)), li={'A': 0, 'B': 1})
    Router.set_layer_dirs(r, {'A': 'h', 'B': 'v'}, 1.0)
    nl, NY, NX = 2, 30, 10
    FB = np.ones((nl, 2 * NY + 1, 2 * NX + 1), np.uint8); U = np.zeros((nl, NY, NX), np.int32)
    H = np.zeros((nl, NY, NX)); LF = np.ones(nl); VM = np.ones((NY, NX), bool)
    S = np.array([[0, 1, 5]], np.int64)
    tl, tj, ti = np.array([0]), np.array([28]), np.array([5])
    p = _astar(FB, U, H, LF, r.DM, VM, True, 1.0, S, tl, tj, ti, 1.0, 0.0, 1.0, False)
    assert (p[:, 0] == 1).sum() > 20                    # the long vertical run on the vertical layer
    p0 = _astar(FB, U, H, LF, np.ones((2, 8)), VM, True, 1.0, S, tl, tj, ti, 1.0, 0.0, 1.0, False)
    assert (p0[:, 0] == 1).sum() == 0                   # without directions: no reason to change layer
