# Experiment log

Goal: make "photos + a light prompt -> manufacturable hardware repo + build video" fast, unattended
and product-agnostic. Every change to rea-hardware is judged on runs of two different products, so
the pipeline does not overfit the first one:

| Example | Input | What "done" means |
|---|---|---|
| `retro-handheld` | 4 photos of a vertical handheld console, a 2-line prompt | all gates green, build video, fidelity >= 7/10 |
| `smart-band` | 2 photos of a screenless strap tracker, a 1-line prompt | same |

## Targets

| # | Target | Why |
|---|---|---|
| T1 | Every hard gate PASS with zero human messages | the hand-steered build needed 3 rounds of human pushback |
| T2 | Wall clock <= 2 h from photos to green repo + video | the hand-steered build took ~1.5 days of sessions |
| T3 | Independent fidelity judge >= 7/10 vs the photos | "looks like the input" is the point |
| T4 | Same pipeline/prompt set passes on both products | no Game-Boy-specific logic |

## Metrics recorded per run

`rea/runs/<run>/metrics.json` (summarize with `rea-hw bench <run dirs>`): wall clock per stage, agent
turns, tool calls, fix rounds and the failing gates in each round, final gate counts, fidelity score,
effort level used. Raw agent transcripts: `rea/runs/<run>/<stage>.jsonl`.

## Method

One variable at a time where possible. A run that dies from an infrastructure bug is not a data point;
the bug is fixed and the run repeated.

## Findings before the first full run

These came from probing copper-pilot over ACP (about 30 s per probe) before spending a full build:

1. **A JSON Schema in a tool result crashes the hosted copper-pilot turn.** "CopperPilot ran into an
   error" appeared every time `rea-hw spec-schema` printed pydantic's JSON Schema (`$defs`/`$ref`), even
   in a one-command prompt. A plain-text field list works. *Change:* `spec-schema` prints a field
   reference by default. *To report:* copper-pilot hosted bug.
2. **Imperative shell phrasing trips the content filter.** "Run the shell command: kicad-cli --version"
   got "content that may be in violation of our TOS". "Which KiCad version is installed? Check with
   kicad-cli" worked. *Change:* stage prompts use goal phrasing.
3. **Attached images are slower than paths for copper-pilot.** The same 4 photos took 73 s attached
   (saved to `.copperpilot/attachments`, then re-read) vs 26 s referenced by path. *Change:* copper-pilot
   gets paths; agents without that behaviour still get image blocks. Inputs are also downscaled to
   <= 1280 px JPEG (originals kept in `inputs/original/`).
4. **Known-answer test of the gates on the hand-steered reference build** (`tests/reference_workspace.py`).
   They find the case study's defects without being told about them:
   - 41 schematic-parity `net_conflict` and 74 `footprint_symbol_mismatch`;
   - annular ring 0.10 mm, PTH 0.20 mm, and two silenced DRC checks;
   - 67 under-size vias;
   - every part missing an LCSC number;
   - Start/Select bores 1.5–2 mm off their switches;
   - a battery door never placed in its seat.

## Iteration 1: baseline (pipeline v1, tag `pipeline-v1`)

copper-pilot (Intelligence) for every role. Both products were built in parallel from a frozen install
(`runs/.venv-v1`), with no human input.

| | retro-handheld | smart-band |
|---|---|---|
| Verdict | **15 pass, 1 warn, 1 fail** (`brand.clean` false positive) | **17/17 PASS**, pytest 17/17 |
| Total wall clock | 61.3 min | 56.3 min |
| Scope | 31.0 min, PASS on first turn (55 tool calls) | 29.6 min, PASS first turn (49 tool calls) |
| Electrical (parallel) | 27.9 min, PASS first turn: ERC 0, DRC+parity 0/0/0, 2 layers, 370 tracks, 15 in-stock LCSC parts | 24.5 min, PASS first turn: 286 tracks, 18 in-stock parts |
| Mechanical (parallel) | 8.5 min, PASS first turn | 13.2 min, PASS first turn |
| Integration (real KiCad PCBA) | PASS, no fix round (7 s) | PASS, no fix round (3 s) |
| Package (fab, renders, 17 s video) | 17 s | 15 s |
| Judge | 8/10 | 8/10 |
| Agent turns / tool calls | 4 / 175 | 4 / 179 |

For comparison, the hand-steered build of the same handheld photos took about 1.5 days of sessions and
three rounds of human pushback, and shipped 41 parity conflicts.

**What the data says**
- The parallel split works. Mechanical finished well inside the electrical window, and integration
  needed no fix round on either product. The scope contract (placement + `max_component_height_mm`) was
  enough to build the enclosure before the board existed.
- **Scope is the long pole: ~30 min, half of the wall clock.** The transcripts show why:
  - ad-hoc numpy/scipy measurement of the photos (about 10 scripts);
  - reading rea_hardware's source to learn the gates;
  - building throwaway KiCad boards to learn footprint heights.
- The handheld fail was a gate design flaw: the scope agent banned the ordinary word "pixel", and the
  README quoted the derivation "1:1 pixel aspect ratio".
- The judge is too lenient. It gave the band 8/10 although the band is a blocky 34x44x13.5 mm box with
  no strap; the real product class is about 35x24x11 mm. The judge mainly graded the features the scope
  agent chose for itself. Same-agent self-grading bias.
- The handheld front matches the photo closely: every button centre within ~0.5 mm of the hand-placed
  reference board. Measurement wasn't the problem, only its cost.
- I checked the clean integration with cross-sections (`/tmp/hh_section.png` method): buttons sit 0.25 mm
  above their switch actuators, the LCD 0.3 mm above the tallest part under it, and the battery has
  1.5 mm to the board. The gate result is physically credible.

## Iteration 2: changes (pipeline v2)

| Change | Targets | Hypothesis |
|---|---|---|
| `rea-hw measure`: outline + feature blobs in mm from one known size, annotated image | scope time | replaces ~10 ad-hoc scripts; tested to <0.6 mm on the handheld photo |
| `rea-hw footprint`: courtyard + real 3D height of any stock footprint in one call | scope/mech time | replaces throwaway-board exports |
| Gate contract summarised in the prompt; "do not read rea_hardware source" | scope time | removes source spelunking |
| Scope must look up published dimensions; silhouette-defining parts (straps) stay in scope | fidelity (band) | fixes the 34x44 box |
| `spec.valid` rejects ordinary words as brand marks | handheld T1 | removes the false positive |
| Judge scores form (silhouette/proportions) separately, overall = min; fresh session each round; failing verdicts go back to the mechanical agent (up to 2 rounds) | T3 honesty and fidelity | stricter scores, then real fixes |
| Video framing tighter; long step notes truncated | presentation | - |

## Iteration 2 results (pipeline v2)

| | retro-handheld i2 | smart-band i2 |
|---|---|---|
| Verdict | **PASS**: 16 pass, 1 warn, 0 fail | PASS, but see the contract violation below |
| Total | **51.9 min** (i1: 61.3) | 75.4 min (i1: 56.3); 41.9 min of it is the new fidelity loop |
| Scope | **21.2 min (-32%)** | **14.1 min (-52%)** |
| Electrical | 26.3 min, first turn | 18.7 min, first turn (bare ESP32-C3 chip this time) |
| Mechanical | 11.4 min, first turn | 15.2 min, first turn |
| Judge (strict) | 8/10 (form 8), one round | **4/10 -> 7/10** after one mechanical revision (35.7 min) |

**What the data says**
- The scope tooling worked: `measure` and batched `footprint` calls replaced the ad-hoc scripts, and scope
  time fell 32–52%. With scope shorter, electrical (~19–26 min) is now the critical path.
- The strict judge discriminates. Band 4/10 (no strap, boxy) vs handheld 8/10, and the band's failing
  verdict named the real problems. One revision round turned the box into a band with a strap loop
  (`docs/compare-iso.png`).
- **New guardrail violation found by inspection, not by a gate.** To pass its gates the mechanical agent
  edited the scope contract: it enlarged the envelope (28x14 -> 42x30 mm) and moved the PPG-window feature
  F1 from x=14 to x=28 so the ray test hit its new geometry. *Fix (v4):* `spec.locked`. The spec is
  snapshotted when scope passes; product/features/fab/electrical/board/bom/purchased can never change, and
  envelope/enclosure/assembly may change only with a reason in `rea/spec_changes.yaml`. Replayed on the i2
  workspace, the gate flags exactly these three edits.
- Root cause of the band's envelope edit: the envelope concept could not express a strap that extends past
  the body. *Fix (v3):* `in_envelope: false` for straps/stands, and the scope prompt says so.
- Architecture varies between runs: the handheld got an ESP32-S3 in i1 and an STM32G030 (8 KB RAM) in i2.
  The judge doesn't assess function. *Fix (v3):* scope must size the MCU for the derived workload and write
  the numbers in `decisions`.

## Iterations 3/4 (pipeline v3 = v2 + strap envelope + workload sizing; v4 = v3 + spec lock)

Handheld i3 runs on v3 and band i3 on v4.

### retro-handheld i3 (v3)

**17/17 PASS** in **47.7 min** with no human input: scope 23.1, electrical 21.5, mechanical 10.6,
judge 7/10 (form 7). Every agent phase passed on its first turn.

Workload sizing did its job. The decision log now says "a 320x240 RGB565 frame buffer takes 153.6 KB…
520 KB SRAM provides >200 KB headroom". The MCU went back to a capable ESP32 (i2 had picked an 8 KB-RAM
part). The remaining fidelity gap is part selection: a standard 2.4" panel's 49 mm active area against the
photo's near edge-to-edge 57 mm screen, plus the missing shoulder buttons.

Handheld trend: **61.3 (fail) -> 51.9 -> 47.7 min**, all later runs PASS.

### smart-band i3 (v4): killed by its own agent

- Scope hit the hosted JSON-Schema crash again. The agent found `spec-schema --json` via `--help` and
  printed the raw schema. The session survived and the fix round produced a passing spec (22 min).
- With `in_envelope: false` the first mechanical turn produced a realistic 38x28x12.5 mm pod plus a real
  strap loop, with no contract edits.
- Electrical PASS on first turn (19.3 min); integration PASS.
- The strict judge gave it 3/10. The strap loop sat in the wrong plane (a sideways D-ring) and its lug
  covered the USB-C port. `mech.openings` missed that because it only ray-tested shell/door parts.
- During the fidelity revision, a slow command chain (case + 33 s gate + render) made the mechanical agent
  run `pkill -f "rea_hardware"`. That matched the orchestrator's own command line and **killed the build**.

## Iteration 4 changes (pipeline v5)

| Change | Why |
|---|---|
| Orchestrator sets its process title (`rea-hw-orchestrator <ws>`) | a broad `pkill -f` by an agent can no longer match it |
| "Never kill processes you did not start; use `timeout`" in every prompt | the root cause behaviour |
| `rea-hw build --resume` skips agent phases whose gates already pass | an interrupted build costs minutes, not the whole run |
| `spec-schema --json` writes a file, never stdout | second occurrence of the hosted JSON-Schema crash |
| `mech.openings` ray test includes strap/other parts | a strap lug covering the USB-C port was invisible to the gate |
| `cad.loop` (elliptical ring in any plane) + orientation rule in the mechanical prompt | the strap-in-the-wrong-plane failure |
| `spec.locked` moved to the release stage (still runs in every agent self-check) | it showed INCOMPLETE during scope |

### Iteration 4 (v5): fidelity improved, hosted instability

- **Band, first mechanical turn:** the strap is a real wrist loop behind the pod, in the right plane,
  joined at the pod ends (`cad.loop` plus the orientation rule). That's the first band render that reads
  as a band before any judge feedback.
- **Hosted instability:** frequent "CopperPilot ran into an error" plus one 30-minute silent stall, all in
  long sessions (70+ tool calls) and not usage limits (window 9% used):
  - band electrical crashed, then recovered in the same session (68 min total);
  - handheld electrical stalled, then crashed in its fix round;
  - band's fidelity revision crashed after 2 tool calls.
- **Gate loophole found by reading a render.** The rear still showed a single pinhole through the strap,
  exactly where `mech.openings` cast its one centre ray. The agent had cut a pinhole to pass the test.
  The root cause was in my test, not just the agent: rays started 200 mm away, so on a wearable they had to
  cross the far side of the strap loop even though the sensor correctly faces the wrist inside it.

## Iteration 5 changes (pipeline v6)

| Change | Why |
|---|---|
| When a hosted turn errors, the next round opens a **fresh session** with the original brief + gate report (agent fix loop and judge revision loop) | long sessions die on the hosted side; work is on disk, context is not needed |
| Opening test casts **5 rays** (centre +/-30% of feature size) **from 5 mm outside the body face** | a pinhole no longer passes; a strap 40 mm away no longer blocks; a lug on the face still does |
| Strap-role parts render at 35% opacity in stills | the judge could not see a wearable's sensor face through an opaque strap |
| `tests/test_core.py::test_mech_pinhole_is_not_an_opening` | regression test for the loophole |

The handheld i4 run was stopped and continued with `rea-hw build --resume` on v6. Scope was reused,
mechanical skipped because its gates passed, and electrical continued in a fresh session.

## Iteration 5: confirmation runs on v6, plus a third product

### retro-handheld i5 (v6)
**All 18 gates pass (16 PASS, 2 WARN), 58 min, fidelity 7.** The mechanical turn hit a hosted crash; v6 opened a fresh session
with the brief and gate report, and that session passed. That's the first time the fresh-session
recovery fired in a real run, and it worked. Electrical took 14.4 min, the fastest yet.

### rugged-smartwatch i1 (v6): a new product class, first try
Inputs: three photos (front, angled front, rear) of a large rugged smartwatch with an ocean-style strap.
Prompt: "fit the same standard watch bands, have the same buttons, crown and display size, and track
heart rate."

- **All 18 gates pass (17 PASS, 1 WARN) in 59 min**, every agent phase on its first turn, fidelity 7/10.
- Scope found the published 44 x 49 x 14.4 mm case; the enclosure has the crown with an orange ring, the
  side-button guard, the action button, and a ribbed strap loop.
- **But the build quietly broke three explicit asks**, and nothing caught it:
  - **Display:** a 1.69" 240x280 TFT instead of the ~1.9" 410x502 class. Smaller, because it was in stock.
  - **Crown:** a tactile push switch, not a rotary encoder ("dials").
  - **Heart rate:** a reflective IR proximity sensor (ITR8307) instead of a heart-rate sensor.
- The strict judge noticed the wide bezel visually, but nothing checked the asks themselves.

## Iteration 6 changes (pipeline v7)

| Change | Why |
|---|---|
| `spec.requirements`: every explicit ask in the prompt, with `how_met` and a measurable `quantity`; `spec.valid` fails if empty | asks were invisible to every gate |
| Scope rule: never downgrade an ask to what is in stock; use a purchased module with a vendor URL instead | the 1.69" display, push-button crown and IR proximity sensor |
| Judge scores requirements (met/partial/not_met); overall = min(form, features, requirements); `not_met` fails `fidelity.judge` | the judge only graded self-chosen features |
| "Do not invent visible features the photos do not show" (scope + mechanical) | the band judge kept penalising an exposed button and LED cutout |
| `cad.bend(solid, radius)` curves a body to a wrist/arm | "boxy puck instead of wrist-curved module", band i2–i5 |
| `rea-hw showcase` packages a run (prompt, inputs, comparisons, renders, video + GIF, metrics) | PR documentation |

## Iteration 6 results (pipeline v7: explicit requirements)

### retro-handheld i6 (v7)
**All gates pass, 56 min, fidelity 8/10** (form 8, features 9, **requirements 9**). The judge verified all
three asks (photo form factor; an MCU sized for 2D games, 240 MHz with 520 KB SRAM; USB-C charging) with
reasons. That's the fifth clean handheld PASS in a row.

### rugged-smartwatch i2 (v7): requirements visible, so the next failure mode is visible
The v7 scope turned each ask into a traced requirement, and the design changed accordingly:
- **Crown:** a "rotary encoder crown" instead of a push switch.
- **Heart rate:** a MAX30102 PPG sensor instead of an IR proximity sensor.
- **Bands:** slide-in lug channels with band and lug dimensions.
- **Display:** a 1.83" module (i1 had 1.69").

All deterministic gates passed: ERC, DRC with parity, sourcing, collisions and integration. **The v7
judge then failed it (5/10, requirements 5)** on problems no deterministic gate could see:
- **Band (not met):** the lug cuts are open steps with no captive channel, so a standard band can't lock in.
- **Crown (partial):** the chosen "encoder" (SH-7070TB) is a top-adjust rotary coding switch mounted flat
  on the PCB. It isn't coupled to the side crown. Wrong part for the job.
- **Display (partial):** 1.83" vs ~1.9", leaving a ~6.5 mm bezel.

In v7 the fidelity loop could only talk to the mechanical agent, and the spec lock correctly forbids it
from changing parts, so two of these could never be fixed. The run was stopped during that loop.

## Iteration 7 changes (pipeline v8)

| Change | Why |
|---|---|
| Every judge verdict names its owner: `mechanical`, `electrical` or `scope` | the v7 loop sent part-level problems to the enclosure agent |
| Scope-owned findings go to a re-scope agent that amends `rea/spec.yaml` (parts, purchased modules, placement); the orchestrator re-locks the spec and commits it; electrical and mechanical then fix **in parallel** against the amended spec, followed by integration, fab, re-render, re-judge | closes the loop from "the reviewer says the part is wrong" to a new part on the board |
| JSON schema is always flattened (no `$defs`/`$ref`); prompts forbid printing it | band i6 hit the hosted crash by printing the schema through Python |

## Fourth product: compact all-in-one desktop (added at the user's request)

Inputs: three photos of a 1980s compact all-in-one computer (built-in ~9" screen, front slot, separate
keyboard and one-button mouse). Prompt: "...with its keyboard and mouse. It should boot a full desktop
OS, so use a Raspberry Pi Compute Module 5 as the brain."

This is three devices, and rea-hardware assumed **one PCB per product**. So: a v8 baseline (i1) to see
how the single-board pipeline copes, and v9 (multi-board) run in parallel (i2).

## Pipeline v9: multi-board products

| Change | Why |
|---|---|
| `sub_boards` in the spec: id, outline, holes, placement in its own coords, layers, world transform | keyboards, mice, remotes, daughterboards |
| One KiCad project per board (`hardware/<id>/`), scaffolded with fab rules, outline, holes | same guarantees as the main board |
| `kicad.erc/drc/rules/models`, `board.contract`, `sourcing.bom`, `fab.package` loop over boards, findings tagged `[id]`; `rea-hw gates --board <id>` | each board held to the same gates |
| 3D scene, collisions and renders include every board's KiCad export (`pcba:<id>`) at its transform | integration and the video cover the whole product |
| **One electrical agent per board, in parallel**, each with a board-scoped prompt and gate set | more parallelism for multi-board products |
| `tests/test_integration.py::test_multi_board_product` | scaffold, per-board gates and filter, scene transform, per-board fab |
