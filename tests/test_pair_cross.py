# Pairs whose P and N swap sides between the ends (pairs.crosses), the _P_C / _N_C endings of a lane after its AC
# caps, and the diagnosis naming the crossover instead of the copper that boxes one net in
import os

import pytest

from pcbroute.pairs import crosses, find_pairs, mate
from tests.test_example import kicad_ok

HERE = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(HERE, '..', 'examples', 'fpga-adc', 'board.kicad_pcb')


def pad(x, y):
    return {'x': x, 'y': y}


def test_ac_coupled_lane_is_a_pair():
    nets = ['PCIE_PER0_P_C', 'PCIE_PER0_N_C', 'PCIE_PER0_P', 'PCIE_PER0_N', 'CLK']
    assert sorted(find_pairs(nets, 'auto')) == [('PCIE_PER0_P', 'PCIE_PER0_N'), ('PCIE_PER0_P_C', 'PCIE_PER0_N_C')]
    assert mate('PCIE_PER0_N_C') == ('PCIE_PER0_P_C', 'PCIE_PER0_N_C')
    assert mate('PCIE_PER0_P') == ('PCIE_PER0_P', 'PCIE_PER0_N')
    assert mate('CLK') is None


def test_p_and_n_swap_sides():
    # the issue's layout: at the BGA, N (x 4.2) left of P (x 5.0); at the caps 16 mm below, P (9.5) left of N (10.9)
    assert crosses([pad(5.0, 57.8), pad(9.5, 74.5)], [pad(4.2, 57.8), pad(10.9, 74.5)]) is True


def test_p_and_n_on_the_same_side_do_not_cross():
    assert crosses([pad(5.0, 57.8), pad(10.9, 74.5)], [pad(4.2, 57.8), pad(9.5, 74.5)]) is False


def test_not_two_ends():
    assert crosses([pad(0, 0), pad(10, 0), pad(20, 0)], [pad(0, 1), pad(10, 1)]) is None
    # P and N far apart at an end: not a pair's two ends
    assert crosses([pad(0, 0), pad(10, 0)], [pad(0, 8), pad(10, 8)]) is None


@pytest.mark.skipif(not kicad_ok(), reason='needs KiCad')
def test_the_example_lane_crosses():
    from pcbroute import boardedit
    b = boardedit._extract(EX)
    pads = {}
    for p in b['pads']:
        pads.setdefault(p['net'], []).append(p)
    P, N = mate('PCIE_PER0_P_C')
    assert crosses(pads[P], pads[N]) is True
    P, N = mate('PCIE_PER0_P')
    assert crosses(pads[P], pads[N]) is not True


def test_report_lists_pairs_routed_as_two_nets():
    from pcbroute.__main__ import pairs_md
    rep = {'stages': [{'stage': 'local', 'pairs_failed': [{'pair': ['/USB_DP', '/USB_DM'], 'why': 'no path for the pair'}]},
                      {'stage': 'finish_1', 'pairs_failed': [{'pair': ['/USB_DP', '/USB_DM'], 'why': 'P and N swap sides between the ends'}]},
                      {'stage': 'finish_2', 'pairs_failed': []}]}
    md = '\n'.join(pairs_md(rep))
    assert '## Differential pairs routed as two nets' in md and 'Warning' in md
    assert 'USB_DP / USB_DM: P and N swap sides between the ends (finish_1)' in md and 'crossover' in md
    assert pairs_md({'stages': [{'stage': 'local', 'pairs_failed': []}]}) == []
