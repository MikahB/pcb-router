# Example: an FPGA and a converter

A generated 8-layer board to try pcb-router on before your own: an Artix-7 in a 0.8 mm BGA (U1), a
144-ball converter (U2), decoupling capacitors, a connector, and a 20-net bus between U1 and U2. The
nets are synthetic (made by `bench/make_board.py`, `easy` variant, 20 bus nets); nothing is routed yet.

```
cd examples/fpga-adc
pcb-router detect board.kicad_pcb     # the BGAs, banks and the bus it finds
pcb-router check route.json
pcb-router explain route.json         # the stages it will run
pcb-router run route.json             # about 15 minutes; writes route-out/
```

`route.json` routes the bus on In2/In5, lets bank 34 of the FPGA swap pins (clock nets only on
clock-capable pins), fans out both BGAs, puts the power balls on their planes, and finishes the rest
in three rounds with KiCad's DRC in between.

What to expect (pcb-router 0.1.0a1 from PyPI, KiCad 10.0.8, macOS, 14 cores, about 15 minutes; fewer cores take
longer): 158 unconnected items before, a few after (2 in our last run: a PCIe net walled in at the FPGA and a
power pad; the diagnosis says why), and no KiCad violation from the copper the router added. The bus stage swaps most of the 20 bus nets inside bank 34: the end of the run says so.
The silkscreen and thermal-relief warnings in the report were on the board before. `route-out/report.md` has the numbers per stage and round,
`route-out/routed.kicad_pcb` the result, `route-out/assign.json` the pin swaps to carry back to the
FPGA constraints.

`tests/test_example.py` runs this end to end when `PCB_ROUTER_E2E=1` is set and KiCad is found.

The footprints and symbols come from KiCad's libraries (CC-BY-SA 4.0, with an exception that lets
you use them in your own designs without that licence applying to the design).
