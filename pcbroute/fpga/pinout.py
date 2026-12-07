# pinout.py : FPGA package pinout files (the vendor's per-package pin table) -> one Pin per ball.
#
# A reader per vendor format, picked by sniffing the text. Each reader also brings the vendor's rules (which pins
# are clock-capable, which serve configuration in which mode, which I/O standards need VREF or which VCCO), so the
# swap-group generator and the pin check stay vendor-neutral. AMD/Xilinx 7-series (and UltraScale, same table) is
# read today; Intel (pin-out .txt) and Lattice (.csv) slot in by adding a reader to READERS.
import os
from dataclasses import dataclass, field, asdict


@dataclass
class Pin:
    ball: str                       # package ball / pin number, e.g. 'P4'
    name: str                       # vendor pin name, e.g. 'IO_L12P_T1_MRCC_34'
    bank: str = None                # I/O bank ('34'), transceiver quad ('216'), '0' for configuration; None for power
    kind: str = 'other'             # io | gt | gt_refclk | config | adc | power | ground | nc | other
    io_type: str = None             # HR, HP, HD (UltraScale+), or the vendor's type column (CONFIG, GTP ...)
    pair: str = None                # differential pair within the bank ('L12'); P and N of one pair share it
    polarity: str = None            # 'P' or 'N' for pins of a pair
    clock: str = None               # clock-capable class: 'MRCC', 'SRCC' (7-series), 'GC', 'HDGC' (UltraScale)
    multi: list = field(default_factory=list)   # multi-function roles: 'VREF', 'DQS', 'D00', 'MOSI', 'FCS_B' ...
    byte_group: str = None          # memory byte group / tile ('T1', or the table's column)
    vccaux_group: str = None
    slr: str = None

    @property
    def vref(self):
        return 'VREF' in self.multi

    @property
    def dqs(self):
        return 'DQS' in self.multi

    def as_dict(self):
        d = asdict(self)
        d['vref'] = self.vref
        return {k: v for k, v in d.items() if v not in (None, [], False)}


@dataclass
class Package:
    vendor: str                     # 'xilinx'
    family: str                     # '7series'
    device: str                     # 'xc7a35tcsg325'
    pins: dict                      # ball -> Pin
    rules: object = None            # the vendor's rules (see xilinx.XilinxRules)
    source: str = None

    def bank_pins(self, bank, kind='io'):
        return [p for p in self.pins.values() if p.bank == bank and (kind is None or p.kind == kind)]

    def banks(self, kind='io'):
        return sorted({p.bank for p in self.pins.values() if p.kind == kind and p.bank is not None}, key=_banksort)

    def partner(self, ball):
        """the other pin of ball's differential pair (same bank, same pair, other polarity)"""
        p = self.pins.get(ball)
        if not p or not p.pair:
            return None
        for q in self.pins.values():
            if q.bank == p.bank and q.pair == p.pair and q.polarity and q.polarity != p.polarity and q.kind == p.kind:
                return q
        return None

    def summary(self):
        by = {}
        for p in self.pins.values():
            by[p.kind] = by.get(p.kind, 0) + 1
        banks = {}
        for b in self.banks():
            ps = self.bank_pins(b)
            banks[b] = {'io': len(ps), 'io_type': sorted({p.io_type for p in ps if p.io_type}),
                        'clock_capable': sorted(p.ball for p in ps if p.clock),
                        'vref': sorted(p.ball for p in ps if p.vref)}
        return {'vendor': self.vendor, 'family': self.family, 'device': self.device, 'pins': len(self.pins),
                'kinds': by, 'io_banks': banks}


def _banksort(b):
    return (0, int(b)) if str(b).isdigit() else (1, str(b))


class UnsupportedPinout(ValueError):
    pass


def readers():
    from . import xilinx
    return [xilinx.Xilinx7Reader()]


# formats we know of but do not read yet: (test, message)
NOT_YET = [
    (lambda t: 'Pin Name/Function' in t and ('Optional Function' in t or 'Configuration Function' in t),
     'an Intel/Altera pin-out file: not read yet (planned). Give the swap groups by hand for now, see '
     '`pcb-router docs llm`.'),
    (lambda t: t.lstrip().startswith(('"Lattice', 'Lattice')) or 'Dual Function' in t and 'PIO' in t,
     'a Lattice package pinout file: not read yet (planned). Give the swap groups by hand for now.'),
]


def parse_pinout(text, source=None):
    """the Package of a pinout file's text"""
    for r in readers():
        if r.sniff(text):
            pkg = r.read(text)
            pkg.source = source
            return pkg
    for test, msg in NOT_YET:
        if test(text):
            raise UnsupportedPinout('%s is %s' % (source or 'the file', msg))
    raise UnsupportedPinout('%s: not a package pinout file this version reads (AMD/Xilinx <device><package>pkg.txt, '
                            'e.g. xc7a35tcsg325pkg.txt from AMD\'s package files page)' % (source or 'the file'))


def read_pinout(path):
    with open(os.path.expanduser(path), encoding='utf-8', errors='replace') as f:
        return parse_pinout(f.read(), source=path)
