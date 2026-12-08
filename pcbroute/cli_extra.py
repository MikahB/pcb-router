# cli_extra.py : subcommands that live outside the routing code: `docs` (the packaged reference) and `mcp`
# (the MCP server). __main__ only registers and dispatches them.
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# name -> (file in the package, what it is)
DOCS = {
    'config': ('docs/config.md', 'the route.json reference: every key, its default and what it does'),
    'llm': ('docs/writing-a-config-with-an-llm.md', 'how to have an LLM or agent write route.json from the board facts'),
    'electrical': ('docs/electrical.md', 'electrical awareness: impedance, crosstalk, current and return-path costs, em-check'),
    'troubleshooting': ('docs/troubleshooting.md', 'reading a run, and which config key to change for what is left'),
    'schema': ('schema/route.schema.json', 'the JSON schema of route.json (check validates against it)'),
    'library-schema': ('schema/library.schema.json', 'the JSON schema of a pin-name library file'),
}


def doc_path(name):
    return os.path.join(HERE, DOCS[name][0])


def read_doc(name):
    with open(doc_path(name), encoding='utf-8') as f:
        return f.read()


def add_parsers(sub):
    s = sub.add_parser('docs', help='print the packaged docs: config (route.json reference), electrical, llm, troubleshooting, schema')
    s.add_argument('name', nargs='?', choices=sorted(DOCS), help='which one; without it, the list')
    s.add_argument('--path', action='store_true', help='print the file path instead of the text')
    s = sub.add_parser('mcp', help='run the MCP server (stdio) for AI agents (Claude Code, Claude Desktop, Cursor ...)')
    s.add_argument('--root', action='append', default=[],
                   help='only boards and configs under this folder (repeatable); default: anywhere')
    add_edit_parsers(sub)
    from .fpga import cli as fpga_cli         # fpga-pins, fpga-groups, fpga-check
    fpga_cli.add_parsers(sub)


EDITS = ('viaspot', 'near', 'decap-check', 'em-check', 'layout-check', 'dfm', 'drc-gate', 'stubs', 'silk', 'fence', 'rip-drc', 'swap-footprint', 'move-part', 'swap-pin', 'add-via', 'add-track', 'straighten', 'sync')


def _xy(s):
    try:
        x, y = (float(v) for v in s.split(','))
    except ValueError:
        raise SystemExit('give a point as x,y in mm: %s' % s)
    return [x, y]


def add_edit_parsers(sub):
    """the board-change loop's helpers (pcb-router docs troubleshooting, section 4): queries, and edits that write a
    new board file (never the input, never one KiCad has open) and log to board-changes.jsonl next to it"""
    def common(s, out=True):
        s.add_argument('board', help='the .kicad_pcb to read')
        if out:
            s.add_argument('out', help='the .kicad_pcb to write (a new file; not one KiCad has open)')
        s.add_argument('--config', help='route.json: KiCad paths, the via size and the neckdown rules')
        s.add_argument('--json', action='store_true', help='print the full result as JSON')
    s = sub.add_parser('viaspot', help='free spots for a through via of a net in a box, best first')
    common(s, out=False)
    s.add_argument('net'); s.add_argument('box', nargs=4, type=float, metavar=('X0', 'Y0', 'X1', 'Y1'))
    s.add_argument('--pads-only', action='store_true', help='only pads count: spots that are free once tracks and vias are ripped')
    s.add_argument('--via', help='diameter,drill in mm (default: the config\'s via, else the board\'s)')
    s.add_argument('--neckdown', help='regex of parts whose courtyard uses the neck-down clearance (on top of the config\'s)')
    s.add_argument('--neck-clearance', type=float, default=0.1)
    s.add_argument('--top', type=int, default=12)
    s = sub.add_parser('near', help='what is in a box: tracks, vias (with uuids), pads, parts, zones, rule areas')
    common(s, out=False)
    s.add_argument('box', nargs=4, type=float, metavar=('X0', 'Y0', 'X1', 'Y1'))
    s = sub.add_parser('decap-check', help='is every decoupling cap at the power pin it serves? (read-only)')
    common(s, out=False)
    s.add_argument('--max-mm', type=float, help='caps up to --small-uf further than this are flagged (default 3)')
    s.add_argument('--bulk-mm', type=float, help='larger caps get a warning past this (default 8)')
    s.add_argument('--small-uf', type=float, help='decoupling caps up to this many uF (default 1)')
    s.add_argument('--all', action='store_true', help='list every cap and pin, not only the flags')
    s = sub.add_parser('em-check', help='electrical report per net: impedance, crosstalk and its aggressor, R, return path (read-only)')
    common(s, out=False)
    s.add_argument('--nets', help='also these nets (regex), on top of the nets of the config\'s electrical classes')
    s.add_argument('--limit', type=int, default=60, help='rows in the table (default 60; --json has all)')
    s = sub.add_parser('layout-check', help='the layout rules (keep-out regions per net class, reference planes, RF via '
                       'fences, group spacing, RF ground pads) on a board (read-only)')
    common(s, out=False)
    s.add_argument('--rules', help='a JSON file with the "layout_rules" (instead of, or on top of, the --config ones)')
    s = sub.add_parser('dfm', help='what an assembler would flag (pad gaps, vias near and in pads, tall parts at connectors, '
                       'courtyards, fiducials, paste on exposed pads), ranked: blocks manufacture, assembly risk, cosmetic (read-only)')
    common(s, out=False)
    s = sub.add_parser('drc-gate', help='KiCad DRC as the post-route gate: the project\'s checks and the strict profile '
                       '(the checks a project may turn off, back on); exit 3 when it fails (read-only)')
    common(s, out=False)
    s = sub.add_parser('stubs', help='write a copy of the board with its track stubs tidied: tracks that end in a pour or '
                       'nowhere removed, ends beside a pad extended to its centre, short leftovers removed, runs merged')
    common(s)
    s.add_argument('--dry-run', action='store_true', help='list what would change, write nothing')
    s.add_argument('--no-drc', action='store_true', help='keep the result without comparing KiCad\'s DRC before and after')
    s.add_argument('--locked', action='store_true', help='tidy locked tracks too (left alone by default)')
    s = sub.add_parser('silk', help='write a copy of the board with its reference texts moved, shrunk or hidden so the fab '
                       'prints them (off the edge, over pads, over other silkscreen), and labels shown on user-facing parts')
    common(s)
    s.add_argument('--rules', help='a JSON file with the "layout_rules" (silk settings)')
    s.add_argument('--dry-run', action='store_true', help='list what would change, write nothing')
    s = sub.add_parser('fence', help='write a copy of the board with ground via fences along the RF tracks')
    common(s)
    s.add_argument('--rules', help='a JSON file with the "layout_rules" (instead of, or on top of, the --config ones)')
    s.add_argument('--dry-run', action='store_true', help='list the vias, write nothing')
    s = sub.add_parser('rip-drc', help='remove the tracks and vias KiCad\'s DRC names (clearance, shorts, holes, mask)')
    common(s)
    s.add_argument('--drc', help='a DRC report (kicad-cli pcb drc --format json); default: run the DRC now')
    s.add_argument('--type', action='append', dest='types', help='violation types to act on (repeatable)')
    s.add_argument('--ref', action='append', dest='refs', help='only violations with a pad of this part (repeatable)')
    s.add_argument('--uuid', action='append', dest='uuids', help='rip exactly these items instead (repeatable; near lists uuids)')
    s = sub.add_parser('swap-footprint', help='replace a part\'s footprint keeping its pad nets; rips its old copper and what clashes')
    common(s)
    s.add_argument('ref'); s.add_argument('footprint', help='Library:Name, path/to/lib.pretty:Name or a .kicad_mod file')
    s.add_argument('--value', help='the new part\'s value (part number)')
    s.add_argument('--net', action='append', default=[], help='PAD=NET for a pad the old footprint did not have (repeatable)')
    s.add_argument('--at', type=_xy, help='x,y in mm'); s.add_argument('--rot', type=float)
    s.add_argument('--side', choices=['F', 'B']); s.add_argument('--keep-clashes', action='store_true')
    s = sub.add_parser('move-part', help='move, turn or flip a part; rips the copper on its pads and what clashes')
    common(s)
    s.add_argument('ref')
    s.add_argument('--at', type=_xy, help='x,y in mm'); s.add_argument('--by', type=_xy, help='dx,dy in mm')
    s.add_argument('--rot', type=float, help='degrees'); s.add_argument('--side', choices=['F', 'B'])
    s.add_argument('--keep-clashes', action='store_true'); s.add_argument('--force', action='store_true', help='move a locked part')
    s = sub.add_parser('swap-pin', help='move a net to a free pad of the same part (or exchange two pads\' nets)')
    common(s)
    s.add_argument('ref'); s.add_argument('net'); s.add_argument('pin', help='the pad number to move the net to')
    s.add_argument('--exchange', action='store_true', help='the pad has a net: swap the two')
    s = sub.add_parser('add-via', help='a through via of a net at a point, with an optional stub')
    common(s)
    s.add_argument('net'); s.add_argument('at', type=_xy, help='x,y in mm')
    s.add_argument('--via', help='diameter,drill in mm'); s.add_argument('--layer', help='the stub\'s layer')
    s.add_argument('--to', type=_xy, help='the stub\'s other end, x,y'); s.add_argument('--width', type=float)
    s.add_argument('--rip', action='store_true', help='remove other nets\' tracks and vias in the way')
    s = sub.add_parser('add-track', help='a track of a net along points on one layer')
    common(s)
    s.add_argument('net'); s.add_argument('layer'); s.add_argument('points', nargs='+', type=_xy, help='x,y x,y ...')
    s.add_argument('--width', type=float)
    s = sub.add_parser('straighten', help='fewer, straighter tracks: runs between pads, vias and branches become the fewest '
                                          '0/45/90 degree pieces that keep clear; checked with KiCad DRC')
    common(s)
    s.add_argument('--nets', help='only nets matching this regex')
    s.add_argument('--locked', action='store_true', help='locked tracks too (the router locks the tracks of its bus stages)')
    s.add_argument('--no-drc', action='store_true', help='skip the DRC check and roll-back (faster; check the board yourself)')
    s.add_argument('--passes', type=int, default=2)
    s = sub.add_parser('sync', help='carry a routed copy into the KiCad project: the board (zones filled), its rules and '
                                    'net classes, pin swaps and part changes into the schematic, the pin constraints; '
                                    'checked against the project as it was (DRC, parity, ERC)')
    s.add_argument('routed', help='the routed .kicad_pcb (its .kicad_pro, .kicad_dru and assign.json next to it)')
    s.add_argument('project', help='the KiCad project folder (or its .kicad_pro); KiCad must not have it open')
    s.add_argument('--xdc', help='pin constraints (.xdc) to update with the moved pins')
    s.add_argument('--xdc-ref', help='the part the constraints are for (default: the part with the most moved pins)')
    s.add_argument('--pinout', help='the FPGA package file (e.g. xc7a35tcsg325pkg.txt): check the new constraints against it '
                                    '(banks, VCCO, clocks, pairs, configuration pins); nothing is written when it fails')
    s.add_argument('--netclasses', choices=('keep', 'routed'), default='keep',
                   help='keep: the project\'s net classes (the routing project\'s new classes added); routed: take the routing project\'s')
    s.add_argument('--lib', help='the project footprint library for parts from libraries the project does not know (default: the project name)')
    s.add_argument('--dry-run', action='store_true', help='report what would change; write nothing in the project')
    s.add_argument('--no-check', action='store_true', help='skip the DRC/parity/ERC before and after')
    s.add_argument('--config', help='route.json: the KiCad paths')
    s.add_argument('--json', action='store_true', help='print the full result as JSON')


def _print_edit(cmd, r, as_json):
    import json
    if as_json:
        print(json.dumps(r, indent=1)); return
    for w in r.get('warnings', []):
        print('warning:', w)
    if cmd == 'viaspot':
        print('%s: %d of %d spots free (via %.2f/%.2f, clearance %.2f%s)' % (r['net'], r['free'], r['checked'], r['via'][0], r['via'][1],
                                                                             r['clearance'], ', pads only' if r['pads_only'] else ''))
        for p in r['spots']:
            print('  (%.2f, %.2f)  margin %+.3f  nearest: %s' % (p['x'], p['y'], p['margin'], p['nearest']))
        return
    if cmd == 'decap-check':
        from .decap import report_lines
        print('\n'.join(report_lines(r, max_lines=10 ** 6)))
        if getattr(r, 'get', None) and r.get('_all'):
            print('\ncaps (supply pad to the nearest power pin):')
            for c in r['caps']:
                print('  %-6s %-8s %-12s %s  %6s mm to %-8s path %s%s' % (c['ref'], c['value'] or '?', c['net'], c['side'],
                      '-' if c['mm'] is None else '%.1f' % c['mm'], c.get('pin') or '-',
                      '-' if c.get('path_mm') is None else '%.1f mm, %d vias' % (c['path_mm'], c['vias']),
                      ('  at ' + c['at_choke']) if c.get('at_choke') else ''))
            print('power pins (not on area arrays): nearest cap of the net')
            for p in r['pins']:
                print('  %-10s %-12s %s' % (p['pin'], p['net'], '%s %.1f mm' % (p['cap'], p['mm']) if p['cap'] else 'none'))
        return
    if cmd == 'em-check':
        from .emaware import check_lines
        print('\n'.join(check_lines(r, r.get('_limit', 60))))
        return
    if cmd == 'layout-check':
        from .layoutrules import report_lines
        print('\n'.join(report_lines(r, max_lines=10 ** 6)))
        return
    if cmd == 'dfm':
        from .hygiene import dfm_lines
        print('\n'.join(dfm_lines(r)))
        return
    if cmd == 'drc-gate':
        print('DRC gate %s' % ('passed' if r['passed'] else 'FAILED'))
        for x in r['failures']:
            print('  - ' + x)
        if r['open']:
            print('  open: ' + '; '.join(r['open']))
        print('the project\'s DRC: ' + (', '.join('%s %d' % kv for kv in sorted(r['project_violations'].items())) or 'clean'))
        if r.get('ignored'):
            print('checks the project turns off: ' + ', '.join(r['ignored']))
        if r.get('strict') is not None:
            print('strict profile: ' + (', '.join('%s %d' % kv for kv in sorted(r['strict'].items())) or 'clean'))
        return
    if cmd == 'silk':
        print('%d reference texts moved, %d labels shown, %d hidden; %d user-facing parts with no room for a label; %d '
              'silkscreen lines cut back from pads and other parts\' silkscreen (%d of them removed)' % (
            len(r['moves']), len(r['shown']), len(r['hidden']), len(r['no_room']), len(r['clip']),
            sum(1 for c in r['clip'] if not c['pieces'])))
        for m in r['moves'] + r['shown']:
            print('  %-6s to %.2f, %.2f  %.2f mm%s%s: %s' % (m['ref'], m['x'], m['y'], m['h'], ', turned' if m['angle'] else '',
                                                          ', over other parts' if m['over_parts'] else '', m['why']))
        for m in r['hidden']:
            print('  %-6s hidden: %s' % (m['ref'], m['why']))
        for m in r['no_room']:
            print('  %-6s NO ROOM: %s' % (m['ref'], m['why']))
        if r.get('out'):
            print('written: %s' % r['out'])
            if r.get('drc_before') and r.get('drc_after'):
                print('KiCad silkscreen DRC before -> after: ' + ', '.join('%s %d -> %d' % (k, r['drc_before'][k], r['drc_after'][k])
                                                                         for k in r['drc_before']))
        return
    if cmd == 'stubs':
        print('%d stubs removed (%d into a pour, %d open), %d ends extended to a pad centre, %d short leftovers removed, '
              '%d joints merged; %d kept' % (len(r['stubs']), sum(1 for x in r['stubs'] if x['why'] == 'pour'),
                                             sum(1 for x in r['stubs'] if x['why'] == 'open'), len(r['snapped']),
                                             len(r['short']), len(r['merged']), len(r['kept'])))
        for x in r['stubs'] + r['short']:
            print('  removed %-6s %-24s %s %.3f,%.3f-%.3f,%.3f' % (x['why'], x['net'].split('/')[-1], x['layer'], x['a'][0], x['a'][1],
                                                                x['b'][0], x['b'][1]))
        for x in r['snapped']:
            print('  extended %-24s %s end %.3f,%.3f to the centre of %s (%.3f mm off)' % (
                x['net'].split('/')[-1], x['layer'], x['end'][0], x['end'][1], x['pad'], x['off']))
        for x in r['kept']:
            print('  kept     %-24s %s %.3f,%.3f-%.3f,%.3f: %s' % (x['net'].split('/')[-1], x['layer'], x['a'][0], x['a'][1],
                                                                 x['b'][0], x['b'][1], x['why']))
        if r.get('refused'):
            print('not written: the DRC got worse (%s)' % ', '.join(r['refused']))
        elif r.get('out'):
            print('written: %s%s' % (r['out'], '; unconnected %d -> %d' % tuple(r['unconnected']) if r.get('unconnected') else ''))
        else:
            print('(dry run: nothing written)' if r['remove'] or r['add'] else 'nothing to tidy')
        return
    if cmd == 'fence':
        print('%d fence vias (%s, via %.2f/%.2f) along %d RF nets; %d spots refused (copper, holes, edge)%s' % (
            len(r['vias']), r['net'], r['via'][0], r['via'][1], len(r['nets']), r['refused'],
            '' if r.get('out') else ' (dry run: nothing written)'))
        if r.get('why'):
            print('  refused for: ' + ', '.join('%s %d' % kv for kv in sorted(r['why'].items(), key=lambda kv: -kv[1])))
        for n, k in sorted(r['nets'].items()):
            print('  %-40s %d' % (n, k))
        if r.get('out'):
            print('written:', r['out'])
            print('logged in', r['change_log'])
        return
    if cmd == 'sync':
        print(open(r['report']).read())
        print('report: %s' % r['report'])
        return
    if cmd == 'straighten':
        b, f = r['before'], r['after']
        print('%-22s %10s %10s' % ('', 'before', 'after'))
        for k, lab in (('segments', 'segments'), ('vias', 'vias'), ('length_mm', 'length (mm)'),
                       ('shorter_than_0.1mm', 'shorter than 0.1 mm'), ('off_angle', 'not 0/45/90 degrees'),
                       ('corners_90', '90 degree corners')):
            print('%-22s %10s %10s' % (lab, b[k], f[k]))
        print('%d nets straightened, %d corners chamfered' % (r['nets_changed'], r.get('chamfered', 0)))
        print('left alone: %d nets (%s)' % (len(r['excluded']), ', '.join(
            sorted({v for v in r['excluded'].values()})) or 'none'))
        if r['kept_back']:
            print('put back after DRC: ' + ', '.join(sorted(n.split('/')[-1] for n in r['kept_back'])))
        if r['drc']:
            print('KiCad DRC of the result: %d unconnected, %s' % (r['drc']['unconnected'], r['drc']['violations']))
        print('written: %s (change log %s)' % (r['out'], r['change_log']))
        return
    if cmd == 'near':
        for t in r['tracks']:
            print('track %-16s %-7s (%.2f, %.2f)-(%.2f, %.2f) w%.2f %s' % (t['net'], t['layer'], *t['a'], *t['b'], t['w'], t['uuid']))
        for v in r['vias']:
            print('via   %-16s (%.2f, %.2f) d%.2f %s' % (v['net'], *v['at'], v['d'], v['uuid']))
        for p in r['pads']:
            print('pad   %-10s %-16s (%.2f, %.2f) %s %s' % (p['pad'], p['net'], *p['at'], '/'.join(p['layers']), p['function']))
        for p in r['parts']:
            print('part  %-10s %s side %s at (%.2f, %.2f) %s' % (p['ref'], p['value'], p['side'], *p['at'], p['footprint']))
        for z in r['zones']:
            print('zone  %-16s %s %s covers %s' % (z['net'], z['name'], ','.join(z['layers']), z['covers']))
        for z in r['rule_areas']:
            print('rule area %s %s: no %s (covers %s)' % (z['name'], ','.join(z['layers']), ', '.join(z['no']) or '-', z['covers']))
        return
    for g in r.get('ripped', []) + r.get('ripped_clashes', []):
        print('ripped %s %s %s%s' % (g['kind'], g['net'], g['layer'] or '', ' (%s)' % g['violation'] if g.get('violation') else ''))
    if 'moved' in r:
        for m in r['moved']:
            print('%s.%s -> %s.%s: %s (%s -> %s)' % (r['ref'], m['from'], r['ref'], m['to'], m['net'], m['from_function'] or '?', m['to_function'] or '?'))
        print(r['follow_up'])
    if cmd in ('swap-footprint', 'move-part'):
        print('%s %s on %s at (%.3f, %.3f) rot %g' % (r['ref'], r['footprint'], r['side'], r['at'][0], r['at'][1], r['rot']))
    print('logged in', r['change_log'])


def dispatch_edit(a):
    import json
    from . import boardedit as E
    cfg = None
    if getattr(a, 'config', None):
        cfg = json.load(open(a.config))
    via = [float(v) for v in a.via.split(',')] if getattr(a, 'via', None) else None
    try:
        if a.cmd == 'viaspot':
            r = E.viaspot(a.board, a.net, a.box, via=via, pads_only=a.pads_only, neckdown_refs=a.neckdown,
                          neck_clearance=a.neck_clearance, cfg=cfg, top=a.top)
        elif a.cmd == 'near':
            r = E.near(a.board, a.box, cfg=cfg)
        elif a.cmd == 'decap-check':
            cfg = dict(cfg or {})
            d = dict(cfg.get('decap') if isinstance(cfg.get('decap'), dict) else {})
            for k in ('max_mm', 'bulk_mm', 'small_uf'):
                if getattr(a, k) is not None:
                    d[k] = getattr(a, k)
            cfg['decap'] = d
            r = E.decap_check(a.board, cfg=cfg)
            r['_all'] = a.all
        elif a.cmd == 'em-check':
            r = E.em_check(a.board, cfg=cfg, nets=a.nets)
            r['_limit'] = a.limit
        elif a.cmd == 'silk':
            cfg = dict(cfg or {})
            if a.rules:
                extra = json.load(open(a.rules))
                cfg['layout_rules'] = dict(cfg.get('layout_rules') or {}, **extra.get('layout_rules', extra))
            r = E.silk(a.board, None if a.dry_run else a.out, cfg=cfg)
        elif a.cmd in ('layout-check', 'fence'):
            cfg = dict(cfg or {})
            if a.rules:
                extra = json.load(open(a.rules))
                cfg['layout_rules'] = dict(cfg.get('layout_rules') or {}, **extra.get('layout_rules', extra))
            if a.cmd == 'layout-check':
                r = E.layout_check(a.board, cfg=cfg)
            else:
                r = E.fence(a.board, None if a.dry_run else a.out, cfg=cfg)
        elif a.cmd == 'stubs':
            r = E.stubs(a.board, None if a.dry_run else a.out, cfg=cfg, check_drc=not a.no_drc, locked=a.locked)
        elif a.cmd == 'drc-gate':
            r = E.drc_gate(a.board, cfg=cfg)
        elif a.cmd == 'dfm':
            r = E.dfm(a.board, cfg=cfg)
        elif a.cmd == 'rip-drc':
            r = E.rip_drc(a.board, a.out, drc=a.drc, types=a.types, refs=a.refs, uuids=a.uuids, cfg=cfg)
        elif a.cmd == 'swap-footprint':
            nets = dict(x.split('=', 1) for x in a.net)
            r = E.swap_footprint(a.board, a.out, a.ref, a.footprint, value=a.value, nets=nets, at=a.at, rot=a.rot,
                                 side=a.side, rip_clashes=not a.keep_clashes, cfg=cfg)
        elif a.cmd == 'move-part':
            r = E.move_part(a.board, a.out, a.ref, at=a.at, by=a.by, rot=a.rot, side=a.side, rip_clashes=not a.keep_clashes,
                            force=a.force, cfg=cfg)
        elif a.cmd == 'swap-pin':
            r = E.swap_pin(a.board, a.out, a.ref, a.net, a.pin, exchange=a.exchange, cfg=cfg)
        elif a.cmd == 'add-via':
            r = E.add_via(a.board, a.out, a.net, a.at, via=via, layer=a.layer, to=a.to, width=a.width, rip=a.rip, cfg=cfg)
        elif a.cmd == 'straighten':
            if cfg and cfg.get('project') and not os.path.isabs(cfg['project']):
                cfg['project'] = os.path.join(os.path.dirname(os.path.abspath(a.config)), cfg['project'])
            r = E.straighten(a.board, a.out, cfg=cfg, nets=a.nets, check_drc=not a.no_drc, passes=a.passes,
                             locked=a.locked, log=lambda *x: print(*x, file=sys.stderr))
        elif a.cmd == 'sync':
            from .sync import sync
            r = sync(a.routed, a.project, xdc=a.xdc, xdc_ref=a.xdc_ref, pinout=a.pinout, netclasses=a.netclasses, lib=a.lib,
                     dry_run=a.dry_run, validate=not a.no_check, cfg=cfg, log=lambda *x: print(*x, file=sys.stderr))
        else:
            r = E.add_track(a.board, a.out, a.net, a.layer, a.points, width=a.width, cfg=cfg)
    except E.EditError as e:
        sys.exit(str(e))
    _print_edit(a.cmd, r, a.json)
    if a.cmd == 'sync' and r.get('ok') is False:
        sys.exit(1)
    if a.cmd == 'drc-gate' and not r['passed']:
        sys.exit(r['exit_code'] or 0)


def dispatch(a):
    """True when a is one of these subcommands (and it ran)"""
    from .fpga import cli as fpga_cli
    if fpga_cli.dispatch(a):
        return True
    if a.cmd == 'docs':
        if not a.name:
            for k in sorted(DOCS):
                print('%-15s %s' % (k, DOCS[k][1]))
            print('\npcb-router docs <name>   (or --path for the file)')
        elif a.path:
            print(doc_path(a.name))
        else:
            sys.stdout.write(read_doc(a.name))
        return True
    if a.cmd in EDITS:
        dispatch_edit(a)
        return True
    if a.cmd == 'mcp':
        try:
            from .mcp_server import serve
        except ImportError as e:
            if 'mcp' not in str(e):
                raise
            sys.exit('the MCP server needs the mcp package (a dependency of pcb-router): pip install "mcp>=1.12" (%s)' % e)
        serve(roots=a.root)
        return True
    return False
