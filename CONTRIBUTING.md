# Contributing

Bug reports with the `route-out/logs/` of the run, and pull requests, are welcome. `make test` runs the
unit tests (no KiCad needed); keep them green.

## Adding a vendor or family to the pin-name library

pcb-router reads what a pin does from its **pin function**: the pin name in the KiCad symbol (for
example `IO_L12P_T1_MRCC_34`). One JSON file per vendor or family in `pcbroute/library/` says how to
read those names. To add one:

1. Copy an existing file (`xilinx.json` for names with the bank in them, `lattice-ecp5.json` for
   names without) to `pcbroute/library/<vendor>-<family>.json`.
2. Fill in, checked against the symbols people use (KiCad's own `FPGA_*.kicad_sym` first, else the
   vendor's pinout file):

   | key | what |
   |---|---|
   | `name` | unique id, lower case, e.g. `gowin-gw1n` |
   | `vendor`, `families` | for people |
   | `source` | where you checked the names: the symbol library or the document and its version |
   | `detect` | regex that matches I/O pin names of this family and of no other in the library |
   | `bank` | regex whose **group 1** is the I/O bank (pins of one bank share one VCCIO), or `null` when the name has no bank |
   | `clock` | regex of clock-capable pins, or `null` |
   | `power` | regexes of the power and ground pin names (their nets go to planes). Leave out analog inputs and references (`VP`, `VN`, `VREF`) |
   | `notes` | what a user must know: banks that share a side, pins that are special |
   | `footprints` | optional: `{"match": <regex on the footprint id>, "pitch": mm, "escape": {"via_in_pad", "dogbone", "min_ring"}}` for known BGA packages |

3. Add a line of real pin names to `SAMPLES` in `tests/test_library.py`; the tests check that every
   file validates (`pcbroute/schema/library.schema.json`), that your family is recognised from its
   names, and that no other family claims them.
4. `make test`, then a pull request. Say in it which symbols or documents you checked.

For a board that just needs to work today, no file is needed: put `"pins": {"bank": "...", "clock": "..."}`
in `route.json`, or keep your own files in `~/.config/pcb-router/library/` (or `$PCB_ROUTER_LIBRARY`).

Gowin, Microchip PolarFire / IGLOO and Intel Cyclone / Agilex are not in KiCad's symbol library, so
they are not in ours yet: contributions with a checked source are welcome.

## Private data

The repository is public. No board files, net lists, logs or names from private designs in code, docs,
tests or commit messages; the benchmark boards (`bench/`) exist so that problems can be shown without them.
