# Issue #4: the board queries and edits (viaspot, add-via, ...) read route.json the way a run does, so a config
# that gives the via only as fab.via (the documented way) gets that via, not the board's own. An explicit via wins.
import asyncio
import json
import types

import pytest

from pcbroute import boardedit as E
from pcbroute import cli_extra
from pcbroute.config import load_edit_config


@pytest.fixture
def files(tmp_path, monkeypatch):
    board = tmp_path / 'b.kicad_pcb'; board.write_text('(kicad_pcb)')
    pro = tmp_path / 'b.kicad_pro'
    pro.write_text(json.dumps({'net_settings': {'classes': [{'name': 'Default', 'via_diameter': 0.45, 'via_drill': 0.25}]}}))
    cfg = tmp_path / 'route.json'
    cfg.write_text(json.dumps({'board': 'b.kicad_pcb', 'fab': {'via': [0.3, 0.2]}}))
    seen = []

    def run(cmd, args, cfg=None, timeout=600):
        seen.append(args)
        return {'net': args['net'], 'free': 1, 'checked': 1, 'via': args.get('via'), 'clearance': 0.1, 'spots': []}
    monkeypatch.setattr(E, '_run', run)
    return tmp_path, str(board), str(cfg), seen


def test_load_edit_config_resolves_fab_and_paths(files):
    d, board, cfg, _ = files
    c = load_edit_config(cfg)
    assert c['via'] == [0.3, 0.2] and c['board'] == board and c['project'] == str(d / 'b.kicad_pro')
    # no via anywhere: the project's Default netclass via, as the stages use
    (d / 'route.json').write_text(json.dumps({'board': 'b.kicad_pcb'}))
    assert load_edit_config(cfg)['via'] == [0.45, 0.25]
    (d / 'route.json').write_text(json.dumps({'board': 'b.kicad_pcb', 'via': [0.5, 0.3], 'fab': {'via': [0.3, 0.2]}}))
    with pytest.raises(ValueError, match='differ'):
        load_edit_config(cfg)


def test_cli_viaspot_uses_fab_via_and_an_explicit_via_wins(files, capsys):
    d, board, cfg, seen = files
    a = types.SimpleNamespace(cmd='viaspot', config=cfg, via=None, board=board, net='N1', box=[0, 0, 1, 1],
                              pads_only=False, neckdown=None, neck_clearance=0.1, top=12, json=True)
    cli_extra.dispatch_edit(a)
    assert seen[-1]['via'] == [0.3, 0.2]
    a.via = '0.4,0.25'
    cli_extra.dispatch_edit(a)
    assert seen[-1]['via'] == [0.4, 0.25]
    capsys.readouterr()


def test_mcp_viaspot_uses_fab_via(files):
    pytest.importorskip('mcp')
    from pcbroute import mcp_server as M
    d, board, cfg, seen = files
    asyncio.run(M.mcp.call_tool('viaspot', {'board': board, 'net': 'N1', 'box': [0, 0, 1, 1], 'config': cfg}))
    assert seen[-1]['via'] == [0.3, 0.2]
    asyncio.run(M.mcp.call_tool('viaspot', {'board': board, 'net': 'N1', 'box': [0, 0, 1, 1], 'config': cfg, 'via': [0.4, 0.25]}))
    assert seen[-1]['via'] == [0.4, 0.25]


def test_a_raw_config_with_fab_via_still_gives_that_via(files):
    d, board, cfg, seen = files
    E.viaspot(board, 'N1', [0, 0, 1, 1], cfg={'fab': {'via': [0.3, 0.2]}})
    assert seen[-1]['via'] == [0.3, 0.2]
