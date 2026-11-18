---
required_inputs: [rea/spec.yaml (electrical.blocks), the board's KiCad schematic under hardware/]
artifact_outputs: [rea/schematic-plan.yaml (the block plan), a schematic drawn to it, build/rea/schematic-shots/ (pictures of each sheet and block)]
---

# Skill: schematic-drawing

## Objective
A schematic that an engineer reads in one pass: blocks they can name, signals flowing left to right, parts wired to
the pins they serve. Not a parts list with a net label on every pin. ERC passing is not the bar; three gates and a
reviewer who looks at pictures of the sheets are.

CopperPilot's own skills hold the drafting rules. Load them before you plan (`load_server_skill`):
- `schematic-conventions`: signal flow, grouping, when a wire and when a label, naming, hierarchy.
- `schematic-engineer`: what each block needs to be complete (protection, decoupling, pull-ups, test points).

## Step 1: plan before placing a symbol
Write `rea/schematic-plan.yaml`. Decide the blocks, what each is for, which sheet it is on and where on that sheet.
Then draw to it. Keep the plan true: when the drawing changes, change the plan.

```yaml
signal_flow: "USB-C and battery in on the left, charger and power path, regulators in the middle, processor, then sensors and outputs on the right"
sheets:
  - {file: band.kicad_sch, title: "Top level", shows: "the sheets below and the rails and buses between them"}
  - {file: power.kicad_sch, title: "Power"}
  - {file: mcu.kicad_sch, title: "Processor and radio"}
blocks:
  - id: usb_input
    title: "USB-C INPUT"          # written as text above the block on the sheet, exactly like this
    purpose: "5 V in, CC pull-downs, ESD on VBUS and data"
    sheet: power.kicad_sch
    area: "top left"              # where on the sheet
    refs: [J1, R1, R2, D4, D5]    # every part of the block; every part on the board is in exactly one block
    in: [VBUS_RAW]
    out: [VBUS, USB_DP, USB_DN]
  - id: charger
    title: "LI-ION CHARGER"
    ...
```
A product with several boards keeps one plan per board in the same file: `boards: {main: {signal_flow, sheets, blocks}, <id>: {...}}`.

## Step 2: draw each block as a circuit
- The main part of the block in the middle; its resistors, capacitors, diodes and crystals next to the pins they
  serve, **joined to those pins with wires**. A decoupling capacitor sits on the supply wire of the pin it decouples.
- Inputs on the left, outputs on the right, supply rails pointing up, ground down.
- A **net label is for a net that leaves the block** (to another block, another sheet) or would cross the sheet.
  Inside a block, use wires. A resistor with a label on each end and nothing else near it tells the reader nothing.
- A processor's I/O pins may end in labels; the parts that belong to it (crystal, decoupling, reset, boot straps,
  programming header) are wired to it.
- Write the block's title as text above it (the same words as `title` in the plan). Add a note where a value was
  chosen for a reason ("R3 = 12 k: 83 mA charge current for the 85 mAh cell").
- Leave space between blocks; no part, label or reference text on top of another.
- More than about 50 parts: one sheet per function (power, processor, sensors, connectors) and a top sheet that shows
  the sheets and what runs between them. Hierarchical labels and sheet pins carry the nets across.
- Redrawing an existing schematic must not change the netlist: same parts, same nets. After moving parts between
  sheets, update the PCB from the schematic (re-link footprints by reference) and check `kicad.drc` parity.

## Step 3: check, then look at it
```
{rhw} gates . --only schematic.plan,schematic.drawing,kicad.erc
{rhw} schematic-shots .            # pictures of every sheet and block in build/rea/schematic-shots/
```
- `schematic.plan`: the plan exists, every part is in one block, each block sits in its own area under its title.
- `schematic.drawing`: at most 25 % of parts drawn alone (no wire to any other part), at least 15 % of connected pins
  wired to another part, at most 50 parts on a sheet, text on every sheet.
- Open the pictures and read them as a stranger would. Fix what you would not accept from a colleague.

After this, a reviewer who has not seen your work looks at the same pictures and files findings as P0 (cannot be
read or is misleading), P1 (hard to follow) and P2 (polish). P0 and P1 come back to you to fix (`schematic.review`).
