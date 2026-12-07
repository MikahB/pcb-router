# schematic.py : changes to KiCad schematics as text (KiCad's python can't edit schematics): pin swaps carried
# from a routed board (a net's label and its stub move to the pin the board gave the net, a pin left free gets a
# no-connect flag) and symbol fields (Footprint, Value, LCSC, ...) set from the board's parts.
import math
import re
import uuid

from .sexpr import parse, quote, splice

R2 = lambda v: round(float(v), 3)
FREE = None             # a pin with no net


def _pt(node):
    at = node.one('at')
    return (R2(at[1]), R2(at[2]))


def _fmt(v):
    return ('%.4f' % v).rstrip('0').rstrip('.') if abs(v) > 1e-9 else '0'


def refs_of(sym):
    """the references of a symbol: one per instance of its sheet (instances block), else its Reference field"""
    out = []
    inst = sym.one('instances')
    if inst is not None:
        for proj in inst.find('project'):
            for p in proj.find('path'):
                r = p.one('reference')
                if r is not None:
                    out.append(r[1])
    if not out:
        for p in sym.find('property'):
            if p[1] == 'Reference':
                out.append(p[2])
    return out


def _lib_pins(tree, lib_id, unit, style=1):
    """[(number, (x, y), angle)] of the library symbol's pins of this unit (lib coordinates, y up)"""
    libs = tree.one('lib_symbols')
    if libs is None:
        return []
    ls = next((x for x in libs.find('symbol') if x[1] == lib_id), None)
    if ls is None:
        return []
    out = []
    for sub in ls.find('symbol'):
        parts = sub[1].rsplit('_', 2)
        if len(parts) != 3:
            continue
        try:
            u, s = int(parts[1]), int(parts[2])
        except ValueError:
            continue
        if u not in (0, unit) or s not in (0, style):
            continue
        for p in sub.find('pin'):
            at = p.one('at'); num = p.one('number')
            if at is None or num is None:
                continue
            out.append((num[1], (float(at[1]), float(at[2])), float(at[3]) if len(at) > 3 else 0.0))
    return out


def _transforms():
    """the 8 orientations: (rotation, mirror) -> function of a lib vector (x, y up) to a sheet vector (y down)"""
    out = []
    for rot in (0, 90, 180, 270):
        for mir in (None, 'x', 'y'):
            def f(v, rot=rot, mir=mir):
                x, y = v[0], -v[1]
                for _ in range(rot // 90):
                    x, y = y, -x
                if mir == 'x':
                    y = -y
                elif mir == 'y':
                    x = -x
                return x, y
            out.append(((rot, mir), f))
    return out


class Sheet:
    def __init__(self, name, text):
        self.name = name; self.text = text; self.tree = parse(text)
        t = self.tree
        self.wires = []
        for w in t.find('wire'):
            xy = w.one('pts').find('xy')
            self.wires.append(((R2(xy[0][1]), R2(xy[0][2])), (R2(xy[1][1]), R2(xy[1][2])), w))
        self.labels = [(l.tag, l[1], _pt(l), l) for tag in ('label', 'global_label', 'hierarchical_label') for l in t.find(tag)]
        self.ncs = [(_pt(n), n) for n in t.find('no_connect')]
        self.junctions = [_pt(j) for j in t.find('junction')]
        self.symbols = t.find('symbol')

    def points(self):
        s = set()
        for a, b, _ in self.wires:
            s.add(a); s.add(b)
        s |= {p for _, _, p, _ in self.labels}
        s |= {p for p, _ in self.ncs}
        return s

    def pins(self, sym):
        """{number: (point, outward unit vector)} of a placed symbol: its orientation is the one of the eight that
        puts most pins on the sheet's wire ends, labels and flags (the stated one wins a tie)"""
        lib_id = sym.one('lib_id')[1]
        unit = int(sym.one('unit')[1]) if sym.one('unit') is not None else 1
        style = int(sym.one('body_style')[1]) if sym.one('body_style') is not None else \
            (int(sym.one('convert')[1]) if sym.one('convert') is not None else 1)
        at = sym.one('at'); sx, sy = float(at[1]), float(at[2]); srot = int(float(at[3])) % 360 if len(at) > 3 else 0
        mir = sym.one('mirror'); smir = mir[1] if mir is not None else None
        lp = _lib_pins(self.tree, lib_id, unit, style)
        pts = self.points()
        best = None
        for (rot, m), f in _transforms():
            hit = 0
            res = {}
            for num, (px, py), ang in lp:
                dx, dy = f((px, py))
                p = (R2(sx + dx), R2(sy + dy))
                a = math.radians(ang)
                ox, oy = f((-math.cos(a), -math.sin(a)))       # the pin points into the body: outward is the reverse
                res[num] = (p, (round(ox), round(oy)))
                hit += p in pts
            key = (hit, (rot, m) == (srot, smir))
            if best is None or key > best[0]:
                best = (key, res)
        return best[1] if best else {}

    def instances(self, ref):
        """the placed symbols carrying ref"""
        return [s for s in self.symbols if ref in refs_of(s)]


def carry_pins(sheets, moves, log=None):
    """sheets: {name: Sheet}; moves: {(ref, pin): (old net, new net)} with None for a pin without a net.
    Returns ({name: new text}, carried [{ref, pin, old, new, sheet}], failed [{ref, pin, old, new, why}])"""
    by_sheet = {}
    failed = []
    for (ref, pin), (old, new) in sorted(moves.items()):
        hits = []
        for name, sh in sheets.items():
            for sym in sh.instances(ref):
                pp = sh.pins(sym)
                if pin in pp:
                    hits.append((name, sym, pp))
        if not hits:
            failed.append({'ref': ref, 'pin': pin, 'old': old, 'new': new, 'why': 'pin not found on any sheet'})
            continue
        name, sym, pp = hits[0]
        if len(refs_of(sym)) > 1:
            failed.append({'ref': ref, 'pin': pin, 'old': old, 'new': new, 'why': 'its sheet is used more than once (%s): move it by hand'
                           % ', '.join(refs_of(sym))})
            continue
        by_sheet.setdefault(name, []).append({'ref': ref, 'pin': pin, 'old': old, 'new': new, 'p': pp[pin][0], 'd': pp[pin][1],
                                              'others': [v[0] for k, v in pp.items() if k != pin]})
    out, carried = {}, []
    for name, pins in by_sheet.items():
        sh = sheets[name]
        ends = {}
        for a, b, w in sh.wires:
            ends.setdefault(a, []).append(w); ends.setdefault(b, []).append(w)
        gone, offer, ok = [], {}, []
        for m in pins:
            p = m['p']
            lab = [l for l in sh.labels if l[2] == p]
            nc = [n for q, n in sh.ncs if q == p]
            ws = ends.get(p, [])
            m['nc'] = nc
            if lab and not ws:
                m['src'] = (lab[0], None, 0.0)
            elif len(ws) == 1:
                w = ws[0]
                a, b = next((x[0], x[1]) for x in sh.wires if x[2] is w)
                e = b if a == p else a
                at_e = [l for l in sh.labels if l[2] == e]
                if at_e and len(ends.get(e, [])) == 1 and e not in sh.junctions:
                    m['src'] = (at_e[0], w, math.hypot(e[0] - p[0], e[1] - p[1]))
                else:
                    m['src'] = None
            else:
                m['src'] = None
            if m['old'] is not FREE and m['src'] is None and not nc:
                failed.append(dict({k: m[k] for k in ('ref', 'pin', 'old', 'new')}, why='its net goes on along a wire (no label on a stub '
                                                                                          'at the pin): move it by hand'))
                m['skip'] = True
                continue
            if m['old'] is not FREE and m['src'] is not None:
                offer[m['old']] = m['src']
        for m in pins:
            if m.get('skip'):
                continue
            if m['new'] is not FREE and m['new'] not in offer:
                failed.append(dict({k: m[k] for k in ('ref', 'pin', 'old', 'new')},
                                   why='no moved pin on sheet %s gave up %s (the swaps there are not a permutation): add its label '
                                       'by hand' % (name, m['new'])))
                m['skip'] = True
        # a source whose pin failed stays where it is: its net must not be given away twice
        keep = {m['old'] for m in pins if m.get('skip') and m['old'] is not FREE}
        edits, add = [], []
        pts = sh.points()
        for m in pins:
            if m.get('skip'):
                continue
            if m['old'] is not FREE and m['old'] not in keep and m['src'] is not None:
                (tag, text, lp, node), w, L = m['src']
                gone.append(node)
                if w is not None:
                    gone.append(w)
            gone += m['nc']
        gone_pts = set()
        for n in gone:
            if n.tag == 'wire':
                xy = n.one('pts').find('xy'); gone_pts |= {(R2(xy[0][1]), R2(xy[0][2])), (R2(xy[1][1]), R2(xy[1][2]))}
            else:
                gone_pts.add(_pt(n))
        busy = pts - gone_pts
        for m in pins:
            if m.get('skip'):
                continue
            p, d = m['p'], m['d']
            if m['new'] is FREE:
                add.append('(no_connect\n\t\t(at %s %s)\n\t\t(uuid "%s")\n\t)' % (_fmt(p[0]), _fmt(p[1]), uuid.uuid4()))
            else:
                (tag, text, lp, node), w, L = offer[m['new']]
                q = (R2(p[0] + d[0] * L), R2(p[1] + d[1] * L))
                if q != p and q in busy:
                    failed.append(dict({k: m[k] for k in ('ref', 'pin', 'old', 'new')}, why='the new label spot %s is taken' % (q,)))
                    continue
                ang = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}.get(tuple(d), 0)
                side = 'left' if ang in (0, 90) else 'right'
                t = sh.text[node.a:node.b]
                first = [True]
                dx, dy = q[0] - lp[0], q[1] - lp[1]

                def mv(mo):
                    if first[0]:
                        first[0] = False
                        return '(at %s %s %d' % (_fmt(q[0]), _fmt(q[1]), ang)
                    return '(at %s %s' % (_fmt(float(mo.group(1)) + dx), _fmt(float(mo.group(2)) + dy))
                t = re.sub(r'\(at ([-\d.]+) ([-\d.]+)(?: [-\d.]+)?', mv, t)
                t = re.sub(r'\(justify (left|right)', '(justify %s' % side, t, count=1)
                t = re.sub(r'\(uuid "[^"]*"\)', '(uuid "%s")' % uuid.uuid4(), t)
                add.append(t)
                if L > 0:
                    add.append('(wire\n\t\t(pts\n\t\t\t(xy %s %s) (xy %s %s)\n\t\t)\n\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n'
                               '\t\t)\n\t\t(uuid "%s")\n\t)' % (_fmt(p[0]), _fmt(p[1]), _fmt(q[0]), _fmt(q[1]), uuid.uuid4()))
                busy.add(q)
            carried.append({'ref': m['ref'], 'pin': m['pin'], 'old': m['old'], 'new': m['new'], 'sheet': name})
        seen = set()
        for n in gone:
            if id(n) in seen:
                continue
            seen.add(id(n))
            # the node with the whitespace before it, so no empty line stays
            a = n.a
            while a > 0 and sh.text[a - 1] in ' \t':
                a -= 1
            if a > 0 and sh.text[a - 1] == '\n':
                a -= 1
            edits.append((a, n.b, ''))
        if add:
            end = sh.tree.b - 1
            edits.append((end, end, '\t' + '\n\t'.join(add) + '\n'))
        if edits:
            out[name] = splice(sh.text, edits)
    return out, carried, failed


def set_fields(sheets, want):
    """want: {ref: {field: value}}. Returns ({name: new text}, changes [{ref, field, old, new, sheet}]).
    A field the symbol lacks is added, hidden, at the symbol's position"""
    out, changes = {}, []
    for name, sh in sheets.items():
        edits = []
        for sym in sh.symbols:
            rs = refs_of(sym)
            hit = [r for r in rs if r in want]
            if not hit:
                continue
            props = {p[1]: p for p in sym.find('property')}
            for field, val in want[hit[0]].items():
                p = props.get(field)
                if p is not None:
                    if p[2] == val:
                        continue
                    seg = sh.text[p.a:p.b]
                    m = re.match(r'\(property\s+"(?:[^"\\]|\\.)*"\s+"(?:[^"\\]|\\.)*"', seg)
                    if not m:
                        continue
                    edits.append((p.a, p.a + m.end(), '(property %s %s' % (quote(field), quote(val))))
                    changes.append({'ref': hit[0], 'field': field, 'old': p[2], 'new': val, 'sheet': name})
                else:
                    at = sym.one('at')
                    last = sym.find('property')[-1]
                    new = '\n\t\t(property %s %s\n\t\t\t(at %s %s 0)\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n' \
                          '\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)' % (quote(field), quote(val), at[1], at[2])
                    edits.append((last.b, last.b, new))
                    changes.append({'ref': hit[0], 'field': field, 'old': None, 'new': val, 'sheet': name})
        if edits:
            out[name] = splice(sh.text, edits)
    return out, changes
