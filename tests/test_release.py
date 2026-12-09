# What a new user meets around the router: the KiCad version check, the config format version, the end-of-run
# summary of design changes, the packaged docs, and a clear message for a missing board. No KiCad needed.
import json
import os
import subprocess
import sys

from pcbroute import kicad, summary, cli_extra
from pcbroute.config import config_version_problem, CONFIG_VERSION

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_kicad_version_check():
    assert kicad.version_problem('10.0.5') is None
    assert kicad.version_problem('(11.0.0-rc1)') is None
    assert kicad.version_problem('') is None                # a build without a number may try
    msg = kicad.version_problem('9.0.2')
    assert 'KiCad 9.0.2 found' in msg and 'KiCad %d or later' % kicad.MIN_MAJOR in msg


def test_kicad_version_override(monkeypatch):
    monkeypatch.setenv('PCB_ROUTER_ALLOW_OLD_KICAD', '1')
    assert kicad.version_problem('8.0.1') is None


def test_config_version():
    assert config_version_problem({}) is None
    assert config_version_problem({'version': CONFIG_VERSION}) is None
    assert 'upgrade pcb-router' in config_version_problem({'version': CONFIG_VERSION + 1})


def _report(moves=(), swaps=0, discarded_last=True):
    rounds = [{'board': 'routed_0', 'drc': {'unconnected': 12, 'unconnected_real': 12, 'unconnected_zone': 9, 'ours': {}, 'pre': {'silk': 5}}},
              {'board': 'routed_1', 'drc': {'unconnected': 40, 'unconnected_real': 30, 'ours': {'clearance': 2}, 'pre': {}},
               'discarded': discarded_last}]
    return {'stages': [{'stage': 'main', 'swap_nets': swaps, 'moves': list(moves)}], 'rounds': rounds}


def test_summary_pin_swaps_against_the_input_board():
    board = {'pads': [{'ref': 'U1', 'n': 'A1', 'net': 'D0'}, {'ref': 'U1', 'n': 'A2', 'net': 'D1'}]}
    assign = {'U1': {'D0': 'A1', 'D1': 'B7'}}            # D0 kept its pin, D1 moved
    L = summary.summary_lines(_report(swaps=2), assign, board)
    assert L[0].startswith('PIN SWAPS: 1 net moved') and '1 on U1' in L[0] and 'assign.json' in L[0]
    # the discarded round is not the result
    assert any('12 unconnected (9 of them zone to zone' in l and "router's copper: 0" in l for l in L)
    assert summary.pin_changes(assign, board) == [('U1', 'D1', 'A2', 'B7')]


def test_summary_moves_and_turns():
    mv = [{'ref': 'C5', 'dx': 0.3, 'dy': 0, 'rot': 90}, {'ref': 'R2', 'dx': 0, 'dy': -0.5}]
    L = summary.summary_lines(_report(moves=mv))
    assert any(l.startswith('PART MOVES: 2 parts moved (C5, R2), 1 of them turned') for l in L)


def test_summary_nothing_changed():
    L = summary.summary_lines(_report(), {}, {'pads': []})
    assert L[0].startswith('No pin swaps and no part moves')


def test_summary_goes_atop_report_md(tmp_path):
    (tmp_path / 'report.md').write_text('# pcb-router report\n\nBoard: x\n\n## Stages\n\n| a |\n')
    (tmp_path / 'assign.json').write_text(json.dumps({'U1': {'D1': 'B7'}}))
    (tmp_path / 'board.json').write_text(json.dumps({'pads': [{'ref': 'U1', 'n': 'A2', 'net': 'D1'}]}))
    logged = []
    summary.finish_summary({'out': str(tmp_path)}, _report(swaps=1), logged.append)
    md = (tmp_path / 'report.md').read_text()
    assert md.index(summary.HEADING) < md.index('## Stages') and 'PIN SWAPS: 1 net' in md
    assert logged and logged[0].startswith('PIN SWAPS')


def test_packaged_docs_exist_and_are_package_data():
    for name in cli_extra.DOCS:
        assert os.path.getsize(cli_extra.doc_path(name)) > 1000, name
    pp = open(os.path.join(ROOT, 'pyproject.toml')).read()
    assert '"pcbroute.docs" = ["*.md"]' in pp and '"pcbroute.schema" = ["*.json"]' in pp


def _cli(*args, cwd=None):
    return subprocess.run([sys.executable, '-m', 'pcbroute'] + list(args), capture_output=True, text=True, cwd=cwd)


def test_docs_command():
    r = _cli('docs')
    assert r.returncode == 0 and 'config' in r.stdout and 'schema' in r.stdout
    r = _cli('docs', 'config')
    assert r.returncode == 0 and r.stdout.startswith('# The route config')
    r = _cli('docs', 'schema', '--path')
    assert r.stdout.strip().endswith('route.schema.json')


def test_missing_board_is_a_message_not_a_traceback(tmp_path):
    cfg = tmp_path / 'route.json'
    cfg.write_text(json.dumps({'board': 'nothere.kicad_pcb'}))
    for cmd in ('check', 'run'):
        r = _cli(cmd, str(cfg))
        assert r.returncode != 0 and 'board not found' in r.stderr and 'Traceback' not in r.stderr, cmd


# words in backticks in troubleshooting.md that are not config keys: reasons, tools, files, CLI flags
NOT_KEYS = {'congestion', 'copper', 'parts', 'sealed pad', 'pair crossover', 'enclosed', 'no pieces', 'get_report', 'pin_map', 'explain_net',
            'write_config', 'run', 'stages', 'reuse_stages', 'resume', 'finish_state.json', 'diagnose', 'assign.json', 'report.md', 'diagnosis/', 'routed.kicad_pcb',
            'pcb-router docs troubleshooting', 'pcb-router docs config', 'pcb-router://docs/troubleshooting',
            'cancel_run', 'pair', 'pcbroute', 'uuid', 'run.log', 'silk_', 'lib_footprint_',
            'viaspot', 'near', 'rip_drc', 'swap_footprint', 'move_part', 'swap_pin', 'add_via', 'add_track', 'decap_check', 'sync'}


def _schema_keys():
    names = set()

    def walk(o):
        if isinstance(o, dict):
            names.update(o.get('properties', {}) if isinstance(o.get('properties'), dict) else ())
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.load(open(cli_extra.doc_path('schema'))))
    return names


def test_troubleshooting_names_only_real_config_keys():
    """the playbook an agent follows must not send it after keys that don't exist (or were renamed)"""
    import re
    text = cli_extra.read_doc('troubleshooting')
    keys = _schema_keys()
    config_md = cli_extra.read_doc('config')
    bad = []
    text = re.sub(r'```.*?```', '', text, flags=re.S)       # command examples
    for tok in set(re.findall(r'`([^`\n]+)`', text)):
        if not (re.fullmatch(r'[a-z_][a-z0-9_.]*', tok) or '"' in tok):
            continue                                    # log lines, commands: not key names
        if tok in NOT_KEYS or tok.startswith(('plane:', '--', 'pcb-router ')) or tok.endswith('.json'):
            continue
        if '"' in tok:                  # a JSON snippet: the names it sets
            bad += [k for k in re.findall(r'"(\w+)"\s*:', tok) if k not in keys]
            continue
        # `a.b`: a sub-key; the last part must be in the schema or documented in the config reference
        last = tok.split('.')[-1]
        if last not in keys and '`%s`' % last not in config_md and '"%s"' % last not in config_md \
                and 'fanout.%s' % last not in config_md:
            bad.append(tok)
    assert not bad, 'troubleshooting.md names keys the schema and config.md lack: %s' % sorted(bad)


def test_release_versions_agree():
    """pyproject, server.json, the CHANGELOG, the plugin's launchers and manifest name one version"""
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'scripts', 'check_release.py')], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
