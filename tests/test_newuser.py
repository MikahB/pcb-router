# What a new user hits first: plane layers kept out of the starter config, clear errors when KiCad is missing.
import pytest
from pcbroute import detect, kicad
from pcbroute.config import check_config
from tests.test_config import board, cfg


def with_plane(L='In1.Cu'):
    b = board()
    b['zones'] = [{'net': 'GND', 'layers': [L], 'pts': [[[0, 0], [50, 0], [50, 30], [0, 30]]]},
                  {'net': '+1V0', 'layers': ['In2.Cu'], 'pts': [[[0, 0], [5, 0], [5, 5], [0, 5]]]}]   # a small island only
    return b


def test_plane_layers_left_out_of_plan():
    b = with_plane()
    assert detect.plane_layers(b) == ['In1.Cu']
    assert detect.plan(b)['layers'] == {'signal': ['F.Cu', 'In2.Cu', 'B.Cu'], 'bus': ['In2.Cu']}


def test_check_warns_on_a_plane_layer():
    c = cfg(layers={'signal': ['F.Cu', 'In1.Cu', 'B.Cu'], 'bus': ['In1.Cu']})
    msgs = [m for l, m in check_config(c, with_plane()) if l == 'warn']
    assert any('In1.Cu carries a plane' in m for m in msgs)


def test_missing_kicad_is_a_clear_error(monkeypatch):
    monkeypatch.setenv('KICAD_PYTHON', '/nonexistent/python3')
    monkeypatch.setenv('KICAD_CLI', '/nonexistent/kicad-cli')
    with pytest.raises(SystemExit) as e:
        kicad.require_python()
    assert 'KICAD_PYTHON' in str(e.value) and 'Windows' in str(e.value)
    with pytest.raises(SystemExit) as e:
        kicad.require_cli()
    assert 'kicad-cli not found' in str(e.value)


def test_config_paths_win_over_environment(monkeypatch):
    monkeypatch.setenv('KICAD_CLI', '/env/kicad-cli')
    assert kicad.cli({'kicad_cli': '/cfg/kicad-cli'}) == '/cfg/kicad-cli'
    assert kicad.cli({}) == '/env/kicad-cli'


def test_schema_ships_with_the_package_and_is_used():
    import os, pcbroute
    assert os.path.exists(os.path.join(os.path.dirname(pcbroute.__file__), 'schema', 'route.schema.json'))
    msgs = [m for l, m in check_config(cfg(move_max='far'), board()) if l == 'error']
    assert any(m.startswith('schema:') for m in msgs)


def test_failed_first_drc_stops_with_kicad_cli_output(tmp_path, monkeypatch):
    import json, sys
    from pcbroute import __main__ as M
    b = tmp_path / 'b.kicad_pcb'; b.write_text('(kicad_pcb)')
    bj = tmp_path / 'b.json'; json.dump({'version': 9, 'layers': ['F.Cu', 'B.Cu']}, open(bj, 'w'))
    fake = tmp_path / 'kicad-cli'; fake.write_text('#!/bin/sh\necho "Failed to load board" >&2\nexit 3\n'); fake.chmod(0o755)
    if sys.platform.startswith('win'):
        pytest.skip('shell script stand-in for kicad-cli')
    with pytest.raises(SystemExit) as e:
        M.extract({'board': str(b), 'board_json': str(bj), 'kicad_cli': str(fake)})
    assert 'Failed to load board' in str(e.value)
