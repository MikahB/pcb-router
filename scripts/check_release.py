"""Fail unless everything that names the release version agrees: pyproject.toml, server.json (both
versions), a CHANGELOG.md heading, and the Claude Code plugin (plugin/: both launchers pin pcb-router==<version>,
.claude-plugin/plugin.json has it as semver, 0.1.0a1 -> 0.1.0-alpha.1; directory-plugin/ too, with the same skill). Given a tag (v0.1.0a1), it must be v + that version.

    python scripts/check_release.py            # the files agree with each other
    python scripts/check_release.py v0.1.0a1   # ... and with the tag
"""
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
version = re.search(r'^version = "([^"]+)"', (root / 'pyproject.toml').read_text(), re.M).group(1)
bad = []
server = json.loads((root / 'server.json').read_text())
if server['version'] != version:
    bad.append('server.json version %s, pyproject.toml %s' % (server['version'], version))
for p in server['packages']:
    if p['version'] != version:
        bad.append('server.json package %s version %s, pyproject.toml %s' % (p['identifier'], p['version'], version))
if not re.search(r'^## %s\b' % re.escape(version), (root / 'CHANGELOG.md').read_text(), re.M):
    bad.append('CHANGELOG.md has no "## %s" section' % version)
if '<!-- mcp-name: %s -->' % server['name'] not in (root / 'README.md').read_text():
    bad.append('README.md lacks the "<!-- mcp-name: %s -->" line the MCP registry checks' % server['name'])
specs = {
    'plugin/scripts/pcb-router-mcp': re.search(r"^SPEC='([^']+)'", (root / 'plugin/scripts/pcb-router-mcp').read_text(), re.M),
    'plugin/scripts/pcb-router-mcp.cmd': re.search(r'^set "SPEC=([^"]+)"', (root / 'plugin/scripts/pcb-router-mcp.cmd').read_text(), re.M),
}
for f, m in specs.items():
    if not m or m.group(1) != 'pcb-router==' + version:
        bad.append('%s pins %s, pyproject.toml %s' % (f, m and m.group(1), version))
m = re.fullmatch(r'(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?', version)
semver = m.group(1) + ('-%s.%s' % ({'a': 'alpha', 'b': 'beta', 'rc': 'rc'}[m.group(2)], m.group(3)) if m.group(2) else '')
plugin = json.loads((root / 'plugin/.claude-plugin/plugin.json').read_text())['version']
if plugin != semver:
    bad.append('plugin/.claude-plugin/plugin.json version %s, expected %s (pyproject.toml %s)' % (plugin, semver, version))
# directory-plugin/: the same plugin for Anthropic's plugin directory, without the MCP server and its launchers
# (the directory takes no local server or scripts from an unverified organization): same version, skill and icon
dmf = json.loads((root / 'directory-plugin/.claude-plugin/plugin.json').read_text())
if dmf['version'] != semver:
    bad.append('directory-plugin/.claude-plugin/plugin.json version %s, expected %s' % (dmf['version'], semver))
if {'mcpServers', 'userConfig', 'hooks'} & set(dmf):
    bad.append('directory-plugin/.claude-plugin/plugin.json must not have mcpServers, userConfig or hooks')
dfiles = sorted(str(f.relative_to(root / 'directory-plugin')) for f in (root / 'directory-plugin').rglob('*') if f.is_file())
if dfiles != ['.claude-plugin/icon.png', '.claude-plugin/plugin.json', 'skills/route-board/SKILL.md']:
    bad.append('directory-plugin/ holds %s: only the manifest, the icon and the skill' % dfiles)
for f in ('skills/route-board/SKILL.md', '.claude-plugin/icon.png'):
    if (root / 'plugin' / f).read_bytes() != (root / 'directory-plugin' / f).read_bytes():
        bad.append('directory-plugin/%s differs from plugin/%s: copy it over' % (f, f))
market = json.loads((root / '.claude-plugin/marketplace.json').read_text())
if [p['source'] for p in market['plugins']] != ['./plugin']:
    bad.append('.claude-plugin/marketplace.json must list the one plugin in ./plugin')
native = re.search(r'^version = "([^"]+)"', (root / 'native/pyproject.toml').read_text(), re.M).group(1)
cargo = re.search(r'^version = "([^"]+)"', (root / 'native/Cargo.toml').read_text(), re.M).group(1)
if native != cargo:
    bad.append('native/pyproject.toml version %s, native/Cargo.toml %s' % (native, cargo))
if len(sys.argv) > 1 and sys.argv[1] != 'v' + version:
    bad.append('tag %s, pyproject.toml version %s (the tag must be v%s)' % (sys.argv[1], version, version))
for b in bad:
    print(b)
if not bad:
    print('ok: pcb-router %s, pcb-router-native %s' % (version, native))
sys.exit(1 if bad else 0)
