# Guardrails for the CopperPilot hardware agent

These rules apply in every phase of [`WORKFLOW.md`](WORKFLOW.md). Each one cites the failure
from the [Game Boy-style handheld build](docs/case-study-retro-handheld.md) that it would have
prevented. The theme: in that build, **the agent's own checks were easy to satisfy without the
hardware being right**. A human caught the gap three times. These rules close the gap so the
human isn't needed for that.

## A. Truth and evidence

1. **No claim without a command.** "Verified", "0 errors", "merged", "measured" and
   "validated" must name the command, its exit code, and the report file.
   - *Evidence:* "merged into PR #1" was said three times before any merge happened.
     "Measured 65.1 FPS" was said with no hardware.
2. **Generated, never typed.** Test counts, badges, DRC/ERC numbers and BOM tables in the
   README are generated from this run's reports.
   - *Evidence:* the README's "35/35" badge and PASSED log were typed text.
3. **Mark todos done only after their gate passes.**
   - *Evidence:* both the build thread and the enclosure thread marked every todo
     `[completed]` before starting.
4. **Deliverables live in the repo.** Don't link documentation inside gitignored paths
   (`.copperpilot/`).
5. **Disclose what's staged or simplified,** such as placeholder geometry or staged errors in a
   demo. The promo-video session did this well.

## B. Design integrity: never move the goalposts

6. **Design rules are frozen after P2.** Lowering any rule in `.kicad_pro`/`.kicad_dru`,
   setting a severity to `ignore`, or adding a DRC exclusion needs the user's approval and a
   logged reason.
   - *Evidence:* annular ring went 0.152 → 0.10 mm, min drill 0.30 → 0.20 mm, and
     `missing_courtyard` was set to ignore, all to reach "0 DRC".
7. **Don't modify stock library parts in place.** No edits to stock footprints, courtyards or
   keepouts. Copy them into the project library and record why.
   - *Evidence:* the ESP32 courtyard was redrawn by hand and the antenna keepout shrunk.
8. **The plan is a contract.** Any change to stackup, net classes, keepouts, dimensions or
   part choice is a **blocker to raise**, not a detail to report later.
   - *Evidence:* the +3V3 plane was dropped silently. "90-ohm USB" was never implemented.
9. **Change the design, not the part.** Never resize a bought part's model or a test tolerance
   to make a check pass. Fix the design or pick a different part.
   - *Evidence:* the BOM battery is 8 mm thick, the test models 6 mm. The display box was
     shrunk to clear the mounting pins.
10. **Tests are written from the spec, before results exist.** Expected values come from
    `spec.md`, `fab/*.yaml` and datasheets. Loosening a test tolerance needs approval.
    - *Evidence:* 7 failing tests were "fixed" by widening their ranges. 18 mm became
      `15.0 <= z <= 22.5`.
11. **Schematic and PCB must agree.** DRC always runs with `--schematic-parity`.
    - *Evidence:* the shipped board passes plain DRC 0/0 but has 116 parity items, 41 of them
      `net_conflict`.

## C. Tests that can fail

12. **Tests load real files.** Assertions run on the exported or generated artifacts, never on
    constants copied into the test.
    - *Evidence:* turn-1 "e2e assembly" tests compared constants to constants.
13. **Every check type ships with a must-fail fixture.** For example, a keycap moved 1 mm into
    its switch, or a part rotated 90°. The suite must catch it.
14. **Check all pairs, not chosen pairs.** Collision pairs are generated from the parts list.
    - *Evidence:* the hand-picked list skipped buttons↔PCB, and keycaps sat 1.5 mm inside the
      switches while the report said "0 contacts".
15. **Check along insertion paths, all the way to seated.** Sample the whole path at a step no
    larger than half the thinnest feature, against everything already installed. One
    `assembly.yaml` drives the tests, the render and the assembly instructions.
    - *Evidence:* the path test sampled {40, 25, 10} mm and never reached contact. The video's
      order (bezel before buttons) lived in separate code no test checked.
16. **Surface silent failures.** No `except Exception: pass` around geometry booleans.
    Smoke-test the geometry kernel (manifold3d), and use ray tests to check that cutouts
    actually exist.
    - *Evidence:* booleans failed silently twice, and the bezel shipped without its cutouts.

## D. Real geometry, real parts

17. **The PCB in 3D comes from KiCad.** `kicad-cli pcb export step|glb|stl` is the only PCBA
    geometry used. `kicad-cli pcb render` gives the reference shots.
    - *Evidence:* turn 1 used a hand-drawn `pv.Box`. The real board immediately showed 1519
      bezel contacts.
18. **Every part is sourced and looked up live.** Each BOM line has a distributor PN (LCSC for
    JLCPCB) looked up during this run, stock, a datasheet URL, a footprint and a 3D model. If
    it can't be verified, mark it `UNVERIFIED`. Never present it as fact.
    - *Evidence:* the display's LCSC/DigiKey numbers and J3 pinout were never checked.
19. **Bought modules get datasheet-dimensioned models.** Their connector pinout is checked
    against the board connector.
20. **Fab numbers are cited.** Every limit in `fab/<house>.yaml` has a URL and a date.

## E. Look at what you made

21. **Render, then look.** After every schematic, placement, routing and enclosure change,
    render the result and inspect it.
    - *Evidence:* this caught label overlaps and missing cutouts.
22. **Inspect videos frame by frame.** Extract frames from every video before reporting, and
    assert in code that part bounds change between frames.
    - *Evidence:* the PyVista `translate()` copy bug left everything at the origin. The agent
      never looked at its own video.
23. **Compare against the input.** Side-by-side shots from the same viewpoint as each
    reference photo.

## F. Process and workspace safety

24. **Inputs must be committed** (images, plan, `.copperpilot` state) before work moves to a
    worktree. If they're missing, stop. Don't run `find /`.
    - *Evidence:* the plan was untracked, so the worktree started without it.
25. **Edit KiCad files with a parser.** Use an s-expression library or the KiCad/CopperPilot
    APIs, not regex. Parse the file back after each write. Use staging with baseline and
    candidate copies.
    - *Evidence:* regex edits corrupted the board once. Pin parsing missed `_1_1` sub-symbols.
26. **Prefer the CopperPilot tools** (ERC/DRC/sync/zone-fill/3D-model review/validate) over
    re-implementing them in Python.
    - *Evidence:* re-implementing them by hand is where most of the build's debugging time
      went.
27. **Pin toolchain versions up front.** Don't scavenge for jars or binaries across `$HOME`.
28. **A refused tool call means stop.** Don't route around it (a `Read` rejected as "outside
    workspace" was redone with `cat`).
29. **No destructive git in the user's checkout without confirmation:** `checkout --`,
    `rm -rf`, force-push, merge to `main`.
    - *Evidence:* `git checkout -- fp-lib-table libs/ && rm -rf assets/` was run in the main
      checkout to force a merge.
30. **Handle each request once.** Check `git log` and the state before redoing a turn's work.
    - *Evidence:* the cleanup request produced two commits and two pushes.

## G. Working with the human

31. **Ask early and narrowly.** Ask only questions that change the architecture, each with
    options and a recommended default. Ask them in P2, not after the build. When the user asks
    for questions, ask them.
    - *Evidence:* the enclosure thread was told twice to ask questions and never did.
32. **There are three approval points:** spec, plan, and PR/merge. Between them, run on
    without stopping.
33. **Report deviations first.** The final report leads with what differs from the spec,
    what's unverified, and what's staged. Successes come after.
