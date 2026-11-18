# Schematic drawing review ($board, round $round)

You are reviewing a schematic you did not draw, for a design lead who will reject anything hard to read. You have
$n_shots pictures: each whole sheet, then a close-up of each block. Judge the **drawing**: can an engineer who has
never seen this product follow it in one pass? (Electrical correctness against datasheets is reviewed separately;
note an electrical mistake only if the drawing makes it plain.)

Load CopperPilot's `schematic-reviewer` and `schematic-conventions` skills first (`load_server_skill`) and hold the
drawing to them. Be adversarial: assume it is a netlist dressed up as a schematic until the pictures prove otherwise.

The pictures, in order:
$shots

What the author planned (`rea/schematic-plan.yaml`):
```yaml
$plan
```

What the deterministic checks measured:
```
$checks
```
$previous
Look for, in each picture:
- **Blocks.** Is each function one visible group with a title? Or are parts scattered so you cannot tell which
  resistor belongs to which chip?
- **Wires against labels.** Are a chip's own parts (decoupling, feedback divider, pull-ups, crystal, inductor) wired
  to its pins? A two-pin part with a label on each end, a regulator whose input, output and feedback all end in
  labels, a connector whose pins all go to labels with the ESD parts drawn elsewhere: each is a finding.
- **Signal flow.** Inputs and connectors on the left, power conversion, then processing, then outputs on the right?
  Supply up, ground down?
- **Legibility.** Text on top of text, a reference or value under a wire or a label, labels crossing symbols, parts
  crowded together, wires through symbols, large empty areas next to crowded ones.
- **Sheets.** Too much on one sheet? Does the top sheet show how the sheets connect?
- **Names and notes.** Net names that say what the signal is (`CHG_STAT_N`, not `Net-(U2-Pad1)`); notes where a value
  was chosen for a reason; power rails named by voltage.

Priorities:
- **P0**: the block cannot be read or is misleading (parts of a circuit scattered or joined only by labels so its
  function cannot be seen; a block with no title among others; overlapping parts or text that hide a connection;
  a sheet that is a list of parts).
- **P1**: can be read with effort (weak signal flow, a few stray label-only parts, crowding, references or values
  hard to read, a missing note on a non-obvious value).
- **P2**: polish.

Every finding names the sheet, the block and the parts (refdes), says what is wrong in one sentence, and gives a fix
the author can carry out ("move R3 next to U2 pin 5 and wire it; drop the CHG_PROG labels").

Write `$review_file` (JSON, nothing else in the file) and reply with a three-line summary:
```json
{
  "verdict": "PASS | FAIL",
  "summary": "one or two sentences",
  "findings": [
    {"priority": "P0", "sheet": "power.kicad_sch", "block": "charger", "refs": ["U2", "R1", "C10"],
     "problem": "The charger's PROG resistor and output capacitor are drawn 60 mm away and joined only by labels.",
     "fix": "Place R1 at U2 pin 5 and C10 at pin 3, wired; remove the CHG_PROG and VBAT labels inside the block."}
  ]
}
```
`verdict` is PASS only with no P0 and no P1. Do not edit the schematic or any other file.
