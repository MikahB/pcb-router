# pcb-router

An agent-driven layout loop for KiCad boards. An agent (Claude Code, or any MCP client) writes the
routing intent with you, runs the router, reads why each net is still open, changes the config or the
board, and runs again, until KiCad's own DRC reports nothing unconnected or what is left needs a
decision only you can make.

The router underneath does the part autorouters do badly: getting signals out of BGAs, running a wide
bus between two of them as straight, parallel, crossing-free lines on the inner layers, and swapping
FPGA pins until that bus untangles. It then finishes the rest of the board in rounds, and KiCad's DRC
decides whether each round is kept.

Each turn of the loop is cheap to repeat. Runs are reproducible (the same board, config and code give
the same result), a stage is reused unless its inputs changed, and the finish phase keeps a checkpoint
after every round. Between runs the agent can move parts, rip copper or seed a via with a pcbnew
script on a copy of the board. Every change is checked with KiCad's DRC and written in a change list,
and pin swaps or smaller packages are proposed to you, never made silently
([troubleshooting.md](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/troubleshooting.md)
is the playbook).

Nothing in it needs an LLM: the same loop works by hand from the command line
([below](#the-agent-loop-or-by-hand)). It is driven by one JSON config, `route.json`, which `plan`
drafts from what it recognises on the board. The tool compiles it into stages, and each stage's copper
is fixed for the next one. Your board file is never written: the result is a new board in the output
folder, plus a report and the new pin map.

**Treat the result as a draft.** Every result is checked twice: by an exact clearance check
of the new copper (shapely) and by `kicad-cli pcb drc` on the written board. Look at the copper,
check the pin map against your FPGA constraints and schematic, and run your own DRC before you order
anything.

<!-- mcp-name: io.github.embeddedci-com/pcb-router -->

## Status: alpha

What to expect from 0.1:

- It plans BGA escapes, routes a bus between two BGAs on the inner layers with FPGA pin swaps, puts
  the BGA power balls on their planes, and finishes the rest in rounds, checked by KiCad's own DRC.
- **The result is a draft, and on a dense board it is not finished.** The example board
  ([`examples/fpga-adc/`](https://github.com/embeddedci-com/pcb-router/blob/main/examples/fpga-adc/)) goes from 158 unconnected items to 1 to 3 (plus
  about 9 zone-to-zone items) in 3 to 4 minutes; runs differ a little. A dense 8-layer board with two
  BGAs ends at about 13 to 24 unconnected items after an hour or more. Finish those by hand in KiCad;
  `report.md` says per net why it is still open.
- The copper it adds has no KiCad violations in our runs (each round's DRC splits the router's own
  violations from those already on the board), but run your own DRC and review before ordering.
- **Pin swaps and part moves change your design.** The end of every run and the top of `report.md`
  list them; `assign.json` must go back into your FPGA constraints and schematic.
- KiCad 10 is required (checked at start). Tested on macOS and Linux; Windows is untested.
- `route.json` keys may still change between alpha releases ([CHANGELOG](https://github.com/embeddedci-com/pcb-router/blob/main/CHANGELOG.md)).

## Install

```
pip install pcb-router                      # or: pipx install pcb-router / uv tool install pcb-router
brew trust embeddedci-com/tap && brew install embeddedci-com/tap/pcb-router   # Homebrew (runs it through uv)
pcb-router --version
```

Python 3.10 or later. **KiCad 10** must be installed: pcb-router reads and writes boards with KiCad's
own python (the `pcbnew` module) and runs the DRC with `kicad-cli`. It finds them where KiCad installs
them on macOS, Linux and Windows; elsewhere set `KICAD_PYTHON` and `KICAD_CLI` (see
[docs/release.md](https://github.com/embeddedci-com/pcb-router/blob/main/docs/release.md#install)). On Linux, use the distribution's KiCad package or the
AppImage: a Flatpak KiCad's python can't be reached from outside the sandbox. The first run compiles
the search kernels (about 30 s, cached after that).

Optional: native search kernels. `native/` is a small Rust extension (`pcb-router-native`) with the
router's grid A* and reachability flood fill. It returns the same paths as the numba versions, about
twice as fast. Without it pcb-router runs exactly as before, only slower.

```
pip install "pcb-router[native]"   # wheels for Linux, macOS and Windows; in a checkout: pip install ./native (Rust toolchain)
pcb-router --version               # "... (search kernels: native)"
```

`PCBROUTE_NATIVE=0` switches it off for a run.

## Quick start

```
pcb-router detect board.kicad_pcb                # BGAs, buses, I/O banks
pcb-router plan board.kicad_pcb -o route.json    # starter config; plane layers are left out of the signal layers
#   edit route.json: which pins are flexible, which stay fixed, clock rules, bus layers
pcb-router check route.json                      # config against the board
pcb-router explain route.json                    # what it will do
pcb-router run route.json --jobs 12              # route, apply, KiCad DRC, finish, report
pcb-router diagnose route.json routed.kicad_pcb  # why nets on a board are still unconnected
pcb-router zones route.json                      # only the working copy: the config's "zones" (power islands) and the input cleanup, DRC, PNG
```

Your board is never written. The result is `route-out/routed.kicad_pcb`, with `route-out/report.md`
(what each stage did, what is left and why) and `route-out/assign.json` (the new pin map).

To try it first on a board that is not yours: [`examples/fpga-adc/`](https://github.com/embeddedci-com/pcb-router/blob/main/examples/fpga-adc/) has a
generated FPGA + converter board and its `route.json` (`cd examples/fpga-adc && pcb-router run route.json`).

## What it does to a board

The example board before (what KiCad reports unconnected; the 20-net bus in red) and after a run (all
copper by layer: the bus on In2/In5, the BGA escapes on the outer layers, the vias):

![the example board before routing: ratsnest](https://raw.githubusercontent.com/embeddedci-com/pcb-router/main/docs/images/example-before.png)
![the example board after routing, copper coloured by layer](https://raw.githubusercontent.com/embeddedci-com/pcb-router/main/docs/images/example-after.png)

The bus between the FPGA (left) and the converter, close up (bank 34 of the FPGA may swap pins, so the bus
is routed in order). Other nets in grey. KiCad's own view of the bus layers:
[example-bus.svg](https://raw.githubusercontent.com/embeddedci-com/pcb-router/main/docs/images/example-bus.svg).

![the bus between the two BGAs, coloured by layer](https://raw.githubusercontent.com/embeddedci-com/pcb-router/main/docs/images/example-bus.png)

The bench's `base` board (`bench/make_board.py`: a 41-net bus with a random pin map, decoupling
capacitors under both BGAs, peripherals in the corridor):

![the bench base board's bus after routing](https://raw.githubusercontent.com/embeddedci-com/pcb-router/main/docs/images/bench-base-bus.png)

`make images` routes both again and redraws these (`scripts/make_images.py`).

## The agent loop (or by hand)

pcb-router is a command line tool with one JSON config, so you can drive it by hand: run `plan`, edit
`route.json` with [the config reference](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/config.md) (`pcb-router docs config`) next to it, run, read `report.md`, adjust
([troubleshooting.md](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/troubleshooting.md), `pcb-router docs troubleshooting`,
says which key to change for what is left). Nothing in it needs an LLM.

It is built to work well with one, though. The parts a router can't know (which pins may move, which
clocks need clock-capable pins, which layers a bus may use) are in your schematic, your FPGA
constraints and your head; a coding agent that can run commands (Claude Code or similar) can read
those, write the config, run the router and read the report back. The loop:

1. **Facts.** The agent runs `pcb-router detect board.kicad_pcb --json facts.json` and
   `pcb-router plan board.kicad_pcb -o route.json`.
2. **Intent.** You give it what only you know: the constraints file (XDC, pin plan), schematic notes,
   parts that may move. It writes `route.json` and runs `pcb-router check route.json` until it passes.
3. **Route.** It runs `pcb-router run route.json` (minutes to an hour on a dense board).
4. **Read the result.** It reads `route-out/report.md`, whose "Not finished" section says per net why
   it is still open and what to change in the config, and the PNGs in `route-out/diagnosis/`.
5. **Adjust and rerun.** Stages whose config didn't change are reused.
6. **Change the board when settings run out.** When two runs leave the same nets for the same reasons,
   it changes the board: part moves, rips and plane fingers go into `route.json`; a seeded via or a
   hand track is a pcbnew script on a copy. Each change is checked with KiCad's DRC, written in a
   change list next to the board, and routed again. Pin swaps by hand and smaller packages are
   proposals for you to accept.
7. **Carry the pin map back.** It updates your constraints and schematic from `route-out/assign.json`.
   Then you run your own DRC and review the copper.

Prompts that work (in an agent session opened in the folder with the board):

> Set up a pcb-router config for `board.kicad_pcb`. Run `pcb-router detect --json` and `plan` first,
> read `pcb-router docs config`, then fill in the flexible pins from `fpga.xdc`: pins with a clock or a
> configuration function stay `fixed`, clock nets only on MRCC/SRCC pins. Run `pcb-router check`
> until it is clean and show me `pcb-router explain`.

> Route it: `pcb-router run route.json --jobs 12`. When it is done, summarise report.md: what each
> stage did, the KiCad DRC counts, and what is still unconnected.

> Why did net `SPI_CLK` fail? Look at its entry in report.md and its picture in route-out/diagnosis,
> tell me what is in the way, and propose the smallest config change that frees it.

> Make the ADC bus go on In2.Cu and In5.Cu only, without vias, and rerun just that stage
> (`--stages`).

> Two clocks moved to pins that are not clock-capable. Fix the `allow` rules so they can't, and rerun.

> Carry route-out/assign.json into `fpga.xdc` and list the schematic pins that change.

The longer version, with a prompt for writing the whole config at once, is
[writing-a-config-with-an-llm.md](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/writing-a-config-with-an-llm.md) (`pcb-router docs llm`).

### MCP server

For agents that can't run shell commands (Claude Desktop, chat apps, IDE assistants), and for any agent
that wants typed results: `pcb-router mcp` is an MCP server (stdio) with the same steps as tools. Runs
start in the background (`run`, then `run_status`), `explain_net` returns the diagnosis picture of an
open net, `pin_map` the swaps to carry back, and the config reference and schema are resources.

```
claude mcp add pcb-router -- uvx pcb-router mcp      # Claude Code
```

Other clients: command `uvx`, arguments `pcb-router mcp` (or `pcb-router-mcp` from a pip install).
`--root <folder>` keeps it to the boards under that folder.

In Claude Code it also comes as a plugin from this repository: the MCP server (one pinned release, started
with uvx; uv is installed privately if it is missing) and a skill for the routing loop (what to ask, how to
read a run, which key to change, when to stop). KiCad's paths can be set in the plugin's settings.

```
/plugin marketplace add embeddedci-com/pcb-router
/plugin install pcb-router@pcb-router
```

| tool | does |
|---|---|
| `detect`, `plan` | board facts; a starter config (returned, not written) |
| `check_config`, `explain_config`, `write_config` | check a config against the board; its stages; write it only when it checks clean |
| `run`, `run_status`, `cancel_run`, `list_runs` | background runs and their progress (stage, KiCad's counts per round, log) |
| `get_report`, `explain_net`, `pin_map`, `stage_image` | the result: summary and counts, why a net is open (with its picture), pin swaps, stage pictures |
| `diagnose` | why nets are open on any routed board, e.g. one edited by hand |
| `viaspot`, `near` | free spots for a via of a net in a box; what is in a box on every layer |
| `straighten` | fewer, straighter tracks on a routed board: 0/45/90 degree pieces between pads, vias and branches, checked with KiCad's DRC (also `finish.straighten` in a run) |
| `sync` | carry the routed copy into the KiCad project: board and rules, pin swaps into the schematic and the XDC, part fields, net names; checked against the project as it was (backs up first; refused while KiCad has it open) |
| `decap_check` | is every decoupling cap at the power pin it serves (read-only; also in each run's report) |
| `rip_drc`, `move_part`, `swap_footprint`, `swap_pin`, `add_via`, `add_track` | board changes between runs, each written to a new file (never the input, never a board KiCad has open) and logged in `board-changes.jsonl` |

The same helpers are commands: `pcb-router viaspot`, `near`, `decap-check`, `straighten`, `rip-drc`, `move-part`, `swap-footprint`, `swap-pin`,
`add-via`, `add-track`, `sync` (`--help` on each). When and how to use them:
[troubleshooting.md](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/troubleshooting.md), section 4.

## The config is the source

Everything starts from `route.json`, which you keep with the board. It describes intent, not
router settings:

- **parts:** the BGAs and how they escape;
- **flexible pins:** pin groups (an FPGA bank) whose nets may trade places, the pins that must
  stay (`fixed`), and rules such as "clock nets only on clock-capable pins" (`allow`);
- **buses:** which two parts to connect, on which layers;
- **fanout / finish:** everything else; the defaults are usually right.

The reference is [pcbroute/docs/config.md](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/config.md) (`pcb-router docs config`) and the JSON schema is
[pcbroute/schema/route.schema.json](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/schema/route.schema.json). The config is small enough for an LLM to write
from the board facts: `pcb-router detect --json facts.json` dumps every BGA bank with each pin's
function and net, plus the buses found. See
[writing-a-config-with-an-llm.md](https://github.com/embeddedci-com/pcb-router/blob/main/pcbroute/docs/writing-a-config-with-an-llm.md).

## What it recognises

`detect` reads the board and prints three things.

- **Area-array parts.** Any part whose SMD pads fill a grid counts: QFN/QFP rows don't. For each one
  it gives the pitch, the signal pins per ring (ring 1 is the outer row), whether it needs escapes,
  and how: via in pad at 0.65 mm pitch and below, else a diagonal dogbone.
- **Buses.** Pairs of parts joined by many signal nets, directly or through a 2-pin series part
  (R, FB, L). For a series part, both of its nets count as part of the bus.
- **Swappable I/O banks.** Groups of pins by pin function, read with the pin-name library
  (`pcbroute/library/`: AMD Xilinx, Lattice iCE40 and ECP5, Intel MAX 10, Efinix Trion, Cologne Chip
  GateMate). Other vendors: a `pins` entry in the config, or a library file by pull request
  ([CONTRIBUTING.md](https://github.com/embeddedci-com/pcb-router/blob/main/CONTRIBUTING.md)).

`plan` drafts the config from it, and `run` compiles the config into stages:

1. One stage per bus, inner layers first. It swaps pins within the banks the bus uses, and clock
   nets may only go to clock-capable pins (`MRCC|SRCC|GC`). It plans escapes for the peer BGA and
   reserves escapes for everything else on the BGAs.
2. One fan-out stage per BGA for its remaining signal pins.
3. Finish rounds.

## What a run does

For every stage:

1. **Select nets.** You can pick them with `match` regexes, take everything `between` two parts,
   everything `touching` a part (following series parts), or everything KiCad reports as
   `unconnected`. Unconnected nets are routed between their existing pieces, so partly routed nets
   aren't torn up.
2. **Plan escapes.** This covers swap-group slots, pads with an `escapes` rule, and `reserve`
   escapes for pins that later stages need. With `refs: "auto"`, that is every BGA plus every
   connector and test point in the stage window. Escapes are planned jointly, so via-to-via
   hole spacing, copper clearance and the dogbone stubs all hold. Pins of later swap groups only
   get a keep-out.
3. **Unblock.** Every net is tried alone first. A net that can't get through even then is walled
   in. The router routes it again with loose copper of other nets as an expensive soft obstacle, and
   rips the few items the cheapest path crosses. Stitching vias of power nets are the cheapest to
   rip, then short signal tracks.

   If pads of small parts are in the way, it tries moving the part 0.25–1.5 mm (`move_max`). By
   default that is R, C, L, FB, D and LED parts with up to 3 pads; list other parts in `movable`.
   The new spot must clear the courtyards and all copper, and the trapped net must route afterwards. Ripped
   copper is reconnected by the finish rounds. Some copper is never ripped:
   - locked copper,
   - copper from earlier stages,
   - nets in a `protect` regex or a protected netclass (default `RF`),
   - power tracks longer than `power_stub_max`.
4. **Differential pairs** (`pairs: "auto"` or a list) are routed first, together: the pair runs
   as one wide track along its centreline from a breakout point near each end. It is then split into
   the P and N tracks at the netclass `diff_pair_width` / `diff_pair_gap`, with a via pair side by
   side at each layer change. The short fan-in from each pad to its track goes with the other nets.
   A pair that has no room, or whose P and N would swap sides between the ends, falls back to two
   separate nets, and the log says why.
5. **Route** with negotiated congestion (PathFinder) on a 0.05 mm grid. The clearance fields come
   from the project rules: netclass clearances, hole clearance, hole to hole and edge clearance.
   Each net has its own layers, width and via permission, and the stage can add cost regions and
   no-via regions.

   When the best result hasn't improved for `stall` passes (20), the stage escalates: the history cost
   of the cells that keep overlapping goes up, the present cost drops back, and the nets still
   fighting may use vias and every signal layer (`escalate`).
6. **Swap pins while routing.** Nets of a swap group that keep crossing trade pins, and nets that
   keep failing move to spare pins.
7. **Run scenarios** in parallel: start assignment `keep` / `lsa` (minimum total distance, which is
   crossing-free for straight lines) / `lsa2` / `random`, times `seeds`. The best one wins:
   fewest failed nets, then overlaps, vias, length.
8. **Repair** what is left by ripping the conflicting nets and routing them one at a time. A repair
   is kept only if it makes the result better. Nets that still overlap afterwards are dropped from
   the result rather than written as shorts; the finish rounds pick them up.
9. **Hot spots.** If overlaps remain, the cells where they piled up are the hot spots. Loose copper
   of other nets near them is ripped and the stage runs again with new seeds (`hotspot_retries`,
   default 1).

Then:

- Exact check and a PNG per stage.
- **Apply:** rips, part moves and pin swaps go into a copy of the board, plus the new tracks and
  vias. Stage copper is locked, so later rounds leave it alone. Zones are refilled.
- **KiCad DRC.**
- **Finish rounds:** whatever is still unconnected is routed between its pieces, and power or ground
  pads that don't reach their plane get a via inside that net's plane zone plus a stub. Where no via
  fits next to the pad, the pad is routed to the nearest existing via of its net instead (within
  `reach`, 5 mm), or to a new via placed where its plane is (within `new_via_reach`, 8 mm), for
  balls that sit over another rail's island. This repeats until nothing is unconnected or a round
  makes no progress.
- **Diagnosis:** every net still unconnected is tried once more on the final board: alone, then
  without loose copper of other nets, then without small parts. The first step that gets it through
  names the reason (`congestion`, `copper` with the loose nets in the way, `parts` with the refs in the
  way, `enclosed`), with a PNG per net in `route-out/diagnosis/`. `pcb-router diagnose` does the same for
  any routed board.
- **`report.md`:** per stage the nets, failures, overlaps, vias, length, swaps, moves and rips, per
  round the KiCad DRC counts, and a "Not finished" section with the diagnosis and its pictures. `assign.json` is the pin map your schematic and FPGA constraints
  have to follow.

## Config (compiled form)

`run` writes the compiled stages to `route-out/compiled.json`. A config with a `stages` list is used as
it is, for full control:

| key | meaning |
|---|---|
| `board`, `project`, `out` | input board, project file (rules), output folder |
| `layers`, `window`, `grid`, `via` | signal layers (outer + inner, top to bottom), model area (mm), grid, via diameter/drill |
| `zone_obstacles` | zone names or `layer:<name>` whose outlines are hard obstacles (other zones refill) |
| `rip[]`, `moves[]` | manual changes to the input: `{nets, region}` / `{items}`, `{ref, dx, dy}` |
| `protect`, `protect_classes`, `protect_width`, `power_stub_max` | copper unblock may not rip |
| `movable_refs`, `move_max_pads`, `movable`, `move_max` | parts unblock may move: refs matching `movable_refs` (R, C, L, FB, D, LED) with up to `move_max_pads` (3) pads, plus every ref in `movable`; at most `move_max` mm (1.5) |
| `diagnose` | default true: diagnose what is left unconnected |
| `groups[]` | swap groups: `ref`, `pins` (pin-function regex), `nets` (regexes), `fixed` pins, `allow` {net regex: pin-function regex}, `spares`, `escape` {via_in_pad, dogbone diag/radial, min_ring} |
| `stages[]` | `name`, `nets` {match, between, touching, follow_series, exclude, unrouted_only, unconnected}, `rip_stage_nets`, `groups`, `layers` (list or `inner_first`), `layer_cost`, `net_layers`, `width`, `vias` (none/all/[regex]), `viacost`, `repair_vias`, `escapes[]` {refs, via_in_pad, dogbone, sides}, `no_escape`, `reserve[]` {ref / refs / `auto`, nets, min_ring, keepout_groups, dogbone, radii_from_pad}, `fanout` {nets, stub_width, inset}, `cost_regions[]` {poly, cost, except}, `novia[]`, `window`, `init`, `seeds`, `iters`, `swap_p`, `reloc_p`, `unblock`, `lock`, `pairs`, `pair_width`, `pair_gap`, `pair_breakout`, `stall`, `escalate` {vias, layers, keep_novia}, `hotspot_retries` |
| `finish` | `rounds`, `power_nets`, plus any stage key for the finish stage (e.g. `net_layers` to keep RF on top) |


## Files

| file | what |
|---|---|
| `pcbroute/detect.py` | BGAs, buses, banks, board facts, starter config |
| `pcbroute/library.py`, `pcbroute/library/` | the pin-name library: banks, clock and power pins per FPGA family, BGA footprint defaults |
| `pcbroute/kicad.py` | where KiCad's python and kicad-cli are |
| `pcbroute/config.py` | intent config: compile to stages, check, explain |
| `pcbroute/rules.py` | design rules from the `.kicad_pro` |
| `pcbroute/model.py` | clearance fields (nearest and second-nearest foreign copper per layer) |
| `pcbroute/astar.py`, `router.py` | numba A* and flood fill, PathFinder |
| `pcbroute/native.py`, `native/` | the optional Rust A* and flood fill (`pcb-router-native`), numba otherwise |
| `pcbroute/viamask.py`, `freemask.py`, `components.py` | via masks at the routing cells, free masks per netclass, components that rule searches out |
| `pcbroute/pins.py` | parts, escape planning, swap groups, slot keep-outs |
| `pcbroute/stage.py` | stage setup, scenario runs, repair, board changes (rips, moves, swaps) |
| `pcbroute/unblock.py` | blocked-net analysis: rip what is in the way, move parts, hot-spot rips |
| `pcbroute/pairs.py` | differential pairs: centreline route, P/N offset, via pairs |
| `pcbroute/diagnose.py` | why a net is still unconnected, with a picture |
| `pcbroute/check.py`, `render.py` | exact clearance check, PNGs |
| `pcbroute/extract.py`, `apply_kicad.py`, `drc.py` | KiCad side: read, write, DRC |
| `pcbroute/zones.py`, `zones_kicad.py` | the working copy of the board: the config's `zones` (power islands, plane extensions) and the input `cleanup` (duplicate vias) |
| `scripts/make_images.py` | the pictures in `docs/images/` (`make images`) |

## Benchmarks

[bench/](https://github.com/embeddedci-com/pcb-router/blob/main/bench/README.md) generates test boards modelled on a dense FPGA + converter card (real
Artix-7 pinout, a second BGA, decaps, peripherals, RF and PCIe pairs, 8 layers) and routes them with
default configs, one variant per knob, to show where the router breaks down.

## Limits

- Through vias only (no blind or buried), one via size.
- Rectilinear and 45° tracks on a grid. No length matching: use
  [pcb-trace-length-analyzer](https://github.com/embeddedci-com/pcb-trace-length-analyzer) on the
  result.
- Pin swaps follow pin-function names; the electrical rules of a bank (I/O standard, VCCO, DCI) are
  yours to check. `assign.json` must go back into the schematic and the constraints.
- Differential pairs need exactly two pads per net (pad to pad). Pairs through series parts or with
  stubs are routed as two nets. The pair keeps its gap, not its impedance: set width and gap in the
  netclass, and use the length tool to check the skew.
- Part moves are nudges of up to `move_max` (turns only with `"rotate": true`). Placement is still yours.
- KiCad 10 only. macOS and Linux are tested; Windows should work (KiCad's `bin\python.exe` is found)
  but has not been run.

## License

Apache 2.0, see [LICENSE](https://github.com/embeddedci-com/pcb-router/blob/main/LICENSE).
