# kicad.py : where KiCad's python (with pcbnew) and kicad-cli are on this machine.
# Order: the config (kicad_python / kicad_cli), the environment (KICAD_PYTHON / KICAD_CLI), the usual install
# places of macOS, Linux and Windows, then the PATH.
import glob, os, shutil, subprocess, sys

MAC = '/Applications/KiCad/KiCad.app/Contents'


def _windows(name):
    roots = [os.environ.get('ProgramFiles', r'C:\Program Files'), os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')]
    hits = []
    for r in roots:
        hits += glob.glob(os.path.join(r, 'KiCad', '*', 'bin', name))
    return sorted(hits, reverse=True)        # newest version first


def python_candidates():
    if sys.platform == 'darwin':
        return [MAC + '/Frameworks/Python.framework/Versions/Current/bin/python3']
    if sys.platform.startswith('win'):
        return _windows('python.exe')
    # Linux packages install pcbnew into the system python
    return ['/usr/bin/python3', '/usr/local/bin/python3']


def cli_candidates():
    if sys.platform == 'darwin':
        return [MAC + '/MacOS/kicad-cli']
    if sys.platform.startswith('win'):
        return _windows('kicad-cli.exe')
    return ['/usr/bin/kicad-cli', '/usr/local/bin/kicad-cli']


def _first(cands):
    return next((c for c in cands if c and os.path.exists(c)), None)


def python(cfg=None):
    """KiCad's python, or None"""
    c = (cfg or {}).get('kicad_python') or os.environ.get('KICAD_PYTHON')
    return c or _first(python_candidates())


def cli(cfg=None):
    """kicad-cli, or None"""
    c = (cfg or {}).get('kicad_cli') or os.environ.get('KICAD_CLI')
    return c or _first(cli_candidates()) or shutil.which('kicad-cli')


MIN_MAJOR = 10      # the oldest KiCad the router is tested with (its board format and pcbnew API)

HELP = ('pcb-router needs KiCad %d or later: its python (with the pcbnew module) to read and write boards, and kicad-cli '
        'for the DRC. Set KICAD_PYTHON and KICAD_CLI (or "kicad_python" / "kicad_cli" in route.json). Usual places:\n'
        '  macOS:   %s/Frameworks/Python.framework/Versions/Current/bin/python3 and %s/MacOS/kicad-cli\n'
        '  Linux:   /usr/bin/python3 (python3 -c "import pcbnew" must work) and /usr/bin/kicad-cli\n'
        '  Windows: C:\\Program Files\\KiCad\\<version>\\bin\\python.exe and kicad-cli.exe' % (MIN_MAJOR, MAC, MAC))


def require_python(cfg=None):
    """KiCad's python that can import pcbnew; exits with a clear message otherwise"""
    p = python(cfg)
    if not p or not (os.path.exists(p) or shutil.which(p)):
        sys.exit('KiCad python not found%s.\n%s' % (' at %s' % p if p else '', HELP))
    r = subprocess.run([p, '-c', 'import pcbnew; print(pcbnew.Version())'], capture_output=True, text=True)
    if r.returncode:
        sys.exit('%s cannot import pcbnew (is it the python that comes with KiCad?).\n%s' % (p, HELP))
    v = (r.stdout.strip().splitlines() or [''])[-1]
    problem = version_problem(v)
    if problem:
        sys.exit('%s: %s' % (p, problem))
    return p


def version_problem(v):
    """None when the KiCad version string v (pcbnew.Version(), e.g. '10.0.5' or '(10.0.5-1)') is new enough,
    else what to tell the user. PCB_ROUTER_ALLOW_OLD_KICAD=1 lets an older KiCad through (untested)."""
    import re
    m = re.search(r'(\d+)\.(\d+)', v or '')
    if not m:
        return None                     # a development build with no number: let it try
    major = int(m.group(1))
    if major >= MIN_MAJOR or os.environ.get('PCB_ROUTER_ALLOW_OLD_KICAD') == '1':
        return None
    return ('KiCad %s found; pcb-router needs KiCad %d or later (older versions are untested). '
            'Install KiCad %d, or set PCB_ROUTER_ALLOW_OLD_KICAD=1 to try this one anyway (untested).'
            % (v, MIN_MAJOR, MIN_MAJOR))


def require_cli(cfg=None):
    c = cli(cfg)
    if not c or not (os.path.exists(c) or shutil.which(c)):
        sys.exit('kicad-cli not found%s.\n%s' % (' at %s' % c if c else '', HELP))
    return c
