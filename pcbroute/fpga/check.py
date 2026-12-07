# check.py : a fast check of FPGA pin constraints against the package file, after pin swaps and before the vendor
# tool: every port on a real ball and no two on one; one VCCO per bank and standards the bank type supports; VREF
# pins free where a bank needs them; clocks on clock-capable pins (single-ended on the P side); differential pairs
# on the two pins of one pair; configuration pins untouched. With the constraints from before the swaps it also
# checks the moves: within the bank, transceivers and fixed pins unmoved. Vivado's own pin check stays the final
# word (DRC on an implemented design catches what this does not: clock regions, I/O banking of IP, SSN).
import re

from .groups import CLOCK_NAME


def check(pkg, after, before=None, fixed=None):
    """-> {'ok', 'errors', 'warnings', 'moved', 'checked'}. after, before: xdc.Constraints; fixed: balls that must
    keep their port (e.g. the generated groups' fixed lists)"""
    rules = pkg.rules
    errors, warnings = [], []
    ball = {}
    for n, p in sorted(after.ports.items()):
        b = p.ball
        if not b:
            continue
        if b not in pkg.pins:
            errors.append('%s: ball %s is not a pin of %s' % (n, b, pkg.device)); continue
        if b in ball:
            errors.append('%s and %s are both on %s' % (ball[b], n, b)); continue
        if pkg.pins[b].kind not in ('io', 'gt', 'gt_refclk'):
            errors.append('%s is on %s (%s), which is not a user I/O pin' % (n, b, pkg.pins[b].name))
        ball[b] = n
    pairs = after.pairs(rules)
    for p, n in pairs:                       # the N side the tools place for a P-only constraint
        if not n and after.ports[p].ball in pkg.pins:
            q = pkg.partner(after.ports[p].ball)
            if q and q.ball in ball:
                errors.append('%s is differential: its N side %s is taken by %s' % (p, q.ball, ball[q.ball]))
    # banks
    banks = {}
    for b, n in ball.items():
        pin = pkg.pins[b]
        if pin.kind == 'io':
            banks.setdefault(pin.bank, []).append(n)
    for bank, ports in sorted(banks.items()):
        stds = sorted({after.ports[n].iostandard for n in ports if after.ports[n].iostandard})
        v = {}
        for s in stds:
            x = rules.vcco(s)
            if x is not None:
                v.setdefault(x, []).append(s)
            why = rules.io_type_ok(s, pkg.bank_pins(bank)[0].io_type)
            if why:
                errors.append('bank %s: %s' % (bank, why))
        if len(v) > 1:
            errors.append('bank %s needs more than one VCCO: %s' % (bank, '; '.join('%s V for %s' % (k, ', '.join(s)) for k, s in sorted(v.items()))))
        vs = [s for s in stds if rules.needs_vref(s)]
        if vs and 'INTERNAL_VREF' not in after.banks.get(bank, {}):
            for n in ports:
                if pkg.pins[after.ports[n].ball].vref:
                    errors.append('%s is on VREF pin %s, which bank %s needs for %s (or set INTERNAL_VREF)' % (n, after.ports[n].ball, bank, ', '.join(vs)))
        unset = [n for n in ports if not after.ports[n].iostandard]
        if unset:
            warnings.append('bank %s: no IOSTANDARD for %s' % (bank, ', '.join(unset)))
    # clocks: create_clock ports, and (with before) ports named like clocks that were on clock-capable pins
    clk = set(after.clocks)
    if before:
        for n, p in before.ports.items():
            if p.ball in pkg.pins and pkg.pins[p.ball].clock and CLOCK_NAME.search(n):
                clk.add(n)
    for n in sorted(clk):
        p = after.ports.get(n)
        if not p or p.ball not in pkg.pins:
            continue
        why = rules.clock_ok(pkg.pins[p.ball], p.iostandard)
        if why:
            errors.append('clock %s on %s: %s' % (n, p.ball, why))
    # pairs
    for p, n in pairs:
        bp = after.ports[p].ball
        if bp not in pkg.pins:
            continue
        pin = pkg.pins[bp]
        if pin.polarity != 'P':
            errors.append('pair %s/%s: %s is on %s, not a P pin' % (p, n or '-', p, pin.name))
        if n:
            bn = after.ports[n].ball
            q = pkg.partner(bp)
            if bn and (not q or q.ball != bn):
                errors.append('pair %s/%s split: %s on %s, %s on %s (the pair is %s/%s)' % (
                    p, n, p, bp, n, bn, bp, q.ball if q else '?'))
    # configuration pins
    roles, why = rules.config_roles(after.design)
    on_cfg = {n: sorted(set(pkg.pins[b].multi) & roles) for b, n in ball.items() if set(pkg.pins[b].multi) & roles}
    # moves
    moved = []
    if before:
        bb = {}
        for n, p in before.ports.items():
            if p.ball:
                bb[n] = p.ball
        for n, p in sorted(after.ports.items()):
            if n not in bb or not p.ball or p.ball == bb[n]:
                continue
            a, b = pkg.pins.get(bb[n]), pkg.pins.get(p.ball)
            m = {'port': n, 'from': bb[n], 'to': p.ball, 'bank': b.bank if b else None}
            moved.append(m)
            if a and b and a.bank != b.bank:
                errors.append('%s moved from bank %s (%s) to bank %s (%s)' % (n, a.bank, bb[n], b.bank, p.ball))
            if a and a.kind in ('gt', 'gt_refclk'):
                errors.append('transceiver pin %s moved (%s -> %s)' % (n, bb[n], p.ball))
            if a and set(a.multi) & roles:
                errors.append('%s moved off configuration pin %s (%s)' % (n, bb[n], '/'.join(sorted(set(a.multi) & roles))))
            if b and set(b.multi) & roles:
                errors.append('%s moved onto configuration pin %s (%s)' % (n, p.ball, '/'.join(sorted(set(b.multi) & roles))))
            if fixed and bb[n] in fixed:
                errors.append('%s moved off fixed pin %s' % (n, bb[n]))
            if before.ports[n].iostandard != p.iostandard:
                warnings.append('%s: I/O standard %s -> %s' % (n, before.ports[n].iostandard, p.iostandard))
        gone = sorted(set(bb) - {n for n, p in after.ports.items() if p.ball})
        new = sorted({n for n, p in after.ports.items() if p.ball} - set(bb))
        if gone:
            warnings.append('ports no longer placed: %s' % ', '.join(gone))
        if new:
            warnings.append('ports placed only now: %s' % ', '.join(new))
    return {'ok': not errors, 'errors': errors, 'warnings': warnings, 'moved': moved,
            'checked': {'ports': len(ball), 'banks': {b: len(p) for b, p in sorted(banks.items())}, 'pairs': len(pairs),
                        'clocks': sorted(clk), 'config_pins': on_cfg, 'device': pkg.device}}


def report_md(res):
    L = ['# FPGA pin check (%s): %s' % (res['checked']['device'], 'OK' if res['ok'] else '%d errors' % len(res['errors'])), '',
         '%d ports in %s; %d differential pairs; clocks checked: %s' % (
             res['checked']['ports'], ', '.join('bank %s: %d' % kv for kv in res['checked']['banks'].items()),
             res['checked']['pairs'], ', '.join(res['checked']['clocks']) or 'none'), '']
    if res['errors']:
        L += ['## Errors', ''] + ['- ' + e for e in res['errors']] + ['']
    if res['warnings']:
        L += ['## Warnings', ''] + ['- ' + w for w in res['warnings']] + ['']
    if res['moved']:
        L += ['## Moved (%d)' % len(res['moved']), '', '| port | was | now | bank |', '|---|---|---|---|']
        L += ['| %s | %s | %s | %s |' % (m['port'], m['from'], m['to'], m['bank']) for m in res['moved']]
    L += ['', 'Run the vendor tool\'s pin check (Vivado: I/O planning, report_drc) on the result: it remains the final check.']
    return '\n'.join(L) + '\n'
