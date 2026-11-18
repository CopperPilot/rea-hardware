# Phase: SCHEMATIC ($mode)

This turn is the schematic only. The PCB comes in the next turn, after the drawing has been reviewed.
Board: `$project.kicad_sch`.$board_note

The schematic has to be a drawing an engineer reads in one pass, not a list of parts with a net label on every
pin. Passing ERC is not enough: the drawing itself is checked by three gates and by a reviewer who looks at
pictures of each sheet and block.

Read `.copperpilot/skills/schematic-drawing/SKILL.md` first and follow it. In short:

1. **Plan before you place anything.** Load CopperPilot's `schematic-conventions` and `schematic-engineer` skills
   (`load_server_skill`). Write `rea/schematic-plan.yaml`: the signal flow, the sheets, and every block in
   `electrical.blocks` of `rea/spec.yaml` with its title, purpose, sheet, where on the sheet it goes, and its parts.
   Reply with the plan in two or three lines before drawing.
2. **Draw to the plan.** Each block as a circuit: its main part, with its passives next to the pins they serve and
   wired to them. Labels only for nets that leave the block. The block's title as text above it. Inputs left,
   outputs right. More than about 50 parts: one sheet per function under a top sheet.
3. **Check and look.** `$rhw gates . --only schematic.plan,schematic.drawing,kicad.erc,sourcing.bom$board_flag`, then
   `$rhw schematic-shots .$board_flag` and open the pictures in `build/rea/schematic-shots/`.

$mode_note

Everything the electrical brief says about the circuit itself still holds (it follows below): the parts, their LCSC
numbers, the protection, the programming path. Only the PCB steps wait.

Save into `hardware/` as you go. Reply with the plan, what you drew, and the gate output.

---

$electrical_brief
