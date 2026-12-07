# groups.py : the router's FPGA pin-swap groups (route.json parts.<ref>.flexible) from the package pinout, the XDC
# and the board: one flexible group per I/O bank and I/O standard; fixed what may not move (clock inputs on
# clock-capable pins, transceiver and reference-clock pins, configuration pins, VREF pins a bank needs,
# differential pairs, and what the user marks timing-critical). Every port gets a decision with its reason, so
# an agent or a person can review the groups before a run.
import re

CLOCK_NAME = re.compile(r'(CLK|CLOCK|_CK(_[PN])?$|^CK_|MCLK|SCLK|BCLK|REFCLK)', re.I)


def _free(net):
    return not net or net.startswith('unconnected-')


def _short(net):
    return (net or '').rsplit('/', 1)[-1]


def generate(pkg, cons, pads=None, ref='U1', critical=(), pairs='fixed', clocks='fixed'):
    """-> {'part', 'device', 'flexible': [group], 'decisions': [...], 'reserved': [...], 'not_in_xdc': [...],
    'warnings': [...], 'errors': [...]}

    pkg: pinout.Package; cons: xdc.Constraints; pads: {ball: {'net', 'fn'}} of the FPGA on the board (None: the
    groups name the XDC ports, `(^|/)PORT$`); critical: regexes on port or net names that must stay; pairs:
    'fixed' (both pins of a differential pair stay) or 'move' (P nets only on P pins, N on N: the router does not
    keep partners together, so check the result with fpga-check); clocks: 'fixed' or 'allow' (a clock input may
    move to another clock-capable pin of its class in the bank)."""
    rules = pkg.rules
    crit = [re.compile(c) for c in critical or ()]
    roles, cfg_why = rules.config_roles(cons.design)
    errors, warnings, decisions, reserved, not_in_xdc = [], [], [], [], []
    ball_port = {}
    for name, port in sorted(cons.ports.items()):
        b = port.ball
        if not b:
            if port.props:
                warnings.append('port %s has properties but no PACKAGE_PIN: not placed, left out' % name)
            continue
        if b not in pkg.pins:
            errors.append('port %s: ball %s is not a pin of %s (line %s)' % (name, b, pkg.device, port.lines.get('PACKAGE_PIN') or port.lines.get('LOC')))
            continue
        if b in ball_port:
            errors.append('ports %s and %s are both on ball %s' % (ball_port[b], name, b))
            continue
        ball_port[b] = name
    pair_list = cons.pairs(rules)
    pair_of = {}
    for p, n in pair_list:
        pair_of[p] = (p, n)
        if n:
            pair_of[n] = (p, n)

    def net_of(b):
        return pads[b]['net'] if pads and b in pads else None

    # every port: what it is and whether it may move
    info = {}            # port -> {'ball', 'pin', 'std', 'fixed': reason or None, ...}
    for b, name in sorted(ball_port.items(), key=lambda x: x[1]):
        port = cons.ports[name]; pin = pkg.pins[b]; std = port.iostandard
        net = net_of(b)
        d = {'port': name, 'ball': b, 'pin': pin.name, 'bank': pin.bank, 'iostandard': std, 'net': net}
        if pads is not None and _free(net):
            warnings.append('port %s is on %s, which has no net on the board: the XDC and the board disagree' % (name, b))
        elif pads is not None and _short(net) != name and not re.sub(r'[\[\]]', '', name) in _short(net):
            d['note'] = 'board net %s, XDC port %s' % (net, name)
        if pin.kind in ('gt', 'gt_refclk'):
            d.update(decision='fixed', reason='transceiver %s pin (%s, quad %s): the lane and its reference clock are '
                     'set by the IP core and the package, not swappable' % ('reference-clock' if pin.kind == 'gt_refclk' else 'lane', pin.name, pin.bank))
        elif pin.kind != 'io':
            d.update(decision='fixed', reason='dedicated %s pin (%s)' % (pin.kind, pin.name))
        else:
            why = None
            hit = [c.pattern for c in crit if c.search(name) or (net and c.search(net))]
            used_roles = sorted(set(pin.multi) & roles)
            if hit:
                why = 'marked timing-critical (%s)' % ', '.join(hit)
            elif used_roles:
                why = 'configuration pin: %s is %s, wired to the configuration source in CONFIG_MODE %s' % (b, '/'.join(used_roles), cons.design.get('CONFIG_MODE') or '(not set: SPI x4 assumed)')
            elif name in cons.clocks:
                bad = rules.clock_ok(pin, std)
                if bad:
                    errors.append('clock %s (create_clock %s) on %s: %s' % (name, cons.clocks[name]['name'], b, bad))
                    why = 'clock input (create_clock %s), but %s: kept where it is; fix it in the pin plan' % (cons.clocks[name]['name'], bad)
                elif clocks == 'allow':
                    d['allow'] = 'MRCC' if pin.clock == 'MRCC' else (pin.clock if pin.clock in ('GC', 'HDGC') else 'MRCC|SRCC')
                else:
                    why = 'clock input (create_clock %s) on clock-capable %s %s' % (cons.clocks[name]['name'], pin.clock, b)
            elif CLOCK_NAME.search(name) and pin.clock:
                if clocks == 'allow' and not rules.clock_ok(pin, std):
                    d['allow'] = 'MRCC' if pin.clock == 'MRCC' else 'MRCC|SRCC'
                else:
                    why = 'named like a clock and on clock-capable %s %s: taken as a clock input (no create_clock in the XDC)' % (pin.clock, b)
            elif name in pair_of:
                p, n = pair_of[name]
                if pairs == 'move':
                    d['allow'] = r'_L\d+%s_' % pin.polarity
                    d['note'] = (d.get('note', '') + '; ' if d.get('note') else '') + \
                        'differential pair %s/%s: may move, P only on P pins and N on N; the router does not keep the two together: run fpga-check after' % (p, n or '(N placed by the tools)')
                else:
                    why = 'differential pair %s/%s: both pins stay (the router swaps single pins, so a moving pair would split)' % (p, n or '(N on %s, placed by the tools)' % (pkg.partner(b).ball if pkg.partner(b) else '?'))
            if why:
                d.update(decision='fixed', reason=why)
            else:
                d.update(decision='flexible', reason=None)
                if CLOCK_NAME.search(name) and not pin.clock and name not in cons.clocks:
                    d['note'] = (d.get('note', '') + '; ' if d.get('note') else '') + \
                        'named like a clock, but on a plain pin and without create_clock: taken as data (an output or a slow clock); mark it critical to keep it'
        info[name] = d
        decisions.append(d)

    # per bank: standards, VCCO, VREF, reserved pins, then the groups
    groups = []
    banks = sorted({d['bank'] for d in info.values() if pkg.pins[d['ball']].kind == 'io'}, key=lambda b: (len(b), b))
    for bank in banks:
        io = {p.ball: p for p in pkg.bank_pins(bank)}
        ds = [d for d in info.values() if d['bank'] == bank and d['ball'] in io]
        stds = sorted({d['iostandard'] or '(none)' for d in ds})
        vccos = {}
        for s in stds:
            v = rules.vcco(s if s != '(none)' else None)
            if v is not None:
                vccos.setdefault(v, []).append(s)
            why = rules.io_type_ok(s, next(iter(io.values())).io_type)
            if why:
                errors.append('bank %s: %s' % (bank, why))
        if len(vccos) > 1:
            errors.append('bank %s mixes I/O standards of different VCCO: %s (one VCCO per bank)' % (
                bank, '; '.join('%s V: %s' % (v, ', '.join(s)) for v, s in sorted(vccos.items()))))
        if '(none)' in stds:
            warnings.append('bank %s: ports without IOSTANDARD (%s): grouped apart; Vivado refuses unset standards on a bitstream' % (
                bank, ', '.join(d['port'] for d in ds if not d['iostandard'])))
        internal = 'INTERNAL_VREF' in cons.banks.get(bank, {})
        vref_std = sorted(s for s in stds if rules.needs_vref(s))
        res = {}
        for b, p in io.items():
            if b in ball_port:
                continue
            used = sorted(set(p.multi) & roles)
            if used:
                res[b] = '%s is a configuration pin (%s) in this mode: no net may move onto it' % (b, '/'.join(used))
            elif p.vref and vref_std and not internal:
                res[b] = 'VREF pin of bank %s, which uses %s without INTERNAL_VREF: the reference voltage goes here' % (bank, ', '.join(vref_std))
        for d in ds:
            if pkg.pins[d['ball']].vref and vref_std and not internal:
                errors.append('port %s is on VREF pin %s, but bank %s needs it for %s (or set INTERNAL_VREF)' % (d['port'], d['ball'], bank, ', '.join(vref_std)))
            p, n = pair_of.get(d['port'], (None, None))
            if p == d['port'] and not n:
                q = pkg.partner(d['ball'])
                if q and q.ball not in ball_port:
                    res[q.ball] = 'N side of %s (%s): taken by the tools for the pair' % (d['port'], d['ball'])
        for b, why in sorted(res.items()):
            reserved.append({'ball': b, 'bank': bank, 'pin': io[b].name, 'reason': why})
        if pads is not None:
            for b in sorted(io):
                if b not in ball_port and not _free(net_of(b)):
                    not_in_xdc.append({'ball': b, 'bank': bank, 'pin': io[b].name, 'net': net_of(b),
                                       'reason': 'a net on the board that the XDC does not name: it stays (a pin held by a net outside the group is not a slot)'})
        free = [b for b in io if b not in ball_port and b not in res and (pads is None or _free(net_of(b)))]
        pins_re = _pins_regex(bank, io, pads)
        for s in stds:
            mine = [d for d in ds if (d['iostandard'] or '(none)') == s]
            mov = [d for d in mine if d['decision'] == 'flexible']
            if not mov:
                continue
            if len(mov) < 2 and not free:
                for d in mov:
                    d.update(decision='fixed', reason='the only %s net in bank %s and no free pin there: nothing to swap with' % (s, bank))
                continue
            single = len(stds) == 1
            name = 'bank%s' % bank if single else 'bank%s_%s' % (bank, re.sub(r'\W', '_', s))
            pat = {}
            for d in mine:
                if pads is None:
                    pat[d['port']] = '(^|/)%s$' % _esc(d['port'])
                elif not _free(d['net']):
                    pat[d['port']] = '^%s$' % _esc(d['net'])
            nets = [pat[d['port']] for d in mine if d['port'] in pat]
            fixed = sorted({d['ball'] for d in mine if d['decision'] == 'fixed'} | set(res), key=_ballsort)
            g = {'name': name, 'pins': pins_re, 'nets': nets, 'fixed': fixed}
            allow = {}
            for d in mov:
                if d.get('allow') and d['port'] in pat:
                    allow[pat[d['port']]] = d['allow']
            if allow:
                g['allow'] = allow
            if not single:
                g['spares'] = False
            nfx = len([d for d in mine if d['decision'] == 'fixed'])
            g['comment'] = ('generated by pcb-router fpga-groups from %s and %s: %d nets may move, %d stay (%s)%s%s' % (
                _base(pkg.source) or pkg.device, _base(cons.source) or 'the XDC', len(mov), nfx,
                ', '.join('%s %s' % (d['ball'], d['port']) for d in mine if d['decision'] == 'fixed') or 'none',
                ', %d pins kept free (%s)' % (len(res), ', '.join(sorted(res, key=_ballsort))) if res else '',
                '' if single else '; bank %s has %d I/O standards: each in its own group, swaps only among its own pins' % (bank, len(stds))))
            for d in mov:
                d['group'] = name
            for d in mine:
                d.setdefault('group', name)
            groups.append(g)
    for d in decisions:
        if d['decision'] == 'flexible' and not d.get('group'):
            d.update(decision='fixed', reason='no group was made for its bank')
    unclocked = [d['port'] for d in decisions if (d.get('reason') or '').startswith('named like a clock and on')]
    if unclocked:
        warnings.append('no create_clock for %s: taken as clock inputs by name; add create_clock (timing) or mark them '
                        'critical to make it explicit' % ', '.join(unclocked))
    return {'part': ref, 'device': pkg.device, 'config': cfg_why, 'flexible': groups, 'decisions': decisions, 'reserved': reserved,
            'not_in_xdc': not_in_xdc, 'config_mode': cons.design.get('CONFIG_MODE'), 'warnings': warnings, 'errors': errors,
            'skipped_xdc': [{'line': l, 'text': t} for l, t in cons.skipped]}


def _base(p):
    import os
    return os.path.basename(p) if p else None


def _ballsort(b):
    m = re.match(r'^([A-Z]+)(\d+)$', b)
    return (m.group(1), int(m.group(2))) if m else (b, 0)


def _pins_regex(bank, io, pads):
    """a regex on the pin function selecting exactly the bank's I/O balls on the board's footprint"""
    std = '^IO_.*_%s$' % bank
    if pads is None:
        return std
    rx = re.compile(std)
    sel = {b for b, p in pads.items() if rx.search(p.get('fn') or '')}
    if sel == set(io):
        return std
    fns = sorted({(pads.get(b) or {}).get('fn') or '' for b in io})
    if '' in fns:
        raise ValueError('the board\'s FPGA pads have no pin function on some bank %s balls (%s): the router selects '
                         'group pins by pin function; use a symbol with pin names' % (bank, ', '.join(sorted(b for b in io if not (pads.get(b) or {}).get('fn')))))
    return '^(%s)$' % '|'.join(re.escape(f) for f in fns)


# --- into a route.json ----------------------------------------------------------------------------------------

def merge(cfg, res, keep_fixed=True):
    """cfg (a route.json dict) with res's groups as parts.<ref>.flexible. An existing group of the same name keeps
    its other keys (escape ...) and its bus:<name> entries; groups the generator does not make are kept as they
    are. keep_fixed: pins the existing group fixes stay fixed even when no pin rule asks for it (they are the
    designer's intent: a net that must leave the BGA on one side, a test pad); False drops them.
    Returns (new cfg, [change lines])."""
    import copy
    cfg = copy.deepcopy(cfg)
    part = cfg.setdefault('parts', {}).setdefault(res['part'], {})
    old = {g.get('name'): g for g in part.get('flexible', [])}
    out, changes = [], []
    for g in res['flexible']:
        o = old.pop(g['name'], None)
        n = dict(g)
        if o:
            for k, v in o.items():
                if k not in ('pins', 'nets', 'fixed', 'allow', 'spares', 'comment'):
                    n[k] = v
            bus = [s for s in (o.get('nets') if isinstance(o.get('nets'), list) else [o.get('nets')]) if s and s.startswith('bus:')]
            if bus:
                n['nets'] = bus + n['nets']
            mine = [b for b in o.get('fixed', []) if b not in n['fixed']]
            if keep_fixed and mine:
                n['fixed'] = sorted(set(n['fixed']) | set(mine), key=_ballsort)
                g['fixed'] = n['fixed']
                changes.append('%s: kept fixed from the config (no pin rule asks for it; --replace-fixed drops it): %s' % (
                    n['name'], ', '.join(sorted(mine, key=_ballsort))))
                for d in res['decisions']:
                    if d['ball'] in mine and d.get('group') == n['name'] and d['decision'] == 'flexible':
                        d.update(decision='fixed', reason='fixed in the existing route.json (designer\'s choice, not a pin rule)')
            changes += diff_group(o, n)
        else:
            changes.append('%s: new group (%d nets, fixed %s)' % (g['name'], len(g['nets']), ', '.join(g['fixed']) or 'none'))
        out.append(n)
    for name, o in old.items():
        out.append(o)
        changes.append('%s: kept as it was (the generator made no group of that name)' % name)
    part['flexible'] = out
    return cfg, changes


def diff_group(o, n):
    L = []
    fo, fn = set(o.get('fixed', [])), set(n.get('fixed', []))
    if fn - fo:
        L.append('%s: now also fixed %s' % (n['name'], ', '.join(sorted(fn - fo, key=_ballsort))))
    if fo - fn:
        L.append('%s: no longer fixed %s' % (n['name'], ', '.join(sorted(fo - fn, key=_ballsort))))
    if o.get('pins') != n.get('pins'):
        L.append('%s: pins %s -> %s' % (n['name'], o.get('pins'), n.get('pins')))
    if o.get('allow') != n.get('allow'):
        L.append('%s: allow %s -> %s' % (n['name'], o.get('allow'), n.get('allow')))
    on = o.get('nets') if isinstance(o.get('nets'), list) else [o.get('nets')]
    if sorted(x for x in on if x) != sorted(n.get('nets', [])):
        L.append('%s: nets %d patterns -> %d' % (n['name'], len([x for x in on if x]), len(n.get('nets', []))))
    return L


def report_md(res):
    L = ['# FPGA pin-swap groups for %s (%s)' % (res['part'], res['device']), '']
    if res['errors']:
        L += ['## Errors', ''] + ['- ' + e for e in res['errors']] + ['']
    for g in res['flexible']:
        L += ['## %s' % g['name'], '', '- pins: `%s`' % g['pins'], '- nets: %d' % len(g['nets']),
              '- fixed: %s' % (', '.join(g['fixed']) or 'none')]
        if g.get('allow'):
            L.append('- allow: %s' % ', '.join('`%s` on `%s`' % kv for kv in g['allow'].items()))
        if g.get('spares') is False:
            L.append('- spares: false (bank shared with another I/O standard)')
        L.append('')
    L += ['## Every port', '', '| port | ball | pin | bank | standard | decision | group | reason / note |', '|---|---|---|---|---|---|---|---|']
    for d in sorted(res['decisions'], key=lambda d: (d['decision'], d['bank'] or '', d['port'])):
        L.append('| %s | %s | %s | %s | %s | %s | %s | %s |' % (d['port'], d['ball'], d['pin'], d['bank'], d['iostandard'] or '',
                                                           d['decision'], d.get('group', ''), '; '.join(x for x in (d.get('reason'), d.get('note')) if x)))
    if res['reserved']:
        L += ['', '## Pins kept free', ''] + ['- %s (%s, bank %s): %s' % (r['ball'], r['pin'], r['bank'], r['reason']) for r in res['reserved']]
    if res['not_in_xdc']:
        L += ['', '## Board nets the XDC does not name (they stay)', ''] + ['- %s (%s): %s' % (r['ball'], r['pin'], r['net']) for r in res['not_in_xdc']]
    if res['warnings']:
        L += ['', '## Warnings', ''] + ['- ' + w for w in res['warnings']]
    if res['skipped_xdc']:
        L += ['', '## XDC lines not evaluated', ''] + ['- line %d: `%s`' % (s['line'], s['text'][:120]) for s in res['skipped_xdc']]
    return '\n'.join(L) + '\n'


def _esc(s):
    """re.escape without the backslash before spaces (net names have them: '/FPGA to AD9363 interface/...')"""
    return re.escape(s).replace('\\ ', ' ')
