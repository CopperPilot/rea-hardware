---
required_inputs: [a routed KiCad board (hardware/<board>.kicad_pcb) whose rea/spec.yaml declares electrical.high_speed groups (DDR byte lanes, CA groups, P/N pairs)]
artifact_outputs: [the board with serpentines added in place, build/rea/tune-<board>.json (per-net need, added length, status), build/rea/<board>.pre-tune.kicad_pcb (the board before tuning)]
---

# Skill: length-tune

## Objective
Match lengths on a routed board: bring every DQ/DM of a DDR byte lane to its DQS pair, CA/CS/CKE to CK, the two legs
of each P/N pair to each other, and length-matched groups to their longest net, by adding serpentines. The targets
are computed by the same code as the `board.ddr` and `board.high_speed` gates, so a net the tool reports as tuned is
one the gate will accept.

## What it does
- Reads each net's delay (ps, from the board stackup and vias) or length (mm), and what it is missing.
- Adds one-sided serpentine bumps on that net's own straight runs, longest first, outside BGA ball fields, inside the
  board, clear of every other net's copper; bump pitch is at least 4 track widths. Each bump adds exactly twice its
  height, so the added length is exact.
- Runs KiCad DRC on the result and puts back, exactly as it was, any net whose serpentine shows up in a new DRC
  violation. A copy of the board before tuning is kept.

## How to use it
- See what each net needs and where it fits, without editing: `./tune.sh hardware/<board>.kicad_pcb --dry-run`
- Tune: `./tune.sh hardware/<board>.kicad_pcb` (add `--nets 'DDR_CH0_DQ*_A'` to limit it, `--board <id>` on a
  multi-board build, `--json` for the full report).
- Then run the gates as usual.

## Reading the result
- `tuned`: the net now meets its target.
- `partial`: it got part of what it needed; the rest had no room on its runs.
- `no_room`: no straight run outside the BGA fields has space beside it. Such a net needs space made for it: a
  longer straight run between the packages, a neighbour moved, a different layer, or the memory placed further from
  the SoC. After that, run the tool again.
- `rolled_back`: its serpentine caused a DRC error and was undone.

The tool can be run again after any change; it only adds what is still missing.
