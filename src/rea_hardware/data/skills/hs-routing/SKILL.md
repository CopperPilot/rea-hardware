---
required_inputs: [a placed KiCad board (hardware/<board>.kicad_pcb) whose rea/spec.yaml declares electrical.high_speed groups]
artifact_outputs: [rea/routing-plan.yaml (the plan, its steps marked done), the routed board in place]
---

# Skill: hs-routing — route a board the way a senior layout engineer does

Autorouted high-speed copper is easy to recognise. It has staircases, diagonals wandering across the BGA, the two
halves of a pair on different layers, a byte lane spread over four layers, and serpentines bolted onto a track that
already wanders. Reviewers reject it, and it fails `board.route_quality`.

An engineer works to a plan instead. The pickiest nets go in first, while the channels are free. Tuning comes last,
once nothing moves any more. The autorouter only gets the slow nets, and only after the critical ones are locked.
This skill is that plan, step by step, with the tools that do each step.

The rules below come from these sources:
- Johnson & Graham, *High-Speed Digital Design*;
- Bogatin, *Signal and Power Integrity — Simplified*;
- Ritchey, *Right the First Time*;
- Ott, *EMC Engineering*;
- TI's LPDDR4 layout guides (SPRAD66B/SPRAD06) and BGA escape note (SLDA021B);
- NXP's i.MX 8M hardware developer guides.

Where the sources disagree, the stricter value is used. A rule in the SoC's own design guide wins over all of them.

## The order (never skip ahead; mark each step `done: true` in `rea/routing-plan.yaml` when its exit holds)

| Step | Do | Exit criteria |
|---|---|---|
| **plan** | Run `{rhw} escape hardware/<board>.kicad_pcb`, then `{rhw} routing-plan hardware/<board>.kicad_pcb --write`. Read both, then edit the plan. | `escape` reports no PROBLEM, or you fixed it (placement, ball assignment, a rule the fab allows) or wrote it to `rea/blockers.md`. Every group has its layer and the reason for it. |
| **planes** | Put a zone on every plane layer of the stackup: GND under the SoC, DRAM and fast interfaces, and power as pours on a plane layer or a signal layer away from DDR. | `board.routing_plan` sees the planes. No split under any high-speed path. |
| **fanout** | Run `{rhw} fanout hardware/<board>.kicad_pcb U1,U2 --style auto` for the SoC first, then the DRAM. Move any bottom-side part whose pads sit on the fan-out grid. | Every power, ground and inner signal ball has its via in a regular pattern. Nothing is skipped (or the skipped balls have a plan). DRC is clean. |
| **critical** | Run `{rhw} hs-route hardware/<board>.kicad_pcb`, which routes the plan's groups in order. Fix what it reports and run it again. | Every high-speed net is connected. `board.route_quality` has no errors. **No tuning yet.** |
| **tune** | Use the `length-tune` skill (`.copperpilot/skills/length-tune/`). | `board.high_speed` and `board.ddr` lengths and skews pass. |
| **rest** | Run `{rhw} route hardware/<board>.kicad_pcb`. FreeRouting leaves the HS_* classes alone. Finish what it lists by hand. | 0 unconnected items. |
| **pours** | Refill the zones. Add GND stitching vias beside every high-speed layer change (within 1.3 mm) and every 5-10 mm on outer pours. | DRC is clean after the refill. |
| **review** | Run `{rhw} gates . --only board.route_quality,board.routing_plan,board.high_speed,board.ddr,kicad.drc`. | All of them pass. |

The pipeline enforces this order. Until `tune` is done, it does not autoroute a board with high-speed groups.
`board.routing_plan` fails if a step is marked done before the steps above it, or if a group's copper is off its
planned layers. `board.route_quality` fails geometry an engineer would not draw.

## 1. Plan: stackup roles and layer assignment

- **Reference planes.** A high-speed track runs on a layer next to a solid ground plane, and its return current
  flows in that plane right under it. Never reference only a power plane (NXP). Never cross a split or a void.
- **Six layers, S-G-S-S-G-S** (F.Cu, In1 GND, In2, In3, In4 GND or power, B.Cu):
  - In2 is the main DDR layer, over In1 GND.
  - F.Cu takes the BGA breakout and short DDR runs, and is the layer for HDMI and USB (microstrip over In1).
  - In3 carries DDR only if In4 is GND.
  - In2 and In3 are broadside-coupled: route them at right angles to each other (In2 mostly X, In3 mostly Y),
    and never run two different high-speed nets on top of each other for more than 5 mm.
- **DDR (LPDDR4/4X):**
  - A whole byte lane goes on one layer with its DQS pair: DQ0-7, DM and DQS_P/N.
  - Clock and command (CK, CA, CS, CKE) go on one layer.
  - Spread the byte lanes over the good layers. One inner layer cannot hold an x32 bus at 0.65 mm pitch: there is
    one track per channel.
  - Use the same number of vias on every net of a group, and at most 2 vias per net.
- **Fast serial pairs** (HDMI TMDS, USB2, MIPI): put them on the outer layer over ground, with no vias if you can.
  Keep the ESD part at the connector, with the track flowing through its pads.
- `routing-plan --write` drafts all of this from the board. Correct it with what you know: the ball map, where
  connectors are, which side the DRAM is on.

## 2. Escape arithmetic (what `{rhw} escape` computes, so you can reason about it)

- One track passes between two balls or vias when **pitch ≥ pad + 2 × clearance + track**. Count the hole too:
  copper keeps the hole-to-copper clearance from the drill edge (JLCPCB: 0.20 mm via hole to track).
- At 0.65 mm pitch:
  - only **one track per channel** fits, on any layer;
  - two tracks never fit;
  - the outer ring escapes straight out on top;
  - the second ring escapes between the first ring's balls;
  - each further layer clears about one more ring of signals.
  Power and ground balls take a via but no channel.
- **Neck down** to the board minimum only inside the ball field, and widen to the class width at its edge
  (`hs-route` does this). JLCPCB accepts 3 mil (0.075 mm) in BGA fan-outs; the project minimum is the floor here.
- If `escape` says a BGA does not escape, the fix is one of:
  - move signals to other balls;
  - add a layer;
  - change a rule the fab allows: smaller vias, via-in-pad (filled and capped), or HDI.
  It is never a staircase squeezed through.

## 3. Fan-out

- **Dog-bone:** the via sits at the diagonal between four balls, pointing away from the package centre, so the vias
  form a regular grid with open channels. Use **via-in-pad** (filled and capped) only where no dog-bone fits.
- Signal balls in the outer two rings get no via: they escape on top. Every power and ground ball gets its via to
  the plane.
- Decoupling capacitors under the BGA sit between via rows, each with its own via to the plane less than 1 mm away.
  A larger part (a flash chip, a regulator) does not belong under a ball field.

## 4. Critical nets, in this order

1. **DDR clock and command:** CK pair, CA, CS, CKE. They are the longest-pole nets, so route them as a ribbon on
   one layer, straight from SoC to DRAM, with ≥ 5W from CK to anything else.
2. **Each byte lane:**
   - The DQS pair goes first, short and symmetric.
   - Then the DQ/DM bits go beside it in the same corridor, in ball order, evenly spaced (3W edge to edge), with no
     crossings.
   - Bits may be swapped *within* a byte if the SoC allows; CA bits never.
3. **HDMI TMDS** (100 Ω diff), then **USB2** (90 Ω), then **SDIO** (clock first).

- `{rhw} hs-route` does this in the plan's order:
  - octilinear, with a cost on every bend;
  - each group on its planned layer, using the escape layer only to break out;
  - each pair routed together: one half leaves room for the other, then the other runs alongside at the pair pitch;
  - KiCad DRC checks every net, and a net with a new violation is taken out again.
- **Running it:**
  - Each group is written to the board as soon as it is routed, and the run stops starting new groups after
    `--max-seconds` (default 600) with the list of groups left. Run it again to go on: nets that already have copper
    are skipped.
  - Do not wrap it in a short `timeout` and do not lower `--res`: a coarse grid cannot pass the 0.10 mm channels
    between fan-out vias.
  - The board before each run is kept as `<board>.pre-hsroute-<time>.kicad_pcb`. Never copy one back over the
    board: that throws away everything routed since. Rip up single nets with `{rhw} unroute --nets` instead.
- When a net fails, the corridor is taken or a ball has no via. Free the corridor (move a part, or
  `{rhw} unroute --nets` what blocks it), then run again. Nets that already have copper are left alone, so rip up
  the ones you want redone.
- **Pairs:**
  - both halves on the same layer, with the same via transitions, symmetric breakouts and a constant gap;
  - spacing to other nets ≥ 3 × the pair gap;
  - a via pair gets a GND via within 1.3 mm.
- **Geometry** (checked by `board.route_quality`):
  - only 0/45/90° tracks, no acute bends, and no 90° corners on high-speed nets (use two 45s);
  - no staircases (runs of short segments turning left/right/left);
  - at most 6 bends per 10 mm;
  - routed length (serpentines excluded) at most 2× the shortest octilinear path (warning above 1.5×);
  - no tracks wandering diagonally across a ball field;
  - no layer hops to dodge a short obstacle.

## 5. Tuning (only after the topology is final)

- Match by **delay** (ps), not length. Count vias, and the SoC package delay if its design guide does.
- LPDDR4 targets:
  - DQ/DM to their DQS within ±10 ps (about 1.5 mm);
  - CA to CK within ±20 ps;
  - CK and DQS P/N within 1 ps (0.15 mm);
  - DQS ≤ CK;
  - never across byte lanes.
- Serpentines:
  - at most 25% of a net's length (aim for 15%);
  - legs ≥ 3W apart (4W preferred), amplitude 3-10W, 45° corners;
  - outside the ball field, at least 1.5 mm after the via;
  - in one or two places, aligned across the lane, near where the mismatch comes from;
  - for a pair, fix intra-pair skew with a small bump on the short leg, at the bend that caused it.
- If a net needs more than that, its topology is wrong: re-route it. Do not pile up bumps.

## 6. The rest, then pours

- Run `{rhw} route` only now. FreeRouting keeps every high-speed track and ignores the HS_* classes.
- Power gets wide, short copper or pours: never below 0.2 mm, and sized by IPC-2221 for its current.
  - Each decoupling capacitor goes right at its pins, with its via to the plane less than 1 mm away.
  - A buck regulator's hot loop (input cap → switch → inductor → output cap → ground) is tiny, and it stays away from
    DDR and HDMI.
- Refill the zones. Stitch outer GND pours to In1/In4. Put a GND via beside every high-speed layer change.

## Checks

- `{rhw} route-quality hardware/<board>.kicad_pcb`: per net, odd angles, staircases, bends, detours, pairs apart,
  vias.
- `{rhw} routing-plan hardware/<board>.kicad_pcb`: plan problems and the next step.
- `{rhw} gates . --only board.routability,board.routing_plan,board.route_quality,board.high_speed,board.ddr`.
