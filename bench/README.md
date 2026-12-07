# Benchmarks: generated test boards

`make_board.py` generates a board modelled on a dense FPGA + converter card, so the router can be
measured on something realistic without a private design:

- **U1**, an Artix-7 in CSG325 (0.8 mm), with the real pinout from KiCad's symbol library (XC7A50T by
  default; `fpga` picks another CSG325 part, they share one pinout), near the edge connector. PCIe pairs run from the connector to its transceivers.
- **U2**, a 144-ball 0.8 mm converter BGA (synthetic pinout: two 12-bit data ports, LVDS clock and frame
  pairs, SPI and control pins) at the far end: a parallel bus to U1
  bank 34 (bank 15 too when the bus is wider), RF pairs to baluns, loop pairs to caps on the bottom.
- Bottom-side decaps under both BGAs, peripherals in the corridor between them (SPI flash on the
  configuration pins, a radio QFN, an oscillator, regulators, LEDs, a fan switch, JTAG pads), and
  filler parts.
- 8 layers S-G-S-G-P-S-G-S (or 6), with split power planes under the BGAs.

It writes `board.kicad_pcb`, `board.kicad_pro` (netclasses and rules) and a `route.json` that uses
only defaults: no tuning for the board. Every knob is a parameter (`DEFAULTS` in the script).

```
python bench/make_board.py out/base --set n_bus=60 --set layers=6
python bench/run.py out --list                      # the variants
python bench/run.py out --only base,dense --jobs 12 # generate, route, tabulate
```

`run.py` writes `out/results.md` (and `results.json` with everything) in two tables. Each variant's
routed board and report are in `out/<variant>/route-out/`; `run.py out --retable` rewrites the tables
from the logs without routing.

Main table, per variant:

- unconnected items before and after (KiCad DRC, zones refilled);
- **power pads off their plane**: before routing / after the `planes` stage / at the end. A power pad is
  a pad in a KiCad unconnected item whose net matches the router's power patterns
  (`^GND$`, `^/?[AD]?GND`, `^\+`, `^/?V(CC|DD)`). "After planes" applies only `planes.json` to the
  input board (`out/<variant>/planes-only/`) and runs the DRC on it; `-` when there is no planes stage;
- new KiCad DRC violations (zone-fill and silkscreen notes left out). When `report.json` has a DRC
  attribution (`drc_attribution`: ours vs pre-existing), only ours are listed, with the pre-existing count;
- failed nets per stage, why nets are left (the diagnosis), minutes, and peak memory in MB: the largest
  single process (`wait4` rusage), and the whole process tree when `psutil` is installed.

Detail table: what each stage did (nets/failed/overlaps/vias), the planes stage's `fanout: N of M pads`,
escape failures (distinct `no reserve escape` / `no escape for slot` / `no escape for <pad>` lines per
stage, summed: every scenario prints them again), nets that `cannot route even alone`, exact-check
violations written to the board (the combined `stages` check plus each finish round), passes and
seconds per pass per stage (from the scenario logs' `iter` lines: most passes of any scenario, median
s/pass), and the DRC attribution.

Variants for the roadmap's measurements ([ROADMAP.md](../ROADMAP.md)):

| variant | what | for |
|---|---|---|
| `planes_off` | `"planes": false` in route.json | control for the plane-via planner |
| `split_planes` | an island for every +1V8 / +1V2 / +3V3 ball cluster under U1, one per ball where a cluster holds another rail's ball | plane vias with split planes |
| `rail_names` | rails named VCCINT, VCCO_34, MGTAVTT, VCC3V3, AVDD_1V1, DVDD_1V1; U2's ground AGND with its own islands on the ground layers | power-net classification (MGTAVTT and *VDD_1V1 match no pattern: only their plane zones make them power; the bench's power count misses them on purpose) |
| `pairs_series` | 2 PCIe lanes, TX and RX pairs each through AC-coupling caps | pairs through series parts |
| `big` | 60 bus nets as two buses: data (DA/DB) on bank 34, the rest on bank 15 | run time, seconds per pass, memory |
| `hotspots` | the hotspots of a dense edge-card board, see below | a few nets left in known clusters, for hotspot work |

### `hotspots`

The base board finishes, or nearly, and says little about where the router is weak. `hotspots` turns on
generator knobs (all off by default) that copy the places a dense 8-layer edge-card board is left unconnected:

- `flash=edge`: the SPI flash (USON-8, bottom) in the 3 mm strip between U1's config balls and the right
  edge. `flash_series=3`: CCLK, D0 and D1 go through 0201 series resistors on the bottom just outside U1's
  last ball column; `strip_vias=6`: a picket of plane vias (GND / +3V3 / +1V8, 0.9 mm apart) between them
  and the flash. CCLK starts deep inside the ball field.
- `rf_fence`: an RF pair (`RF_P5D_*`, netclass `RF_INNER`) on U2's inner balls F10 / F11, ringed by
  +1V1_D and GND balls; GND vias on its upper via sites, 0402-size caps on the bottom over the lower ones,
  bias inductors and caps beyond U2's edge and a picket of GND vias with one gap before its balun (T6, bottom).
- `ldos=2`: LDOs with their own islands on the power layer: +1V5 for U2's IF balls (an island per ball, to
  join to the LDO's) and +2V5 for the radio.
- `jtag_header`: a THT 1.27 mm 2x5 JTAG header and a row of THT test points between U1 and the connector,
  and a second oscillator in the corner whose clock (`CLK_REF`, a fixed bank-14 clock pin at U1's bottom right)
  has to pass them and the PCIe pairs.
- `outline=card`: chamfered corners, a half-moon notch at the far end and a key notch beside the connector.
- More decaps under the BGAs (`decaps_u1=60`, `decaps_u2=30`) and one LED.

```
python bench/run.py out --only hotspots --jobs 6
```

`make_board.py` and `kicad_build.py` need KiCad 10 (`KICAD_PYTHON`, `KICAD_SYMBOLS`,
`KICAD_FOOTPRINTS` if it is not where macOS puts it). Parts whose spot is taken are nudged or left
out; the count is in the table.
