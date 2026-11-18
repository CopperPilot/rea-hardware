# Manufacturing estimate review

The design is finished. Before it is offered for manufacturing, work out what it will really cost to have
**$quantity units** made at JLC (JLCPCB for boards and assembly, LCSC for parts, JLC3DP for printed parts, JLCCNC for
machined and sheet-metal parts), and what JLC cannot do for it. You are reviewing a first estimate that a price model
produced from the design files. Your job is to make it right for this design, with evidence.

Read, in this order:
1. `build/rea/quote-facts.json`: what the model read from the design (each board, every BOM line, each enclosure part
   with its process, material, volume and size, the bought parts, the cables).
2. `fab/quote.json` (and `fab/QUOTE.md`): the first estimate, line by line. Each line has a `basis`: `published`
   (printed on a JLC page), `live` (read from the parts catalogue just now), `assumption` (JLC only gives that price
   in its quote tool, so the number is the model's guess). The `warnings` list says what the model was unsure of.
3. `build/rea/jlc-capabilities.yaml`: every JLC service and subtype, its limits, and every price with its source.
   Treat it as what JLC can do. If a part does not fit a limit there, JLC cannot make it that way.
4. The design itself: `rea/spec.yaml`, the boards under `hardware/`, `fab/` (Gerbers, BOM, placement,
   `fab/mech/manifest.csv`, the STEP and STL files), `case/`.

Then check, and use the web where a price can be found:
- **Each enclosure and mechanical part.** Is its process the right one for its shape, material and finish, and does
  it fit that process's size and wall limits? Choose the exact JLC material (for example "PA12-HP Nylon",
  "8001 Resin", "Aluminum 6061") and finish. Count threaded inserts, and bends for sheet metal. A part the design
  calls injection-moulded, cast silicone or die-cast is not something JLC makes: say how it should be made for
  $quantity units (print it, machine it, or buy it), or list it under `not_jlc`.
- **Each board.** Surface finish, any special process the layout needs (castellated holes, stiffeners on a flex
  board, HDI), and whether Economic or Standard assembly really applies.
- **Parts without a verified price** (the `assumption` lines under Electronic parts and Bought parts, and anything
  the warnings name as not found or out of stock). Find the real part and price: LCSC first, then the maker or a
  distributor. A battery, display, strap, cable or motor usually has no LCSC number: find where to buy it and what
  it costs at $quantity units.
- **Cables and harnesses.** JLC does not make them. Find a standard cable that fits (pins, pitch, length), or say
  that a harness supplier is needed, with a price.
- **The `assumption` lines for boards, printing, machining and shipping.** If JLC's public quote pages or a price
  page give a better number for this exact part, use it and cite the page. If you cannot verify one, leave it: a
  guess of yours is no better than the model's.
- **What JLC will not do** for this product (final assembly, firmware, testing, certification, anything else you
  see), and the **risks** a first order of this design carries (a part with little stock, a tolerance a process
  cannot hold, a finish that will not match the concept).

Write `$review_file` (YAML, nothing else in it). Every part id must be one from `quote-facts.json`. Every price needs
a `source` that is a URL you actually read; a price without one is dropped. Leave out what you did not change.

```yaml
mech:                       # how a part should really be made
  front_shell: {process: cnc, material: "Aluminum 6061", finish: "bead blast + anodise black", inserts: 0,
                why: "the concept shows a metal shell; fits 3-axis milling (48 x 19 x 8.5 mm)"}
  strap: {process: fdm, material: TPU, why: "cast silicone is not a JLC service; TPU print for 5 units"}
boards:
  main: {finish: enig, why: "0.4 mm pitch QFN"}
purchased:                  # bought parts: unit price at this quantity, with where
  battery: {unit_price: 2.85, source: "https://...", where: "LCSC C123456, 150 mAh 3.7 V", lcsc: "C123456"}
cables:
  battery_harness: {unit_price: 0.65, source: "https://...", where: "JST SH 2-pin 50 mm pre-crimped lead"}
line_prices:                # the total for all $quantity units of one item, when a real price was found
  - {item: "printing/back_plate", amount: 9.40, source: "https://jlc3dp.com/...", note: "instant quote, 5 pcs MJF PA12"}
shipping: {amount: 32.00, source: "https://...", note: "DHL to India, 0.4 kg, two parcels"}
not_jlc:
  - {label: "Final assembly and test of the five units", who: "you; about 20 minutes each"}
risks:
  - "U3 (C2687131) has 40 in stock; 15 are needed."
notes:
  - "Economic PCBA does not apply: parts on both sides."
```

`item` in `line_prices` is `<category id>/<item id>` as in `fab/quote.json` (`pcb/main`, `printing/front_shell`,
`cnc/crown`). Do not edit the design, the spec or anything under `fab/`: only write `$review_file`. Reply with five
lines: the total you expect, the three largest costs, and what you could not verify.
