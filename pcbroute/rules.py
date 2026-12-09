# rules.py : design rules from a KiCad project file (netclasses, patterns, board rules)
import json, fnmatch


def item_clearance(R, s):
    """the clearance a board item (a shape or a pad record of the board json) asks of other nets' copper: its net's
    class clearance, or its own clearance ('cl': a pad's or its footprint's local clearance in KiCad) when that is
    larger. A pair keeps the larger of its two items' clearances, as KiCad's DRC does."""
    c = R.clearance(s['net'])
    o = s.get('cl')
    return max(c, o) if o else c


class Rules:
    def __init__(self, pro_path, override=None):
        pro = json.load(open(pro_path))
        ns = pro['net_settings']
        self.classes = {c['name']: c for c in ns['classes']}
        self.patterns = [(p['pattern'], p['netclass']) for p in ns.get('netclass_patterns', [])]
        r = pro.get('board', {}).get('design_settings', {}).get('rules', {})
        o = override or {}
        self.min_clearance = o.get('min_clearance', max(r.get('min_clearance', 0.1), 0.1))
        self.hole_clearance = o.get('hole_clearance', r.get('min_hole_clearance', 0.25))
        self.hole_to_hole = o.get('hole_to_hole', r.get('min_hole_to_hole', 0.25))
        self.edge_clearance = o.get('edge_clearance', r.get('min_copper_edge_clearance', 0.5))
        self._c = {}

    def netclass(self, net):
        if net not in self._c:
            k = 'Default'
            for pat, cls in self.patterns:
                if fnmatch.fnmatchcase(net, pat):
                    k = cls
                    break
            self._c[net] = k
        return self._c[net]

    def clearance(self, net):
        c = self.classes.get(self.netclass(net), self.classes.get('Default', {})).get('clearance', self.min_clearance)
        return max(self.min_clearance, c or self.min_clearance)

    def width(self, net):
        return self.classes.get(self.netclass(net), self.classes.get('Default', {})).get('track_width', 0.1)
