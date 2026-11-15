---
required_inputs: [a routed KiCad board (hardware/<board>.kicad_pcb) whose rea/spec.yaml declares electrical.high_speed groups (DDR byte lanes, CA groups, P/N pairs)]
artifact_outputs: [the board with straightened runs and serpentines added in place, build/rea/tune-<board id>.json (tune-main.json on a one-board build; per-lane and per-net numbers, reasons, outliers), build/rea/<pcb file name>.pre-tune.kicad_pcb (the board before tuning)]
---

# Skill: length-tune

## Objective
Match lengths on a routed board. The goals:
- every DQ/DM of a DDR byte lane matches its DQS pair;
- CA/CS/CKE match their CK pair;
- the two legs of each P/N pair match each other;
- length-matched groups match their longest net.

The targets come from the same code as the `board.ddr` gate (delay in ps from the stackup) and the `board.high_speed`
gate (length in mm).

## What it does, in order
1. **Straightens** staircase chains: runs of a net's segments on one layer, joined only to each other, outside BGA
   ball fields. A chain becomes one straight segment where that is clear of other copper. This shortens the net and
   makes runs long enough for serpentines.
2. **Tunes each lane's reference pair first**, CK channels before DQS lanes, both legs to the same level. A DQS lane
   is kept within the DQS-vs-CK window of its channel's CK (40 ps on the RK3588). If one leg cannot get there, the
   other is held back to exactly its partner's level (status `held`), so the pair's skew never grows. A member that
   is an extreme detour (over 1.6x its straight line and well above the lane) does not set the lane's target.
3. **Brings members to the level the pair really reached.** Members already longer than that are `outlier`s:
   adding copper elsewhere cannot fix them, so shorten or re-route them.
4. **Adds one-sided serpentines** on straight runs outside the ball fields, inside the board, and clear of other
   copper by the clearance it prints. Bump pitch is at least 4 track widths, and each bump adds exactly twice its
   height. A serpentine needs a straight run of about 2 pitches plus 0.6 mm (about 1.6 mm for 0.1 mm tracks at
   0.15 mm clearance).
5. **Checks:**
   - It runs KiCad DRC and puts back any net whose change shows up in a new violation.
   - It also puts back changes that would make a declared mm length group fail when it passed before (delay
     matching in ps and length matching in mm can disagree when a lane mixes outer and inner layers).
   - A copy of the board before tuning is kept.

## How to use it
Put the board path first. Quote globs.
- See the plan, without editing (a large board takes a few minutes):
  `./tune.sh hardware/<board>.kicad_pcb --dry-run`
- Tune: `./tune.sh hardware/<board>.kicad_pcb`
- Limit the run:
  - one lane or group: `--lane 'DQS 0/A byte 1'` or a spec group name such as `--lane DDR_CH0_BYTE_A1`
    (comma-separated; parts of names work);
  - some nets: `--nets 'DDR_CH0_DQ*_A,DDR_CH0_DM*_A'`. Only lanes holding those nets are reported.
- Other options:
  - `--clearance 0.1` to use a smaller clearance than the Default net class (never below the board minimum);
  - `--no-straighten` to leave staircases alone;
  - `--board <id>` on a multi-board build;
  - `--json` for the full report.
- Then run the gates as usual. The tool can be run again after any change: it only adds what is still missing.

## Reading the result
Statuses:
- `tuned`: the net reached its target.
- `partial`: it got part of what it needed.
- `held`: a pair leg kept back to its partner.
- `outlier`: too long; shorten or re-route.
- `rolled_back`: undone by the DRC or length-group check.
- `straightened`: only straightened.

A `partial` net says how much its straight runs took (`runs_full`): it needs more straight run for the rest.

An `outlier` note gives how far the net is from its straight line between pads:
- well above 1x: a detour, so shorten or re-route it;
- close to 1x while the reference pair fell short: the pair needs room, not this net.

A `no_room` net says why:
- `short_runs`: the longest straight run outside the ball fields is shorter than a serpentine needs.
- `inside_bga`: most of the net is inside a ball field.
- `blocked`: there are runs, but copper sits close on both sides; the nearest nets are named.

All three mean the net needs space made for it: a longer straight run between the packages, a neighbour moved, a
different layer, or the parts placed further apart. The per-lane lines show P/N skew and member spread before and
after.
