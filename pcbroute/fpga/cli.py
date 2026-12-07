# cli.py : `pcb-router fpga-pins | fpga-groups | fpga-check`: the FPGA package pinout and XDC readers as commands.
import json
import os
import sys


def add_parsers(sub):
    s = sub.add_parser('fpga-pins', help="what pcb-router reads from an FPGA package pinout file (AMD/Xilinx pkg.txt): "
                                         "per ball the bank, I/O type, clock-capable, VREF, pair, configuration role")
    s.add_argument('pinout', help='the package file, e.g. xc7a35tcsg325pkg.txt')
    s.add_argument('--bank', action='append', help='only these banks (repeatable)')
    s.add_argument('--json', action='store_true', help='every pin as JSON')
    s = sub.add_parser('fpga-groups', help='the route.json pin-swap groups (parts.<ref>.flexible) from the package '
                                           'pinout, the XDC and the board, with the reason for every port')
    s.add_argument('--pinout', required=True, help='the package file (xc7a35tcsg325pkg.txt)')
    s.add_argument('--xdc', required=True, help='the pin constraints (.xdc)')
    s.add_argument('--board', help='the .kicad_pcb: groups name its nets and see which pins are free (recommended)')
    s.add_argument('--ref', help='the FPGA on the board (default: the footprint with the package\'s balls)')
    s.add_argument('--critical', action='append', default=[], metavar='REGEX',
                   help='ports or nets that must stay where they are (timing-critical; repeatable)')
    s.add_argument('--pairs', choices=('fixed', 'move'), default='fixed',
                   help='differential pairs: fixed (default) or move (P on P pins, N on N; check after with fpga-check)')
    s.add_argument('--clocks', choices=('fixed', 'allow'), default='fixed',
                   help='clock inputs: fixed (default) or allow (other clock-capable pins of their class in the bank)')
    s.add_argument('--write', metavar='ROUTE_JSON', help='merge the groups into this route.json (parts.<ref>.flexible); '
                                                         'groups of the same name keep their escape settings and bus: entries')
    s.add_argument('--replace-fixed', action='store_true', help='with --write: drop fixed pins of the existing groups that no pin '
                   'rule asks for (default: they stay, as the designer\'s intent)')
    s.add_argument('--report', metavar='MD', help='write the decisions as Markdown')
    s.add_argument('--json', action='store_true', help='print the full result as JSON')
    s = sub.add_parser('fpga-check', help='check pin constraints against the package (after pin swaps, before Vivado): '
                                          'banks, VCCO, VREF, clocks on clock-capable pins, pairs, configuration pins')
    s.add_argument('--pinout', required=True)
    s.add_argument('--xdc', required=True, help='the constraints to check (after the swaps)')
    s.add_argument('--before', help='the constraints before the swaps: also check the moves')
    s.add_argument('--config', help='route.json: its flexible groups\' fixed pins must keep their ports')
    s.add_argument('--json', action='store_true')


def dispatch(a):
    if a.cmd not in ('fpga-pins', 'fpga-groups', 'fpga-check'):
        return False
    from .pinout import read_pinout, UnsupportedPinout
    try:
        pkg = read_pinout(a.pinout)
    except (OSError, UnsupportedPinout) as e:
        raise SystemExit(str(e))
    if a.cmd == 'fpga-pins':
        pins = [p for p in pkg.pins.values() if not a.bank or p.bank in a.bank]
        if a.json:
            print(json.dumps({'package': pkg.summary(), 'pins': [p.as_dict() for p in pins]}, indent=1))
            return True
        s = pkg.summary()
        print('%s (%s %s): %d pins %s' % (s['device'], s['vendor'], s['family'], s['pins'], s['kinds']))
        for b, x in s['io_banks'].items():
            if not a.bank or b in a.bank:
                print('bank %s: %d I/O, %s, clock-capable %s, VREF %s' % (b, x['io'], '/'.join(x['io_type']),
                                                                       ' '.join(x['clock_capable']), ' '.join(x['vref'])))
        if a.bank:
            for p in sorted(pins, key=lambda p: (p.kind, p.name)):
                print('  %-5s %-28s %-9s %s' % (p.ball, p.name, p.kind, ' '.join(filter(None, [p.clock, 'VREF' if p.vref else None]))))
        return True
    from .xdc import read_xdc
    if a.cmd == 'fpga-groups':
        from .groups import generate, merge, report_md
        cons = read_xdc(a.xdc)
        ref, pads = a.ref or 'U1', None
        if a.board:
            from .board import fpga_pads
            try:
                ref, pads = fpga_pads(a.board, pkg, a.ref)
            except ValueError as e:
                raise SystemExit(str(e))
        res = generate(pkg, cons, pads, ref, critical=a.critical, pairs=a.pairs, clocks=a.clocks)
        if a.write:
            cfg = json.load(open(a.write)) if os.path.exists(a.write) else {}
            cfg, changes = merge(cfg, res, keep_fixed=not a.replace_fixed)
            res['changes'] = changes
            if not res['errors']:
                json.dump(cfg, open(a.write, 'w'), indent=2); open(a.write, 'a').write('\n')
        if a.report:
            open(a.report, 'w').write(report_md(res))
        if a.json:
            print(json.dumps(res, indent=1))
        else:
            _print_groups(res, a)
        sys.exit(1 if res['errors'] else 0)
    if a.cmd == 'fpga-check':
        from .check import check, report_md
        fixed = None
        if a.config:
            cfg = json.load(open(a.config))
            fixed = {b for pc in cfg.get('parts', {}).values() for g in pc.get('flexible', []) for b in g.get('fixed', [])}
        res = check(pkg, read_xdc(a.xdc), read_xdc(a.before) if a.before else None, fixed=fixed)
        print(json.dumps(res, indent=1) if a.json else report_md(res), end='')
        sys.exit(0 if res['ok'] else 1)
    return True


def _print_groups(res, a):
    for e in res['errors']:
        print('error %s' % e)
    for g in res['flexible']:
        print('group %s: pins %s, %d nets, fixed %s%s' % (g['name'], g['pins'], len(g['nets']), ', '.join(g['fixed']) or 'none',
                                                         ', allow %s' % g['allow'] if g.get('allow') else ''))
    for d in res['decisions']:
        if d['decision'] == 'fixed':
            print('  fixed %-16s %-5s %s' % (d['port'], d['ball'], d['reason']))
    for d in res['decisions']:
        if d.get('note'):
            print('  note  %-16s %-5s %s' % (d['port'], d['ball'], d['note']))
    for r in res['reserved']:
        print('  free  %-16s %-5s %s' % ('', r['ball'], r['reason']))
    for w in res['warnings']:
        print('warn  %s' % w)
    for c in res.get('changes', []):
        print('change %s' % c)
    if a.write:
        print(('wrote %s' % a.write) if not res['errors'] else 'not written (errors above): %s' % a.write)
    else:
        print('flexible %d groups, %d ports flexible, %d fixed (--write route.json to merge them, --report f.md for every decision)' % (
            len(res['flexible']), sum(d['decision'] == 'flexible' for d in res['decisions']),
            sum(d['decision'] == 'fixed' for d in res['decisions'])))
