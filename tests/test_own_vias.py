import types
import numpy as np
from pcbroute.router import Router


class _Stub:
    _disc = Router._disc
    _disc_arr = Router._disc_arr
    _own_via_keepout = Router._own_via_keepout

    def __init__(self):
        self.m = types.SimpleNamespace(G=0.1, via_drill=0.3, R=types.SimpleNamespace(hole_to_hole=0.25))
        self._discs = {}


def test_own_vias_keep_hole_to_hole():
    r = _Stub(); VM = np.ones((40, 40), bool)
    out = r._own_via_keepout(VM, [(20, 20)], (0, 40, 0, 40))
    assert VM.all()                     # the cached mask is not changed
    assert out[20, 20]                  # the via spot itself stays usable
    assert not out[20, 24] and not out[24, 20]      # 0.4 mm < 0.55 mm: too close
    assert out[20, 26] and out[26, 20]              # 0.6 mm: far enough
    # window offset and vias outside the box
    out = r._own_via_keepout(np.ones((10, 10), bool), [(22, 30), (100, 100)], (20, 30, 25, 35))
    assert out[2, 5] and not out[2, 7] and out[9, 0]
