# xilinx.py : AMD/Xilinx package files (<device><package>pkg.txt, 7-series and UltraScale) and the pin rules the
# swap-group generator and the pin check apply to them (UG471 SelectIO, UG472 clocking, UG470 configuration).
import re

from .pinout import Pin, Package

BALL = re.compile(r'^[A-Z]{1,3}\d{1,2}$')

# multi-function name pieces that end in _B: joined back, so FCS_B is one role, not FCS and B
_B_ROLES = {'FCS', 'CSI', 'PUDC', 'FOE', 'FWE', 'ADV', 'RDWR', 'CSO', 'INIT', 'PROGRAM', 'PERSTN0', 'PERSTN1'}

DEDICATED_CONFIG = re.compile(r'^(DONE|CCLK|PROGRAM_B|INIT_B|M[012]|TCK|TMS|TDI|TDO|CFGBVS|PUDC_B|POR_OVERRIDE|'
                              r'DXP|DXN|VCCBATT|RDWR_FCS_B|D0[0-3]|EMCCLK|PERSTN\d)(_\d+)?$')
ADC = re.compile(r'^(VP|VN|VREFP|VREFN|VCCADC|GNDADC|VCCAMS|AD\d+[PN])(_\d+)?$')


def _vendor_bank(tok):
    return tok if tok.isdigit() else None


def classify(name, bank_col=None):
    """(kind, pair, polarity, clock, multi, bank) of a Xilinx pin name"""
    bank = bank_col if bank_col not in (None, 'NA', '') else None
    if name.startswith('IO_'):
        toks = name.split('_')[1:]
        if toks and toks[-1].isdigit():
            bank = bank or toks[-1]; toks = toks[:-1]
        pair = pol = clock = None; multi = []; tile = None
        for t in toks:
            m = re.match(r'^L(\d+)([PN])$', t)
            if m:
                pair, pol = 'L' + m.group(1), m.group(2); continue
            if re.match(r'^T\d[LU]?$', t):
                tile = t; continue
            if t.isdigit() or re.match(r'^N\d+$', t):         # IO_0_14 (unpaired), UltraScale nibble N0
                continue
            if t == 'B' and multi and multi[-1] in _B_ROLES:
                multi[-1] += '_B'; continue
            if t in ('MRCC', 'SRCC', 'GC', 'HDGC'):
                clock = t
            multi.append(t)
        return 'io', pair, pol, clock, multi, bank, tile
    if name.startswith('MGT'):
        base = name.split('_')[0]
        if 'REFCLK' in base:
            m = re.match(r'^MGTREFCLK(\d)([PN])$', base)
            return 'gt_refclk', ('REFCLK' + m.group(1)) if m else None, m.group(2) if m else None, None, [], bank, None
        m = re.match(r'^MGT[A-Z]?([RT])X([PN])(\d+)$', base)
        if m:
            return 'gt', '%sX%s' % (m.group(1), m.group(3)), m.group(2), None, [], bank, None
        if base.startswith(('MGTAVCC', 'MGTAVTT', 'MGTVCCAUX')):
            return 'power', None, None, None, [], None, None
        return 'gt', None, None, None, [], bank, None          # MGTRREF, MGTAVTTRCAL
    if name.startswith('GND'):
        return ('adc' if name.startswith('GNDADC') else 'ground'), None, None, None, [], (bank if name.startswith('GNDADC') else None), None
    if ADC.match(name):
        return 'adc', None, None, None, [], bank, None
    if DEDICATED_CONFIG.match(name):
        return 'config', None, None, None, [], bank, None
    if name.startswith(('VCC', 'VREF', 'VBATT')):
        return 'power', None, None, None, [], None, None
    if name in ('NC', 'RSVDGND', 'RSVDVCC1', 'RSVDVCC2', 'RSVDVCC3') or name.startswith('RSVD'):
        return 'nc', None, None, None, [], None, None
    return 'other', None, None, None, [], bank, None


class Xilinx7Reader:
    def sniff(self, text):
        head = text[:4000]
        return 'Device/Package' in head and 'Pin Name' in head

    def read(self, text):
        lines = text.splitlines()
        device = None
        cols = None
        pins = {}
        for line in lines:
            s = line.strip()
            if not s:
                continue
            if s.startswith('Device/Package'):
                device = s.split()[1] if len(s.split()) > 1 else None
                continue
            if s.startswith('Pin') and 'Pin Name' in s:
                cols = [c.strip().lower() for c in re.split(r'\s{2,}', s)]
                continue
            parts = s.split()
            if not BALL.match(parts[0]) or len(parts) < 2:
                continue
            row = dict(zip(cols or ['pin', 'pin name', 'memory byte group', 'bank', 'vccaux group',
                                    'super logic region', 'i/o type', 'no-connect'], parts))
            name = row.get('pin name', parts[1])
            kind, pair, pol, clock, multi, bank, tile = classify(name, row.get('bank'))
            na = lambda k: None if row.get(k) in (None, 'NA', '') else row.get(k)
            io_type = na('i/o type')
            pins[parts[0]] = Pin(ball=parts[0], name=name, bank=bank, kind=kind, io_type=io_type, pair=pair,
                                 polarity=pol, clock=clock, multi=multi, byte_group=na('memory byte group') or tile,
                                 vccaux_group=na('vccaux group'), slr=na('super logic region'))
        if not pins:
            raise ValueError('no pin rows found')
        fam = '7series'
        if any(p.clock in ('GC', 'HDGC') for p in pins.values()) or any((p.io_type or '') in ('HD',) for p in pins.values()):
            fam = 'ultrascale'
        return Package(vendor='xilinx', family=fam, device=device, pins=pins, rules=XilinxRules(fam))


# --- the rules ------------------------------------------------------------------------------------------------

DIFF_STD = re.compile(r'^(DIFF_|LVDS|TMDS|MINI_LVDS|RSDS|PPDS|BLVDS|SUB_LVDS|SLVS|MIPI_DPHY)')
VREF_STD = re.compile(r'^(SSTL|HSTL|HSUL|POD)')           # single-ended standards with a reference voltage
HR_ONLY = re.compile(r'^(LVCMOS33|LVTTL|LVCMOS25|PCI33_3|TMDS_33|.*_25)$')
HP_ONLY = re.compile(r'^(LVDS|.*DCI.*)$')

# Configuration roles per CONFIG_MODE (UG470 table 1-2 / 2-1): the dual-purpose pins wired to the configuration
# source. They are user I/O after configuration, but the flash or host is soldered to them.
CONFIG_ROLES = [
    (r'^SPIX1$', {'MOSI', 'DIN', 'FCS_B'}),
    (r'^SPIX2$', {'D00', 'D01', 'MOSI', 'DIN', 'FCS_B'}),
    (r'^SPIX4$', {'D00', 'D01', 'D02', 'D03', 'MOSI', 'DIN', 'FCS_B'}),
    (r'^SPIX8$', {'D00', 'D01', 'D02', 'D03', 'D04', 'D05', 'D06', 'D07', 'MOSI', 'DIN', 'FCS_B'}),
    (r'^BPI8$', {'D%02d' % k for k in range(8)} | {'A%02d' % k for k in range(29)} | {'FCS_B', 'FOE_B', 'FWE_B', 'ADV_B', 'RS0', 'RS1'}),
    (r'^BPI16$', {'D%02d' % k for k in range(16)} | {'A%02d' % k for k in range(29)} | {'FCS_B', 'FOE_B', 'FWE_B', 'ADV_B', 'RS0', 'RS1'}),
    (r'^(S|M)_SELECTMAP(8)?$', {'D%02d' % k for k in range(8)} | {'CSI_B', 'RDWR_B', 'CSO_B', 'DOUT'}),
    (r'^(S|M)_SELECTMAP16$', {'D%02d' % k for k in range(16)} | {'CSI_B', 'RDWR_B', 'CSO_B', 'DOUT'}),
    (r'^(S|M)_SELECTMAP32$', {'D%02d' % k for k in range(32)} | {'CSI_B', 'RDWR_B', 'CSO_B', 'DOUT'}),
    (r'^(S|M)_SERIAL$', {'DIN', 'DOUT', 'CSO_B'}),
    (r'^JTAG$', set()),
]


class XilinxRules:
    vendor = 'xilinx'

    def __init__(self, family='7series'):
        self.family = family

    def is_diff(self, std):
        return bool(std and DIFF_STD.match(std.upper()))

    def needs_vref(self, std):
        return bool(std and VREF_STD.match(std.upper()))

    def vcco(self, std):
        """the bank supply an output of this standard needs, in V (None: not known)"""
        if not std:
            return None
        s = std.upper()
        if s in ('LVTTL', 'PCI33_3', 'TMDS_33'):
            return 3.3
        m = re.match(r'^LVCMOS(\d)(\d)$', s)
        if m:
            return float(m.group(1) + '.' + m.group(2))
        if s in ('LVDS', 'SUB_LVDS', 'SLVS_400_18', 'MIPI_DPHY_DCI'):
            return 1.8
        m = re.search(r'_(33|25|18|15|135|12|10)(_|$)', s) or re.search(r'(?:SSTL|HSUL|POD)(135|15|18|12|10)', s)
        if m:
            return {'33': 3.3, '25': 2.5, '18': 1.8, '15': 1.5, '135': 1.35, '12': 1.2, '10': 1.0}[m.group(1)]
        if s.startswith(('HSTL_I', 'HSTL_II', 'DIFF_HSTL_I', 'DIFF_HSTL_II')):
            return 1.5
        return None

    def io_type_ok(self, std, io_type):
        """None when the standard is allowed on the bank's I/O type, else why not"""
        if not std or not io_type:
            return None
        s = std.upper()
        if io_type == 'HP' and HR_ONLY.match(s):
            return '%s needs a high-range (HR) bank; this bank is HP (1.8 V max)' % std
        if io_type in ('HR', 'HD') and HP_ONLY.match(s):
            return '%s exists only in high-performance (HP) banks; this bank is %s (use LVDS_25 on HR)' % (std, io_type)
        return None

    def config_roles(self, design_props):
        """(roles in use, why) for the design's CONFIG_MODE, plus PUDC_B and EMCCLK"""
        mode = (design_props.get('CONFIG_MODE') or '').upper()
        roles = {'PUDC_B'}
        why = 'PUDC_B (pull-up strap during configuration) is always reserved'
        if mode:
            for pat, rs in CONFIG_ROLES:
                if re.match(pat, mode):
                    roles |= rs
                    why = 'CONFIG_MODE %s uses %s' % (design_props.get('CONFIG_MODE'), ', '.join(sorted(rs)) or 'no dual-purpose pins')
                    break
            else:
                roles |= CONFIG_ROLES[2][1]
                why = 'CONFIG_MODE %s is not known here: the SPI x4 pins are kept as a precaution' % design_props.get('CONFIG_MODE')
        else:
            roles |= CONFIG_ROLES[2][1]
            why = 'no CONFIG_MODE in the XDC: the SPI x4 pins (D00-D03, FCS_B) are kept as a precaution; set CONFIG_MODE to free them'
        em = str(design_props.get('BITSTREAM.CONFIG.EXTMASTERCCLK_EN', '')).upper()
        if em and em != 'DISABLE':
            roles.add('EMCCLK'); why += '; EMCCLK (EXTMASTERCCLK_EN %s)' % design_props['BITSTREAM.CONFIG.EXTMASTERCCLK_EN']
        return roles, why

    def clock_ok(self, pin, std):
        """None when a clock input may enter on this pin, else why not (UG472: single-ended clocks on the P side)"""
        if pin.kind == 'gt_refclk':
            return None
        if not pin.clock:
            return 'not a clock-capable pin (%s)' % pin.name
        if pin.polarity == 'N' and not self.is_diff(std):
            return 'a single-ended clock must use the P side of a clock-capable pair (%s is the N side)' % pin.name
        return None
