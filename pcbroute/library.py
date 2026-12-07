# library.py : the pin-name library. What the pin functions of FPGA (and other) parts mean: which I/O bank a
# pin is in, which pins are clock capable, which are power and ground; and escape defaults for known BGA
# footprints. One JSON file per vendor or family in pcbroute/library/ (add yours by pull request, see
# CONTRIBUTING.md), checked against pcbroute/schema/library.schema.json.
#
# Merge order (later wins, by "name"):
#   1. the files that ship in pcbroute/library/
#   2. a user folder: $PCB_ROUTER_LIBRARY (folders separated by os.pathsep), else ~/.config/pcb-router/library
#   3. "library" in route.json: a folder or a list of folders (relative to the config)
#   4. inline overrides in route.json, for quick and dirty use:
#        "pins": {"family": "xilinx", "bank": "...", "clock": "...", "power": ["..."]}  (every part)
#        "parts": {"U1": {"pins": {...}, "footprint": "<library footprint match> | {pitch, escape}"}}
import glob, json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_DETECT = 2          # pins a part needs that match a family's "detect" to be of that family


def folders(cfg=None):
    out = [os.path.join(HERE, 'library')]
    env = os.environ.get('PCB_ROUTER_LIBRARY')
    out += [d for d in env.split(os.pathsep) if d] if env else [os.path.expanduser('~/.config/pcb-router/library')]
    lib = (cfg or {}).get('library')
    if lib:
        out += [lib] if isinstance(lib, str) else list(lib)
    return out


def validate(entry, where=''):
    """problems of one library entry (schema + every regex compiles): [message]"""
    out = []
    try:
        import jsonschema
        sch = json.load(open(os.path.join(HERE, 'schema', 'library.schema.json')))
        for e in jsonschema.Draft202012Validator(sch).iter_errors(entry):
            out.append('%s: %s at %s' % (where, e.message[:160], '/'.join(map(str, e.path)) or '(top)'))
    except ImportError:
        pass
    rx = [entry.get('detect'), entry.get('bank'), entry.get('clock')] + list(entry.get('power') or []) + \
         [f.get('match') for f in entry.get('footprints') or []]
    for r in rx:
        if isinstance(r, str):
            try:
                re.compile(r)
            except re.error as e:
                out.append('%s: bad regex %r: %s' % (where, r, e))
    if isinstance(entry.get('bank'), str) and re.compile(entry['bank']).groups < 1:
        out.append('%s: "bank" needs a group for the bank, e.g. "^IO_.*_(\\\\d+)$"' % where)
    return out


def load(cfg=None):
    """{'families': {name: entry}, 'files': {name: path}, 'problems': [...]}"""
    fam = {}; files = {}; problems = []
    for d in folders(cfg):
        for f in sorted(glob.glob(os.path.join(d, '*.json'))):
            try:
                e = json.load(open(f))
            except ValueError as x:
                problems.append('%s: not JSON: %s' % (f, x)); continue
            p = validate(e, f)
            if p:
                problems += p; continue
            fam[e['name']] = e; files[e['name']] = f
    return {'families': fam, 'files': files, 'problems': problems}


_cache = {}


def get(cfg=None):
    k = json.dumps(folders(cfg))
    if k not in _cache:
        _cache[k] = load(cfg)
    return _cache[k]


def family_of(pads, cfg=None):
    """the library entry the part's pin functions match best, or None"""
    best = None; bn = MIN_DETECT - 1
    for e in get(cfg)['families'].values():
        r = re.compile(e['detect'])
        n = sum(1 for p in pads if r.search(p.get('fn') or ''))
        if n > bn:
            best, bn = e, n
    return best


def pin_rules(ref, pads, cfg=None):
    """{family, bank, clock, power} for part ref: its family from the library, then the config's "pins", then
    the part's own "pins" (each key replaces the one before)"""
    cfg = cfg or {}
    lib = get(cfg)['families']
    ov = dict(cfg.get('pins') or {})
    ov.update(((cfg.get('parts') or {}).get(ref) or {}).get('pins') or {})
    e = lib.get(ov['family']) if ov.get('family') else family_of(pads, cfg)
    out = {'family': e['name'] if e else None, 'bank': e['bank'] if e else None, 'clock': e['clock'] if e else None,
           'power': list(e['power']) if e else []}
    for k in ('bank', 'clock', 'power'):
        if k in ov:
            out[k] = ov[k]
    return out


def power_pin_nets(board, cfg=None):
    """nets on the power and ground pins of parts of a known family (FPGAs ...), by the family's names and the
    config's "pins.power". Only those parts: a sensor's VDD pin may well sit on a switched, routed rail"""
    byref = {}
    for p in board.get('pads', []):
        byref.setdefault(p['ref'], []).append(p)
    out = set()
    for ref, ps in byref.items():
        if len(ps) < 16:
            continue
        rx = pin_rules(ref, ps, cfg)['power']
        if not rx or (pin_rules(ref, ps, cfg)['family'] is None and not _has_override(ref, cfg)):
            continue
        r = re.compile('|'.join('(?:%s)' % x for x in rx))
        out |= {p['net'] for p in ps if p['net'] and not p['net'].startswith('unconnected') and r.search(p.get('fn') or '')}
    return out


def _has_override(ref, cfg):
    cfg = cfg or {}
    return bool((cfg.get('pins') or {}).get('power') or (((cfg.get('parts') or {}).get(ref) or {}).get('pins') or {}).get('power'))


def power_pins(cfg=None):
    """regexes of power and ground pin functions, every family plus the config's"""
    out = []
    for e in get(cfg)['families'].values():
        out += e['power']
    out += list(((cfg or {}).get('pins') or {}).get('power') or [])
    for pc in ((cfg or {}).get('parts') or {}).values():
        out += list(((pc or {}).get('pins') or {}).get('power') or [])
    return sorted(set(out))


def footprint(fpid, ref, cfg=None):
    """escape defaults for a part from its footprint: the library's first match, then the part's "footprint"
    in the config (a library footprint's match string, or {pitch, escape})"""
    cfg = cfg or {}
    fps = [f for e in get(cfg)['families'].values() for f in e.get('footprints') or []]
    ov = ((cfg.get('parts') or {}).get(ref) or {}).get('footprint')
    if isinstance(ov, dict):
        return ov
    if isinstance(ov, str):
        hit = next((f for f in fps if f['match'] == ov or re.search(f['match'], ov)), None)
        if hit:
            return hit
    if fpid:
        return next((f for f in fps if re.search(f['match'], fpid)), None)
    return None


def bank_regex(pat, bank):
    """the pins of one bank: the bank pattern with its first capturing group replaced by the bank itself"""
    depth = 0; start = None; sd = 0; k = 0
    while k < len(pat):
        c = pat[k]
        if c == '\\':
            k += 2; continue
        if c == '[':                        # skip a character class
            k = pat.index(']', k + 2 if pat.startswith('[]', k) or pat.startswith('[^]', k) else k + 1) + 1; continue
        if c == '(':
            if start is None and not pat.startswith('(?', k):
                start, sd = k, depth
            depth += 1
        elif c == ')':
            depth -= 1
            if start is not None and depth == sd:
                return pat[:start] + re.escape(bank) + pat[k + 1:]
        k += 1
    return pat
