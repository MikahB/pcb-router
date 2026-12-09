from pcbroute.drc import board_spelling, escaped_names, item


def test_drc_net_names_take_the_boards_spelling(tmp_path):
    # the board file escapes '/' in a label name; the DRC report shows it unescaped
    b = tmp_path / 'b.kicad_pcb'
    b.write_text('(kicad_pcb\n (net 3 "/JTAG{slash}TDI")\n (net 4 "GND")\n)\n')
    assert escaped_names(str(b)) == {'/JTAG/TDI': '/JTAG{slash}TDI'}
    rep = {'unconnected_items': [{'items': [
        {'description': 'Pad 16 [/JTAG/TDI] of U3 on F.Cu', 'pos': {'x': 1, 'y': 2}},
        {'description': 'Pad 2 [GND] of C1 on F.Cu', 'pos': {'x': 3, 'y': 4}}]}], 'violations': []}
    board_spelling(rep, str(b))
    its = [item(i) for i in rep['unconnected_items'][0]['items']]
    assert [i['net'] for i in its] == ['/JTAG{slash}TDI', 'GND']


def test_drc_names_unchanged_without_escapes(tmp_path):
    b = tmp_path / 'b.kicad_pcb'
    b.write_text('(kicad_pcb\n (net 4 "GND")\n)\n')
    rep = {'unconnected_items': [{'items': [{'description': 'Pad 2 [GND] of C1 on F.Cu', 'pos': {'x': 3, 'y': 4}}]}]}
    assert board_spelling(rep, str(b)) is rep
    assert rep['unconnected_items'][0]['items'][0]['description'] == 'Pad 2 [GND] of C1 on F.Cu'
