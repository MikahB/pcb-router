# make_board.py : generate a test board for pcb-router, modelled on a dense FPGA + converter card:
#   - U1: an Artix-7 in CSG325 (0.8 mm, the real pinout from KiCad's symbol library; `fpga` picks the part, and
#     the CSG325 parts share one pinout), near the edge connector, with PCIe pairs from the connector to its
#     transceivers;
#   - U2: a 144-ball 0.8 mm converter BGA at the far end (a synthetic pinout: two 12-bit data ports, LVDS clock and
#     frame pairs, SPI and control pins), with a parallel bus to U1 bank 34 (and 15 when the bus is wider than a
#     bank), RF pairs to baluns on top and loop pairs to caps on the bottom;
#   - decoupling caps under both BGAs on the bottom side, peripherals in the corridor between them
#     (flash, a radio QFN, an oscillator, regulators, LEDs, a fan switch, JTAG pads), filler parts;
#   - 8 layers S-G-S-G-P-S-G-S (or 6: S-G-S-P-G-S) with split power planes under the BGAs.
# Every knob is a parameter, so a sweep shows where the router breaks down.
#
#   python bench/make_board.py out_dir [--set key=value ...]      (see DEFAULTS)
import json, math, os, random, re, subprocess, sys, argparse

DEFAULTS = {
    'seed': 1,
    'fpga': 'XC7A50T-CSG325',             # U1's symbol in KiCad's FPGA_Xilinx_Artix7 library (any CSG325 part)
    'width': 22.0, 'height': 80.0,        # board, mm
    'layers': 8,                          # 8 or 6
    'n_bus': 41,                          # nets U2 <-> U1
    'scramble': 'random',                 # initial pin map of the bus on U1: random | ordered
    'series': 0.0,                        # fraction of bus nets through a series resistor (bottom side)
    'u2_rot': 0,                          # rotation of U2 (0 / 90 / 180 / 270)
    'u2_y': 22.0,                         # U2 centre y (U1 sits at height - 21)
    'decaps_u1': 40, 'decaps_u2': 16,     # bottom-side caps under the BGAs
    'decap_style': 'power_balls',         # power_balls (on power/GND ball pairs) | grid (between balls)
    'filler': 30,                         # extra 0402 caps scattered in the corridor
    'peripherals': True,                  # flash, radio, oscillator, regulators, LEDs, fan, JTAG
    'leds': 3,
    'rf': True,                           # RF pairs and loop pairs on U2
    'pcie': True,                         # PCIe pairs connector <-> U1 transceivers
    'pcie_lanes': 1,                      # PCIe lanes (1..4); each is a TX and an RX pair
    'pcie_caps': 'tx',                    # AC-coupling caps in series: tx (FPGA TX pairs) | both (RX pairs too)
    'planes': True,                       # False: route.json says "planes": false (no plane-via stage; the control)
    'split_planes': False,                # more rail islands under U1: every +1V8 / +1V2 / +3V3 cluster gets one,
                                          # clusters with another rail's ball inside split into one island per ball
    'rail_names': False,                  # rails named VCCINT / VCCO_34 / MGTAVTT / AVDD_1V1 / DVDD_1V1 / VCC3V3, U2's
                                          # ground AGND: names that only partly match the power patterns
    'two_buses': False,                   # two buses: data (DA/DB) on bank 34, control + the rest on bank 15
    # hotspots of a dense edge-card board (all off by default; the `hotspots` variant turns them on)
    'flash': 'soic',                      # soic: SOIC-8 in the corridor | edge: USON-8 in the strip between U1's
                                          # config balls and the right board edge
    'flash_series': 0,                    # config nets (CCLK, D0, D1, CS, D2, D3 in that order) through 0201 series
                                          # resistors on the bottom, in U1's escape path toward the flash
    'strip_vias': 0,                      # plane vias (GND / +3V3 / +1V8) in that strip, between the resistors
    'rf_fence': False,                    # an inner TX pair on U2, ringed by power balls, its via sites fenced by
                                          # 0402 L/C on the bottom and GND vias; it goes to a balun on the bottom
    'ldos': 0,                            # extra LDOs (0..2) with their own islands on the power layer:
                                          # +1V5 for U2's IF balls (an island per ball), +2V5 for the radio
    'jtag_header': False,                 # a THT 1.27 mm 2x5 JTAG header and THT test points between U1 and the
                                          # connector, a second oscillator (CLK_REF) whose clock passes them
    'outline': 'rect',                    # rect | card: chamfered corners, a key notch beside the connector and a
                                          # half-moon notch at the far end
}

# rail_names: the rails' names in that variant (+3V3 keeps a VCC name, +1V2 / +1V1_* match no power pattern)
RAIL_NAMES = {'+1V0': 'VCCINT', '+1V8': 'VCCO_34', '+1V2': 'MGTAVTT', '+3V3': 'VCC3V3', '+1V1_A': 'AVDD_1V1', '+1V1_D': 'DVDD_1V1'}
DATA_BUS = r'^BUS_D[AB]\d+$'

KICAD_PYTHON = os.environ.get('KICAD_PYTHON', '/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3')
SYMBOLS = os.environ.get('KICAD_SYMBOLS', '/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols')
U1_ROWS = 'ABCDEFGHJKLMNPRTUV'
U2_ROWS = 'ABCDEFGHJKLM'
P = 0.8


def artix_pins(sym):
    t = open(os.path.join(SYMBOLS, 'FPGA_Xilinx_Artix7.kicad_sym')).read()
    a = t.index('\t(symbol "%s"' % sym); b = t.index('\n\t(symbol "', a + 10)
    return {num: name for name, num in re.findall(r'\(name "([^"]*)"[\s\S]*?\(number "([^"]*)"', t[a:b])}


def rc(num, rows):
    m = re.match(r'([A-Z]+)(\d+)$', num)
    return rows.index(m.group(1)), int(m.group(2)) - 1


def ball_xy(num, rows, n, cx, cy, rot=0):
    r, c = rc(num, rows)
    x, y = (c - (n - 1) / 2) * P, (r - (n - 1) / 2) * P
    a = math.radians(-rot)          # KiCad: positive rotation is counter-clockwise on screen (y down)
    return cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a)


def u1_power(fn):
    if fn.startswith('GND') or fn in ('GNDADC_0',):
        return 'GND'
    for pat, net in (('VCCINT', '+1V0'), ('VCCBRAM', '+1V0'), ('MGTAVCC', '+1V0'), ('VCCAUX', '+1V8'), ('VCCO_34', '+1V8'),
                     ('VCCO_', '+3V3'), ('MGTAVTT', '+1V2'), ('VCCADC', '+1V8'), ('VCCBATT', 'GND')):
        if fn.startswith(pat):
            return net
    return None


BUS_NAMES = (['DA%d' % k for k in range(12)] + ['DB%d' % k for k in range(12)] +
             ['OUT_CLK_P', 'OUT_CLK_N', 'IN_CLK_P', 'IN_CLK_N', 'FRAME_OUT_P', 'FRAME_OUT_N', 'FRAME_IN_P', 'FRAME_IN_N',
              'EN', 'DIR', 'SPI_CLK', 'SPI_DI', 'SPI_DO', 'SPI_CS_N', 'RST_N', 'SYNC', 'GAIN_EN'] +
             ['CFG%d' % k for k in range(4)] + ['STAT%d' % k for k in range(8)] + ['GPO%d' % k for k in range(4)])


FENCE_PAIR = {(5, 9): 'P5D_P', (5, 10): 'P5D_N'}      # rf_fence: U2 F10 / F11, ringed by power and GND balls


def u2_pinout(n_bus, rf, fence=False):
    """synthetic converter pinout, rows A..M with row M toward U1 (before rotation)"""
    fn = {}
    for r, R in enumerate(U2_ROWS):
        for c in range(12):
            num = '%s%d' % (R, c + 1)
            if fence and (r, c) in FENCE_PAIR:
                fn[num] = FENCE_PAIR[(r, c)]
            elif fence and 4 <= r <= 6 and 8 <= c <= 11:
                fn[num] = 'VDD_D' if (r + c) % 2 else 'GND'      # the ring around the pair
            elif r == 0 and rf:
                fn[num] = ['GND', 'P1A_P', 'P1A_N', 'GND', 'P2A_P', 'P2A_N', 'GND', 'P3A_P', 'P3A_N', 'GND', 'P4A_P', 'P4A_N'][c]
            elif r == 1 and rf:
                fn[num] = ['GND', 'P1B_P', 'P1B_N', 'GND', 'P2B_P', 'P2B_N', 'GND', 'P3B_P', 'P3B_N', 'GND', 'P4B_P', 'P4B_N'][c]
            elif r <= 1:
                fn[num] = 'GND' if c % 2 else 'NC'
            elif r == 2 and c in (0, 1):
                fn[num] = ['XTALP', 'XTALN'][c]
            elif r in (2, 3) and 2 <= c <= 9:
                fn[num] = 'VDD_A' if (r + c) % 2 else 'GND'
            elif 4 <= r <= 7 and 3 <= c <= 8:
                fn[num] = 'VDD_D' if (r + c) % 2 else 'GND'
            else:
                fn[num] = None          # bus candidate
    cand = [k for k, v in fn.items() if v is None]
    # nearest to U1 first (high row), then toward the middle columns
    cand.sort(key=lambda k: (-rc(k, U2_ROWS)[0], abs(rc(k, U2_ROWS)[1] - 5.5)))
    names = iter(BUS_NAMES); bus = []
    for k, num in enumerate(cand):
        if k % 5 == 4:
            fn[num] = 'GND'
        elif len(bus) < n_bus:
            nm = next(names, None)
            if nm is None:
                nm = 'GPIO%d' % len(bus)
            fn[num] = nm; bus.append(num)
        else:
            fn[num] = 'VDD_IF' if k % 7 == 0 else 'NC'
    return fn, bus


def make(p, out):
    rnd = random.Random(p['seed'])
    W, H = p['width'], p['height']
    fps = []; zones = []; vias = []          # vias: free plane vias placed with the parts
    cx = W / 2; u1y = H - 21.0; u2y = p['u2_y']
    used = set()          # U1 balls taken

    # ---- U1 ---------------------------------------------------------------
    a7 = artix_pins(p['fpga'])
    u1 = {}
    for num, f in a7.items():
        pw = u1_power(f)
        u1[num] = {'fn': f, 'net': pw}
        if pw:
            used.add(num)
    bank = {b: sorted([n for n, f in a7.items() if re.match(r'^IO_.*_%s$' % b, f)], key=lambda n: rc(n, U1_ROWS)) for b in ('14', '15', '34')}
    clockpins = {b: [n for n in bank[b] if re.search('MRCC|SRCC', a7[n])] for b in bank}

    def take(b, pred=None, prefer=None):
        free = [n for n in bank[b] if n not in used and (pred is None or pred(a7[n]))]
        if not free:
            return None
        if prefer is not None:
            free.sort(key=prefer)
        n = free[0] if prefer is not None else rnd.choice(free)
        used.add(n); return n

    # ---- U2 and the bus ----------------------------------------------------
    u2fn, busballs = u2_pinout(p['n_bus'], p['rf'], p['rf_fence'])
    u2 = {}
    for num, f in u2fn.items():
        net = {'GND': 'GND', 'VDD_A': '+1V1_A', 'VDD_D': '+1V1_D', 'VDD_IF': '+1V8'}.get(f)
        u2[num] = {'fn': f, 'net': net}
    busnets = []
    banks_for_bus = ['34', '15']
    # where the bus lands on U1: clocks on clock-capable pins, the rest random or ordered by position
    u2xy = {n: ball_xy(n, U2_ROWS, 12, cx, u2y, p['u2_rot']) for n in u2fn}
    for num in busballs:
        f = u2fn[num]; net = 'BUS_' + f
        u2[num]['net'] = net; busnets.append((num, net))
    order = sorted(busnets, key=lambda t: u2xy[t[0]][0])
    for num, net in order:
        pref = banks_for_bus
        if p['two_buses']:
            pref = ['34', '15'] if re.match(DATA_BUS, net) else ['15', '34']
        b = next((b for b in pref if any(n not in used for n in bank[b])), None)
        if b is None:
            raise SystemExit('bus wider than banks 34 + 15')
        if net.endswith('CLK_P'):
            n1 = take(b, lambda f: re.search('MRCC|SRCC', f) and '_L' in f and 'P_' in f) or take(b)
        elif p['scramble'] == 'ordered':
            n1 = take(b, prefer=lambda n: (rc(n, U1_ROWS)[1], -rc(n, U1_ROWS)[0]))
        else:
            n1 = take(b)
        u1[n1]['net'] = net
    # series resistors on the bottom between the parts
    nser = int(round(p['series'] * len(busnets)))
    ser = rnd.sample(busnets, nser) if nser else []
    yser = (u2y + 7 + u1y - 9) / 2
    for k, (num, net) in enumerate(ser):
        x = 2.0 + (W - 4.0) * (k + 0.5) / max(1, nser); y = yser + (k % 3) * 0.9
        n1 = next(n for n, d in u1.items() if d['net'] == net)
        u1[n1]['net'] = net + '_R'
        fps.append({'lib': 'Resistor_SMD', 'name': 'R_0201_0603Metric', 'ref': 'RS%d' % (k + 1), 'x': x, 'y': y, 'rot': 90, 'side': 'B',
                    'pads': {'1': {'net': net}, '2': {'net': net + '_R'}}})

    # ---- peripherals -------------------------------------------------------
    rid = [100]

    def ref(pfx):
        rid[0] += 1; return '%s%d' % (pfx, rid[0])

    def two(lib, name, x, y, n1, n2, side='F', rot=0, r=None):
        fps.append({'lib': lib, 'name': name, 'ref': r or ref(name[0]), 'x': x, 'y': y, 'rot': rot, 'side': side,
                    'pads': {'1': {'net': n1}, '2': {'net': n2}}})

    def io14(net, pred=None):
        n = take('14', pred)
        if n:
            u1[n]['net'] = net
        return n
    if p['peripherals']:
        # flash on the config pins (dedicated: they stay)
        fl = {}
        for key, pat in (('MOSI', r'D00_MOSI'), ('MISO', r'D01_DIN'), ('D2', r'_D02_'), ('D3', r'_D03_'), ('CS', r'FCS_B')):
            n = next((n for n, f in a7.items() if re.search(pat, f)), None)
            if n:
                u1[n]['net'] = 'FLASH_' + key; used.add(n); fl[key] = 'FLASH_' + key
        cc = next(n for n, f in a7.items() if f.startswith('CCLK'))
        u1[cc]['net'] = 'FLASH_CLK'; fl['CLK'] = 'FLASH_CLK'
        fpads = {'1': {'net': fl.get('CS')}, '2': {'net': fl.get('MISO')}, '3': {'net': fl.get('D2')}, '4': {'net': 'GND'},
                 '5': {'net': fl.get('MOSI')}, '6': {'net': 'FLASH_CLK'}, '7': {'net': fl.get('D3')}, '8': {'net': '+3V3'}}
        if p['flash'] == 'edge':
            # USON-8 (3x2 mm) on the bottom in the 3 mm strip between U1's config balls (columns 14-17) and the right
            # edge, its pull-up and cap beside it; the config nets reach it through 0201 series resistors on the
            # bottom just outside U1's last ball column, behind a picket of plane vias: U1's right escape path
            fy = u1y + 0.6
            fps.append({'lib': 'Package_SON', 'name': 'Winbond_USON-8-1EP_3x2mm_P0.5mm_EP0.2x1.6mm', 'ref': 'U3', 'x': W - 1.65, 'y': fy,
                        'rot': 90, 'side': 'B', 'pads': fpads})
            two('Capacitor_SMD', 'C_0402_1005Metric', W - 1.65, fy - 3.3, '+3V3', 'GND', side='B', rot=90)
            two('Resistor_SMD', 'R_0201_0603Metric', W - 1.65, fy + 3.1, '+3V3', fl.get('CS'), side='B', rot=90)
            order = [k for k in ('CLK', 'MOSI', 'MISO', 'CS', 'D2', 'D3') if fl.get(k)][:max(0, p['flash_series'])]
            xs = cx + 7.45                      # 0.65 mm outside U1's last ball column (cx + 6.8)
            for k, key in enumerate(order):
                net = fl[key]; ys = fy - 1.9 + k * 1.45
                n1 = next(n for n, d in u1.items() if d['net'] == net)
                u1[n1]['net'] = net + '_R'
                fps.append({'lib': 'Resistor_SMD', 'name': 'R_0201_0603Metric', 'ref': 'RC%d' % (k + 1), 'x': xs, 'y': ys, 'rot': 90,
                            'side': 'B', 'pads': {'1': {'net': net}, '2': {'net': net + '_R'}}})
            rails = ['GND', '+3V3', 'GND', '+1V8']
            for k in range(max(0, p['strip_vias'])):
                # a picket between the resistors and the flash, 0.9 mm apart: one 0.1 mm track fits between two
                vias.append({'x': xs + 0.45, 'y': fy - 2.5 + k * 0.9, 'net': rails[k % len(rails)]})
        else:
            fps.append({'lib': 'Package_SO', 'name': 'SOIC-8_3.9x4.9mm_P1.27mm', 'ref': 'U3', 'x': 5.0, 'y': u1y - 13.0, 'rot': 90,
                        'side': 'F', 'pads': fpads})
            two('Capacitor_SMD', 'C_0402_1005Metric', 8.0, u1y - 13.0, '+3V3', 'GND', rot=90)
            two('Resistor_SMD', 'R_0402_1005Metric', 2.2, u1y - 16.5, '+3V3', fl.get('CS'), rot=90)
        # radio QFN-24 on bank 14, RF out to a U.FL near the edge
        rpads = {'25': {'net': 'GND'}}
        for k, nm in enumerate(['RADIO_CS_N', 'RADIO_SCK', 'RADIO_MOSI', 'RADIO_MISO', 'RADIO_RDY', 'RADIO_IRQ', 'RADIO_RST_N']):
            io14(nm); rpads[str(k + 13)] = {'net': nm}
        rpads.update({'1': {'net': '+3V3'}, '2': {'net': 'GND'}, '6': {'net': 'RADIO_RF'}, '7': {'net': 'GND'}, '24': {'net': '+3V3'}})
        fps.append({'lib': 'Package_DFN_QFN', 'name': 'QFN-24-1EP_4x4mm_P0.5mm_EP2.15x2.15mm', 'ref': 'U4', 'x': W - 5.0, 'y': u2y + 17.0,
                    'rot': 0, 'side': 'F', 'pads': rpads})
        two('Capacitor_SMD', 'C_0402_1005Metric', W - 2.0, u2y + 14.5, 'RADIO_RF', 'RADIO_ANT', rot=90)
        fps.append({'lib': 'Connector_Coaxial', 'name': 'U.FL_Hirose_U.FL-R-SMT-1_Vertical', 'ref': 'J11', 'x': W - 2.5, 'y': u2y + 11.0,
                    'rot': 0, 'side': 'F', 'pads': {'1': {'net': 'RADIO_ANT'}, '2': {'net': 'GND'}}})
        for k in range(3):
            two('Capacitor_SMD', 'C_0402_1005Metric', W - 7.6, u2y + 15.5 + k * 1.2, '+3V3', 'GND')
        # oscillator to a clock-capable pin of bank 14 and to U2's XTALP
        oc = io14('CLK_FPGA', lambda f: re.search('MRCC|SRCC', f) and 'P_' in f)
        fps.append({'lib': 'Oscillator', 'name': 'Oscillator_SMD_SiT_PQFN-4Pin_2.0x1.6mm', 'ref': 'X1', 'x': 3.5, 'y': u2y + 9.0, 'rot': 0,
                    'side': 'F', 'pads': {'1': {'net': '+1V8'}, '2': {'net': 'GND'}, '3': {'net': 'CLK_OSC'}, '4': {'net': '+1V8'}}})
        u2['C1']['net'] = 'CLK_OSC'
        two('Resistor_SMD', 'R_0402_1005Metric', 3.5, u2y + 11.5, 'CLK_OSC', 'CLK_FPGA', rot=90)
        # regulators
        for k, (vin, vout) in enumerate((('+3V3', '+1V0'), ('+3V3', '+1V8'), ('+3V3', '+1V1_A'), ('+3V3', '+1V1_D'), ('+3V3', '+1V2'))):
            x, y = [(2.4, u2y + 13.0), (6.6, u2y + 13.0), (10.8, u2y + 13.0), (6.6, u2y + 17.6), (10.8, u2y + 17.6)][k]
            pg = 'PG_%d' % k
            fps.append({'lib': 'Package_TO_SOT_SMD', 'name': 'SOT-23-5', 'ref': 'U%d' % (10 + k), 'x': x, 'y': y, 'rot': 90, 'side': 'F',
                        'pads': {'1': {'net': vin}, '2': {'net': 'GND'}, '3': {'net': vin}, '4': {'net': pg}, '5': {'net': vout}}})
            two('Capacitor_SMD', 'C_0402_1005Metric', x + 1.9, y - 0.6, vin, 'GND', rot=90)
            two('Capacitor_SMD', 'C_0402_1005Metric', x + 1.9, y + 0.8, vout, 'GND', rot=90)
            io14(pg)
        # LEDs on the right next to U1
        for k in range(p['leds']):
            n = 'LED%d' % k; io14(n)
            fps.append({'lib': 'LED_SMD', 'name': 'LED_0603_1608Metric', 'ref': 'D%d' % (k + 1), 'x': W - 1.4, 'y': u1y - 5 + k * 3.2, 'rot': 90,
                        'side': 'F', 'pads': {'1': {'net': n + '_K'}, '2': {'net': '+3V3'}}})
            two('Resistor_SMD', 'R_0402_1005Metric', W - 1.4, u1y - 5 + k * 3.2, n, n + '_K', side='B', rot=90)
        # fan switch on the bottom
        io14('FAN_PWM')
        fps.append({'lib': 'Package_TO_SOT_SMD', 'name': 'SOT-23', 'ref': 'Q1', 'x': W - 4.0, 'y': u1y - 10.5, 'rot': 0, 'side': 'B',
                    'pads': {'1': {'net': 'FAN_G'}, '2': {'net': 'GND'}, '3': {'net': 'FAN_N'}}})
        two('Resistor_SMD', 'R_0402_1005Metric', W - 6.5, u1y - 10.5, 'FAN_PWM', 'FAN_G', side='B')
        fps.append({'custom': [{'n': '1', 'x': 0, 'y': 0, 'w': 1.0, 'h': 1.4}, {'n': '2', 'x': 1.6, 'y': 0, 'w': 1.0, 'h': 1.4}],
                    'crtyd': [-0.8, -1.0, 2.4, 1.0], 'ref': 'J12', 'x': W - 4.0, 'y': u1y - 14.0, 'side': 'F',
                    'pads': {'1': {'net': '+3V3'}, '2': {'net': 'FAN_N'}}})
        # JTAG pads on the bottom along the left edge
        for k, (nm, pat) in enumerate((('JTAG_TCK', '^TCK'), ('JTAG_TMS', '^TMS'), ('JTAG_TDI', '^TDI'), ('JTAG_TDO', '^TDO'))):
            n = next(n for n, f in a7.items() if re.match(pat, f)); u1[n]['net'] = nm
            fps.append({'custom': [{'n': '1', 'x': 0, 'y': 0, 'w': 1.0, 'h': 1.0, 'back': False}], 'crtyd': [-0.7, -0.7, 0.7, 0.7],
                        'ref': 'TP%d' % (k + 1), 'x': 1.3, 'y': u1y - 3.0 + k * 2.0, 'side': 'B', 'pads': {'1': {'net': nm}}})
        for nm, pat in (('FPGA_DONE', '^DONE'), ('FPGA_PROG_B', '^PROGRAM_B'), ('FPGA_INIT_B', 'INIT_B')):
            n = next((n for n, f in a7.items() if re.search(pat, f)), None)
            if n:
                u1[n]['net'] = nm; used.add(n)
                two('Resistor_SMD', 'R_0402_1005Metric', 1.4, u1y + 5.0 + len(nm) % 3 * 1.5, '+3V3', nm, side='B', rot=90)
    # ---- JTAG header, test points and a clock past them ---------------------
    if p['jtag_header'] and p['peripherals']:
        # a THT 1.27 mm 2x5 header between U1 and the connector, left of the PCIe pairs, THT test points around it,
        # and a second oscillator in the corner whose clock (CLK_REF) goes to a clock-capable pin of bank 14 (U1's
        # bottom right): past the header's pins, the test points and the PCIe pairs
        hy = u1y + 11.6           # the header's first pin row, just clear of U1's courtyard
        jt = {'1': '+3V3', '2': 'JTAG_TMS', '3': 'GND', '4': 'JTAG_TCK', '5': 'GND', '6': 'JTAG_TDO', '7': None, '8': 'JTAG_TDI',
              '9': 'GND', '10': 'FPGA_PROG_B'}
        fps.append({'lib': 'Connector_PinHeader_1.27mm', 'name': 'PinHeader_2x05_P1.27mm_Vertical', 'ref': 'J13', 'x': 1.6, 'y': hy,
                    'rot': 90, 'side': 'F', 'pads': {k: {'net': v} for k, v in jt.items()}})
        io14('CLK_REF', lambda f: re.search('MRCC|SRCC', f) and 'P_' in f)
        fps.append({'lib': 'Oscillator', 'name': 'Oscillator_SMD_SiT_PQFN-4Pin_2.0x1.6mm', 'ref': 'X2', 'x': 2.2, 'y': hy + 3.8, 'rot': 0,
                    'side': 'F', 'pads': {'1': {'net': '+3V3'}, '2': {'net': 'GND'}, '3': {'net': 'CLK_REF_OSC'}, '4': {'net': '+3V3'}}})
        two('Resistor_SMD', 'R_0402_1005Metric', 4.6, hy + 3.8, 'CLK_REF_OSC', 'CLK_REF', rot=0)
        two('Capacitor_SMD', 'C_0402_1005Metric', 2.2, hy + 5.8, '+3V3', 'GND', rot=0)
        for k, nm in enumerate(('CLK_REF', 'JTAG_TCK', 'FPGA_DONE', 'GND', 'PCIE_PERST_N', 'JTAG_TMS', '+1V0', 'GND')):
            x = 9.0 + (k % 4) * 2.15; y = hy - 1.6 + (k // 4) * 2.15
            fps.append({'lib': 'TestPoint', 'name': 'TestPoint_THTPad_D1.0mm_Drill0.5mm', 'ref': 'TP%d' % (20 + k), 'x': x, 'y': y,
                        'side': 'F', 'pads': {'1': {'net': nm}}})
    # ---- LDOs with their own islands -------------------------------------------
    ldo_islands = []
    if p['ldos'] > 0:
        # +1V5 for U2's IF balls (each ball gets an island on the power layer, the LDO another one), +2V5 for the radio
        for num, d in u2.items():
            if d['net'] == '+1V8' and u2fn[num] == 'VDD_IF':
                d['net'] = '+1V5'
        lds = [('+1V5', W - 2.6, u2y + 8.6)] + ([('+2V5', W - 8.0, u2y + 21.8)] if p['ldos'] > 1 else [])
        for k, (rail, x, y) in enumerate(lds):
            fps.append({'lib': 'Package_TO_SOT_SMD', 'name': 'SOT-23-5', 'ref': 'U%d' % (20 + k), 'x': x, 'y': y, 'rot': 90, 'side': 'F',
                        'pads': {'1': {'net': '+3V3'}, '2': {'net': 'GND'}, '3': {'net': '+3V3'}, '4': {'net': None}, '5': {'net': rail}}})
            two('Capacitor_SMD', 'C_0402_1005Metric', x - 2.2, y - 0.6, '+3V3', 'GND', rot=90)
            two('Capacitor_SMD', 'C_0402_1005Metric', x - 2.2, y + 0.8, rail, 'GND', rot=90)
            two('Capacitor_SMD', 'C_0402_1005Metric', x - 3.4, y + 0.8, rail, 'GND', side='B', rot=90)
            ldo_islands.append((rail, (x - 4.0, y - 1.8, x + 1.8, y + 1.8)))
        if p['ldos'] > 1:
            for f in fps:
                if f['ref'] == 'U4':
                    f['pads']['1']['net'] = f['pads']['24']['net'] = '+2V5'
                    ldo_islands.append(('+2V5', (f['x'] - 2.6, f['y'] - 2.6, f['x'] + 2.6, f['y'] + 2.6)))
    # ---- PCIe from the edge connector ---------------------------------------
    if p['pcie']:
        pads = []; pn = {}
        lanes = max(1, min(4, p['pcie_lanes']))
        nets = []
        for ln in range(lanes):
            nets += ['GND', 'PET%d_P' % ln, 'PET%d_N' % ln, 'GND', 'PER%d_P' % ln, 'PER%d_N' % ln]
        nets += ['GND', 'REFCLK_P', 'REFCLK_N', 'GND', 'PERST_N', '+3V3', '+3V3', 'GND', 'CLKREQ_N', '+3V3', '+3V3', 'GND']
        x0 = cx - (len(nets) - 1) * 0.6 / 2
        for k, nm in enumerate(nets):
            pads.append({'n': str(k + 1), 'x': k * 0.6, 'y': 0, 'w': 0.35, 'h': 2.0, 'round': False}); pn[str(k + 1)] = {'net': nm}
        fps.append({'custom': pads, 'crtyd': [-0.4, -1.2, (len(nets) - 1) * 0.6 + 0.4, 1.2], 'ref': 'J1', 'x': x0, 'y': H - 1.8,
                    'side': 'F', 'fixed': True, 'pads': pn})
        for a, b in (('REFCLK_P', 'MGTREFCLK0P'), ('REFCLK_N', 'MGTREFCLK0N')):
            n = next(n for n, f in a7.items() if f.startswith(b)); u1[n]['net'] = 'PCIE_' + a
        # AC-coupling caps in a row above the connector, one pair of caps per coupled pair
        coupled = []
        for ln in range(lanes):
            coupled += [('PER%d_%s' % (ln, s), 'MGTPTX%s%d' % (s, ln)) for s in 'PN']
            rx = [('PET%d_%s' % (ln, s), 'MGTPRX%s%d' % (s, ln)) for s in 'PN']
            if p['pcie_caps'] == 'both':
                coupled += rx
            else:
                for a, b in rx:
                    n = next(n for n, f in a7.items() if f.startswith(b)); u1[n]['net'] = 'PCIE_' + a
        for k, (a, b) in enumerate(coupled):
            n = next(n for n, f in a7.items() if f.startswith(b)); u1[n]['net'] = 'PCIE_' + a + '_C'
            xk = cx - 1.5 + k * 1.4 if len(coupled) == 2 else cx - (len(coupled) - 1) * 0.7 + k * 1.4
            two('Capacitor_SMD', 'C_0402_1005Metric', xk, H - 6.0, 'PCIE_' + a + '_C', 'PCIE_' + a, rot=90)
        for k in range(len(nets)):
            if nets[k].startswith('P') or nets[k].startswith('R'):
                pn[str(k + 1)]['net'] = 'PCIE_' + nets[k] if not nets[k].startswith('PERST') else 'PCIE_PERST_N'
        io14('PCIE_PERST_N')
    # ---- RF ------------------------------------------------------------------
    if p['rf']:
        for k, base in enumerate(('P1A', 'P2A', 'P3A', 'P4A')):
            x = 2.6 + k * (W - 5.2) / 3
            pads = [{'n': str(i + 1), 'x': (i % 3) * 0.5, 'y': (i // 3) * 1.2, 'w': 0.3, 'h': 0.45} for i in range(6)]
            fps.append({'custom': pads, 'crtyd': [-0.45, -0.5, 1.45, 1.7], 'ref': 'T%d' % (k + 1), 'x': x - 0.5, 'y': u2y - 12.5, 'side': 'F',
                        'pads': {'1': {'net': 'RF_' + base + '_50'}, '2': {'net': 'GND'}, '3': {'net': 'GND'},
                                 '4': {'net': 'RF_' + base + '_P'}, '5': {'net': 'GND'}, '6': {'net': 'RF_' + base + '_N'}}})
            fps.append({'lib': 'Connector_Coaxial', 'name': 'U.FL_Hirose_U.FL-R-SMT-1_Vertical', 'ref': 'J%d' % (2 + k), 'x': x, 'y': 2.6,
                        'side': 'F', 'pads': {'1': {'net': 'RF_' + base + '_50'}, '2': {'net': 'GND'}}})
        for num, f in u2fn.items():
            if re.match(r'^P\d[AB]_[PN]$', f):
                u2[num]['net'] = 'RF_' + f
        for k, base in enumerate(('P1B', 'P2B', 'P3B', 'P4B')):
            for j, s in enumerate('PN'):
                x = 2.0 + k * (W - 4.0) / 3 + (j - 0.5) * 1.1
                two('Capacitor_SMD', 'C_0402_1005Metric', x, u2y - 7.6, 'RF_%s_%s' % (base, s), 'GND', side='B', rot=90)
    # ---- the fenced RF pair ---------------------------------------------------
    if p['rf_fence']:
        # U2 F10 / F11 (inside a ring of +1V1_D and GND balls) to a balun on the bottom beyond U2's right edge. The
        # pair's via sites above it hold GND vias, the ones around it below are taken by 0402 caps on the bottom;
        # bias inductors and caps on the bottom between U2 and the balun, and a picket of GND vias with one gap
        def loc(dx, dy):
            a = math.radians(-p['u2_rot'])
            return cx + dx * math.cos(a) - dy * math.sin(a), u2y + dx * math.sin(a) + dy * math.cos(a)
        for num, f in u2fn.items():
            if f in FENCE_PAIR.values():
                u2[num]['net'] = 'RF_' + f
        for dx in (2.4, 3.2, 4.0):
            x, y = loc(dx, -0.8); vias.append({'x': x, 'y': y, 'net': 'GND'})
        for k, (a, b, na, nb) in enumerate((((1.6, 0.8), (2.4, 0.8), '+1V1_D', 'GND'), ((3.2, 0.8), (4.0, 0.8), 'GND', '+1V1_D'),
                                            ((1.6, 0.0), (1.6, -0.8), '+1V1_D', 'GND'))):
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            x, y = loc(mx, my)
            pa = loc(a[0], a[1]); pb = loc(b[0], b[1])
            pads = [{'n': '1', 'x': pa[0] - x, 'y': pa[1] - y, 'w': 0.42, 'h': 0.42, 'back': True},
                    {'n': '2', 'x': pb[0] - x, 'y': pb[1] - y, 'w': 0.42, 'h': 0.42, 'back': True}]
            fps.append({'custom': pads, 'crtyd': [min(q['x'] for q in pads) - 0.3, min(q['y'] for q in pads) - 0.3,
                                                  max(q['x'] for q in pads) + 0.3, max(q['y'] for q in pads) + 0.3],
                        'ref': 'CR%d' % (k + 1), 'x': x, 'y': y, 'side': 'B', 'pads': {'1': {'net': na}, '2': {'net': nb}}})
        for k, (dx, dy, n1, n2, lib) in enumerate(((6.4, -2.0, 'RF_P5D_P', '+1V1_D', 'L'), (6.4, 1.4, 'RF_P5D_N', '+1V1_D', 'L'),
                                                   (6.4, -3.3, '+1V1_D', 'GND', 'C'), (6.4, 2.7, '+1V1_D', 'GND', 'C'))):
            x, y = loc(dx, dy)
            nm = ('Inductor_SMD', 'L_0402_1005Metric') if lib == 'L' else ('Capacitor_SMD', 'C_0402_1005Metric')
            two(nm[0], nm[1], x, y, n1, n2, side='B', rot=90 + p['u2_rot'], r=ref(lib))
        for dy in (-1.6, -0.9, 0.3, 1.0):
            x, y = loc(5.7, dy); vias.append({'x': x, 'y': y, 'net': 'GND'})
        x, y = loc(7.8, -0.9)
        pads = [{'n': str(i + 1), 'x': (i % 3) * 0.5, 'y': (i // 3) * 1.2, 'w': 0.3, 'h': 0.45, 'back': True} for i in range(6)]
        fps.append({'custom': pads, 'crtyd': [-0.45, -0.5, 1.45, 1.7], 'ref': 'T6', 'x': x - 0.5, 'y': y, 'side': 'B',
                    'pads': {'1': {'net': 'GND'}, '2': {'net': 'GND'}, '3': {'net': 'GND'},
                             '4': {'net': 'RF_P5D_P'}, '5': {'net': 'GND'}, '6': {'net': 'RF_P5D_N'}}})
    # ---- decaps under the BGAs ----------------------------------------------
    def decaps(n, part, rows, nb, cxx, cyy, rot, prefix):
        balls = {num: d for num, d in part.items()}
        pw = [num for num, d in balls.items() if (d['net'] or '').startswith('+')]
        cands = []
        for num in pw:
            r, c = rc(num, rows)
            for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                if 0 <= r + dr < nb and 0 <= c + dc < nb:
                    nn = '%s%d' % (rows[r + dr], c + dc + 1)
                    if balls.get(nn, {}).get('net') == 'GND':
                        cands.append((num, nn))
        rnd.shuffle(cands)
        k = 0
        if p['decap_style'] == 'power_balls':
            for a, g in cands:
                if k >= n:
                    break
                xa, ya = ball_xy(a, rows, nb, cxx, cyy, rot); xg, yg = ball_xy(g, rows, nb, cxx, cyy, rot)
                # an 0402-size cap between the rail ball and its GND neighbour, across them: its two pads sit on the
                # two diagonal via spots the balls share, so each ball's dogbone via lands in its own cap pad
                mx, my = (xa + xg) / 2, (ya + yg) / 2
                ux, uy = (yg - ya) / 0.8 * 0.4, -(xg - xa) / 0.8 * 0.4       # half a pitch across the ball axis
                pads = [{'n': '1', 'x': ux, 'y': uy, 'w': 0.42, 'h': 0.42, 'back': True},
                        {'n': '2', 'x': -ux, 'y': -uy, 'w': 0.42, 'h': 0.42, 'back': True}]
                fps.append({'custom': pads, 'crtyd': [min(ux, -ux) - 0.3, min(uy, -uy) - 0.3, max(ux, -ux) + 0.3, max(uy, -uy) + 0.3],
                            'ref': '%s%d' % (prefix, k + 1), 'x': mx, 'y': my, 'rot': 0, 'side': 'B',
                            'pads': {'1': {'net': balls[a]['net']}, '2': {'net': 'GND'}}})
                k += 1
        else:
            for a, g in cands:
                if k >= n:
                    break
                xa, ya = ball_xy(a, rows, nb, cxx, cyy, rot)
                fps.append({'lib': 'Capacitor_SMD', 'name': 'C_0402_1005Metric', 'ref': '%s%d' % (prefix, k + 1), 'x': xa + 0.4,
                            'y': ya + 0.4, 'rot': 90, 'side': 'B', 'pads': {'1': {'net': balls[a]['net']}, '2': {'net': 'GND'}}})
                k += 1
    decaps(p['decaps_u1'], u1, U1_ROWS, 18, cx, u1y, 0, 'CD')
    decaps(p['decaps_u2'], u2, U2_ROWS, 12, cx, u2y, p['u2_rot'], 'CE')
    # ---- filler parts in the corridor ------------------------------------------
    for k in range(p['filler']):
        x = rnd.uniform(1.5, W - 1.5); y = rnd.uniform(u2y + 7.5, u1y - 8.5)
        rail = rnd.choice(['+3V3', '+1V8', '+1V0'])
        fps.append({'lib': 'Capacitor_SMD', 'name': 'C_0402_1005Metric', 'ref': 'CF%d' % (k + 1), 'x': x, 'y': y,
                    'rot': rnd.choice([0, 90]), 'side': rnd.choice(['F', 'B', 'B']), 'pads': {'1': {'net': rail}, '2': {'net': 'GND'}}})
    # ---- the two BGAs (placed first so nothing is nudged onto them) ---------------
    u1fp = {'lib': 'Package_BGA', 'name': 'Xilinx_CSG325', 'ref': 'U1', 'x': cx, 'y': u1y, 'rot': 0, 'side': 'F', 'fixed': True,
            'locked': True, 'pads': u1}
    u2fp = {'lib': 'Package_BGA', 'name': 'LFBGA-144_10x10mm_Layout12x12_P0.8mm', 'ref': 'U2', 'x': cx, 'y': u2y, 'rot': p['u2_rot'],
            'side': 'F', 'fixed': True, 'pads': u2}
    fps = [u1fp, u2fp] + fps
    # ---- planes -------------------------------------------------------------------
    m = 0.6
    full = [[m, m], [W - m, m], [W - m, H - m], [m, H - m]]
    names = ['F.Cu'] + ['In%d.Cu' % k for k in range(1, p['layers'] - 1)] + ['B.Cu']
    if p['layers'] == 8:
        gnd, pwr, sig = ['In1.Cu', 'In3.Cu', 'In6.Cu'], 'In4.Cu', ['F.Cu', 'In2.Cu', 'In5.Cu', 'B.Cu']
    else:
        gnd, pwr, sig = ['In1.Cu', 'In4.Cu'], 'In3.Cu', ['F.Cu', 'In2.Cu', 'B.Cu']
    for L in gnd:
        zones.append({'layer': L, 'net': 'GND', 'pts': full, 'name': 'GND ' + L})
    for L in ('F.Cu', 'B.Cu'):
        zones.append({'layer': L, 'net': 'GND', 'pts': full, 'name': 'POUR ' + L})
    zones.append({'layer': pwr, 'net': '+3V3', 'pts': full, 'name': 'PWR +3V3', 'priority': 0})

    def box(x0, y0, x1, y1):
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    zones.append({'layer': pwr, 'net': '+1V0', 'pts': box(cx - 8, u1y - 8, cx + 8, u1y + 8), 'name': 'PWR +1V0', 'priority': 1})
    # U2's rails: an island over each rail's own balls (half a pitch around them)
    for net in ('+1V1_A', '+1V1_D'):
        xy = [ball_xy(n, U2_ROWS, 12, cx, u2y, p['u2_rot']) for n, d in u2.items() if d['net'] == net]
        if xy:
            xs = [a for a, b in xy]; ys = [b for a, b in xy]
            zones.append({'layer': pwr, 'net': net, 'pts': box(min(xs) - 0.35, min(ys) - 0.35, max(xs) + 0.35, max(ys) + 0.35),
                          'name': 'PWR %s' % net, 'priority': 1})
    zones.append({'layer': pwr, 'net': '+1V8', 'pts': box(m, u2y + 7, W - m, u1y - 9), 'name': 'PWR +1V8', 'priority': 1})
    # small islands for clusters of other rails' balls under U1, where no ball of another rail sits inside;
    # balls outside an island have to be routed to a via in their plane
    allxy = {n: (ball_xy(n, U1_ROWS, 18, cx, u1y), d['net']) for n, d in u1.items()}
    for net in ('+1V8', '+1V2'):
        xy = [xy for xy, nn in allxy.values() if nn == net]
        cl = []
        for q in xy:
            hit = [c for c in cl if any(math.dist(q, r) < 1.2 for r in c)]
            for c in hit:
                cl.remove(c)
            cl.append(sum(hit, []) + [q])
        boxes = [(min(a for a, b in c) - 0.6, min(b for a, b in c) - 0.6, max(a for a, b in c) + 0.6, max(b for a, b in c) + 0.6) for c in cl]
        merged = True
        while merged:           # clusters whose islands would overlap become one island
            merged = False
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    a, b = boxes[i], boxes[j]
                    if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                        boxes[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])); boxes.pop(j); merged = True
                        break
                if merged:
                    break
        for k, bx in enumerate(boxes):
            if any(nn and nn != net and nn.startswith('+') and bx[0] < a < bx[2] and bx[1] < b < bx[3] for (a, b), nn in allxy.values()):
                continue
            zones.append({'layer': pwr, 'net': net, 'pts': box(*bx), 'name': 'PWR %s U1 %d' % (net, k), 'priority': 2})
    if p['split_planes']:
        # every +1V8 / +1V2 / +3V3 ball cluster under U1 gets an island; a cluster that would hold another rail's
        # ball is split into one island per ball (1.2 mm squares: the neighbours at 0.8 mm stay outside)
        for net in ('+1V8', '+1V2', '+3V3'):
            xy = [xy for xy, nn in allxy.values() if nn == net]
            cl = []
            for q in xy:
                hit = [c for c in cl if any(math.dist(q, r) < 1.2 for r in c)]
                for c in hit:
                    cl.remove(c)
                cl.append(sum(hit, []) + [q])
            for k, c in enumerate(cl):
                xs = [a for a, b in c]; ys = [b for a, b in c]
                bx = (min(xs) - 0.6, min(ys) - 0.6, max(xs) + 0.6, max(ys) + 0.6)
                clash = any(nn and nn != net and nn.startswith('+') and bx[0] < a < bx[2] and bx[1] < b < bx[3] for (a, b), nn in allxy.values())
                if not clash and net != '+3V3':
                    continue            # already an island above
                for j, q in enumerate(c if clash else [None]):
                    pts = box(q[0] - 0.6, q[1] - 0.6, q[0] + 0.6, q[1] + 0.6) if clash else box(*bx)
                    zones.append({'layer': pwr, 'net': net, 'pts': pts, 'name': 'PWR %s U1 split %d.%d' % (net, k, j), 'priority': 2})
    for k, (net, bx) in enumerate(ldo_islands):
        zones.append({'layer': pwr, 'net': net, 'pts': box(*bx), 'name': 'PWR %s LDO %d' % (net, k), 'priority': 3})
    if p['ldos'] > 0:
        for k, (num, d) in enumerate(sorted(u2.items())):
            if d['net'] == '+1V5':
                x, y = ball_xy(num, U2_ROWS, 12, cx, u2y, p['u2_rot'])
                zones.append({'layer': pwr, 'net': '+1V5', 'pts': box(x - 0.6, y - 0.6, x + 0.6, y + 0.6), 'name': 'PWR +1V5 U2 %d' % k,
                              'priority': 3})
    if p['rail_names']:
        # rename the rails everywhere, and U2's ground (balls and the caps under it) to AGND with its own islands
        def rn(net):
            return RAIL_NAMES.get(net, net)
        u2box = (cx - 5.6, u2y - 5.6, cx + 5.6, u2y + 5.6)
        for f in fps:
            agnd = f['ref'] == 'U2' or (f['ref'].startswith('CE') and u2box[0] < f['x'] < u2box[2] and u2box[1] < f['y'] < u2box[3])
            for d in f['pads'].values():
                if d.get('net') == 'GND' and agnd:
                    d['net'] = 'AGND'
                elif d.get('net'):
                    d['net'] = rn(d['net'])
        for z in zones:
            z['net'] = rn(z['net']); z['name'] = z['name'].replace('+', '')
        for L in gnd:
            zones.append({'layer': L, 'net': 'AGND', 'pts': box(*u2box), 'name': 'AGND ' + L, 'priority': 1})
    outline = [[0, 0], [W, 0], [W, H], [0, H]]
    if p['outline'] == 'card':
        # an edge-card outline: chamfered corners, a half-moon notch for the screw at the far end (y = 0), and a key
        # notch beside the connector (right of it)
        c, r, kx, kw, kd = 0.6, 1.75, W - 4.6, 1.2, 4.0
        moon = [[cx + r * math.cos(math.radians(a)), r * math.sin(math.radians(a))] for a in range(180, -1, -15)]
        outline = ([[c, 0]] + moon + [[W - c, 0], [W, c], [W, H - c], [W - c, H], [kx + kw, H], [kx + kw, H - kd], [kx, H - kd], [kx, H],
                   [c, H], [0, H - c], [0, c]])
    spec = {'layers': p['layers'], 'outline': outline, 'edge': [0, 0, W, H], 'footprints': fps, 'zones': zones, 'vias': vias,
            'rules': {'clearance': 0.1, 'hole_clearance': 0.2, 'hole_to_hole': 0.25, 'edge_clearance': 0.5, 'min_track': 0.09}}
    os.makedirs(out, exist_ok=True)
    json.dump(spec, open(os.path.join(out, 'build.json'), 'w'), indent=0)
    json.dump(p, open(os.path.join(out, 'params.json'), 'w'), indent=1)
    here = os.path.dirname(os.path.abspath(__file__))
    r = subprocess.run([KICAD_PYTHON, os.path.join(here, 'kicad_build.py'), os.path.join(out, 'build.json'), os.path.join(out, 'board.kicad_pcb')],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stdout + r.stderr)
    print(r.stdout.strip().splitlines()[-1])
    project(os.path.join(out, 'board.kicad_pro'), p['rail_names'])      # after the build: saving the board writes a default project
    route_config(p, out, sig, (any(b == '15' for b in banks_for_bus) and p['n_bus'] > 48) or p['two_buses'])


def project(path, rail_names=False):
    def cls(name, clr, w, dw=None, dg=None, prio=0):
        return {'name': name, 'clearance': clr, 'track_width': w, 'via_diameter': 0.35, 'via_drill': 0.2, 'microvia_diameter': 0.3,
                'microvia_drill': 0.1, 'diff_pair_width': dw or w, 'diff_pair_gap': dg or 0.2, 'diff_pair_via_gap': 0.25,
                'wire_width': 6, 'bus_width': 12, 'line_style': 0, 'schematic_color': 'rgba(0, 0, 0, 0.000)',
                'pcb_color': 'rgba(0, 0, 0, 0.000)', 'priority': prio}
    pro = {'board': {'design_settings': {'rules': {'min_clearance': 0.1, 'min_hole_clearance': 0.2, 'min_hole_to_hole': 0.25,
                                                   'min_copper_edge_clearance': 0.5, 'min_track_width': 0.09, 'min_via_diameter': 0.3,
                                                   'min_through_hole_diameter': 0.2, 'min_via_annular_width': 0.05}}},
           'net_settings': {'classes': [cls('Default', 0.1, 0.1, prio=2147483647), cls('BUS', 0.1, 0.1, prio=1), cls('PWR', 0.15, 0.3, prio=2),
                                        cls('RF_DIFF', 0.2, 0.34, 0.34, 0.29, prio=3), cls('RF_LOOP', 0.2, 0.1, 0.1, 0.24, prio=4),
                                        cls('RF_50', 0.2, 0.11, prio=5), cls('RF_INNER', 0.15, 0.1, 0.1, 0.2, prio=8), cls('PCIE', 0.15, 0.14, 0.14, 0.26, prio=6), cls('CLK', 0.15, 0.18, prio=7)],
                            'netclass_patterns': [{'netclass': 'BUS', 'pattern': 'BUS_*'}, {'netclass': 'PWR', 'pattern': '+*'}] +
                                                 ([{'netclass': 'PWR', 'pattern': v} for v in RAIL_NAMES.values()] if rail_names else []) + [
                                                  {'netclass': 'RF_DIFF', 'pattern': 'RF_P?A_*'}, {'netclass': 'RF_LOOP', 'pattern': 'RF_P?B_*'}, {'netclass': 'RF_INNER', 'pattern': 'RF_P5D_*'},
                                                  {'netclass': 'RF_50', 'pattern': 'RF_*_50'}, {'netclass': 'RF_50', 'pattern': 'RADIO_RF'},
                                                  {'netclass': 'RF_50', 'pattern': 'RADIO_ANT'}, {'netclass': 'PCIE', 'pattern': 'PCIE_*'},
                                                  {'netclass': 'CLK', 'pattern': 'CLK_*'}],
                            'meta': {'version': 4}},
           'meta': {'filename': os.path.basename(path), 'version': 3}}
    json.dump(pro, open(path, 'w'), indent=2)


def route_config(p, out, sig, two_banks):
    bus_layers = [L for L in sig if L.startswith('In')]
    b34, b15 = ('data', 'ctrl') if p['two_buses'] else ('main', 'main')
    flex = [{'name': 'bank34', 'pins': '^IO_.*_34$', 'nets': ['bus:' + b34], 'allow': {'CLK_P$|CLK_N$': 'MRCC|SRCC'}}]
    if two_banks:
        flex.append({'name': 'bank15', 'pins': '^IO_.*_15$', 'nets': ['bus:' + b15], 'allow': {'CLK_P$|CLK_N$': 'MRCC|SRCC'}})
    flex.append({'name': 'bank14', 'pins': '^IO_.*_14$', 'nets': ['^(RADIO_|LED\\d|FAN_PWM|PG_\\d|PCIE_PERST)'],
                 'allow': {'CLK_FPGA': 'MRCC|SRCC'}})
    cfg = {'board': 'board.kicad_pcb', 'project': 'board.kicad_pro', 'out': 'route-out',
           'layers': {'signal': sig, 'bus': bus_layers},
           'protect': ['^RF_', '^RADIO_(RF|ANT)$'],
           'parts': {'U1': {'escape': {'via_in_pad': True, 'dogbone': 'diag'}, 'flexible': flex},
                     'U2': {'escape': {'via_in_pad': False, 'dogbone': 'diag', 'sides': ['F']}}},
           'buses': ([{'name': 'data', 'between': ['U1', 'U2'], 'nets': DATA_BUS, 'width': 0.1},
                      {'name': 'ctrl', 'between': ['U1', 'U2'], 'nets': '^BUS_', 'exclude': DATA_BUS, 'width': 0.1}] if p['two_buses'] else
                     [{'name': 'main', 'between': ['U1', 'U2'], 'width': 0.1}]),
           'fanout': 'auto',
           'finish': {'rounds': 3, 'pairs': 'auto', 'net_layers': {'^RF_..A_': ['F.Cu'], '^RF_.*_50$': ['F.Cu']},
                      'vias': ['^(?!RF_..A_|RF_.*_50$)']}}
    if not p['planes']:
        cfg['planes'] = False
    json.dump(cfg, open(os.path.join(out, 'route.json'), 'w'), indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--set', action='append', default=[])
    a = ap.parse_args()
    p = dict(DEFAULTS)
    for kv in a.set:
        k, v = kv.split('=', 1)
        if k not in DEFAULTS:
            raise SystemExit('unknown parameter %r (see DEFAULTS)' % k)
        p[k] = type(DEFAULTS[k])(v) if not isinstance(DEFAULTS[k], bool) else v.lower() in ('1', 'true', 'yes')
    make(p, a.out)


if __name__ == '__main__':
    main()
