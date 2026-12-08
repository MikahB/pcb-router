# extract.py reads tracks and vias in a fixed order: KiCad saves a board's items in UUID order, and new tracks
# get random UUIDs, so the same tracks applied in two runs come out in a different order, and the router's results depended on that order (a board that routed with 3
# unconnected in one run and 7 in the next, same code and seeds).
import json
import os
import subprocess

import pytest

from pcbroute import boardedit
from tests.test_example import kicad_ok

HERE = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(HERE, '..', 'examples', 'fpga-adc', 'board.kicad_pcb')

@pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')
def test_the_extract_does_not_depend_on_the_order_of_the_tracks_in_the_file(tmp_path):
    py = boardedit._kicad_python()
    # the same tracks and vias added twice (each time with new random UUIDs, as an apply step gives them)
    add = '''
import pcbnew, sys
b = pcbnew.LoadBoard(sys.argv[1])
net = b.GetNetsByName()
names = [n for n in net.keys() if str(n)][:8]
for k, n in enumerate(names):
    for j in range(3):
        t = pcbnew.PCB_TRACK(b); t.SetLayer(pcbnew.F_Cu); t.SetWidth(pcbnew.FromMM(0.15))
        t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(10 + j), pcbnew.FromMM(10 + k)))
        t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(10.5 + j), pcbnew.FromMM(10 + k)))
        t.SetNet(net[n]); b.Add(t)
    v = pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(20), pcbnew.FromMM(10 + k)))
    v.SetNet(net[n]); b.Add(v)
pcbnew.SaveBoard(sys.argv[2], b)
'''
    (tmp_path / 'add.py').write_text(add)
    src, rev = tmp_path / 'a.kicad_pcb', tmp_path / 'b.kicad_pcb'
    for out in (src, rev):
        subprocess.run([py, str(tmp_path / 'add.py'), EX, str(out)], check=True, capture_output=True)
    assert open(src).read() != open(rev).read()          # the files differ (UUIDs and their order)
    a, b = boardedit._extract(str(src)), boardedit._extract(str(rev))

    def items(x):
        return {L: [(s['k'], s.get('ref'), s.get('net'), s.get('a'), s.get('b'), s.get('x'), s.get('y'))
                    for s in ss if s.get('ref') in ('trk', 'via')] for L, ss in x['shapes'].items()}
    ia, ib = items(a), items(b)
    assert sum(len(v) for v in ia.values()) > 0
    assert ia == ib
