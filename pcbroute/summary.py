# summary.py : the end of a run, said plainly: what the router changed in the design (pin swaps, part moves
# and turns) and where the result stands (KiCad's counts, ours against pre-existing). Printed last and put
# at the top of report.md, because a swapped FPGA pin that never reaches the constraints is a board that
# doesn't work.
import os

HEADING = '## Changes to your design'


def kept_round(report):
    """the DRC of the board that became the result: the last round that was not discarded"""
    for r in reversed(report.get('rounds', [])):
        if r.get('drc') and not r.get('discarded'):
            return r['drc']
    return None


def pin_changes(assign, board):
    """[(ref, net, old pin, new pin)] for every net whose pin assign.json changed against the input board"""
    orig = {(p['ref'], p['net']): p.get('n') for p in (board or {}).get('pads', [])}
    return [(ref, net, orig.get((ref, net)), pin) for ref, m in sorted((assign or {}).items())
            for net, pin in sorted(m.items()) if orig.get((ref, net)) != pin]


def design_changes(report, assign=None, board=None):
    """{'swapped': {ref: n nets}, 'moves': [move], 'rotated': [move]} from report.json, assign.json and the
    input board's json (without the board, every net in assign.json counts)"""
    swapped = {}
    if board is not None:
        for ref, net, old, new in pin_changes(assign, board):
            swapped[ref] = swapped.get(ref, 0) + 1
    else:
        for ref, m in (assign or {}).items():
            if m:
                swapped[ref] = len(m)
    if not swapped:
        n = sum(s.get('swap_nets', 0) for s in report.get('stages', []))
        if n:
            swapped['?'] = n
    moves = list(report.get('courtyard_moves', [])) + [m for s in report.get('stages', []) for m in s.get('moves', [])]
    return {'swapped': swapped, 'moves': moves, 'rotated': [m for m in moves if m.get('rot')]}


def summary_lines(report, assign=None, board=None):
    ch = design_changes(report, assign, board)
    L = []
    if ch['swapped']:
        parts = ', '.join('%d on %s' % (n, ref) for ref, n in sorted(ch['swapped'].items()) if ref != '?')
        total = sum(ch['swapped'].values())
        L.append('PIN SWAPS: %d net%s moved to other pins%s. Carry assign.json into your FPGA constraints and '
                 'schematic before you order this board.' % (total, '' if total == 1 else 's', ' (%s)' % parts if parts else ''))
    if ch['moves']:
        refs = ', '.join(m['ref'] for m in ch['moves'][:12]) + (' ...' if len(ch['moves']) > 12 else '')
        L.append('PART MOVES: %d part%s moved (%s)%s; review their placement in KiCad. The list is in report.md.' % (
            len(ch['moves']), '' if len(ch['moves']) == 1 else 's', refs,
            ', %d of them turned' % len(ch['rotated']) if ch['rotated'] else ''))
    if not L:
        L.append('No pin swaps and no part moves: only tracks and vias were added.')
    d = kept_round(report)
    if d:
        ours = sum((d.get('ours') or {}).values()) if 'ours' in d else None
        pre = sum((d.get('pre') or {}).values()) if 'pre' in d else None
        zz = d.get('unconnected_zone', 0)
        L.append('KiCad DRC of the result: %d unconnected%s%s.' % (
            d['unconnected'], ' (%d of them zone to zone: pours of one net that nothing joins)' % zz if zz else '',
            '; violations from the router\'s copper: %d, already on the board: %d' % (ours, pre) if ours is not None else ''))
        if d['unconnected_real']:
            L.append('Not finished: see "Not finished" in report.md for why each net is still open; finish those in KiCad.')
    L.append('The result is a draft: review the copper and run your own DRC before ordering.')
    return L


def finish_summary(cfg, report, log=print):
    """print the summary, and put it at the top of report.md (after the header lines)"""
    import json
    out = cfg['out']
    def load(path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError, TypeError):
            return None
    assign = load(os.path.join(out, 'assign.json'))
    board = load(cfg.get('board_json') or os.path.join(out, 'board.json'))
    L = summary_lines(report, assign, board)
    for line in L:
        log(line)
    md = os.path.join(out, 'report.md')
    try:
        text = open(md).read()
    except OSError:
        return L
    section = ([HEADING, ''] + ['- ' + line for line in L] + ['', ''] + decoupling(cfg, report, log) + layout(cfg, report, log)
               + electrical(cfg, report, log))
    lines = text.split('\n')
    at = next((i for i, x in enumerate(lines) if x.startswith('## ')), len(lines))
    with open(md, 'w') as f:
        f.write('\n'.join(lines[:at] + section + lines[at:]))
    return L


DECAP_HEADING = '## Decoupling'


def decoupling(cfg, report, log=print):
    """the Decoupling section: are the caps still at their pins on the result (moves, footprint swaps and the
    courtyard fixer can carry them off)? Also written to decap.json. Never stops a run: a failure is one line."""
    from . import decap
    final = (report or {}).get('final')
    if not decap.enabled(cfg) or not final or not os.path.exists(final):
        return []
    try:
        from .boardedit import decap_check
        res = decap_check(final, cfg)
    except Exception as e:          # the routed board is written: a failing check must not hide it
        log('decap check failed: %s' % e)
        return [DECAP_HEADING, '', 'The check failed: %s (pcb-router decap-check %s)' % (e, final), '', '']
    import json
    with open(os.path.join(cfg['out'], 'decap.json'), 'w') as f:
        json.dump(res, f, indent=1)
    log('DECOUPLING: %s' % ('every cap at its pin' if not res['flags'] else '%d to look at (report.md, decap.json)' % len(res['flags'])))
    return [DECAP_HEADING, ''] + decap.report_lines(res) + ['', '']


LAYOUT_HEADING = '## Layout rules'


def layout(cfg, report, log=print):
    """the Layout rules section (layoutrules.py) on the result, also written to layout.json. Runs when the config has
    "layout_rules"; a failure is one line"""
    from . import layoutrules
    final = (report or {}).get('final')
    if not cfg.get('layout_rules') or not layoutrules.enabled(cfg) or not final or not os.path.exists(final):
        return []
    try:
        from .boardedit import layout_check
        res = layout_check(final, cfg)
    except Exception as e:
        log('layout check failed: %s' % e)
        return [LAYOUT_HEADING, '', 'The check failed: %s (pcb-router layout-check %s)' % (e, final), '', '']
    import json
    with open(os.path.join(cfg['out'], 'layout.json'), 'w') as f:
        json.dump(res, f, indent=1)
    log('LAYOUT RULES: %s' % ('nothing flagged' if not res['flags'] else '%d to look at (report.md, layout.json)' % len(res['flags'])))
    return [LAYOUT_HEADING, ''] + layoutrules.report_lines(res) + ['', '']


ELECTRICAL_HEADING = '## Electrical'


def electrical(cfg, report, log=print):
    """the Electrical section: per net of an `electrical` class its impedance, worst crosstalk and aggressor, R,
    return-path breaks and loop area on the result (also electrical.json; pcb-router em-check). Only with an
    `electrical` config; a failure is one line"""
    from .emaware import settings, check_lines
    final = (report or {}).get('final')
    if settings(cfg) is None or not final or not os.path.exists(final):
        return []
    try:
        from .boardedit import em_check
        res = em_check(final, cfg)
    except Exception as e:          # the routed board is written: a failing check must not hide it
        log('electrical check failed: %s' % e)
        return [ELECTRICAL_HEADING, '', 'The check failed: %s (pcb-router em-check %s)' % (e, final), '', '']
    import json
    with open(os.path.join(cfg['out'], 'electrical.json'), 'w') as f:
        json.dump(res, f, indent=1)
    over = [n for n, e in res['nets'].items() if e.get('xtalk_over')]
    log('ELECTRICAL: %d nets checked, %s' % (len(res['nets']), 'all within their crosstalk budget' if not over else
                                              '%d over their crosstalk budget (report.md, electrical.json)' % len(over)))
    return [ELECTRICAL_HEADING, ''] + check_lines(res) + ['', '']
