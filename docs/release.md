# Release checklist

What pcb-router needs before a public release, so that someone with their own KiCad board can install
it and get a routed board out without help. Found by installing it in a clean virtualenv and going
through `detect` → `plan` → `check` → `run` on a benchmark board (`bench/make_board.py`, the `easy`
variant) as a new user would.

Ranked: **blockers** first (a new user gets stuck or gets a wrong result without knowing), then
**should** (rough edges a new user will hit), then **nice**. Status: **done** (in this change),
**open**, **covered** (done elsewhere).

## Blockers

| # | item | status |
|---|---|---|
| B1 | **`plan` routed on the planes.** Without `--inner`, every inner layer became a signal layer, planes included, and `check` said "ok". On an 8-layer S-G-S-G-P-S-G-S board the bus stage would cut the ground and power planes. `plan` now leaves out inner layers whose zones cover 40 % or more of the board (`detect.plane_layers`), and `check` warns when a signal layer is a plane. | done |
| B2 | **KiCad not found = a Python traceback.** A missing or wrong `KICAD_PYTHON` raised `FileNotFoundError` from `subprocess`; the paths were macOS-only. `pcbroute/kicad.py` now looks in the config, the environment, then the usual places on macOS, Linux and Windows, checks that the python can `import pcbnew`, and otherwise exits with the paths to set. | done |
| B3 | **A missing board file = a KiCad traceback** (`'NoneType' object has no attribute 'GetEnabledLayers'`). Now: `board not found: <path> (paths in route.json are relative to the config file)`. | done |
| B4 | **A failed KiCad DRC was silent.** If `kicad-cli` wrote no report, the run went on with zero unconnected items: no plane vias, no finish rounds, and a report that looks finished. It now stops with kicad-cli's output and the command to run (S7). | done |
| B5 | **The example doesn't run.** `examples/route.json` points to `../board.kicad_pcb`, which isn't in the repo. A new user has nothing to try the tool on before their own board. Ship `examples/fpga-adc/` with a generated board (`bench/make_board.py`, `easy` variant), its `route.json`, and the expected `report.md` numbers; a test (skipped without KiCad) runs it end to end. Tried as a new user on that board (clean venv, `plan --inner In2.Cu,In5.Cu`, `run --jobs 6`): 3.3 minutes, 157 unconnected items before, 9 after that are not zone-to-zone (all power pads whose plane is out of reach), 0 KiCad violations from our copper. The board is built from KiCad's symbol and footprint libraries (CC-BY-SA 4.0 with the design exception), so it can ship, with a note. `tests/test_example.py` runs it with `PCB_ROUTER_E2E=1` (opt-in: it takes minutes), and the KiCad CI job sets it. | done |
| B6 | **Schema validation is off after `pip install`.** `check_config` looks for `schema/route.schema.json` next to the package, which a wheel doesn't contain, and `jsonschema` is only in the `test` extra. Both missing → the schema check is skipped without a word. The schema now lives in `pcbroute/schema/` (package data) and `jsonschema` is a dependency; a missing schema is a warning, not silence. | done |
| B7 | **No published package.** Today: `pip install git+<repo>` or a checkout. For the release: the repo public, a tag, and `pip install pcb-router` from PyPI (check that the name is free; else `pcbroute`). The entry point `pcb-router` already works, and the KiCad-side scripts (`extract.py`, `apply_kicad.py`), the schemas and the pin-name library are in the wheel; `python -m build` makes the sdist and wheel. Now `pip install pcb-router` from PyPI (the name is free), `.github/workflows/publish.yml` (manual, run on the tag: tests, the native wheels, PyPI with trusted publishing, the MCP Registry, a GitHub release, the Homebrew formula) and `scripts/check_release.py`, which also keeps the Claude Code plugin (`plugin/`, marketplace `.claude-plugin/marketplace.json`) on the same version. The plugin installs from the default branch and its launcher pins the release, so bump the version in the commit that is tagged, not earlier. Left, each the user's call: the repo public, the tag, the publish run. | ready (publishing open) |

## Should

| # | item | status |
|---|---|---|
| S1 | **`--version`**, so bug reports say which version. | done |
| S2 | **CI**: no CI existed. `.github/workflows/test.yml` runs `pytest -q` on Python 3.10 and 3.12 (KiCad tests skip themselves). A second job runs in the `kicad/kicad:10.0` container and routes the example board end to end (`kicad-e2e`). KiCad 8/9 and Windows have no job. The workflows run only when started by hand (`workflow_dispatch`); test locally otherwise. | done |
| S3 | **Error message wording**: `check` called an unnamed bus `bus None`. Now `bus0`, `bus1`, … as the compiled stages call it. | done |
| S4 | **I/O bank naming is Xilinx-only.** `detect` and `plan` find banks with `^IO_.*_(\d+)$` (7-series pin functions). Intel (`IO_<bank>...`?), Lattice (`PL..`/`PT..`/`PB..`) and Microchip names give no flexible groups, and the pattern isn't a CLI option (only `facts(bank_pat=)`). Now a pin-name library, `pcbroute/library/<vendor>.json` (Xilinx 7-series, Lattice iCE40 and ECP5, Intel MAX 10, Efinix Trion, Cologne Chip GateMate), one file per family that anyone can add by PR (`CONTRIBUTING.md`); a user folder (`$PCB_ROUTER_LIBRARY`), a config `library` folder and inline `pins` / `parts.<ref>.pins` override it. Known BGA footprints (pitch, via in pad) are in the same files. Not in yet: Gowin, Microchip PolarFire, Intel Cyclone (no KiCad symbols to check against). | done |
| S5 | **Hard-coded names that should be config** (all have sane defaults; they need to be listed in `pcbroute/docs/config.md` and settable): clock-capable pin pattern `MRCC\|SRCC\|GC` (`detect.plan`); series parts `^(R\|FB\|L)\d` (`detect.SERIES`); connectors and test points `^(J\|P\|CN\|TP\|X)\d` (`detect.CONNECTOR`); power nets (`nets.POWER`, overridable with `finish.power_nets` but not for the planes stage and `detect`); differential pair suffixes `_P/_N`, `+/-` (`pairs.find_pairs`, `pairs: "auto"`); the protected netclass `RF`. Now settable: `series_refs`, `connector_refs`, `passive_refs`, `pair_suffixes`, the clock and bank patterns (`pins`), and power pins from the library (`power`), which also feed the planes stage. The `RF` netclass is still fixed. | done (except RF) |
| S6 | **Fab capabilities** (via in pad, filled vias, via sizes, minimum drill, other options that cost extra at the fab) as one section of the config. | covered (main session) |
| S7 | **Stop instead of warn** when the first KiCad DRC fails (B4), with kicad-cli's stderr. Done: `drc.LAST_ERROR` keeps kicad-cli's stderr, and `extract` exits with it. | done |
| S8 | **KiCad versions**: tested with KiCad 10 (bench, real board). Now the README says KiCad 10, and `kicad.require_python` refuses an older pcbnew with the version it found (`PCB_ROUTER_ALLOW_OLD_KICAD=1` to try anyway). KiCad 8/9 support is on the ROADMAP. | done (KiCad 10 only) |
| S9 | **Run time and progress.** A dense board takes 20–60 minutes; the log shows passes but not "stage 2 of 5, about N minutes left". `explain` could print an estimate from passes × nets. | open |
| S10 | **Windows**: untested. The spawn-based process pool and the KiCad python on Windows (`bin\python.exe`) should work; paths with spaces in `subprocess` calls are passed as lists, which is right. Needs one run. The README says untested. | open (documented) |
| S11 | **Linux**: KiCad's python is the system `python3` there. If pcb-router is installed in a venv, `KICAD_PYTHON=/usr/bin/python3` must still be the one with `pcbnew`; the new error message says so. Flatpak KiCad has no usable python from outside: document "use the distribution package or the AppImage". In the README now. | done (documented) |
| S12 | **Speed, native code.** Profiled on the bench `base` board: the workers spend about 70 % of their time in the grid searches (`_astar`, `_reach`, numba), 12 % in free masks, 8 % in via masks; the main process mostly waits for them (unblock, hotspot analysis, the exact check and KiCad together about 10 % of the wall time). Moving the A* to Rust alone gives about 2x on the searches; most of the gain is algorithmic (a two-sided flood fill, searches the masks' components rule out, via and free masks computed once per netclass), and works without Rust too. `native/` (`pcb-router-native`, PyO3 + maturin, one abi3 wheel per platform) is optional: same paths as numba, which stays the fallback. The `native` workflow builds and tests the wheels for Linux x86_64/aarch64, macOS arm64/x86_64 and Windows; `publish.yml` uploads them to PyPI as `pcb-router-native` (`pip install "pcb-router[native]"`). | done (publishing open) |

## Nice

| # | item | status |
|---|---|---|
| N1 | MCP server (below). | done (`pcb-router mcp`) |
| N2 | A `pcb-router init` that runs `detect --json` + `plan` + `check` and prints what to fill in next. `plan` already prints the next step. | open |
| N3 | `report.md` links: open `routed.kicad_pcb` in KiCad from the report. | open |
| N5 | Small things seen in that run: the diagnosis lists `+1V2: plane (0 pads)` (a net with nothing left to say), and a fan-out stage with 0 nets still shows up in the table. | open |
| N4 | Tests: no end-to-end test runs in CI without KiCad. A mini board in pure Python (`tests/test_miniboard.py` exists for parts of it) through the stages, without apply/DRC. | open |

## Install

```
pip install pcb-router            # or: brew install embeddedci-com/tap/pcb-router
```

Python 3.10 or later; numpy, scipy, shapely, numba and matplotlib come with it. The first run compiles
the numba kernels (about 30 s, cached after that).

KiCad 10 must be installed. pcb-router looks for it in this order: `kicad_python` /
`kicad_cli` in `route.json`, the environment variables `KICAD_PYTHON` / `KICAD_CLI`, then:

| OS | KiCad python (must `import pcbnew`) | kicad-cli |
|---|---|---|
| macOS | `/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3` | `/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli` |
| Linux (distribution package, AppImage) | `/usr/bin/python3` | `/usr/bin/kicad-cli` or on the PATH |
| Windows | `C:\Program Files\KiCad\<version>\bin\python.exe` (newest version first) | `C:\Program Files\KiCad\<version>\bin\kicad-cli.exe` |

pcb-router itself runs in any python; only the board read/write scripts run in KiCad's.

Optional, for speed: the Rust search kernels in `native/` (package `pcb-router-native`, module
`pcbroute_native`). They return the same paths as the numba kernels, about twice as fast.

```
pip install ./native                 # a checkout and a Rust toolchain (rustup); or a wheel from the native workflow
pcb-router --version                 # ... (search kernels: native)
PCBROUTE_NATIVE=0 pcb-router run ... # numba for one run
```

Building: `maturin build --release` in `native/` (or `pip install ./native`, which runs it). Plain
`cargo build` doesn't link a Python extension on macOS; use maturin. The wheel is abi3 (CPython 3.10 and
later), so one wheel per OS and architecture. `.github/workflows/native.yml` builds them with
`PyO3/maturin-action` on Linux (x86_64, aarch64, manylinux), macOS (arm64; x86_64 cross-built) and
Windows (x64), tests each against the numba kernels (`tests/test_native.py`) and keeps them as artifacts.
To publish later: a `pypa/gh-action-pypi-publish` step on tags, and `pip install pcb-router[native]`
then pulls it (the extra is already in `pyproject.toml`).

## First run on your own board

```
pcb-router detect board.kicad_pcb                 # what it sees: BGAs, buses, banks
pcb-router plan board.kicad_pcb -o route.json     # starter config
pcb-router check route.json
pcb-router explain route.json
pcb-router run route.json
```

A minimal `route.json` (everything else has defaults):

```json
{
  "board": "board.kicad_pcb",
  "layers": {"signal": ["F.Cu", "In2.Cu", "In5.Cu", "B.Cu"], "bus": ["In2.Cu", "In5.Cu"]},
  "buses": [{"name": "adc", "between": ["U1", "U2"]}]
}
```

That routes the U1–U2 bus on In2/In5 without pin swaps, fans out every BGA, puts the BGA power balls
on their planes, and finishes the rest. Pin swaps need a `parts.U1.flexible` group; see
[config.md](../pcbroute/docs/config.md).

## Errors a new user hits

| message | cause | fix |
|---|---|---|
| `KiCad python not found ...` / `... cannot import pcbnew` | KiCad isn't installed where expected, or `KICAD_PYTHON` points to a normal python | set `KICAD_PYTHON` to KiCad's python (table above) |
| `kicad-cli not found` | as above | set `KICAD_CLI` |
| `board not found: ...` | `board` in `route.json` is relative to the config file, not to the current folder | fix the path |
| `config error: ...` then `fix the config first` | `check` found an error (unknown part, layer, pin, more nets than pins, an `allow` rule no pin satisfies) | run `pcb-router check route.json`, which lists them all |
| `warn layer In1.Cu carries a plane` | a plane layer is in `layers.signal` | leave it out, unless you mean to route on it |
| `KiCad DRC failed on <board>: ...` | kicad-cli failed on the board (version too old, a broken board, a missing project file); its output follows | run the printed command |
| `stage X: every scenario crashed` | a bug; the scenario logs are in `route-out/logs/` | report it with the log |
| `no escape for slot` / `no reserve escape for` in the log | a BGA ball has no legal via spot | usually harmless; if the net then fails, see "Not finished" in `report.md` |

## License

Apache 2.0 (`LICENSE`, and `license` in `pyproject.toml`). The Python dependencies are BSD or
compatible. KiCad (GPL) is not linked: pcb-router calls `kicad-cli` and runs its two board scripts in
KiCad's own python, which imports `pcbnew`. Those two scripts are the only code that touches GPL
code; have that checked once before the release. Generated example boards use KiCad's libraries
(CC-BY-SA 4.0 with an exception for designs): fine to ship, with a note.

Before the repo goes public: no private board names, project names, net lists or logs anywhere
(`git log -p` included). `docs/` and `bench/` were written generically. The internal working notes
(`open-work.md`, `review-speed-features.md`, `roadmap-painpoints.md`) moved to the private docs repo;
[ROADMAP.md](../ROADMAP.md) replaces them here. They are still in the git history: publish the history as it
is (they name no board), or squash it before the repo goes public.

## Claude plugin directory

The plugin in `plugin/` (the MCP server launchers in `plugin/scripts/`, the `route-board` skill, the icon at
`plugin/.claude-plugin/icon.png`) is ready to submit to Claude's plugin directory, where it can be added from
claude.ai and used in chat, Cowork (when the session runs on the user's computer, which has KiCad) and Claude
Code (`/plugin directory`). The launchers are in `scripts/`, not `bin/`, because a plugin with a top-level `bin/`
installs only in Claude Code. `claude plugin validate --strict plugin` and `... .` (the marketplace) pass.

Steps, in order (each the owner's call):

1. Publish 0.1.0a1 to PyPI (the publish run). Until then the launcher's `uvx --from pcb-router==0.1.0a1`
   fails for everyone else.
2. Submit at claude.ai/directory/manage as a plugin: repository `embeddedci-com/pcb-router`, folder `plugin`,
   tracked branch `main`. Submit from the EmbeddedCI organization that will keep the listing: the first
   organization to submit a repository folder holds the listing, and on Team/Enterprise only an Owner can submit.
   The icon submitted first becomes the listing icon and doesn't follow later changes.
3. Review can start while the repository is private; it must be public before the listing goes live.
4. Later versions are picked up from the tracked branch: bump the version (pyproject, `server.json`, the
   CHANGELOG, the plugin's launchers and `plugin.json`; `scripts/check_release.py` checks them) in the commit
   that is tagged and published, so the plugin on `main` never pins a release that isn't on PyPI yet.

Not used: Desktop Extensions (`.mcpb`, no longer accepted; a local MCP server goes in a plugin) and the
Connectors directory (remote MCP servers; pcb-router needs KiCad on the user's computer).

## MCP server

**Built** (`pcbroute/mcp_server.py`): `pcb-router mcp` or `pcb-router-mcp`, stdio, `mcp` is a plain dependency.
The tools are listed in the README; `tests/test_mcp.py` covers them without KiCad. It started as the
proposal below, with typed `check_config` results, `list_runs`, `stage_image`, `diagnose`, and the config
reference and schema as resources added. Runs are named by their config path (one run per config), their
state is `<out>/mcp-run.json`, their log `<out>/run.log`, so a run survives a restart of the server and a
person sees the same files.

### The original proposal

**Proposal, not built.** An MCP server lets an agent that cannot run shell commands (a chat app, an
IDE without a terminal) use the router, and gives every agent typed results instead of log text.

Tools:

| tool | does | returns |
|---|---|---|
| `detect(board)` | `detect --json` | the facts: BGAs, banks with pins and nets, buses |
| `plan(board, inner?)` | starter config | the config JSON (not written until `write_config`) |
| `validate_config(config)` | `check` + `explain` | errors, warnings, the compiled stages |
| `write_config(path, config)` | writes `route.json` after validating | the path |
| `run(config, stages?, jobs?)` | starts a run in the background | a run id |
| `status(run_id)` | progress: current stage, pass, best score, elapsed, and an estimate | progress record |
| `report(run_id or out)` | `report.json`: per stage, per round, KiCad DRC counts (ours / pre-existing), what is left | the report |
| `explain_net(out, net)` | the diagnosis of one net: reason, blockers, the PNG as an image | diagnosis record + image |
| `pin_map(out)` | `assign.json` as a table: net, old pin, new pin, pin function | the map |
| `cancel(run_id)` | stops a run | — |

Runs take minutes to an hour, so `run` must not block: a run id, then `status`. No tool writes the
input board; everything goes to the output folder, as with the CLI.

**Ship it with v1?** No, as an option: `pip install pcb-router[mcp]` adds the `mcp` dependency and a
`pcb-router-mcp` entry point. Reasons:

- every agent that can run commands (Claude Code, Codex, Cursor, …) is already well served by the CLI
  and the README prompts, and the CLI is what the docs, tests and bench use;
- the MCP layer is thin (each tool wraps a CLI step) but adds a background-run manager and a
  dependency, and it is easier to design once a few users have shown which calls they make;
- it is still worth it soon, because `status` and `explain_net` with images are much better over
  MCP than as log text. Target: the first release after v1, about 300 lines plus tests.
