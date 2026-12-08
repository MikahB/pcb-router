# More boards for the regression suite

Boards checked (2026-12) but not added yet. Commits are pinned; licences were read from the LICENSE / README at
that commit. Sizes: copper layers, nets in the net table, segments + arcs of the original routing. "K4" / "K5" are
the old KiCad file formats (KiCad 10 reads them). See [README.md](README.md#adding-a-board) to add one.

## In the suite

| case | board | why |
|---|---|---|
| `rp2040-min` | Sleepdealr/RP2040-designguide, MIT | small 2-layer MCU, USB FS pair |
| `dual-analog-in` | Tinkerforge industrial-dual-analog-in-v2-bricklet, CERN-OHL-1.1 | AGND / DGND split, isolated ADC |
| `esp32-poe` | OLIMEX/ESP32-POE rev M2, Apache-2.0 | 4 layers, Ethernet PHY and pairs, PoE |
| `catsniffer` | ElectronicCats/CatSniffer, CERN-OHL-1.2 | RF: CC1352P + SX1262, SMA |
| `vesc4` | vedderb/bldc-hardware BLDC_4, CC-BY-SA-4.0 | wide power traces, K4 format (project made from its net classes) |

## Next candidates

| board | file @ commit | format, Cu, nets, seg | licence | for |
|---|---|---|---|---|
| tinyfpga/TinyFPGA-BX | board/TinyFPGA-BX.kicad_pcb @ 27c97a36958cb65ee7529a5410650d07b9a1a3d2 | K4, 4 | CERN-OHL-1.2 | iCE40 0.4 mm BGA-81. Tried: `kicad-cli pcb drc --refill-zones` (KiCad 10.0.8) hangs on it, also after `pcb upgrade`; without the refill it loads |
| GlasgowEmbedded/glasgow revC3 | hardware/boards/glasgow/revC3/glasgow.kicad_pcb @ f18dfa285658c4acc26cb5654ca1e2015a45a857 | K7, 4, 252, 4715 | 0BSD OR Apache-2.0 (docs/manual/src/license.rst) | USB HS + iCE40 BGA-121 at 0.8 mm: modern-format FPGA case |
| GreatScottGadgets/hackrf, HackRF One | hardware/hackrf-one/hackrf-one.kicad_pcb @ 6166455ade2685559d2472e8ec8e178f5279bd14 | K6, 4, 380, 3817 | CERN-OHL-P-2.0 (hardware/hackrf-one/LICENSE) | RF transceiver + ADC/DAC; a `large` case |
| GreatScottGadgets/hackrf, LNA915 | hardware/LNA915/LNA915.kicad_pcb @ same | K5, 4, 18, 124 | GPL-2.0 (repo) | tiny RF smoke test |
| emard/ulx3s | ulx3s.kicad_pcb @ 6a92cec6b177191c5b0f80e260013a1f8ec147dd | K7, 4, 330, 4811 | MIT-style (LICENSE.md; logos on top silk stay) | ECP5 CABGA-381 + SDRAM |
| GreatScottGadgets/cynthion-hardware | cynthion.kicad_pcb @ babfb2332e1cb94ea850381e27483d200ad8a1c9 | K7, 6, 376, 3622 | CERN-OHL-P-2.0 | 3 USB HS PHYs + ECP5, 6 layers; `large` |
| orangecrab-fpga/orangecrab-hardware r0.2.1 | hardware/orangecrab_r0.2.1/OrangeCrab.kicad_pcb @ c511d569fe2af39467041f888bc231020f40c6ac | K5, 6, 171, 7280 | CERN-OHL-1.2 | ECP5 + DDR3, length-matched memory bus |
| fossasia/pslab-hardware (branch pslab-v6) | schematics/PSLab.kicad_pcb @ c9d668747cf6cb6dd6fb204b8ea2e61044dfdfcc | K7, 4, 174, 1922 | Apache-2.0 | 4-layer mixed signal, VDDA zone |
| Tinkerforge/energy-monitor-bricklet | hardware/energy-monitor.kicad_pcb @ 6f1c1f1716ef27c66578af7e2835b0a1a7bb8f4f | K5, 2, 40, 218 | CERN-OHL-1.1 | small metering ADC, AGND / GND |
| mjbots/moteus c1 | hw/c1/moteus_c1.kicad_pcb @ dfd74db65ce33b8e8a7bd9c37afc32e2ed7a1fe5 | K7, 4, 101, 1099 | Apache-2.0 | motor driver, current in zones |
| LibreSolar/mppt-2420-hc | kicad/mppt-2420-hc.kicad_pcb @ b1c11fee826d40b0465eae3dd58a15a336be2d7c | K5, 4, 100, 1263 | CERN-OHL-W-2.0 (LICENCE; README says 1.2) | 20 A buck; copper layers renamed Top / GND / 3V3 / Bottom (parser edge case) |
| LibreSolar/bms-8s50-ic | kicad/bms-8s50-ic.kicad_pcb @ 3904858673206ee54baeda014a3e92408ab6a3ef | K5, 2, 145, - | CC-BY-SA-4.0 | BMS, many 0.5 mm traces |
| Hydra-Designs/project-hydra-meshtastic-pcb | meshtastic-diy.kicad_pcb @ 3ff34b532b74792a773c70989041756519516835 | K5, 2, 54, - | GPL-3.0 | LoRa module + U.FL, 2 layers |
| KiCad demos (kicad-source-mirror) | demos/pic_programmer, demos/interf_u, demos/multichannel @ 3092c2044b072bde66177b201cbef450cdc84d42 | K9-K10, 2 | GPL-3.0 | current file format; multichannel has an unrouted copy beside it |
| owntech-foundation/Twist (TWIST-V1.4.X) | KiCAD_files/Power.kicad_pcb @ fe20e5fe597c8216f677efba746d5093a073e1ff | K8, 6, 213, - | CERN-OHL-S | power, PGND / DGND split; heavy |

Avoid: KiCad's `demos/stickhub` (CC-BY-NC-SA-4.0: non-commercial only), `gregdavill/ButterStick` (6 layers,
17k segments: too slow for now).

## Our own boards

The private boards are cases in a folder outside this repository (see README, "Private boards"); they are not
listed here.
