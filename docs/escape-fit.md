# Local placement and escape trials

Use a saved, fully routed KiCad 10 project with a matching schematic. Keep
its board, project, design rules, libraries and sheets in the same dedicated
directory. Use a new destination outside the project.

```sh
python -m rea_hardware.fit_trial hardware/design.kicad_pcb move.json \
  --trial-dir /tmp/fit-01 --max-seconds 90 --pcbnew-python /usr/bin/python3
```

Here is an example input for a 0.1 mm translation. All coordinates are in
the KiCad board frame in mm. The distance limits must meet the project floors.

```json
{
  "region_mm": [142, 96, 170, 115],
  "moves_mm": {"UD1": [0, -0.1]},
  "movable": ["CD7"],
  "travel_mm": 0.25,
  "copper_gap_mm": 0.105,
  "hole_gap_mm": 0.205,
  "pairs": [["DDR_CK_P", "DDR_CK_N"]],
  "loads": {"DDR_CK_P": [["UD1.J8", "UD1.J9"], ["UD1.P8", "UD1.P9"]]},
  "max_skew_mm": 0.19,
  "ball_drill_margin_mm": {"UD1": 0.04},
  "protect_drills": ["UD1"]
}
```

## Planning

* The solver translates the specified footprints. Only named movable parts may
  follow. A copper node is a via or track endpoint keyed by its original XY.
  Coincident nodes move together. Outside the open rectangle they stay fixed.
  A segment joining an inside node to a fixed node can change over its length.
  Protect through tracks explicitly if their interior must remain clear.
* Restrict copper by exact `nets`, `layers` (a via must fit on the entire
  allowed span), and `lock_uuids`. The default allows all unlocked copper.
  Arcs and KiCad locks freeze their nodes. Rip-up and new vias are forbidden.
  By default pad contacts follow their footprint. `via_shift_mm` and
  `endpoint_shift_mm` are per-axis travel relative to the pad. For individual
  overrides use `via_offsets_mm` keyed by reference and then net.
* Headings stay fixed by default. `max_bend_deg` allows up to 2 degrees of
  change, penalized by transverse travel. Limit it to `bend_nets` if useful.
  `pad_to_track_mm`, `net_clearance_mm` and `h616` protect extra gaps.
  The linear model preserves the initial separation where it falls short.
  It uses original nearest points and cannot prove the final clearance.
  `ball_drill_margin_mm` protects the edge distance of same-net drill circles
  centered inside circular pads using a 16-sided inner polygon. Already
  smaller margins may persist. Review mask, plating and all moved features.
* Declare each DRAM pair and map each receiver once by reference and pad
  number. Single-load pairs can be inferred. The solver targets zero modeled
  delay difference at every receiver. An optional `max_skew_mm` also limits
  each path's physical mismatch. `copper_pairs` targets equal total copper
  delay, suitable for a separate comparison on simple HDMI routes. Multi-tap
  routes require separate endpoint analysis. All distances include modeled
  barrel travel. Package timing, pins, loading and discontinuities are excluded.

## What the result means

The time limit covers the subprocess and its KiCad children, including the
snapshot, baseline check, search, save, refill and measurement. Exit 124
discards a timeout and reports the last stage. Exit 2 discards a failed
trial. A solver conflict lists a possible relaxation for diagnosis only.
A KiCad rejection includes example endpoints or violations and full counts.
Check the suggested next experiment against the plan.

Exit 0 publishes an isolated copy, the plan, motion, KiCad reports and
`trial.json`. Verification requires clean saved input, clean candidate
during refill/save, as saved, and on a fresh refill, each with parity and
all severities. Every post-save copper position, span, width, drill and
placement is compared to the plan. Complete nets are multi-pad nets from
that checked board. One-pad nets are counted separately. Each measured skew
must be no worse than the larger of its initial magnitude or the plan's
`skew_floor_ps` (default 0.01 ps), with a 0.000001 ps numerical allowance.
Review the per-pin and total-copper estimates separately. Short segments
inside via disks can appear only in the latter.

Before promoting a trial compare coupling outside ball fields, estimated
impedance at the sampled gap, exact projected trace length over saved
`return_net` zone fills (default GND), and the other design gates. Missing
samples stay absent. Plane overlap includes antipad gaps and omits tracks
and pad copper. It cannot demonstrate a continuous low-inductance return.
These are engineering comparisons. A green trial does not authorize release.

## Rectangular land margins

For an SMD clamp with a signal ending on pin 1 and a ground drill in pin 2,
set `"land_margin_mm": {"ED21.1": 0.07, "ED21.2": 0.07}` in the plan.
Distances are to the trace centerline termination or the **edge** of each
drill. The tool checks both pad axes in the local coordinate frame, including
the rotation. Allow enough relative travel for contacts to move inward.
Interior bends do not count as terminations. The verifier measures original
contacts at their saved locations and includes newly covered contacts on the
final board. An unknown pin, an empty contact set, a repeated pad, a routed
arc termination or a nonrectangular land fails closed. Use the separate
ball guard for circular BGA lands.

A request sets an engineering target. It does not bound the entire via
annulus or the trace width, verify a mask dam, guarantee finished drill
registration or simulate solderability. Check manufacturing tolerances
separately before release.

## Recover a short clearance on a BGA

The optional `ball_track_mm` maps specific pin names to minimum edge gaps.
For instance, use `"ball_track_mm": {"UD1.D1": 0.1002}` along with
`"moves_mm": {"UD1": [0,0]}` for a stationary part. Use `lock_uuids`,
`nets` and `layers` to allow only the desired copper to move. Specify the
other timing pairs even when locked so the saved board gets measured.

Each target must be one circular front SMD land. A separating line keeps
both ends of each nearby foreign straight segment far enough from the ball,
accounting for trace width and land diameter. A 2 nm numerical allowance
applies to recovered gaps. Locked tracks at the specified gap can stay
where they are. Existing excess clearance may decrease to the specified
limit. A nearby arc or degenerate track requires another plan. The solver
can be conservative where an alternative escape changes the direction of
the closest point. A failed plan identifies the conflicting pin, net and
track UUID where available. The target applies to tracks only. Via holes,
pads, mask, manufacturing tolerances and electrical clearances require their
own checks.

Review `before.ball_gaps` and `after.ball_gaps`. Each entry records the
closest measured gap, net and track ID. A null value means no foreign front
trace is close enough to constrain the target within the search radius.
The original and reloaded board are queried independently. Changing the
nearest trace cannot evade the post-save check. The trial is discarded if a
measured gap is too small. The general `pad_to_track_mm` setting continues
to protect existing separations without forcing recovery.

## Clear a ball with one local bend

A segment near a ball may be blocked at the opposite end by a via and
an already tuned pair on an inner layer. A parallel move would also move
the via. To try a small turn, put the UUID of the affected straight
segment into `ball_pivots`, keyed by the same pin as `ball_track_mm`.
Set the permitted `max_bend_deg` and restrict `bend_nets`. Lock the
via and the other pair by UUID. The pivot option changes how the
separating line is computed. It does not add locks.

The solver draws the nearer of two tangents to the ball plus clearance
and half the track width from the farther original endpoint. Both ends
must stay on the safe side. The extra travel cost discourages shortening
the segment simply to reduce the transverse bend penalty. Use only on
a named segment with an existing shortfall and at least one endpoint
outside the required radius. Missing, irrelevant and degenerate pivot
requests fail the trial. Check the resulting absolute heading as well as
the change in angle. Retain the independent saved clearance measurement,
both DRC checks and the impedance, return and timing comparison.
