# run.py : generate test boards and route them, one variant at a time, and tabulate the result.
#
#   python bench/run.py OUT [--only base,dense] [--jobs 12] [--list] [--retable]
#
# Each variant changes a few knobs of make_board.py from the base board (a dense FPGA + converter
# card). results.md has two tables. The main one says, per variant: what is left unconnected, the power
# pads not on their plane (before, after the planes stage, at the end), new KiCad DRC violations (ours
# when the report attributes them), failed nets, why nets are left (the diagnosis), time and peak memory.
# The detail table has what the stages did, escape failures, nets that cannot route even alone,
# exact-check violations written to the board, passes and seconds per pass, and the DRC attribution.
import argparse, collections, json, os, re, shutil, statistics, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KICAD_CLI = os.environ.get('KICAD_CLI', '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli')

VARIANTS = {
    'base': {},                                                   # 41-net bus, random pin map, 8 layers
    'easy': {'n_bus': 20, 'scramble': 'ordered', 'decaps_u1': 10, 'filler': 0, 'peripherals': False, 'rf': False},
    'ordered': {'scramble': 'ordered'},
    'wide_bus': {'n_bus': 60},                                    # spills into a second bank
    'series': {'series': 0.5},                                    # half the bus through series resistors
    'six_layers': {'layers': 6},
    'dense': {'decaps_u1': 80, 'decaps_u2': 30, 'filler': 90},
    'grid_decaps': {'decap_style': 'grid'},                       # caps between the balls, where escape vias go
    'u2_rotated': {'u2_rot': 90},
    'short': {'height': 64.0, 'u2_y': 18.0},                      # less room between the parts
    'narrow': {'width': 19.0},
    'planes_off': {'planes': False},                              # no planes stage: the control for plane-via work
    'split_planes': {'split_planes': True},                       # more rail islands under the FPGA
    'rail_names': {'rail_names': True},                           # VCCINT / VCCO_34 / MGTAVTT / AGND ...: power-net classification
    'pairs_series': {'pcie_lanes': 2, 'pcie_caps': 'both'},       # 4 PCIe pairs, each through AC-coupling caps
    'big': {'n_bus': 60, 'two_buses': True},                      # two buses (data on bank 34, control on bank 15), 60 nets
    # the hotspots of a dense edge-card board: flash in the strip beside U1 behind series resistors and plane vias, an
    # RF pair fenced in under U2, LDO islands, a THT JTAG header and test points by a clock, edge-card outline
    'hotspots': {'flash': 'edge', 'flash_series': 3, 'strip_vias': 6, 'rf_fence': True, 'ldos': 2, 'jtag_header': True,
                 'outline': 'card', 'decaps_u1': 60, 'decaps_u2': 30, 'leds': 1},
}
IGNORE = ('silk', 'lib_', 'text_', 'starved_thermal', 'isolated_copper', 'courtyards_overlap', 'solder_mask')
POWER = ['^GND$', '^/?[AD]?GND', r'^\+', '^/?V(CC|DD)']           # the router's power patterns (config.POWER)
POWER_RX = [re.compile(x) for x in POWER]


def is_power(net):
    return bool(net) and any(r.search(net) for r in POWER_RX)


# ---------------------------------------------------------------------------- KiCad DRC
def drc_json(board):
    out = board + '.drc.json'
    subprocess.run([KICAD_CLI, 'pcb', 'drc', '--format', 'json', '--severity-all', '--refill-zones', '-o', out, board],
                   capture_output=True, text=True)
    return json.load(open(out))


def drc_counts(d):
    v = collections.Counter(x['type'] for x in d['violations'] if not x['type'].startswith(IGNORE))
    return len(d['unconnected_items']), v


PAD_RX = re.compile(r'^Pad (\S+) \[(.*?)\] of (\S+)')


def power_unconnected(d):
    """power pads KiCad reports unconnected (by net: GND, +rails, VCC/VDD...): {'pads': n distinct pads, 'items': n items}"""
    pads = set(); items = 0
    for u in d.get('unconnected_items', []):
        hit = False
        for it in u.get('items', []):
            m = PAD_RX.match(it.get('description', ''))
            if m and is_power(m.group(2)):
                pads.add((m.group(3), m.group(1), m.group(2))); hit = True
        items += hit
    return {'pads': len(pads), 'items': items}


# ---------------------------------------------------------------------------- run.log
STAGE_HDR = re.compile(r'^stage (\S+): ')
EXACT = re.compile(r'^(\S+): exact check (\d+) violations')
ALONE = re.compile(r'unblock round (\d+): (\d+) nets cannot route even alone: (\[.*\])')
FANOUT = re.compile(r'fanout: (\d+) of (\d+) pads')
TIMING = re.compile(r'^\s*(?:time|phase)\s+(\S+)\s+([\d.]+)\s*s', re.I)


def parse_log(text):
    """split run.log into stages (a stage's unblock lines come before its 'stage X:' header, and its exact-check
    line ends it) and count per stage: escape failures (distinct lines: every scenario prints them again),
    nets that cannot route even alone, the plane-via fan-out, the exact-check violations"""
    segs = []; cur = {'name': None, 'lines': []}
    exact = {}
    for line in text.splitlines():
        m = STAGE_HDR.match(line)
        if m and cur['name'] is None:
            cur['name'] = m.group(1)
        cur['lines'].append(line)
        m = EXACT.match(line)
        if m:
            exact[m.group(1)] = int(m.group(2))
            if cur['name'] is None:
                cur['name'] = m.group(1)
            segs.append(cur); cur = {'name': None, 'lines': []}
    if cur['lines']:
        segs.append(cur)
    stages = []
    for s in segs:
        ls = [l.strip() for l in s['lines']]
        reserve = {l for l in ls if l.startswith('no reserve escape for')}
        slot = {l for l in ls if l.startswith('no escape for slot')}
        pad = {l for l in ls if l.startswith('no escape for') and not l.startswith('no escape for slot')}
        alone = set(); alone_max = 0
        for l in ls:
            m = ALONE.search(l)
            if m:
                alone_max = max(alone_max, int(m.group(2)))
                try:
                    alone |= set(json.loads(m.group(3).replace("'", '"')))
                except ValueError:
                    pass
        fo = next((FANOUT.search(l) for l in ls if FANOUT.search(l)), None)
        phases = {}
        for l in ls:
            m = TIMING.match(l)
            if m:
                phases[m.group(1)] = phases.get(m.group(1), 0.0) + float(m.group(2))
        stages.append({'stage': s['name'] or '?', 'reserve_fail': len(reserve), 'slot_fail': len(slot), 'pad_fail': len(pad),
                       'alone': alone_max, 'alone_nets': sorted(alone), 'fanout': [int(fo.group(1)), int(fo.group(2))] if fo else None,
                       'phases': phases})
    # copper written to the board: the combined check of the stages (applied as routed_0) and each finish round
    written = sum(n for t, n in exact.items() if t == 'stages' or t.startswith('finish'))
    return {'stages': stages, 'exact': exact, 'exact_written': written}


ITER = re.compile(r'^iter (\d+) .* (\d+)s')


def parse_scenario_logs(logd):
    """per stage: passes run (most of any scenario) and seconds per pass (median over its scenarios)"""
    per = {}
    if not os.path.isdir(logd):
        return {}
    for f in sorted(os.listdir(logd)):
        if not f.endswith('.log'):
            continue
        last = None
        for line in open(os.path.join(logd, f), errors='replace'):
            m = ITER.match(line)
            if m:
                last = (int(m.group(1)) + 1, float(m.group(2)))
        if last is None:
            continue
        stage = f[:-4].rsplit('_', 2)[0]          # <stage>_<init>_<seed>.log
        per.setdefault(stage, []).append(last)
    out = {}
    for st, xs in per.items():
        out[st] = {'passes': max(p for p, s in xs), 'scenarios': len(xs),
                   's_per_pass': round(statistics.median(s / p for p, s in xs), 2)}
    return out


def attribution(R):
    """the report's DRC attribution (ours vs pre-existing), whatever shape it has; None when the report has none"""
    a = R.get('drc_attribution') or R.get('attribution')
    if a is None:
        for r in reversed(R.get('rounds', [])):
            a = (r.get('drc') or {}).get('attribution') or r.get('drc_attribution')
            if a is not None:
                break
    if not isinstance(a, dict):
        return None

    def count(v):
        if isinstance(v, bool) or v is None:
            return 0, {}
        if isinstance(v, (int, float)):
            return int(v), {}
        if isinstance(v, dict):
            if all(isinstance(x, (int, float)) for x in v.values()):
                return int(sum(v.values())), {k: int(n) for k, n in v.items()}
            if 'count' in v or 'total' in v:
                n, _ = count(v.get('count', v.get('total')))
                return n, count(v.get('by_type', {}))[1]
            return sum(count(x)[0] for x in v.values()), {}
        if isinstance(v, list):
            types = collections.Counter(x.get('type', '?') for x in v if isinstance(x, dict))
            return len(v), dict(types)
        return 0, {}
    ours = next((a[k] for k in ('ours', 'new', 'ours_by_type') if k in a), None)
    pre = next((a[k] for k in ('pre_existing', 'preexisting', 'existing', 'pre') if k in a), None)
    if ours is None and pre is None:
        return None
    n_o, t_o = count(ours); n_p, _ = count(pre)
    t_o = {k: n for k, n in t_o.items() if not k.startswith(IGNORE)}
    return {'ours': n_o, 'pre_existing': n_p, 'ours_by_type': t_o}


# ---------------------------------------------------------------------------- one variant
class PeakMem:
    """peak RSS of a process tree: max of one process (wait4) and, with psutil, of the whole tree (sampled)"""

    def __init__(self, pid):
        self.pid = pid; self.tree = 0; self.stop = False
        try:
            import psutil
            self.ps = psutil
        except ImportError:
            self.ps = None
        if self.ps:
            self.t = threading.Thread(target=self.sample, daemon=True); self.t.start()

    def sample(self):
        while not self.stop:
            try:
                p = self.ps.Process(self.pid)
                tot = sum(q.memory_info().rss for q in [p] + p.children(recursive=True))
                self.tree = max(self.tree, tot)
            except Exception:
                pass
            time.sleep(0.5)


def run_measured(args, **kw):
    """run args, return (exit code, peak RSS MB of the largest process, peak RSS MB of the tree or None)"""
    p = subprocess.Popen(args, **kw)
    pm = PeakMem(p.pid)
    _, status, ru = os.wait4(p.pid, 0)
    pm.stop = True
    p.returncode = os.waitstatus_to_exitcode(status)
    rss = ru.ru_maxrss / (1 << 20) if sys.platform == 'darwin' else ru.ru_maxrss / 1024      # bytes on macOS, KB on Linux
    return p.returncode, round(rss), (round(pm.tree / (1 << 20)) if pm.tree else None)


APPLY_PLANES = r'''
import json, sys
from pcbroute.__main__ import apply
compiled, planes, src, dst, out = sys.argv[1:]
cfg = json.load(open(compiled)); cfg['out'] = out
apply(cfg, [json.load(open(planes))], src, dst)
'''


def planes_board(d, py, code):
    """the input board with only the planes stage's result applied (KiCad then says which power pads reach a plane)"""
    ro = os.path.join(d, 'route-out')
    pl = os.path.join(ro, 'planes.json'); comp = os.path.join(ro, 'compiled.json')
    if not (os.path.exists(pl) and os.path.exists(comp)):
        return None
    out = os.path.join(d, 'planes-only'); os.makedirs(out, exist_ok=True)
    dst = os.path.join(out, 'planes_only.kicad_pcb')
    subprocess.run([py, '-c', APPLY_PLANES, comp, pl, os.path.join(d, 'board.kicad_pcb'), dst, out], cwd=code, capture_output=True, text=True)
    if not os.path.exists(dst):
        return None
    shutil.copy(os.path.join(d, 'board.kicad_pro'), os.path.join(out, 'planes_only.kicad_pro'))
    return dst


def run_variant(name, params, out, jobs, py, code=ROOT):
    d = os.path.join(out, name)
    os.makedirs(d, exist_ok=True)
    args = [py, os.path.join(HERE, 'make_board.py'), d]
    for k, v in params.items():
        args += ['--set', '%s=%s' % (k, v)]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        return {'name': name, 'error': 'make_board: ' + (r.stdout + r.stderr)[-500:]}
    built = json.load(open(os.path.join(d, 'board.build.json')))
    D0 = drc_json(os.path.join(d, 'board.kicad_pcb'))
    unc0, v0 = drc_counts(D0)
    shutil.rmtree(os.path.join(d, 'route-out'), ignore_errors=True)  # a fresh board: never reuse stage results
    t = time.time()
    with open(os.path.join(d, 'run.log'), 'w') as log:
        code_, rss, tree = run_measured([py, '-m', 'pcbroute', 'run', os.path.join(d, 'route.json'), '--jobs', str(jobs)], cwd=code,
                                        stdout=log, stderr=subprocess.STDOUT)
    dt = time.time() - t
    res = {'name': name, 'params': params, 'skipped_parts': len(built['skipped']), 'unconnected_before': unc0, 'minutes': round(dt / 60, 1),
           'exit': code_, 'peak_mb': rss, 'peak_tree_mb': tree, 'power_before': power_unconnected(D0)}
    res.update(metrics(d))
    rep = os.path.join(d, 'route-out', 'report.json')
    if not os.path.exists(rep):
        tail = open(os.path.join(d, 'run.log')).read()[-800:]
        res['error'] = 'no report: ' + tail
        return res
    R = json.load(open(rep))
    D1 = drc_json(R['final'])
    unc1, v1 = drc_counts(D1)
    new = {k: n - v0.get(k, 0) for k, n in v1.items() if n > v0.get(k, 0)}
    pb = planes_board(d, py, code)
    res.update(unconnected_after=unc1, new_violations=new, power_after=power_unconnected(D1),
               power_planes=power_unconnected(drc_json(pb)) if pb else None,
               attribution=attribution(R),
               stages=[{k: s[k] for k in ('stage', 'nets', 'conflicts', 'vias')} | {'failed': len(s['failed'])} for s in R['stages']],
               diagnosis=dict(collections.Counter(x['reason'] for x in R.get('diagnosis', []))),
               left=[x['net'] for x in R.get('diagnosis', [])][:30])
    return res


def metrics(d):
    """what the logs say: escape failures, nets failing alone, exact-check violations written, passes and s/pass"""
    lp = os.path.join(d, 'run.log')
    L = parse_log(open(lp, errors='replace').read()) if os.path.exists(lp) else {'stages': [], 'exact': {}, 'exact_written': 0}
    sc = parse_scenario_logs(os.path.join(d, 'route-out', 'logs'))
    st = L['stages']
    fo = next((s['fanout'] for s in st if s['stage'] == 'planes' and s['fanout']), None)
    return {'log_stages': st, 'exact': L['exact'], 'exact_written': L['exact_written'], 'passes': sc,
            'reserve_fail': sum(s['reserve_fail'] for s in st), 'slot_fail': sum(s['slot_fail'] for s in st),
            'pad_fail': sum(s['pad_fail'] for s in st),
            'alone_nets': sorted({n for s in st for n in s['alone_nets']}), 'planes_fanout': fo}


# ---------------------------------------------------------------------------- tables
def _kv(d):
    return ', '.join('%s %d' % kv for kv in sorted(d.items())) or '0'


def _pw(r):
    def f(x):
        return '-' if not x else str(x['pads'])
    return '%s / %s / %s' % (f(r.get('power_before')), f(r.get('power_planes')), f(r.get('power_after')))


def table(results):
    L = ['| variant | parts left out | unconnected before -> after | power pads off plane: before / after planes / end '
         '| new DRC violations | failed nets per stage | why nets are left | min | peak MB |',
         '|---|---|---|---|---|---|---|---|---|']
    for r in results:
        if 'error' in r and 'unconnected_after' not in r:
            L.append('| %s | | | | error: %s | | | | |' % (r['name'], r['error'][:120].replace('\n', ' ').replace('|', '/'))); continue
        a = r.get('attribution')
        viol = ('ours: %s (pre-existing %d)' % (_kv(a['ours_by_type']) if a['ours_by_type'] else a['ours'], a['pre_existing'])
                if a else _kv(r['new_violations']))
        failed = ', '.join('%s %d' % (s['stage'], s['failed']) for s in r['stages'] if s['failed']) or '0'
        mem = '%s' % r.get('peak_mb', '-') + (' (tree %s)' % r['peak_tree_mb'] if r.get('peak_tree_mb') else '')
        L.append('| %s | %d | %d -> %d | %s | %s | %s | %s | %.0f | %s |' % (
            r['name'], r['skipped_parts'], r['unconnected_before'], r['unconnected_after'], _pw(r), viol, failed,
            _kv(r['diagnosis']) if r['diagnosis'] else '-', r['minutes'], mem))
    L += ['', '### Detail', '',
          '| variant | stages (nets/failed/overlaps/vias) | planes fan-out | escape failures (reserve/slot/pad) | nets failing alone '
          '| exact-check violations written | passes, s/pass per stage | DRC attribution |',
          '|---|---|---|---|---|---|---|---|']
    for r in results:
        if 'stages' not in r and 'log_stages' not in r:
            continue
        st = '; '.join('%s %d/%d/%d/%d' % (s['stage'], s['nets'], s['failed'], s['conflicts'], s['vias']) for s in r.get('stages', [])) or '-'
        fo = r.get('planes_fanout'); fo = '%d of %d' % tuple(fo) if fo else '-'
        esc = '%d/%d/%d' % (r.get('reserve_fail', 0), r.get('slot_fail', 0), r.get('pad_fail', 0))
        al = r.get('alone_nets', [])
        al = ('%d: %s' % (len(al), ', '.join(n.split('/')[-1] for n in al[:8]) + (' ...' if len(al) > 8 else ''))) if al else '0'
        ps = '; '.join('%s %d, %.1f' % (k, v['passes'], v['s_per_pass']) for k, v in r.get('passes', {}).items()) or '-'
        a = r.get('attribution')
        at = 'ours %d, pre-existing %d' % (a['ours'], a['pre_existing']) if a else 'n/a'
        L.append('| %s | %s | %s | %s | %s | %s | %s | %s |' % (r['name'], st, fo, esc, al, r.get('exact_written', 0), ps, at))
    return '\n'.join(L) + '\n'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--only'); ap.add_argument('--jobs', type=int, default=12); ap.add_argument('--list', action='store_true')
    ap.add_argument('--code', default=ROOT, help='directory with the pcbroute package to run (a snapshot, if you edit the code meanwhile)')
    ap.add_argument('--retable', action='store_true', help='rewrite results.md from results.json, re-reading the logs; route nothing')
    a = ap.parse_args()
    if a.list:
        for k, v in VARIANTS.items():
            print('%-12s %s' % (k, v))
        return
    names = a.only.split(',') if a.only else list(VARIANTS)
    os.makedirs(a.out, exist_ok=True)
    rp = os.path.join(a.out, 'results.json')
    results = json.load(open(rp)) if os.path.exists(rp) else []
    if a.retable:
        for r in results:
            if os.path.isdir(os.path.join(a.out, r['name'])):
                r.update(metrics(os.path.join(a.out, r['name'])))
        json.dump(results, open(rp, 'w'), indent=1)
        open(os.path.join(a.out, 'results.md'), 'w').write(table(results))
        return
    for n in names:
        print('== %s %s' % (n, VARIANTS[n])); sys.stdout.flush()
        r = run_variant(n, VARIANTS[n], a.out, a.jobs, sys.executable, a.code)
        results = [x for x in results if x['name'] != n] + [r]
        json.dump(results, open(rp, 'w'), indent=1)
        open(os.path.join(a.out, 'results.md'), 'w').write(table(results))
        print(json.dumps({k: r.get(k) for k in ('unconnected_before', 'unconnected_after', 'power_planes', 'power_after', 'new_violations',
                                                'exact_written', 'diagnosis', 'minutes', 'peak_mb', 'error')}))
        sys.stdout.flush()


if __name__ == '__main__':
    main()
