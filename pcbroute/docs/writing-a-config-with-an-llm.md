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

## 2. Ask

Give the model `facts.json`, the starter `route.json`, [config.md](config.md), and whatever
says what may not move: the XDC or pin plan, the FPGA datasheet's pin rules, notes from the
schematic. A prompt that works:

> You are writing the route config for pcb-router. The reference is config.md. The board facts are
> in facts.json and a starter config is route.json.
> 1. Keep the buses the starter found that are real buses (data/address/control between two
>    chips). Drop pairs that only share a few control lines.
> 2. For each FPGA bank a bus uses, make a flexible group. Mark as `fixed`:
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
new pin map. Have the same model (or a script) carry it into the schematic and the constraints file,
then run your own ERC/DRC.

## What to keep

Keep `route.json` with the board, in version control. It is the routing intent: re-run it after a
placement change instead of rerouting by hand. Everything under `route-out/` can be regenerated.
