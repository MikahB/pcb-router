# Writing the config with an LLM

The config is small and declarative, so an LLM (Claude Opus or similar) can write it, as long as it
gets the facts of the board and the intent of the designer. The tool provides the facts. The
designer provides the intent: the schematic, the FPGA pin plan, and what may not move.

## 1. Get the facts

```
pcb-router detect board.kicad_pcb --json facts.json
pcb-router plan board.kicad_pcb --inner In2.Cu,In5.Cu -o route.json
```

`facts.json` holds:

- the copper layers;
- per BGA: the pitch, signal pins per ring, and every I/O bank with each pin's number, pin function
  and current net;
- which other parts the BGA's nets reach;
- the buses found (pairs of parts with many shared nets, through series resistors).

`route.json` is the starter config made from the same facts.

For an FPGA with a constraints file, let the tool write the pin-swap groups instead of the model:

```
pcb-router fpga-groups --pinout xc7a35tcsg325pkg.txt --xdc pins.xdc --board board.kicad_pcb \
    --write route.json --report groups.md
```

It reads the vendor's package file (AMD/Xilinx `pkg.txt`) and the XDC and fixes clock inputs,
transceiver, configuration and VREF pins and differential pairs, with the reason for each in
`groups.md` ([config.md](config.md), "flexible pins from the XDC and the package file"). The model's job is
then to review `groups.md` with the designer and add what only they know: `--critical` for
timing-critical nets, and the bus layers. Intel and Lattice package files are not read yet: there the
model writes the groups as in step 2.

## 2. Ask

Give the model `facts.json`, the starter `route.json`, [config.md](config.md), and whatever
says what may not move: the XDC or pin plan, the FPGA datasheet's pin rules, notes from the
schematic. A prompt that works:

> You are writing the route config for pcb-router. The reference is config.md. The board facts are
> in facts.json and a starter config is route.json.
> 1. Keep the buses the starter found that are real buses (data/address/control between two
>    chips). Drop pairs that only share a few control lines.
> 2. If route.json has no flexible groups from `pcb-router fpga-groups` yet, for each FPGA bank a bus uses, make a flexible group. Mark as `fixed`:
>    - clock inputs (MRCC/SRCC pins carrying a clock);
>    - configuration and mode pins, and pins named in the notes below;
>    - pins whose net must stay for other reasons.
>    Put clock nets that may move under `allow` with the clock-capable pin pattern. Keep both halves
>    of differential pairs on P/N pins.
> 3. Leave I/O standards apart: one group per bank, never mix banks with different VCCO.
> 4. Bus layers: the inner signal layers next to a ground plane.
> 5. Under `finish`, set `"pairs": "auto"` if the board has differential pairs, and keep RF nets on the
>    layers the notes allow (`net_layers`).
> 6. List parts the notes say may move under `movable`.
> 7. Answer with the JSON only.
>
> Notes from the designer: ...

## 3. Check it

```
pcb-router check route.json      # errors: unknown parts/pins/layers, more nets than pins, unsatisfiable allow rules
pcb-router explain route.json    # what it turns into
pcb-router run route.json --jobs 12
```

Read `route-out/report.md` and look at the PNGs and the output board. Its "Not finished" section
says, per net, why it is still open and what to change in the config; give that section and its
pictures back to the model for the next version of the config. `route-out/assign.json` is the
new pin map. `pcb-router sync` carries it into the schematic and the constraints file (`--xdc`), and with
`--pinout` checks the new constraints against the package first; then run Vivado's pin check and your own
ERC/DRC.

## What to keep

Keep `route.json` with the board, in version control. It is the routing intent: re-run it after a
placement change instead of rerouting by hand. Everything under `route-out/` can be regenerated.
