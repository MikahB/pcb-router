# xdc.py : read the pin constraints of an XDC file (Vivado's Tcl subset): which port sits on which ball, its I/O
# standard and the other port properties, the clocks (create_clock), the design properties (CONFIG_MODE ...),
# per-bank properties (INTERNAL_VREF) and the differential pairs.
#
# Not a Tcl interpreter: variables, loops and procs are not evaluated (reported as skipped lines). Handles
# `-dict {...}`, `[get_ports {a b[3] {c[4]}}]`, wildcards in get_ports (against the ports the file names),
# line continuations and `;#` comments.
import fnmatch
import re
from dataclasses import dataclass, field

PIN_PROPS = ('PACKAGE_PIN', 'LOC')
INFO_PROPS = ('DRIVE', 'SLEW', 'PULLTYPE', 'PULLUP', 'PULLDOWN', 'KEEPER', 'DIFF_TERM', 'IN_TERM', 'OFFCHIP_TERM',
              'IBUF_LOW_PWR', 'IOB', 'IODELAY_GROUP', 'DCI_CASCADE')


@dataclass
class Port:
    name: str
    props: dict = field(default_factory=dict)       # PROPERTY -> value
    lines: dict = field(default_factory=dict)       # PROPERTY -> line number

    @property
    def ball(self):
        return self.props.get('PACKAGE_PIN') or self.props.get('LOC')

    @property
    def iostandard(self):
        return self.props.get('IOSTANDARD')


@dataclass
class Constraints:
    ports: dict = field(default_factory=dict)       # name -> Port
    design: dict = field(default_factory=dict)      # properties on [current_design]
    banks: dict = field(default_factory=dict)       # bank -> {prop: value} (get_iobanks)
    clocks: dict = field(default_factory=dict)      # port -> {'name', 'period', 'line'}
    skipped: list = field(default_factory=list)     # (line, text) of commands not understood
    source: str = None

    def ball_of(self):
        return {p.ball: n for n, p in self.ports.items() if p.ball}

    def pairs(self, rules=None):
        """[(p_port, n_port or None)]: ports named X_P / X_N (either case, bus index kept), and ports with a
        differential I/O standard (whose N side the tools place on the pair's other ball)"""
        out, seen = [], set()
        for n in sorted(self.ports):
            m = re.match(r'^(.*?)(_?)([Pp])(\[\d+\])?$', n)
            if not m or not m.group(2) and not (rules and rules.is_diff(self.ports[n].iostandard)):
                continue
            nn = m.group(1) + m.group(2) + ('N' if m.group(3) == 'P' else 'n') + (m.group(4) or '')
            if nn in self.ports:
                out.append((n, nn)); seen |= {n, nn}
            elif rules and rules.is_diff(self.ports[n].iostandard):
                out.append((n, None)); seen.add(n)
        for n, p in sorted(self.ports.items()):
            if n not in seen and rules and rules.is_diff(p.iostandard) and not re.search(r'_[Nn](\[\d+\])?$', n):
                out.append((n, None))
        return out


def _statements(text):
    """(line number, statement text) with continuations joined and comments dropped"""
    out = []
    buf, start = '', None
    for k, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if start is None:
            start = k
        if line.endswith('\\'):
            buf += line[:-1] + ' '; continue
        buf += line
        # split on ; outside braces/brackets/quotes; a # that begins a command is a comment
        depth, q, cur, parts = 0, False, '', []
        for ch in buf:
            if ch == '"' and depth == 0:
                q = not q
            elif not q and ch in '{[':
                depth += 1
            elif not q and ch in '}]':
                depth -= 1
            if ch == ';' and depth == 0 and not q:
                parts.append(cur); cur = ''; continue
            cur += ch
        parts.append(cur)
        for s in parts:
            s = s.strip()
            if s and not s.startswith('#'):
                out.append((start, s))
            elif s.startswith('#'):
                break               # the rest of the line is the comment
        buf, start = '', None
    return out


def _words(s):
    """Tcl words: {braced} (as text, outer braces off), [bracketed] (kept with brackets), "quoted", bare"""
    out, i = [], 0
    while i < len(s):
        if s[i].isspace():
            i += 1; continue
        if s[i] in '{[':
            o, c = s[i], '}' if s[i] == '{' else ']'
            d, j = 0, i
            while j < len(s):
                if s[j] == o:
                    d += 1
                elif s[j] == c:
                    d -= 1
                    if d == 0:
                        break
                j += 1
            out.append(s[i + 1:j] if o == '{' else s[i:j + 1]); i = j + 1
        elif s[i] == '"':
            j = s.find('"', i + 1)
            j = len(s) if j < 0 else j
            out.append(s[i + 1:j]); i = j + 1
        else:
            j = i
            while j < len(s) and not s[j].isspace():
                j += 1
            out.append(s[i:j]); i = j
    return out


def _objects(word):
    """('ports', [names]) | ('design', None) | ('iobanks', [banks]) | (kind, None) for a [get_xxx ...] word"""
    w = word.strip()
    if not (w.startswith('[') and w.endswith(']')):
        return None, None
    inner = _words(w[1:-1])
    if not inner:
        return None, None
    cmd = inner[0]
    args = [a for a in inner[1:] if not a.startswith('-')]
    if cmd == 'current_design':
        return 'design', None
    if cmd in ('get_ports', 'get_iobanks'):
        if any(a.startswith('-') for a in inner[1:]):            # -of_objects, -filter: not evaluated
            return cmd[4:], None
        names = []
        for a in args:
            names += _words(a)
        return cmd[4:], names
    return cmd, None


def parse_xdc(text, source=None):
    c = Constraints(source=source)
    pending = []        # (patterns, props, line) for get_ports wildcards, resolved once every port is known

    def setp(names, props, line):
        for n in names:
            if any(ch in n for ch in '*?') or re.search(r'\[\*\]$', n):
                pending.append((n, props, line)); continue
            p = c.ports.setdefault(n, Port(n))
            for k, v in props.items():
                p.props[k] = v; p.lines[k] = line

    for line, st in _statements(text):
        w = _words(st)
        if not w:
            continue
        cmd = w[0]
        if cmd == 'set_property':
            rest = w[1:]
            if rest and rest[0] == '-dict':
                kv = _words(rest[1]) if len(rest) > 1 else []
                props = {kv[i].upper(): kv[i + 1] for i in range(0, len(kv) - 1, 2)}
                objw = rest[2] if len(rest) > 2 else ''
            elif len(rest) >= 3:
                props = {rest[0].upper(): rest[1]}; objw = rest[2]
            else:
                c.skipped.append((line, st)); continue
            kind, names = _objects(objw)
            if kind == 'design':
                c.design.update(props)
            elif kind == 'ports' and names is not None:
                setp(names, props, line)
            elif kind == 'iobanks' and names is not None:
                for b in names:
                    c.banks.setdefault(b, {}).update(props)
            elif kind in ('cells', 'nets', 'pins', 'clocks', 'sites', 'bels', 'pblocks') or kind is None:
                pass                # timing / placement on cells: not pin constraints
            else:
                c.skipped.append((line, st))
        elif cmd == 'create_clock':
            opts, objs = {}, []
            i = 1
            while i < len(w):
                if w[i].startswith('-') and i + 1 < len(w) and w[i] != '-add':
                    opts[w[i]] = w[i + 1]; i += 2
                else:
                    if w[i] != '-add':
                        objs.append(w[i])
                    i += 1
            for o in objs:
                kind, names = _objects(o)
                if kind == 'ports' and names:
                    for n in names:
                        c.clocks[n] = {'name': opts.get('-name', n), 'period': opts.get('-period'), 'line': line}
        elif cmd in ('set', 'proc', 'foreach', 'for', 'if', 'source', 'eval'):
            c.skipped.append((line, st))
        # every other command (set_input_delay, set_false_path, create_generated_clock ...) is timing: ignored
    for pat, props, line in pending:
        rx = re.compile(fnmatch.translate(pat.replace('[', '\x00').replace(']', '\x01')).replace('\x00', r'\[').replace('\x01', r'\]'))
        hit = [n for n in c.ports if rx.match(n)]
        if not hit:
            c.skipped.append((line, 'get_ports %s matches no port the file places' % pat))
        for n in hit:
            p = c.ports[n]
            for k, v in props.items():
                p.props.setdefault(k, v); p.lines.setdefault(k, line)
    return c


def read_xdc(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return parse_xdc(f.read(), source=path)
