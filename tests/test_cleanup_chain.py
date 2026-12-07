# cleanup_kicad.py: removing a dangling segment takes the rest of its dead-end branch with it (KiCad's DRC only
# ever calls the last segment of a branch dangling, so one segment a pass never got to the end of a long stub),
# and stops where anything else touches: a branch point, a via, a pad.
import json
import os
import subprocess

import pytest

from pcbroute import kicad
from tests.test_example import kicad_ok

needs_kicad = pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')
HERE = os.path.dirname(os.path.abspath(__file__))

BOARD = r'''
import pcbnew, sys, json
M = pcbnew.FromMM
b = pcbnew.BOARD(); b.SetCopperLayerCount(4)
def net(n, code):
    ni = pcbnew.NETINFO_ITEM(b, n, code); b.Add(ni); return ni
a, o = net('/x/SIG', 1), net('/x/OTHER', 2)
fp = pcbnew.FOOTPRINT(b); fp.SetReference('J1'); fp.SetValue('x')
# pads 1 and 2 of /x/SIG; pad 3 gives /x/OTHER a pad (a track that reaches no pad of its net is saved with the
# net of the copper it touches)
for num, x, y, n in (('1', 10, 10, a), ('2', 30, 10, a), ('3', 26, 20, o)):
    pd = pcbnew.PAD(fp); pd.SetNumber(num); pd.SetShape(pcbnew.PAD_SHAPE_RECT); pd.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pd.SetSize(pcbnew.VECTOR2I(M(1), M(1))); ls = pcbnew.LSET(); ls.AddLayer(pcbnew.F_Cu); pd.SetLayerSet(ls)
    pd.SetPosition(pcbnew.VECTOR2I(M(x), M(y))); pd.SetNet(n); fp.Add(pd)
b.Add(fp)
ids = {}
def trk(name, n, layer, pts):
    for k, (p, q) in enumerate(zip(pts, pts[1:])):
        t = pcbnew.PCB_TRACK(b); t.SetStart(pcbnew.VECTOR2I(M(p[0]), M(p[1]))); t.SetEnd(pcbnew.VECTOR2I(M(q[0]), M(q[1])))
        t.SetWidth(M(0.2)); t.SetLayer(layer); t.SetNet(n); b.Add(t); ids['%s%d' % (name, k)] = t.m_Uuid.AsString()
def via(name, n, x, y):
    v = pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(M(x), M(y))); v.SetWidth(M(0.6)); v.SetDrill(M(0.3))
    v.SetNet(n); b.Add(v); ids[name] = v.m_Uuid.AsString()
trk('main', a, pcbnew.F_Cu, [(10, 10), (20, 10), (30, 10)])                 # pad to pad: stays
trk('dead', a, pcbnew.F_Cu, [(20, 10), (20, 15), (22, 17), (22, 20)])       # a dead branch off its middle
trk('tee', a, pcbnew.F_Cu, [(25, 10), (25, 4), (27, 2)])                     # starts on main's interior (a T)
trk('stub', a, pcbnew.F_Cu, [(30, 10), (34, 10), (36, 12)])                  # from pad 2 to a via ...
via('v', a, 36, 12)
trk('under', a, pcbnew.In1_Cu, [(36, 12), (40, 12), (40, 16)])               # ... and on from it, dead
trk('far', o, pcbnew.F_Cu, [(22, 20), (26, 20)])                             # another net at the dead end
pcbnew.SaveBoard(sys.argv[1], b)
print(json.dumps(ids))
'''


def _cleanup(py, d, src, out, remove):
    cj = os.path.join(d, 'c.json'); rp = os.path.join(d, 'r.json')
    json.dump({'remove': remove, 'dedupe': False, 'refill': False, 'report': rp}, open(cj, 'w'))
    r = subprocess.run([py, os.path.join(HERE, '..', 'pcbroute', 'cleanup_kicad.py'), src, out, cj], capture_output=True, text=True)
    assert os.path.exists(out), r.stdout + r.stderr
    return json.load(open(rp))['removed']


@needs_kicad
def test_a_dead_branch_goes_in_one_pass_and_stops_at_branches_vias_and_pads(tmp_path):
    py = kicad.require_python(None)
    d = str(tmp_path); pcb = os.path.join(d, 'b.kicad_pcb')
    open(os.path.join(d, 'mk.py'), 'w').write(BOARD)
    r = subprocess.run([py, os.path.join(d, 'mk.py'), pcb], capture_output=True, text=True)
    ids = json.loads(r.stdout.strip().splitlines()[-1])
    key = lambda x: (x['layer'], tuple(x['a']), tuple(x['b'])) if x['k'] == 'seg' else ('via', x['x'], x['y'])

    # the dangling end of the dead branch: all three of its segments go, main (pad to pad) stays, and so does the
    # other net's track at the dead end
    got = {key(x) for x in _cleanup(py, d, pcb, os.path.join(d, 'c.kicad_pcb'), [ids['dead2']])}
    assert got == {('F.Cu', (22.0, 17.0), (22.0, 20.0)), ('F.Cu', (20.0, 15.0), (22.0, 17.0)), ('F.Cu', (20.0, 10.0), (20.0, 15.0))}

    # a branch that starts on another track's interior goes up to that T; main is not cut there
    got = {key(x) for x in _cleanup(py, d, pcb, os.path.join(d, 't.kicad_pcb'), [ids['tee1']])}
    assert got == {('F.Cu', (25.0, 4.0), (27.0, 2.0)), ('F.Cu', (25.0, 10.0), (25.0, 4.0))}

    # a dead end below a via stops at the via (the next pass removes it); the via removed takes the stub on the
    # other layer up to the pad
    got = {key(x) for x in _cleanup(py, d, pcb, os.path.join(d, 'u.kicad_pcb'), [ids['under1']])}
    assert got == {('In1.Cu', (40.0, 12.0), (40.0, 16.0)), ('In1.Cu', (36.0, 12.0), (40.0, 12.0))}
    got = {key(x) for x in _cleanup(py, d, os.path.join(d, 'u.kicad_pcb'), os.path.join(d, 'v.kicad_pcb'), [ids['v']])}
    assert got == {('via', 36.0, 12.0), ('F.Cu', (34.0, 10.0), (36.0, 12.0)), ('F.Cu', (30.0, 10.0), (34.0, 10.0))}
