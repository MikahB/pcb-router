---
name: route-board
description: Route a KiCad board with pcb-router - write its route.json with the user, run the router, read the result, explain what is still unconnected, and carry the FPGA pin swaps back. Use when the user asks to autoroute or route a KiCad board, escape a BGA, route a bus between two BGAs or FPGAs, swap FPGA pins to untangle a bus, or asks why nets are still unconnected after a pcb-router run.
---

# Route a board with pcb-router

pcb-router routes from a JSON intent config, `route.json`, kept next to the board. The router can't know
what is in the user's head and constraints files: which FPGA pins may move, which clocks need
clock-capable pins, which layers a bus may use. Your job is to get that from the user and their files,
write the config, run the router, and report honestly what it did and what is left.

The tools named here (`detect`, `plan`, `run`, ...) come from pcb-router's MCP server. If you don't have
them, the server isn't added yet: tell the user so and point them to "How to use it" in the README
(https://github.com/embeddedci-com/pcb-router#how-to-use-it), which has the line for their client. Don't
install anything yourself.

KiCad 10 must be installed. If a tool says KiCad was not found or is too old, tell the user that, with the
message; don't work around it.

## 1. Facts

- `detect` with the `.kicad_pcb`: BGAs (pitch, rings, FPGA family), each BGA's banks with pin functions
  and nets, the buses it found.
- `plan` with the board: a starter config. It is returned, not written.
- Read the resource `pcb-router://docs/config` before you change any key you haven't seen in the plan.

## 2. Intent (ask; don't guess)

Ask the user, and read their files when they point you to them (XDC or other pin constraints, the
schematic, notes):

- **Flexible pins.** `plan` marks every FPGA bank on a bus as flexible: the router may then move those
  nets to other pins of the bank. That changes the FPGA pinout. Confirm per group, list pins that must
  stay in `fixed` (configuration, clocks with a fixed source, pins wired elsewhere), and clock nets only
  on clock-capable pins (`allow`). If the user doesn't want swaps, remove `flexible`.
  With an XDC and the FPGA vendor's package file (AMD/Xilinx `<device><package>pkg.txt`; ask the user for
  it, or fetch it from AMD's package files page), call `fpga_swap_groups` (with the board, `write_to` the
  route.json) instead of writing the groups: it fixes clock inputs, transceiver, configuration and VREF
  pins and differential pairs, and gives a reason for each. Show the user the fixed pins and ask which
  other nets are timing-critical (`critical`).
- **Layers.** Which inner layers carry signals (never the planes) and which the bus prefers.
- **Parts that may move.** Small passives are nudged up to `move_max` (1.5 mm) when they block a net.
  Turning parts is off unless the user sets `"rotate": true`.

Then `write_config` with the path next to the board (`route.json`). It runs the check; fix every error
it returns and call it again. Show the user `explain_config`: the stages it will run.

## 3. Run

- `run` starts in the background. A small board takes minutes, a dense one up to an hour.
- Poll `run_status` every minute or two, not faster. Tell the user which stage it is in and KiCad's
  unconnected count after each round. `cancel_run` if the user asks.

## 4. Result

- `get_report`: its `summary` first. Always pass on, in your own words:
  - pin swaps: how many, on which part, and that `pin_map` / `assign.json` must go into the FPGA
    constraints and the schematic before ordering;
  - part moves (and turns);
  - KiCad's count of unconnected items, and that the router's own copper added no violations (or how
    many: `violations_ours`).
- For each net in `not_finished`: `explain_net` gives the reason and a picture of what is in the way.
  Look at the picture. Read the resource `pcb-router://docs/troubleshooting` once: it maps each reason
  (`congestion`, `copper`, `parts`, `sealed pad`, `pair crossover`, `enclosed`, the `plane:` ones) to the config keys to try, in order.
  Propose the first fix from it to the user, or say the net needs a hand route in KiCad. Use only keys
  that doc or `pcb-router://docs/config` names; don't invent any.
- `pin_map` for the swap table; offer to update the user's XDC from it.
- When the routed copy is at 0 and the user wants it in their project: follow section 7 of
  `pcb-router://docs/troubleshooting` (pin swaps and part changes into the schematic, the routing project's
  `.kicad_dru` and net classes, net names, then DRC with schematic parity and ERC on the real project against a
  baseline taken before the change). Work on a branch or backup, with KiCad closed.

## 5. Iterate

Change one thing at a time with `write_config`, then `run` again. A stage is reused when the board, its own
config and every earlier stage are unchanged, so a change to the finish rounds doesn't redo the bus, and a
change to the bus reruns everything after it. `stages` reruns only the named ones; `no_finish` stops after
the stages, to see quickly whether a bus closes.

When two runs in a row leave the same nets for the same reasons, settings are exhausted: change the board
(section 4 of `pcb-router://docs/troubleshooting`). That is a normal step, not a last resort:

- `diagnose` / `explain_net` say what blocks each net: a pad (move a part), loose tracks (rip and reroute),
  or no via spot (search for one near the pad, against all copper and against pads alone).
- `viaspot` finds free via spots near a stuck pad (`pads_only` for spots that ripping would free); `near`
  shows what is in a box (rule areas, a power entry's vias, parts on the other side) before you use it.
- Put what the config can say in the config (`moves`, `rip`, `zones`, `neckdown`); do the rest with the
  edit tools, each writing a new copy (never the input or a board KiCad has open): `add_via` (with a stub to
  its pad), `add_track`, `rip_drc` (what DRC names, or uuids from `near`), `move_part` (also flips),
  `swap_footprint`, `swap_pin`. Read their warnings: copper KiCad saved onto another net, a courtyard
  smaller than the pads, pins in different banks.
- A pin swap to an unused pin of the same bank: ask the user first; schematic, constraints and gateware
  must follow.
- After every change: KiCad DRC with zones refilled; keep it only if it adds no violation.
- When the board is at 0 and the user wants cleaner copper: `straighten` (or `finish.straighten` in the
  config for the next run) turns the router's stair-steps into straight and 45 degree pieces; it checks itself
  with KiCad's DRC. Ask before including locked tracks the user placed (`locked`).
- When the user wants the routed copy in their project: `sync` (ask first: it changes their project; KiCad
  closed). Run it with `dry_run` first and show the report: pin swaps, part changes, net class conflicts (the
  user's values are kept unless they choose `routed`). Pass `xdc` and, when you have it, `pinout` (the package
  file): the new constraints are checked against the package before anything is written. Afterwards relay its to-do: the FPGA tool's pin check,
  the gateware, the BOM. It fails when a check got worse than before: read the report's new problems.
- After any placement change (`move_part`, `swap_footprint`, `moves`): run `decap_check`, and put every
  decoupling cap that moved away from its power pin back before routing on.
- Route again on the changed board (for a scripted copy: a config with the copy as `board`, no `buses`,
  `"fanout": []`, `"planes": false`, so only the finish runs). Use `net_layers` when two nets fight over
  one corridor.
- When the open nets cluster in one area, list the parts there and look for the same function in a
  smaller package (a USON flash instead of a WSON, 0402 instead of 0603, SOT-523/723 instead of SOT-23,
  a 2016 oscillator instead of a 2520). Check stock and limits (capacity, voltage, current, thermal,
  assembly class); it is the user's call, and schematic, BOM and firmware/FPGA constraints must follow.
  Then `swap_footprint` (pads keep their nets; the clashing copper is ripped), place it where it frees the
  area, and run again.
- Keep a change list (markdown next to the board): what, where, why, DRC before and after, so the same
  changes can be made on the real board.

- Before using a free spot or moving a part there, check rule areas and keep-outs (card edge, no-via
  areas) and what sits there on other layers (a power entry's plane vias).
- When it is at 0: have the result checked independently (KiCad DRC, and the user or a second agent on
  the last pictures), then carry the change list over to the real board with KiCad closed, and every pin
  swap into the schematic, the pin constraints and the gateware.

The doc's section 3 explains the log lines (`plain pass ... (not kept)`, `with rips`) and how to stop or
move a long run.

Stop when a round of board changes closes nothing, or what is left needs the user (a large part's
placement, a plane split, a pin the gateware fixes). Report those nets as hand routes: reason, what is in
the way, the picture, what was tried.

## Rules

- The input board is never written; the result is `routed.kicad_pcb` in the output folder. Tell the user
  where it is, and that it is a draft: they review the copper and run their own DRC in KiCad.
- Don't promise a finished board. On dense boards a dozen or two items are left for a hand route; say
  which and why.
- Never change the input board or any board KiCad has open; board changes go on copies, are checked with
  KiCad's DRC and are written in the change list.
- A run overwrites `routed.kicad_pcb`: ask the user to close it in KiCad, and to copy it before editing by
  hand, before you run again.
- Plane layers never go into `layers`; a net that needs a plane split is the user's design change.
