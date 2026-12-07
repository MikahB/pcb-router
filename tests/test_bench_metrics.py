# bench/run.py's metric parsers on synthetic logs, DRC output and reports (no KiCad, no routing)
import importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('bench_run', os.path.join(HERE, '..', 'bench', 'run.py'))
run = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(run)

LOG = """extracting board.kicad_pcb
  fanout: 61 of 100 pads
stage planes: 1 scenarios on 6 workers
  fanout: 61 of 100 pads
  keep/1: failed 0 conflicts 0 vias 90 len 82
stage planes: best keep/1 failed [] conflicts 0 (22s)
planes: exact check 0 violations
  no escape for slot U1 V8
  no reserve escape for U1 A3 SPI_CS
stage main: 2 scenarios on 6 workers
  no escape for slot U1 V8
  no reserve escape for U1 A3 SPI_CS
  no escape for slot U1 V8
  no reserve escape for U1 A3 SPI_CS
  no reserve escape for U1 B4 SPI_D2
  no escape for U2 M5 BUS_DA2
stage main: best lsa/1 failed [] conflicts 0 (33s)
main: exact check 3 violations
unblock round 0: 2 nets cannot route even alone: ['PCIE_PER0_N_C', 'JTAG_TCK']
unblock round 1: 1 nets cannot route even alone: ['JTAG_TCK']
stage fanout_U1: 6 scenarios on 6 workers
stage fanout_U1: best keep/1 failed ['A'] conflicts 0 (100s)
fanout_U1: exact check 32 violations
stages: exact check 32 violations
apply -> routed_0.kicad_pcb: ok
  fanout: 1 of 31 pads
stage finish_1: 1 scenarios on 6 workers
finish_1: exact check 2 violations
"""


def test_parse_log_stages_and_counts():
    L = run.parse_log(LOG)
    st = {s['stage']: s for s in L['stages']}
    assert list(st)[:4] == ['planes', 'main', 'fanout_U1', 'stages']
    assert st['planes']['fanout'] == [61, 100]
    # every scenario prints the same escape failures: they are counted once per stage
    assert (st['main']['reserve_fail'], st['main']['slot_fail'], st['main']['pad_fail']) == (2, 1, 1)
    assert st['fanout_U1']['alone'] == 2 and st['fanout_U1']['alone_nets'] == ['JTAG_TCK', 'PCIE_PER0_N_C']
    assert st['finish_1']['fanout'] == [1, 31]
    assert L['exact'] == {'planes': 0, 'main': 3, 'fanout_U1': 32, 'stages': 32, 'finish_1': 2}
    assert L['exact_written'] == 34            # the combined stages check + the finish round, not each stage again


def test_metrics_from_a_run_dir(tmp_path):
    (tmp_path / 'run.log').write_text(LOG)
    logs = tmp_path / 'route-out' / 'logs'; logs.mkdir(parents=True)
    (logs / 'main_lsa2_1.log').write_text('main/lsa2/1: 40 nets, setup 3s\niter 0 failed 0 overlap 9 pairs 1 best 9 2s []\n'
                                          'iter 10 failed 0 overlap 2 pairs 1 best 2 22s []\niter 19 failed 0 overlap 0 pairs 0 best 0 40s []\n')
    (logs / 'main_keep_1.log').write_text('iter 0 failed 0 overlap 9 pairs 1 best 9 1s []\niter 9 failed 0 overlap 0 pairs 0 best 0 30s []\n')
    (logs / 'fanout_U1_keep_2.log').write_text('iter 0 failed 1 overlap 0 pairs 0 best 1000 4s []\n')
    (logs / 'planes.solved').write_text('x')
    m = run.metrics(str(tmp_path))
    assert m['passes']['main'] == {'passes': 20, 'scenarios': 2, 's_per_pass': 2.5}      # median of 2.0 and 3.0
    assert m['passes']['fanout_U1']['passes'] == 1
    assert (m['reserve_fail'], m['slot_fail'], m['pad_fail']) == (2, 1, 1)
    assert m['alone_nets'] == ['JTAG_TCK', 'PCIE_PER0_N_C'] and m['planes_fanout'] == [61, 100]
    assert m['exact_written'] == 34


def test_metrics_without_logs(tmp_path):
    m = run.metrics(str(tmp_path))
    assert m['passes'] == {} and m['exact_written'] == 0 and m['planes_fanout'] is None


def test_power_unconnected_uses_router_patterns():
    def pad(n, net, ref='U1'):
        return {'description': 'Pad %s [%s] of %s on F.Cu' % (n, net, ref), 'pos': {'x': 0, 'y': 0}}
    zone = {'description': "Zone 'GND In1.Cu' [GND] on In1.Cu", 'pos': {'x': 0, 'y': 0}}
    d = {'unconnected_items': [{'items': [pad('A1', 'GND'), zone]}, {'items': [pad('A1', 'GND'), pad('A2', 'GND')]},
                               {'items': [pad('B1', '+1V0'), pad('1', '+1V0', 'C5')]}, {'items': [pad('C1', 'VCCINT')]},
                               {'items': [pad('C2', 'AGND')]}, {'items': [pad('C3', '/DGND')]},
                               {'items': [pad('D1', 'BUS_D0'), pad('1', 'BUS_D0', 'U2')]},
                               {'items': [pad('D2', 'MGTAVTT')]}],          # a rail no pattern knows: not counted
         'violations': []}
    assert run.power_unconnected(d) == {'pads': 7, 'items': 6}
    assert run.is_power('VCCO_34') and run.is_power('AGND') and not run.is_power('MGTAVTT') and not run.is_power('BUS_GND_SENSE')


def test_attribution_shapes():
    assert run.attribution({}) is None
    assert run.attribution({'drc_attribution': None}) is None
    a = run.attribution({'drc_attribution': {'ours': {'hole_to_hole': 2, 'silk_overlap': 5}, 'pre_existing': 7}})
    assert a == {'ours': 7, 'pre_existing': 7, 'ours_by_type': {'hole_to_hole': 2}}
    a = run.attribution({'drc_attribution': {'ours': [{'type': 'via_dangling', 'stage': 'main'}, {'type': 'via_dangling'}],
                                             'pre_existing': [{'type': 'clearance'}]}})
    assert a['ours'] == 2 and a['pre_existing'] == 1 and a['ours_by_type'] == {'via_dangling': 2}
    a = run.attribution({'rounds': [{'drc': {'attribution': {'ours': 1, 'preexisting': 0}}}]})
    assert a['ours'] == 1 and a['pre_existing'] == 0
    a = run.attribution({'drc_attribution': {'ours': {'count': 3, 'by_type': {'hole_clearance': 3}}, 'pre_existing': {'count': 1}}})
    assert a == {'ours': 3, 'pre_existing': 1, 'ours_by_type': {'hole_clearance': 3}}


def test_table_handles_old_and_new_results():
    old = {'name': 'base', 'params': {}, 'skipped_parts': 5, 'unconnected_before': 300, 'minutes': 40.0, 'exit': 0, 'unconnected_after': 30,
           'new_violations': {'hole_to_hole': 3}, 'stages': [{'stage': 'main', 'nets': 41, 'conflicts': 0, 'vias': 50, 'failed': 1}],
           'diagnosis': {'plane': 4}, 'left': []}
    new = dict(old, name='easy', power_before={'pads': 134, 'items': 124}, power_planes={'pads': 28, 'items': 23},
               power_after={'pads': 5, 'items': 5}, attribution={'ours': 2, 'pre_existing': 9, 'ours_by_type': {'hole_to_hole': 2}},
               peak_mb=900, peak_tree_mb=5000, reserve_fail=2, slot_fail=1, pad_fail=0, alone_nets=['A', 'B'], exact_written=4,
               planes_fanout=[61, 100], passes={'main': {'passes': 20, 'scenarios': 6, 's_per_pass': 1.5}})
    err = {'name': 'narrow', 'error': 'make_board: boom|x'}
    md = run.table([old, new, err])
    lines = md.splitlines()
    assert lines[0].count('|') == lines[1].count('|')
    row = next(l for l in lines if l.startswith('| easy |'))
    assert '134 / 28 / 5' in row and 'ours: hole_to_hole 2 (pre-existing 9)' in row and '900 (tree 5000)' in row
    assert '| base | 5 | 300 -> 30 | - / - / - | hole_to_hole 3 |' in md
    det = next(l for l in lines[lines.index('### Detail'):] if l.startswith('| easy |'))
    assert '61 of 100' in det and '2/1/0' in det and '2: A, B' in det and 'main 20, 1.5' in det and '| 4 |' in det
    assert 'error: make_board: boom/x' in md


def test_new_variants_listed():
    for k in ('planes_off', 'split_planes', 'rail_names', 'pairs_series', 'big'):
        assert k in run.VARIANTS
    assert run.VARIANTS['planes_off'] == {'planes': False}


def test_make_board_defaults_cover_variant_keys():
    spec = importlib.util.spec_from_file_location('bench_make_board', os.path.join(HERE, '..', 'bench', 'make_board.py'))
    mb = importlib.util.module_from_spec(spec); spec.loader.exec_module(mb)
    for name, params in run.VARIANTS.items():
        for k, v in params.items():
            assert k in mb.DEFAULTS, (name, k)
            assert isinstance(v, type(mb.DEFAULTS[k])) or (isinstance(v, int) and isinstance(mb.DEFAULTS[k], float)), (name, k)
    # the two-bus split: data nets on one bus, everything else on the other
    import re
    assert re.match(mb.DATA_BUS, 'BUS_DA11') and re.match(mb.DATA_BUS, 'BUS_DB0') and not re.match(mb.DATA_BUS, 'BUS_DIR')
