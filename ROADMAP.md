# Roadmap

Where pcb-router is going after the 0.1 alpha. Not a promise of dates; issues and pull requests that move
any of this are welcome. What already works is in the [README](README.md); what changed is in the
[CHANGELOG](CHANGELOG.md).

## Finishing dense boards

The main gap today: on a dense board with two BGAs a run ends with a dozen or two items to finish by hand.

- **Power pads that can't reach their plane.** Most of what is left on dense boards is BGA power and
  ground balls (and decaps under them) whose plane has no free via spot within reach. Better plane-via
  planning before the signals take the room, and plane extensions (`zones`) suggested from the diagnosis.
- **Nets enclosed by earlier copper.** Ripping and rerouting walled-in regions together (hot-spot
  renegotiation) works on test boards; it needs to work on more of them.
- **A net order for the finish phase**: route the nets a board change was made for first (today the plain
  pass takes KiCad's order).
- **A container image** for long runs on another machine (KiCad 10 and pcb-router).
- **A second via size** for BGA escapes (the model has one via size per board), and fab presets per
  board house.
- **Grid against the exact check.** The clearance fields keep the two nearest nets per grid point, so a
  third net with a larger clearance can be missed and the route is dropped afterwards
  (`tests/test_consistency.py` has the known case as an expected failure).

## Speed

A dense board takes up to an hour. About 70 % of the worker time is the grid searches; the rest is
building models and masks.

- Patch the model in place when a part moves, instead of rebuilding it per offset.
- Share escape and fan-out planning between a stage's relaxed and normal contexts.
- Split finish rounds by hot-spot window and run the windows in parallel.
- Native (Rust) kernels for more than the A* and the flood fill.

## Using it

- **Progress and a time estimate**: "stage 2 of 5, about 6 minutes left", also for the MCP server's
  `run_status`.
- **Back into the project**: a `zone-islands` report (the cut-off pieces of a net's planes, with their position and
  what they hold), for the hand fixes in section 7 of the troubleshooting doc (`sync` does the rest), and pin swaps
  on sheets used more than once.
- **`pcb-router init`**: detect, plan and check in one step, with what to fill in next.
- **KiCad's newer API.** pcb-router reads and writes boards with KiCad's SWIG `pcbnew` bindings, which
  KiCad has deprecated in favour of its IPC API. Before they go away, board reading and writing move to
  the IPC API or to the board file itself.
- **KiCad 9** (and maybe 8), if users ask: today pcb-router checks for KiCad 10 at start.
- **Windows**: should work, never run. One run, then a CI job.
- **A KiCad plugin** (Plugin and Content Manager) as a launcher: route the open board with the
  `route.json` next to it, show the progress, open the result. The routing stays in the command line
  tool; the plugin is for finding it and for reviewing results.
- **More pin-name libraries**: Gowin, Microchip PolarFire, Intel Cyclone / Agilex
  ([CONTRIBUTING.md](CONTRIBUTING.md) says how).
