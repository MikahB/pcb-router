# neck.py : neck-down regions (F5). Inside an area-array part's courtyard, tracks may be narrower and keep a
# smaller clearance than their netclass asks, so nets of a wide class (clocks, power) can pass between the
# balls. Config (top level):
#   neckdown: [{refs: regex, width: mm, clearance: mm, margin: mm}]  (margin: the region reaches that far past the courtyard)
# compiles to cfg['neck_regions'] = [{ref, box: [x0, y0, x1, y1], w, c}] (the courtyard boxes).
# The rule is geometric, so every consumer agrees without extra data in the results: a piece of track whose
# midpoint lies in a region is at most the region's width, and keeps at least the region's clearance (less
# than its class). Stage results split tracks where they cross a region's edge. The KiCad side gets the same
# rule as a custom design rule (condition: intersects the part's courtyard).


def compile_regions(cfg, board):
    from .unblock import crtyd
    rules = cfg.get('neckdown') or []
    if not rules:
        return []
    import re
    cy = crtyd(board)
    out = []
    for r in rules:
        for ref, (side, box) in sorted(cy.items()):
            if re.fullmatch(r['refs'], ref):
                m = float(r.get('margin', 0.0))
                reg = {'ref': ref, 'box': [round(float(v), 4) for v in (box[0] - m, box[1] - m, box[2] + m, box[3] + m)],
                       'w': r.get('width', 0.1), 'c': r.get('clearance', 0.1)}
                if m > 0:
                    reg['area'] = 'pcbroute neck %s' % ref      # the rule area apply writes (KiCad has no "courtyard + m")
                out.append(reg)
    return out


def inside(box, x, y):
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def at(regions, x, y):
    """(width cap, clearance cap) at (x, y), or None"""
    best = None
    for r in regions:
        if inside(r['box'], x, y):
            best = (r['w'], r['c']) if best is None else (min(best[0], r['w']), min(best[1], r['c']))
    return best


def width(regions, a, b, w):
    """the width of a piece of track a-b of base width w"""
    if not regions:
        return w
    k = at(regions, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    return min(w, k[0]) if k else w


def cap(regions, a, b):
    """the clearance cap of a piece of track a-b, or None"""
    if not regions:
        return None
    k = at(regions, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    return k[1] if k else None


def _cuts(a, b, box):
    """parameters t in (0, 1) where a-b crosses the box's edge"""
    out = []
    dx, dy = b[0] - a[0], b[1] - a[1]
    for x in (box[0], box[2]):
        if abs(dx) > 1e-12:
            t = (x - a[0]) / dx
            if 1e-9 < t < 1 - 1e-9 and box[1] - 1e-9 <= a[1] + t * dy <= box[3] + 1e-9:
                out.append(t)
    for y in (box[1], box[3]):
        if abs(dy) > 1e-12:
            t = (y - a[1]) / dy
            if 1e-9 < t < 1 - 1e-9 and box[0] - 1e-9 <= a[0] + t * dx <= box[2] + 1e-9:
                out.append(t)
    return out


def split(regions, segs):
    """[(L, a, b)] with every piece cut where it crosses a region's edge"""
    if not regions:
        return segs
    out = []
    for L, a, b in segs:
        ts = sorted({t for r in regions for t in _cuts(a, b, r['box'])})
        if not ts:
            out.append((L, a, b)); continue
        pts = [tuple(a)] + [(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])) for t in ts] + [tuple(b)]
        pts = [(round(x, 4), round(y, 4)) for x, y in pts]
        for p, q in zip(pts, pts[1:]):
            if p != q:
                out.append((L, p, q))
    return out


def condition(f, k):
    """an item inside the region; a zone's own outline does not count as inside (a pour over the part intersects
    its courtyard too, and would get the neck-down clearance on the whole board), but a track or pad inside still
    keeps the neck-down clearance to the pour"""
    return "(A.Type != 'Zone' && A.%s('%s')) || (B.Type != 'Zone' && B.%s('%s'))" % (f, k, f, k)


def not_zones(text):
    """pcbroute neck-down rules written before zones were handled (a plain A/B intersects test, or the version that
    dropped every pair with a zone): rewritten to condition(); other rules stay as they are"""
    import re

    def fix(m):
        c = m.group(2)
        q = re.match(r"^\(?A\.(intersects\w+)\('([^']*)'\) \|\| B\.\1\('\2'\)\)?"
                     r"(?: && A\.Type != 'Zone' && B\.Type != 'Zone')?$", c.strip())
        return m.group(1) + condition(q.group(1), q.group(2)) + m.group(3) if q else m.group(0)
    return re.sub(r'(\(rule "pcbroute[^"]*"\s*\(condition ")([^"]*)(")', fix, text)


def dru(regions, base=''):
    """KiCad custom rules (.kicad_dru text): the project's own rules, then one rule per region (see condition)"""
    lines = [l for l in not_zones(base).splitlines() if l.strip() and not l.strip().startswith('(version')]
    out = ['(version 1)'] + lines
    for r in regions:
        f = 'intersectsArea' if r.get('area') else 'intersectsCourtyard'
        k = r.get('area') or r['ref']
        out += ['(rule "pcbroute neck-down %s"' % r['ref'],
                '  (condition "%s")' % condition(f, k),
                '  (constraint track_width (min %smm))' % r['w'],
                '  (constraint clearance (min %smm)))' % r['c']]
    return '\n'.join(out) + '\n'
