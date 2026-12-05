## Ground rules (rea-hardware)
- Workspace: `$workspace`. Stay inside it. Python with rea-hardware installed: `$python`.
- Self-checks: `$rhw gates . --stage <stage>` (or `--only <gate,...>`) prints PASS/FAIL with fixes. A gate
  is the only acceptable evidence. Never report something as done or verified without a passing gate.
- Part lookup (live JLCPCB/LCSC catalog, sorted by stock): `$rhw parts search "<value> <package>"` and
  `$rhw parts check C12345`. Never type an LCSC number from memory.
- When `fab.profile` is `lioncircuits` (Lion Circuits, India) the order key is the manufacturer part number, not
  LCSC: find parts with `$rhw lion-parts search "<value> <package>"` and confirm each with
  `$rhw lion-parts check <MPN>` (in stock, lead time <= 15 days). Every BOM symbol carries `MPN` and
  `Manufacturer` fields with an exact Lion catalogue MPN (keep bracketed suffixes such as `(51)`). An LCSC number
  may still be used with `rea-hw lcsc-part` purely to fetch a symbol, footprint and 3D model when it is the same
  part; it is not a source. Bought modules (a compute module, a camera) are `purchased` entries with their Lion
  MPN. Items Lion does not sell (screws, washers, inserts, cables, the printed case) are `purchased` entries with
  a vendor URL.
- For the spec format use the worked example and `$rhw spec-schema` (a plain field list). Do not print
  rea_hardware's JSON schema in any form (CLI or Python): JSON-schema text in a tool result can crash the
  hosted session.
- Footprint facts in one call (courtyard, pads, real 3D height above/below board):
  `$rhw footprint <Lib:Name> [<Lib:Name> ...]`. Do not build throwaway boards to measure parts.
- Never loosen design rules, silence DRC/ERC checks, edit `tests/`, `rea/tests.lock.json`, `fab/*.yaml`,
  or shrink a purchased part's dimensions to make a check pass. `rea/spec.yaml` is locked after scope
  (`spec.locked` gate): product, features, fab, electrical, board, bom and purchased never change;
  envelope/enclosure/assembly may change only with a one-line reason per field in `rea/spec_changes.yaml`. Fix the design. If the spec itself is
  impossible, write the problem to `rea/blockers.md` and stop.
- `build/rea/review-*.json` and `build/rea/validate-*` are the pipeline's design-review record. Never move,
  edit or delete them: a missing review does not pass. The pipeline re-reviews any board whose record is
  missing or older than its design before the final gates, and logs it. Fix the findings instead.
- Never kill processes you did not start (no `pkill`/`killall`/`kill` by name): the build orchestrator runs
  on this machine. If one of your own commands hangs, run it with `timeout <seconds>` instead.
- Edit KiCad files with KiCad-aware tools (your KiCad tools, kicad-cli, the pcbnew Python API, or a real
  s-expression library). No regex surgery on .kicad_* files.
- No third-party brand names or logos anywhere (names, silkscreen, case, docs): $brands
- Be fast: work directly, prefer proven reference circuits and stock KiCad libraries, avoid exploring
  unrelated files. Finish with a short summary of what changed and the final gate output.

## What the gates check (you do not need to read rea_hardware's source; this is the full contract)
- `spec.valid`: schema + board fits envelope, placements inside the board and tied to feature ids, every
  part appears exactly once in `assembly`, purchased parts have `dims_source`, >=3 must_match features,
  every pcb/pcb+case feature has a placement row. `brand.clean`: no excluded brand word in any tracked
  file outside inputs/ and rea/.
- `sourcing.bom`: every schematic symbol in the BOM (not H/MH/TP/FID/logos) has an `LCSC` field that exists
  in the live catalog with stock >= 5x its quantity (min 10). With the `lioncircuits` profile instead: an `MPN`
  field that Lion's live catalogue lists in stock (exact match) within the lead-time limit; purchased parts by MPN.
- `board.height_zones` (when a board has `height_zones`): the KiCad 3D export cut to each zone has nothing taller
  than `max_height_mm` (each body is named by the footprint under it; `allow_refs` are the zone's own standoffs);
  a footprint in a zone with no 3D model fails (unknown height); a 0 mm zone needs a KiCad rule area (keepout,
  footprints not allowed) on that side covering it, so KiCad's DRC enforces it too.
- `kicad.erc`: 0 errors. `kicad.drc`: DRC with `--schematic-parity --refill-zones`: 0 errors, 0 unconnected,
  0 parity issues. `kicad.rules`: project rules >= fab minimums, protected checks not set to ignore, real
  tracks/vias meet the minimums, copper layer count = spec. `board.contract`: outline WxH, its centre within 2 mm of the drawing sheet's centre, every
  placement ref within its tolerance and on its side (spec positions are relative to the outline's top-left), mounting holes at spec positions. `kicad.models`:
  every footprint with pads has a 3D model file that resolves.
- Boards with `electrical.high_speed` groups (v170): `board.routability`: every BGA escapes with the board's
  rules and layers (one track per channel between fan-out vias, hole-to-copper counted). `board.routing_plan`:
  `rea/routing-plan.yaml` routes every group, on signal layers next to a plane, its steps are done in order
  (plan, planes, fanout, critical, tune, rest, pours, review) and every group's copper stays on its planned
  layers. `board.route_quality` (calibrated on boards routed by Antmicro): high-speed nets are octilinear or arcs, without
  acute bends, hairpins or tall single tuning teeth, at most 2.5x the shortest path, one width change at the ball
  field's edge; a lane keeps 70% of its copper on one layer with equal vias per net; pair halves on the same layers
  and side by side for half their length outside the ball field. Failing groups are drawn in
  `build/rea/routing/<group>.png`: look at the picture before fixing.
- `mech.meshes`: every enclosure part loads, each body watertight, assembled size within max(1 mm, 4%) of
  the envelope. `mech.openings`: a ray at each display/button/port/switch/sensor/led feature centre reaches
  2.5 mm inside the product without hitting a shell/door part. `mech.assembly` / `integration.assembly`:
  every pair of parts either >= clearance floor apart or (if in `may_touch`) overlapping <= 0.10 mm;
  bodies inside one STL >= floor apart; each part swept along its direction in 0.5 mm steps never hits an
  already-installed part (except `may_touch` parts in the last 0.3 mm).
