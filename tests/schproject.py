# A small KiCad project with a schematic and a board in step (schematic parity 0), for the sync tests: written as
# text (the schematic) and with KiCad's python (the board).
#
# Root sheet: U1 (an 8-pin IC), J1 (a 6-pin connector), C1 (a cap), local labels on short wire stubs, a power
# pair as global labels, pin 7 of U1 free (no-connect flag). Sub-sheet "io": U2 (another 8-pin IC) whose pins carry
# hierarchical labels IO_A / IO_B, wired on the root to J1 through the sheet's pins.
import json
import os
import subprocess
import uuid as _uuid

U = lambda: str(_uuid.uuid4())
F = lambda v: ('%.4f' % v).rstrip('0').rstrip('.')

ROOT = 'a0000000-0000-4000-8000-000000000001'
SUB = 'a0000000-0000-4000-8000-000000000002'
SYM = {'U1': 'b0000000-0000-4000-8000-000000000001', 'J1': 'b0000000-0000-4000-8000-000000000002',
       'C1': 'b0000000-0000-4000-8000-000000000003', 'U2': 'b0000000-0000-4000-8000-000000000004'}

# U1's pins (number -> net); None: a no-connect flag
U1 = {'1': 'SIG_A', '2': 'SIG_B', '3': 'SIG_C', '4': 'GND', '5': 'VCC', '6': 'SIG_D', '7': None, '8': 'SIG_E'}
J1 = {'1': 'SIG_A', '2': 'SIG_B', '3': 'SIG_C', '4': 'SIG_D', '5': 'IO_A', '6': 'IO_B'}
U2 = {'1': 'IO_A', '2': 'IO_B', '3': None, '4': 'GND', '5': 'VCC', '6': None, '7': None, '8': None}
GLOBAL = ('GND', 'VCC')
HIER = ('IO_A', 'IO_B')


def _font(hide=False):
    return '(effects (font (size 1.27 1.27))%s)' % (' (hide yes)' if hide else '')


def _lib_ic():
    pins = []
    for k in range(8):
        n = str(k + 1)
        if k < 4:
            x, y, a = -7.62, 3.81 - 2.54 * k, 0
        else:
            x, y, a = 7.62, -3.81 + 2.54 * (k - 4), 180
        pins.append('(pin bidirectional line (at %s %s %d) (length 2.54) (name "P%s" %s) (number "%s" %s))' % (
            F(x), F(y), a, n, _font(), n, _font()))
    return ('(symbol "pcbroute_test:IC8" (in_bom yes) (on_board yes)'
            ' (property "Reference" "U" (at 0 7.62 0) %s) (property "Value" "IC8" (at 0 -7.62 0) %s)'
            ' (property "Footprint" "" (at 0 0 0) %s) (property "Datasheet" "" (at 0 0 0) %s)'
            ' (symbol "IC8_0_1" (rectangle (start -5.08 6.35) (end 5.08 -6.35) (stroke (width 0.254) (type default)) (fill (type background))))'
            ' (symbol "IC8_1_1" %s))' % (_font(), _font(), _font(True), _font(True), ' '.join(pins)))


def _lib_conn():
    pins = ['(pin passive line (at -5.08 %s 0) (length 2.54) (name "P%d" %s) (number "%d" %s))' % (F(6.35 - 2.54 * k), k + 1, _font(), k + 1, _font())
            for k in range(6)]
    return ('(symbol "pcbroute_test:CONN6" (in_bom yes) (on_board yes)'
            ' (property "Reference" "J" (at 0 8.89 0) %s) (property "Value" "CONN6" (at 0 -8.89 0) %s)'
            ' (property "Footprint" "" (at 0 0 0) %s) (property "Datasheet" "" (at 0 0 0) %s)'
            ' (symbol "CONN6_1_1" %s))' % (_font(), _font(), _font(True), _font(True), ' '.join(pins)))


def _lib_cap():
    pins = '(pin passive line (at 0 3.81 270) (length 2.54) (name "~" %s) (number "1" %s)) ' \
           '(pin passive line (at 0 -3.81 90) (length 2.54) (name "~" %s) (number "2" %s))' % ((_font(),) * 4)
    return ('(symbol "pcbroute_test:C" (in_bom yes) (on_board yes)'
            ' (property "Reference" "C" (at 2.54 0 0) %s) (property "Value" "C" (at 2.54 -2.54 0) %s)'
            ' (property "Footprint" "" (at 0 0 0) %s) (property "Datasheet" "" (at 0 0 0) %s)'
            ' (symbol "C_1_1" %s))' % (_font(), _font(), _font(True), _font(True), pins))


def ic_pin(n, at):
    """the connection point of pin n of an IC8 placed at `at` (rotation 0)"""
    k = int(n) - 1
    x, y = (-7.62, 3.81 - 2.54 * k) if k < 4 else (7.62, -3.81 + 2.54 * (k - 4))
    return at[0] + x, at[1] - y


def conn_pin(n, at):
    k = int(n) - 1
    return at[0] - 5.08, at[1] - (6.35 - 2.54 * k)


def _sym(ref, lib, at, value, fp, pins, sheet_path, project='board', fields=()):
    props = [('Reference', ref), ('Value', value), ('Footprint', fp), ('Datasheet', '')] + list(fields)
    ps = ' '.join('(property "%s" "%s" (at %s %s 0) %s)' % (k, v, F(at[0]), F(at[1]), _font(k not in ('Reference', 'Value')))
                  for k, v in props)
    pn = ' '.join('(pin "%s" (uuid "%s"))' % (p, U()) for p in pins)
    return ('(symbol (lib_id "%s") (at %s %s 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "%s") %s %s'
            ' (instances (project "%s" (path "%s" (reference "%s") (unit 1)))))' % (
                lib, F(at[0]), F(at[1]), SYM[ref], ps, pn, project, sheet_path, ref))


def _stub(p, dx, name, kind):
    """a wire from pin p dx mm to the side, and a label of kind at its end"""
    q = (p[0] + dx, p[1])
    w = '(wire (pts (xy %s %s) (xy %s %s)) (stroke (width 0) (type default)) (uuid "%s"))' % (F(p[0]), F(p[1]), F(q[0]), F(q[1]), U())
    ang = 180 if dx < 0 else 0
    just = 'right' if dx < 0 else 'left'
    if kind == 'global':
        lab = '(global_label "%s" (shape bidirectional) (at %s %s %d) (fields_autoplaced yes) (effects (font (size 1.27 1.27)) (justify %s)) (uuid "%s"))' % (
            name, F(q[0]), F(q[1]), ang, just, U())
    elif kind == 'hier':
        lab = '(hierarchical_label "%s" (shape bidirectional) (at %s %s %d) (effects (font (size 1.27 1.27)) (justify %s)) (uuid "%s"))' % (
            name, F(q[0]), F(q[1]), ang, just, U())
    else:
        lab = '(label "%s" (at %s %s %d) (effects (font (size 1.27 1.27)) (justify %s bottom)) (uuid "%s"))' % (
            name, F(q[0]), F(q[1]), ang, just, U())
    return w + '\n' + lab


def _nc(p):
    return '(no_connect (at %s %s) (uuid "%s"))' % (F(p[0]), F(p[1]), U())


def _kind(net, hier=False):
    return 'global' if net in GLOBAL else ('hier' if hier and net in HIER else 'local')


def schematic(out, name='board'):
    libs = '(lib_symbols %s %s %s)' % (_lib_ic(), _lib_conn(), _lib_cap())
    items = []
    u1 = (100.0, 80.0)
    items.append(_sym('U1', 'pcbroute_test:IC8', u1, 'IC8', 'pcbroute_test:SO8', U1, '/' + ROOT, name))
    for n, net in U1.items():
        p = ic_pin(n, u1)
        items.append(_nc(p) if net is None else _stub(p, -5.08 if int(n) <= 4 else 5.08, net, _kind(net)))
    j1 = (60.0, 80.0)
    items.append(_sym('J1', 'pcbroute_test:CONN6', j1, 'CONN6', 'pcbroute_test:CONN6', J1, '/' + ROOT, name))
    for n, net in J1.items():
        p = conn_pin(n, j1)
        if net in HIER:
            items.append(_stub(p, -10.16, net, 'local'))         # joined to the sheet pins below by label
        else:
            items.append(_stub(p, -5.08, net, _kind(net)))
    c1 = (130.0, 80.0)
    items.append(_sym('C1', 'pcbroute_test:C', c1, '100n', 'pcbroute_test:C0603', {'1': 1, '2': 2}, '/' + ROOT, name,
                      fields=[('LCSC', 'C14663')]))
    items.append('(wire (pts (xy 130 76.19) (xy 130 73.65)) (stroke (width 0) (type default)) (uuid "%s"))' % U())
    items.append('(global_label "VCC" (shape bidirectional) (at 130 73.65 90) (effects (font (size 1.27 1.27)) (justify left)) (uuid "%s"))' % U())
    items.append('(wire (pts (xy 130 83.81) (xy 130 86.35)) (stroke (width 0) (type default)) (uuid "%s"))' % U())
    items.append('(global_label "GND" (shape bidirectional) (at 130 86.35 270) (effects (font (size 1.27 1.27)) (justify right)) (uuid "%s"))' % U())
    # the sub-sheet, its two pins joined to J1's IO labels
    sx, sy = 60.0, 110.0
    pins = []
    for k, net in enumerate(HIER):
        py = sy + 2.54 * (k + 1)
        pins.append('(pin "%s" bidirectional (at %s %s 180) (uuid "%s") (effects (font (size 1.27 1.27)) (justify left)))' % (net, F(sx), F(py), U()))
        items.append('(wire (pts (xy %s %s) (xy %s %s)) (stroke (width 0) (type default)) (uuid "%s"))' % (F(sx - 5.08), F(py), F(sx), F(py), U()))
        items.append('(label "%s" (at %s %s 180) (effects (font (size 1.27 1.27)) (justify right bottom)) (uuid "%s"))' % (net, F(sx - 5.08), F(py), U()))
    items.append('(sheet (at %s %s) (size 20.32 10.16) (fields_autoplaced yes) (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000)) (uuid "%s")'
                 ' (property "Sheetname" "io" (at %s %s 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
                 ' (property "Sheetfile" "io.kicad_sch" (at %s %s 0) (effects (font (size 1.27 1.27)) (justify left top)))'
                 ' %s (instances (project "%s" (path "/%s" (page "2")))))' % (
                     F(sx), F(sy), SUB, F(sx), F(sy - 0.7), F(sx), F(sy + 10.8), ' '.join(pins), name, ROOT))
    root = ('(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") (uuid "%s") (paper "A4")\n%s\n%s\n'
            '(sheet_instances (path "/" (page "1"))))\n' % (ROOT, libs, '\n'.join(items)))
    open(os.path.join(out, name + '.kicad_sch'), 'w').write(root)
    # the sub-sheet
    items = []
    u2 = (100.0, 80.0)
    items.append(_sym('U2', 'pcbroute_test:IC8', u2, 'IC8', 'pcbroute_test:SO8', U2, '/%s/%s' % (ROOT, SUB), name))
    for n, net in U2.items():
        p = ic_pin(n, u2)
        items.append(_nc(p) if net is None else _stub(p, -5.08 if int(n) <= 4 else 5.08, net, _kind(net, hier=True)))
    sub = ('(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") (uuid "c0000000-0000-4000-8000-000000000001") (paper "A4")\n%s\n%s\n)\n'
           % (libs, '\n'.join(items)))
    open(os.path.join(out, 'io.kicad_sch'), 'w').write(sub)


BOARD = r'''
import json, sys, pcbnew
spec = json.load(open(sys.argv[1])); out = sys.argv[2]
b = pcbnew.BOARD()
b.SetCopperLayerCount(2)
M = pcbnew.FromMM
nets = {}
def net(n):
    if not n:
        return None
    if n not in nets:
        ni = pcbnew.NETINFO_ITEM(b, n); b.Add(ni); nets[n] = ni
    return nets[n]
for f in spec['fps']:
    fp = pcbnew.FOOTPRINT(b)
    lib, name = f['fpid'].split(':')
    fp.SetFPID(pcbnew.LIB_ID(lib, name)); fp.SetReference(f['ref']); fp.SetValue(f['value'])
    fp.SetPath(pcbnew.KIID_PATH(f['path']))
    for k, v in f.get('fields', {}).items():
        fp.SetField(k, v)
    for p in f['pads']:
        pd = pcbnew.PAD(fp); pd.SetNumber(p['n']); pd.SetShape(pcbnew.PAD_SHAPE_RECT)
        pd.SetSize(pcbnew.VECTOR2I(M(p['w']), M(p['h']))); pd.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        ls = pcbnew.LSET(); ls.AddLayer(pcbnew.F_Cu); ls.AddLayer(pcbnew.F_Paste); ls.AddLayer(pcbnew.F_Mask); pd.SetLayerSet(ls)
        pd.SetPosition(pcbnew.VECTOR2I(M(f['x'] + p['x']), M(f['y'] + p['y'])))
        if p.get('net'):
            pd.SetNet(net(p['net']))
        fp.Add(pd)
    fp.SetPosition(pcbnew.VECTOR2I(M(f['x']), M(f['y'])))
    b.Add(fp)
for x0, y0, x1, y1 in [(0, 0, 60, 0), (60, 0, 60, 40), (60, 40, 0, 40), (0, 40, 0, 0)]:
    s = pcbnew.PCB_SHAPE(b); s.SetShape(pcbnew.SHAPE_T_SEGMENT); s.SetStart(pcbnew.VECTOR2I(M(x0), M(y0)))
    s.SetEnd(pcbnew.VECTOR2I(M(x1), M(y1))); s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(M(0.1)); b.Add(s)
pcbnew.SaveBoard(out, b)
'''


def board_spec(netnames):
    """footprints with pads named by the netlist's net names (netnames: {(ref, pin): net})"""
    def pads(ref, n, pitch=1.27, x0=-2.5):
        out = []
        for k in range(n):
            col = 0 if k < n // 2 else 1
            row = k if col == 0 else n - 1 - k
            out.append({'n': str(k + 1), 'x': x0 if col == 0 else -x0, 'y': (row - (n // 2 - 1) / 2) * pitch, 'w': 1.5, 'h': 0.6,
                        'net': netnames.get((ref, str(k + 1)))})
        return out
    fps = [{'ref': 'U1', 'fpid': 'pcbroute_test:SO8', 'value': 'IC8', 'x': 20, 'y': 20, 'path': '/' + SYM['U1'], 'pads': pads('U1', 8)},
           {'ref': 'U2', 'fpid': 'pcbroute_test:SO8', 'value': 'IC8', 'x': 40, 'y': 20, 'path': '/%s/%s' % (SUB, SYM['U2']), 'pads': pads('U2', 8)},
           {'ref': 'J1', 'fpid': 'pcbroute_test:CONN6', 'value': 'CONN6', 'x': 8, 'y': 20, 'path': '/' + SYM['J1'],
            'pads': [{'n': str(k + 1), 'x': 0, 'y': (k - 2.5) * 2.54, 'w': 1.7, 'h': 1.7, 'net': netnames.get(('J1', str(k + 1)))} for k in range(6)]},
           {'ref': 'C1', 'fpid': 'pcbroute_test:C0603', 'value': '100n', 'x': 30, 'y': 32, 'path': '/' + SYM['C1'], 'fields': {'LCSC': 'C14663'},
            'pads': [{'n': '1', 'x': -0.8, 'y': 0, 'w': 0.9, 'h': 0.9, 'net': netnames.get(('C1', '1'))},
                     {'n': '2', 'x': 0.8, 'y': 0, 'w': 0.9, 'h': 0.9, 'net': netnames.get(('C1', '2'))}]}]
    return {'fps': fps}


def netlist(sch, cli):
    """{(ref, pin): net} from kicad-cli's netlist of sch"""
    import tempfile
    import xml.etree.ElementTree as ET
    td = tempfile.mkdtemp()
    x = os.path.join(td, 'n.xml')
    subprocess.run([cli, 'sch', 'export', 'netlist', '--format', 'kicadxml', '-o', x, sch], capture_output=True, text=True)
    out = {}
    for n in ET.parse(x).getroot().iter('net'):
        for nd in n.iter('node'):
            out[(nd.get('ref'), nd.get('pin'))] = n.get('name')
    return out


def build(out, name='board'):
    """board.kicad_pro, board.kicad_sch (+ io.kicad_sch) and board.kicad_pcb in out, in step"""
    from pcbroute import kicad
    os.makedirs(out, exist_ok=True)
    schematic(out, name)
    cli, py = kicad.require_cli(None), kicad.require_python(None)
    nn = netlist(os.path.join(out, name + '.kicad_sch'), cli)
    sp = os.path.join(out, 'board.json'); json.dump(board_spec(nn), open(sp, 'w'))
    bs = os.path.join(out, 'build_board.py'); open(bs, 'w').write(BOARD)
    r = subprocess.run([py, bs, sp, os.path.join(out, name + '.kicad_pcb')], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stdout + r.stderr)
    os.remove(sp); os.remove(bs)
    pro = os.path.join(out, name + '.kicad_pro')
    if not os.path.exists(pro):
        json.dump({'meta': {'filename': name + '.kicad_pro', 'version': 3}}, open(pro, 'w'))
    p = json.load(open(pro))
    p['net_settings'] = {'classes': [{'name': 'Default', 'clearance': 0.15, 'track_width': 0.2, 'via_diameter': 0.6, 'via_drill': 0.3,
                                      'diff_pair_width': 0.2, 'diff_pair_gap': 0.25, 'priority': 2147483647},
                                     {'name': 'Power', 'clearance': 0.2, 'track_width': 0.4, 'via_diameter': 0.8, 'via_drill': 0.4,
                                      'diff_pair_width': 0.2, 'diff_pair_gap': 0.25, 'priority': 0}],
                         'netclass_patterns': [{'netclass': 'Power', 'pattern': 'VCC'}], 'meta': {'version': 4}}
    json.dump(p, open(pro, 'w'), indent=2)
    return nn
