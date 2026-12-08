# The example board in examples/fpga-adc routed end to end (extract, stages, apply, KiCad DRC, finish
# rounds, report). Needs KiCad and takes minutes: runs with PCB_ROUTER_E2E=1. PCB_ROUTER_E2E=quick (the KiCad
# CI job) runs one finish round without the plain pass: the same KiCad path (apply, DRC, finish, cleanup,
# checkpoint) in a fraction of the time, without the bound on what stays unconnected.
import json, os, shutil, subprocess, sys
import pytest
from pcbroute import kicad

HERE = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(os.path.dirname(HERE), 'examples', 'fpga-adc')


def kicad_ok():
    p, c = kicad.python(), kicad.cli()
    if not (p and c and (os.path.exists(p) or shutil.which(p)) and (os.path.exists(c) or shutil.which(c))):
        return False
    return subprocess.run([p, '-c', 'import pcbnew'], capture_output=True).returncode == 0


MODE = os.environ.get('PCB_ROUTER_E2E')
QUICK = MODE == 'quick'
pytestmark = [pytest.mark.skipif(MODE not in ('1', 'quick'), reason='end to end: set PCB_ROUTER_E2E=1 (or quick)'),
              pytest.mark.skipif(MODE in ('1', 'quick') and not kicad_ok(), reason='needs KiCad')]


def test_example_routes_end_to_end(tmp_path):
    d = tmp_path / 'fpga-adc'
    shutil.copytree(EX, d, ignore=shutil.ignore_patterns('route-out'))
    if QUICK:
        c = json.load(open(d / 'route.json'))
        c['finish'] = dict(c.get('finish', {}), rounds=1, plain_pass=False)
        json.dump(c, open(d / 'route.json', 'w'), indent=1)
    r = subprocess.run([sys.executable, '-m', 'pcbroute', 'check', 'route.json'], cwd=d, capture_output=True, text=True,
                       env=dict(os.environ, PYTHONPATH=os.path.dirname(HERE)))
    assert r.returncode == 0, r.stdout + r.stderr
    r = subprocess.run([sys.executable, '-m', 'pcbroute', 'run', 'route.json', '--jobs', str(max(2, (os.cpu_count() or 4) - 1))],
                       cwd=d, capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=os.path.dirname(HERE)))
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    rep = json.load(open(d / 'route-out' / 'report.json'))
    drcs = [r['drc'] for r in rep['rounds'] if r.get('drc')]
    assert rep['unconnected_before'] > 100 and drcs
    # the kept round (a worse last round is discarded); 13 on KiCad 10 / macOS, mostly power pads out of
    # their plane's reach. The margin is for run-to-run and platform differences.
    if not QUICK:
        assert min(d['unconnected_real'] for d in drcs) <= 25, [d['unconnected_real'] for d in drcs]
    # no KiCad violation from our copper on the board the run hands over (the last round kept: the cleanup's).
    # Rounds before it may still carry a dangling end: the cleanup at the end removes those, by design.
    final = [r['drc'] for r in rep['rounds'] if r.get('drc') and not r.get('discarded')][-1]
    assert not final.get('ours'), (final.get('ours'), [(x['type'], x['net'], x['stage'], x['at']) for x in final.get('ours_list', [])],
                                   final.get('unconnected_nets'))
    assert (d / 'route-out' / 'routed.kicad_pcb').exists() and (d / 'route-out' / 'assign.json').exists()
    # the finish keeps a checkpoint: running again with nothing changed continues from it (here: all done)
    # and writes the same board
    ck = d / 'route-out' / 'finish_state.json'
    assert json.load(open(ck))['step'] == 'straighten'       # the tidy-up's last step
    first = open(d / 'route-out' / 'routed.kicad_pcb', 'rb').read()
    env = dict(os.environ, PYTHONPATH=os.path.dirname(HERE))
    r = subprocess.run([sys.executable, '-m', 'pcbroute', 'run', 'route.json', '--jobs', '2'], cwd=d, capture_output=True, text=True, env=env)
    assert r.returncode == 0 and 'finish: resuming after straighten' in r.stdout + r.stderr, r.stdout[-3000:] + r.stderr[-3000:]
    assert 'finish_1: ' not in r.stdout + r.stderr          # no round routed again
    assert open(d / 'route-out' / 'routed.kicad_pcb', 'rb').read() == first
    # a checkpoint from other code is not taken unless --resume says so
    st = json.load(open(ck)); st['key'] = 'other'; json.dump(st, open(ck, 'w'))
    r = subprocess.run([sys.executable, '-m', 'pcbroute', 'run', 'route.json', '--jobs', '2', '--resume'], cwd=d,
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 and 'finish: resuming after straighten' in r.stdout + r.stderr, r.stdout[-3000:] + r.stderr[-3000:]
