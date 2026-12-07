# decap.py : is every decoupling capacitor at the power pin it serves? A read-only check of a board's placement
# (pcb-router decap-check, MCP decap_check, and the "Decoupling" section of report.md after a run), because part
# moves, footprint swaps and the courtyard fixer can carry a cap away from its pin.
#
# A decoupling cap: a part matching cap_refs with two numbered pads, one on a ground net and one on another net (its
# supply). Any net with such a cap and an IC power pin is a supply, whatever its name. A power pin: a pad of an IC
# (ic_refs) whose pin type (from the schematic) is power_in / power_out, or, on a board without pin types, any IC
# pad on a supply. Pads without a number (the paste pads of KiCad's 0201 footprints) don't count.
#
# Per cap: the nearest power pin of its supply (parts on the cap's own schematic sheet first), the straight distance,
# and the copper path (tracks and vias of the net, no zones) with its via count. Flags: a cap up to small_uf more than
# max_mm from its pin, a bulk cap more than bulk_mm, a cap that sits at another net's pin of the same part (an LDO's
# input cap at its output pin and the other way round: "mirror" when two caps trade places), a cap whose nearest pad
# of the supply is a choke or ferrite (reported, not flagged: often a bias feed's RF ground). Per power pin of a
# part that is not an area array: the nearest cap of its net, flagged past max_mm.
import heapq
import math
import re

DEFAULTS = {'max_mm': 3.0, 'bulk_mm': 8.0, 'small_uf': 1.0, 'cap_refs': r'^C[A-Z]*\d+', 'ic_refs': r'^(U|IC|OSC|Y|X)[A-Z]*\d+',
            'choke_refs': r'^(L|FB)[A-Z]*\d+', 'ground': r'(^|/)(GND|AGND|DGND|PGND|SGND|GNDA|GNDD|GNDPWR|VSS|VSSA|EARTH)[^/]*$',
            'max_pads': 40, 'mirror_mm': 1.5, 'limits': [], 'at_choke': 'warn'}
POWER_TYPES = ('power_in', 'power_out')
SNAP = 0.01


def settings(cfg=None):
    d = dict(DEFAULTS)
    c = (cfg or {}).get('decap')
    if isinstance(c, dict):
        d.update({k: v for k, v in c.items() if k != 'enabled'})
    return d


def limit_rule(S, c):
    """the first of S['limits'] that matches cap c ({'net', 'f', 'ref'}): a rule {'mm', and any of 'nets' (regex on
    the supply), 'refs' (regex), 'max_uf' / 'min_uf' (the value)}, or None"""
    for r in S.get('limits') or []:
        if r.get('nets') and not re.search(r['nets'], c['net']):
            continue
        if r.get('refs') and not re.search(r['refs'], c['ref']):
            continue
        if r.get('max_uf') is not None and (c['f'] is None or c['f'] > r['max_uf'] * 1e-6 * 1.0001):
            continue
        if r.get('min_uf') is not None and (c['f'] is None or c['f'] < r['min_uf'] * 1e-6 * 0.9999):
            continue
        return r
    return None


def enabled(cfg):
    c = (cfg or {}).get('decap', True)
    return c is not False and not (isinstance(c, dict) and c.get('enabled') is False)


def farads(v):
    """'100n', '4.7u', '4u7', '10uF', '0.1 µF', '1nF 50V' -> farads, or None"""
    s = (v or '').replace('µ', 'u').replace('μ', 'u').strip()
    m = re.match(r'^(\d+)([pnum])(\d+)', s)           # 4u7
    if m:
        return float('%s.%s' % (m.group(1), m.group(3))) * {'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3}[m.group(2)]
    m = re.match(r'^(\d+(?:\.\d+)?)\s*([pnum]?)\s*F?\b', s, re.I)
    if not m:
        return None
    unit = m.group(2).lower()
    if not unit and 'F' not in s[m.end(1):m.end(1) + 2].upper():
        return None                                  # a bare number: not a value we can read
    return float(m.group(1)) * {'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, '': 1.0}[unit]


def _short(n):
    return n.split('/')[-1] or n


def _numbered(pads):
    return [p for p in pads if p.get('n')]


def area_array(fp, max_pads):
    """a BGA-like part: many pads named like A1 (its pins get no per-pin check: its caps sit on the other side)"""
    pads = _numbered(fp['pads'])
    named = sum(1 for p in pads if re.fullmatch(r'[A-Z]{1,2}\d{1,2}', p['n']))
    return len(pads) > max_pads or (len(pads) > 8 and named > len(pads) / 2)


# --- the copper path ---------------------------------------------------------------------------------------------

def copper_path(copper, a, b):
    """shortest path along the net's tracks and vias from pad a to pad b: (length mm, vias) or None.
    copper: {'segs': [{'a', 'b', 'layer'}], 'vias': [{'x', 'y'}]}; a pad: {'x', 'y', 'bbox', 'layers'}"""
    nodes = {}

    def node(x, y, layer):
        k = (round(x / SNAP), round(y / SNAP), layer)
        nodes.setdefault(k, [])
        return k
    adj = nodes
    for s in copper.get('segs', []):
        u = node(s['a'][0], s['a'][1], s['layer']); v = node(s['b'][0], s['b'][1], s['layer'])
        w = math.hypot(s['a'][0] - s['b'][0], s['a'][1] - s['b'][1])
        adj[u].append((v, w, 0)); adj[v].append((u, w, 0))
    layers = sorted({k[2] for k in list(adj)})
    for v in copper.get('vias', []):
        ks = [node(v['x'], v['y'], L) for L in layers]
        for i in range(len(ks)):
            for j in range(len(ks)):
                if i != j:
                    adj[ks[i]].append((ks[j], 0.0, 1))

    def inside(p, k):
        x, y = k[0] * SNAP, k[1] * SNAP
        l, t, r, bt = p['bbox']
        return l - SNAP <= x <= r + SNAP and t - SNAP <= y <= bt + SNAP and (k[2] in p['layers'] or 'all' in p['layers'])
    start = [k for k in list(adj) if inside(a, k)]
    goal = {k for k in list(adj) if inside(b, k)}
    if not start or not goal:
        return None
    best = {}
    q = [(math.hypot(k[0] * SNAP - a['x'], k[1] * SNAP - a['y']), 0, k) for k in start]
    heapq.heapify(q)
    while q:
        d, nv, k = heapq.heappop(q)
        if k in best:
            continue
        best[k] = (d, nv)
        if k in goal:
            return round(d + math.hypot(k[0] * SNAP - b['x'], k[1] * SNAP - b['y']), 2), nv
        for u, w, iv in adj[k]:
            if u not in best:
                heapq.heappush(q, (d + w, nv + iv, u))
    return None


# --- the check ---------------------------------------------------------------------------------------------------

def check(facts, cfg=None):
    """facts: from edit_kicad decap_facts ({'footprints': [...], 'copper': {net: ...}}). Returns
    {'caps': [...], 'pins': [...], 'flags': [...], 'settings': {...}}"""
    S = settings(cfg)
    gnd = re.compile(S['ground'], re.I)
    cap_re, ic_re, ch_re = re.compile(S['cap_refs']), re.compile(S['ic_refs']), re.compile(S['choke_refs'])
    fps = facts['footprints']
    typed = any(p.get('type') for f in fps for p in f['pads'])
    caps = []
    for f in fps:
        pads = _numbered(f['pads'])
        if not cap_re.match(f['ref']) or len(pads) != 2:
            continue
        g = [p for p in pads if p['net'] and gnd.search(p['net'])]
        s = [p for p in pads if p['net'] and not gnd.search(p['net'])]
        if len(g) == 1 and len(s) == 1:
            caps.append({'ref': f['ref'], 'value': f['value'], 'f': farads(f['value']), 'net': s[0]['net'], 'pad': s[0],
                         'side': f['side'], 'sheet': f.get('sheet', '')})
    supplies = {c['net'] for c in caps}
    pins = []
    for f in fps:
        if not ic_re.match(f['ref']):
            continue
        arr = area_array(f, S['max_pads'])
        for p in _numbered(f['pads']):
            if not p['net'] or gnd.search(p['net']):
                continue
            if (p.get('type') in POWER_TYPES) if typed else (p['net'] in supplies):
                pins.append({'ref': f['ref'], 'pin': p['n'], 'net': p['net'], 'pad': p, 'sheet': f.get('sheet', ''),
                             'side': f['side'], 'fn': p.get('fn', ''), 'type': p.get('type', ''), 'array': arr})
    chokes = [{'ref': f['ref'], 'pin': p['n'], 'net': p['net'], 'pad': p} for f in fps if ch_re.match(f['ref'])
              for p in _numbered(f['pads']) if p['net']]
    pins_by_net = {}
    for p in pins:
        pins_by_net.setdefault(p['net'], []).append(p)
    dist = lambda a, b: math.hypot(a['x'] - b['x'], a['y'] - b['y'])
    copper = facts.get('copper', {})
    flags, out_caps = [], []
    for c in caps:
        own = pins_by_net.get(c['net'], [])
        cand = [p for p in own if p['sheet'] and p['sheet'] == c['sheet']] or own
        rec = {'ref': c['ref'], 'value': c['value'], 'net': _short(c['net']), 'side': c['side'], 'sheet': c['sheet']}
        bulk = c['f'] is not None and c['f'] > S['small_uf'] * 1e-6 * 1.0001
        rec['kind'] = 'bulk' if bulk else 'decoupling' if c['f'] is not None else 'unknown value'
        lim = S['bulk_mm'] if bulk else S['max_mm']
        rule = limit_rule(S, c)
        if rule is not None:
            lim = rule['mm']
        if not cand:
            rec.update(pin=None, mm=None, note='no IC power pin on %s' % _short(c['net']))
            out_caps.append(rec)
            continue
        d, p = min(((dist(c['pad'], p['pad']), p) for p in cand), key=lambda t: t[0])
        rec.update(pin='%s.%s' % (p['ref'], p['pin']), mm=round(d, 2), same_sheet=bool(p['sheet'] and p['sheet'] == c['sheet']))
        path = copper_path(copper.get(c['net'], {}), c['pad'], p['pad'])
        rec['path_mm'], rec['vias'] = (path if path else (None, None))
        ch = [(dist(c['pad'], k['pad']), k) for k in chokes if k['net'] == c['net']]
        if ch:
            dc, k = min(ch, key=lambda t: t[0])
            if dc < d:
                rec['at_choke'] = '%s.%s' % (k['ref'], k['pin'])
        # the same part's pin of another supply, right next to the cap: an input/output mix-up
        others = [(dist(c['pad'], q['pad']), q) for q in pins if q['ref'] == p['ref'] and q['net'] != c['net']]
        if others:
            do, q = min(others, key=lambda t: t[0])
            if do < d and do <= S['mirror_mm']:
                rec['at_other_pin'] = {'pin': '%s.%s' % (q['ref'], q['pin']), 'net': _short(q['net']), 'mm': round(do, 2)}
        if rec.get('at_choke') and (S['at_choke'] == 'note' or d <= lim):
            rec['note'] = 'nearest pad of %s is the choke/ferrite %s: a bias feed or RF ground? not flagged' % (rec['net'], rec['at_choke'])
        elif rec.get('at_choke'):
            # at a choke, far from the IC: the RF ground of a bias feed, or a decap that ended up at the wrong end. A
            # warning (at_choke 'note' turns it off): the IC's pin may still want a cap of this value of its own
            rec['flag'] = 'cap %s (%s, %s) is %.1f mm from %s (limit %g mm); it sits at the choke/ferrite %s: if it is the ' \
                          'RF ground of a bias feed, fine; if it decouples %s, move it to the pin' % (
                              c['ref'], c['value'] or '?', rec['net'], d, rec['pin'], lim, rec['at_choke'], rec['pin'])
            flags.append({'kind': 'cap at choke', 'ref': c['ref'], 'text': rec['flag'], 'severity': 'warning'})
        elif d > lim:
            rec['flag'] = '%s %s (%s, %s) is %.1f mm from %s (limit %g mm)' % ('bulk cap' if bulk else 'cap', c['ref'], c['value'] or '?',
                                                                               rec['net'], d, rec['pin'], lim)
            flags.append({'kind': 'bulk far' if bulk else 'cap far', 'ref': c['ref'], 'text': rec['flag'], 'severity': 'warning' if bulk else 'error'})
        if rec.get('at_other_pin'):
            o = rec['at_other_pin']
            flags.append({'kind': 'other pin', 'ref': c['ref'], 'severity': 'error', 'net': c['net'], 'part': p['ref'],
                          'other_net': o['net'],
                          'text': 'cap %s on %s sits at %s (%s, %.1f mm), not at its own pin %s (%.1f mm)'
                                  % (c['ref'], rec['net'], o['pin'], o['net'], o['mm'], rec['pin'], d)})
        out_caps.append(rec)
    # two caps that traded places on one part: a mirror
    op = [f for f in flags if f['kind'] == 'other pin']
    for f in op:
        for g in op:
            if f is not g and f['part'] == g['part'] and _short(f['net']) == g['other_net'] and _short(g['net']) == f['other_net'] \
                    and f['ref'] < g['ref']:
                flags.append({'kind': 'mirror', 'ref': '%s/%s' % (f['ref'], g['ref']), 'severity': 'error',
                              'text': 'caps %s and %s at %s look swapped: each sits at the other one\'s pin (%s / %s), e.g. an '
                                      'LDO\'s input and output caps' % (f['ref'], g['ref'], f['part'], _short(f['net']), _short(g['net']))})
    out_pins = []
    small = [c for c in caps if c['f'] is None or c['f'] <= S['small_uf'] * 1e-6 * 1.0001]
    for p in pins:
        if p['array']:
            continue
        cs = sorted((dist(p['pad'], c['pad']), c['ref'], c['value']) for c in caps if c['net'] == p['net'])
        rec = {'pin': '%s.%s' % (p['ref'], p['pin']), 'net': _short(p['net']), 'function': p['fn']}
        if cs:
            rec.update(cap=cs[0][1], value=cs[0][2], mm=round(cs[0][0], 2))
        else:
            rec.update(cap=None, mm=None)
        near_small = [x for x in cs if x[1] in {c['ref'] for c in small}]
        if not near_small or near_small[0][0] > S['max_mm']:
            rec['flag'] = 'pin %s (%s) has no cap of %g uF or less within %g mm%s' % (
                rec['pin'], rec['net'], S['small_uf'], S['max_mm'],
                ' (nearest: %s, %.1f mm)' % (near_small[0][1], near_small[0][0]) if near_small else '')
            flags.append({'kind': 'pin bare', 'ref': rec['pin'], 'text': rec['flag'], 'severity': 'error'})
        out_pins.append(rec)
    out_caps.sort(key=lambda r: -(r['mm'] or 0))
    return {'caps': out_caps, 'pins': out_pins, 'flags': flags, 'pin_types': typed, 'power_pins': len(pins),
            'settings': {k: S[k] for k in ('max_mm', 'bulk_mm', 'small_uf')}}


def report_lines(res, max_lines=40):
    """the Decoupling section of report.md"""
    S = res['settings']
    L = ['%d decoupling caps checked against %d power pins (%s); caps up to %g uF within %g mm of their pin, bulk caps '
         'within %g mm.' % (len(res['caps']), res['power_pins'],
                            'pin types from the schematic' if res['pin_types'] else 'no pin types on the board: every IC pad on a supply',
                            S['small_uf'], S['max_mm'], S['bulk_mm']), '']
    fl = sorted(res['flags'], key=lambda f: (f['severity'] != 'error', f['kind'], f['ref']))
    if not fl:
        L.append('Every cap is at its pin, and every power pin has a cap.')
    for f in fl[:max_lines]:
        L.append('- %s%s' % ('' if f['severity'] == 'error' else '(warning) ', f['text']))
    if len(fl) > max_lines:
        L.append('- ... %d more (pcb-router decap-check)' % (len(fl) - max_lines))
    notes = [c for c in res['caps'] if c.get('at_choke') and not c.get('flag')]
    if notes:
        L += ['', 'At a choke or ferrite, not flagged: ' + ', '.join('%s (%s)' % (c['ref'], c['at_choke']) for c in notes)]
    return L
