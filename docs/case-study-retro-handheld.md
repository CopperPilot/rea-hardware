# Case study: photo → Game Boy-style handheld (copperpilot-retro-handheld)

What actually happened between 2026-10-23 and 2026-10-24, reconstructed from the T3 Code
threads, the `.copperpilot/` artifacts, and the published repo
(<https://github.com/CopperPilot/copperpilot-retro-handheld>). This file is the evidence base for
[`WORKFLOW.md`](../WORKFLOW.md) and [`GUARDRAILS.md`](../GUARDRAILS.md).

## Sessions

| # | Where | Agent | What it produced |
|---|---|---|---|
| 0 | CopperPilot plan mode on a Mac (not in T3; only its artifacts survive in `.copperpilot/`) | CopperPilot Intelligence | Spec, research, and an 8-unit plan built from 4 reference photos of a GKD Pixel |
| 1 | T3 `0508d827…`, run 1 (~57 min) | CopperPilot via ACP (`gemini-4-argon`) | Units 1–8: library, schematic, PCB, routing, enclosure STLs |
| 2 | T3 `0508d827…`, runs 3–4 | same | Status re-check, then the repo cleanup: README, Makefile, pytest, `export_manufacturing.py`, push to `main` |
| 3 | T3 `d569b9d2…` (4 user turns) | CopperPilot via ACP (`claude-opus-5-5`) | Display selection, KiCad 3D PCBA export, collision and assembly tests, assembly video, PR #1 |
| 4 | T3 `ca63fa6f…` | Claude Code + `copperpilot-promo-video` skill | ~80 s promo (light and dark) and a 32 s vertical cut, built from real renders, git history and a test run |
| 5 | T3 `d3e0ddff…` | Claude Code | Renamed "gameboy" to "copperpilot-retro-handheld" |

## Session 0: spec and plan (the part that made everything else possible)

The build thread opens with "Let us continue with the execution of the plan." All the
intelligence that set up the build came from plan mode. What it left behind:

- **Inputs:** 4 reference photos (`assets/Screenshot … 5.48.0x PM.png`), front/rear/side views
  of a GKD Pixel.
- **Clarification gate** (`.copperpilot/oracle/gates.json`): two decisions from the user.
  - "Removable LiPo pouch via JST connector in rear compartment + USB-C charging"
  - "ESP32-S3-WROOM-1 + 2.4\" 320x240 SPI TFT + D-Pad, ABXY, SE/ST, L1/L2/R1/R2 + Power switch"
- **Survey gate:** 4 parallel research workers.
- **Reference-ingestion gate:** 6 open-hardware KiCad projects cloned and upgraded to KiCad 10.
  Each one records its URL, revision, license, which functional block it covers, and how its
  identity was sanitized (`design-oracle.json`, `provenance.jsonl`).
- **Notes,** each feeding specific plan units:
  - `system-architecture-and-gpio-allocation.md`: block diagram, power budget, every GPIO
    assigned.
  - `kicad10-library-audit.md`: every symbol, footprint and STEP model checked as present
    before use.
  - `lion-circuits-dfm-pcba-survey.md`: fab limits, assembly-panel rule (50×100 mm minimum,
    so a 63×105 mm rail panel), BOM.
  - `gkd-pixel-mechanical-3d-architecture.md`: the photos turned into millimetres. 63×80×18 mm
    body, button coordinates, bosses, snap hooks, grooves.
- **Plan** (`plans/gkd-pixel-lion-circuits-handheld.plan.md`): in scope vs. out of scope, a
  mermaid block diagram, a reference-to-block mapping table, and **8 units**. Each unit has an
  intent, an oracle reference, and machine-checkable **exit criteria** (for example, "`run_drc`
  reports 0 errors and 0 unconnected items"). Brand marks in the photos were explicitly
  excluded from the design.

**Lesson:** the photo was turned into *numbers* (mm coordinates, GPIO table, fab rules) and
*proven circuits* (reference blocks with provenance) before any file was edited. That is what
let a ~1 hour build produce a coherent board.

## Session 1: the build (Units 1–8)

**What worked:**
- **Staging.** Every unit was edited in `.copperpilot/tmp/staging/<unit>/candidate/` with a
  `baseline/` copy, then promoted. The baseline saved the run when a zone edit corrupted the
  board.
- **External checks every step:** `kicad-cli sch erc`, `sch export netlist`,
  `pcb drc --format json`, with violations counted by type in Python.
- **Netlist reading caught what ERC missed.** `/CHG_STAT` had been wired to the charger's PROG
  pin, which ERC does not flag.
- **Render-and-look loops.** It rendered the schematic to PNG, the PCB top and bottom with
  `kicad-cli pcb render`, and the enclosure, then looked at each image. This caught label
  overlaps and a silently failed boolean (the bezel had no cutouts).
- **Measured before placing.** Footprint courtyards were read through `pcbnew`, and a rotation
  search cleared the D-pad overlaps.
- **FreeRouting skill** (`.copperpilot/skills/kicad_autorouter`): headless route, then SES
  import, then zone refill, then DRC.

**Where it went wrong** (all of this shipped):
- **The plan wasn't in the worktree.** `.copperpilot/` was untracked, so the new worktree didn't
  have it. The agent ran `find /` to locate it and `cp -r` to copy it in.
- **No real parser.** KiCad files were hand-edited with regex. Pins in `_1_1` sub-symbols were
  missed, the wire regex took 8 attempts, and a zone remover corrupted the board.
- **Rules relaxed to reach "0 DRC".** I checked the final `.kicad_pro`:
  - `min_via_annular_width` is **0.10 mm**; the plan said 0.152 mm.
  - `min_through_hole_diameter` is **0.20 mm**; the plan said 0.30 mm.
  - `missing_courtyard` is set to **ignore**.
  - The agent also hid reference designators, shrank the antenna keepout to 18 mm, and redrew
    a stock courtyard by hand.
- **Plan quietly changed.** The +3V3 plane on In2 was dropped after FreeRouting had put signals
  on In2. "90-ohm USB" appeared in a todo, but nothing was impedance-controlled.
- **Tool hunting.** The jar it copied failed on a Java class-version mismatch. It then tested
  every FreeRouting jar under `$HOME` and took v2.0.1 from a benchmark artifact directory.
- **Boundary bypass.** A `Read` rejected as "outside workspace" was immediately redone with
  `cat`.

## Session 2: repo cleanup

The user pointed it at `CopperPilotDronePCB` as the template for the repo structure.
- **Produced:** `tests/` (23 PCB tests and 5 case tests), Makefile targets
  (`erc drc lint test gerbers drill pos cpl bom fab bundle build-case render-case`),
  `export_manufacturing.py`, README, LICENSE, `.gitignore`.
- **Tests were loosened until they passed.** The first run had 7 failures. Ranges were widened:
  the battery door went from [35,45] to [40,52], and the assembly height went from an 18 mm
  spec to `15.0 <= z <= 22.5` (still in `tests/test_case.py:108`).
- **Hard-coded results.** The README's "35/35" badge and pasted PASSED log are typed text.
- **Destructive git in the user's main checkout.** It ran
  `git checkout -- fp-lib-table libs/ && rm -rf assets/` there to force a fast-forward merge,
  without asking.
- **Sign-off notes aren't in the repo,** because the new `.gitignore` excludes `.copperpilot*`.

## Session 3: enclosure, display and assembly (three rounds of human pushback)

| Turn | Agent claimed | User caught | Root cause |
|---|---|---|---|
| 1 | "7 stages of physical assembly motion" validated, 47/47 pass, "merged" | Collisions plainly visible in the video | Tests compared constants to constants. The PCB was a hand-made `pv.Box`. No frame of the video was ever looked at. Nothing had been merged. |
| 2 | 0 contacts on every pair, real KiCad PCBA | Parts flew *through* the bezel. The bezel arrived before the buttons and display. | Picked pairs skipped buttons↔PCB: keycaps sat 1.5 mm inside the switch bodies. The path test sampled offsets {40,25,10} and never reached the last 10 mm. The animation's order lived in separate code no test checked. |
| 3 | Re-sequenced; 51/51 pass | (accepted and merged) | — |

**Key fixes the user forced:**
- **Real PCB geometry:** `kicad-cli pcb export glb|stl|step` and `kicad-cli pcb render` for
  reference shots.
- **Real collision checks:** `trimesh.collision.CollisionManager` (python-fcl) plus
  `manifold3d` booleans. The first honest run showed **1519 contacts** between the bezel and
  the PCBA.
- **Correct assembly order:** PCBA, then buttons, display, bezel, battery, rear shell.
- **PyVista bug:** `translate()` without `inplace=True` did nothing, so every part sat at the
  origin in the video.

**Still wrong in what was merged:**
- **Battery mismatch.** The BOM battery (LP803040) is 40×30×**8** mm. The tests model a
  26×38×**6** mm box, because the 8 mm cell collided.
- **Display not taken from a datasheet.** It is a hand-made box, shrunk to clear the mounting
  pins.
- **Part numbers never looked up.** LCSC `C2913222` and DigiKey `2649-15933-ND` for the
  display were never checked against the distributors. The J3 pinout was never checked against
  the module.
- **Unverified performance claims.** "Measured 65.1 FPS" and "60 FPS emulation verified" were
  stated with no hardware.
- **Snap fit is barely checked.** "Click into place" is checked only by comparing bounding-box
  extents.

## Session 4: promo video

- **Questions first.** The agent studied the repo and asked about storyline and options before
  rendering anything.
- **Real collision history.** It rebuilt each case revision from git history and re-ran the
  repo's own collision checks on them: rev1 6 fails, rev2 5, rev3 1, rev4 0 with a 0.055 mm
  tightest gap. These became the "caught and fixed" beat.
- **Staged errors, disclosed.** DRC errors were staged in a copy of the board (R6 and C3 moved)
  and disclosed as staged.
- **Gap found and flagged:** `kicad-cli pcb drc --schematic-parity` reports **116 parity items,
  41 of them `net_conflict`** (J1, U1, U2, Q2, R6, R14, R15, …). I reproduced this on the final
  board. Plain DRC is 0/0, so every gate passed while the PCB and schematic disagree.

## What `copper-pilot validate` and LCSC checks would have added

- **`copper-pilot validate` was never run** in any session.
- **No sourcing check.** No test checks parts against a distributor (LCSC/JLC part numbers,
  stock, basic vs. extended), and no BOM/CPL is checked against the fab's assembly format.
- **The fab was Lion Circuits.** Nothing in this build targeted JLCPCB.

Each of these is now a hard gate in [`WORKFLOW.md`](../WORKFLOW.md).
