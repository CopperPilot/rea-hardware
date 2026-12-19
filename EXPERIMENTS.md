# Experiment log

**Goal:** a few photos + a basic prompt -> a good-looking build video and valid design files that can be
manufactured and assembled (PCB + PCBA at JLCPCB, 3D-printed and CNC parts), **correctly and as fast as
possible**, with zero human input. Every change to rea-hardware is measured on several different products so
the pipeline does not overfit one of them.

## Dashboard (updated 2026-10-25 10:45 IST)

| Product | Runs | Best run so far | Gates | Fidelity (strict judge) | Wall clock | Open issues |
|---|---|---|---|---|---|---|
| retro-handheld | i1–i6 | i6 (v7) | all pass at the time; **fails v20 `integration.rf`** (external-antenna ESP32 with no antenna) | 8/10 (requirements 9) | 56 min (best 48, i3) | shoulder buttons; edge-to-edge screen needs a larger panel |
| smart-band | i1–i6 | **i6 (v7): PASS, 8/10** (form 8, req 9); under v16 it fails `spec.valid` (an invented left pairing button) and under v20 `integration.rf` (external-antenna ESP32, no antenna) | all pass | 8/10 | 285 min for i6 (long revision loop; best 56) | strap loop depth; slide-on battery pack not reproduced |
| rugged-smartwatch | i1–i5 | i1 (v6); i3 (v8) FAIL at 6/10 (4 -> 5 -> 6 over revisions); i4 (v14) 6/10 on its first judge, stopped (invented USB-C, strap pushed in, controls not coupled); i5 (v16) stopped in scope; i6 (v17) stopped after scope (B3U-3000P falsely declared side-actuated); **i7 (v18): judge 8/10 (best watch), every actuator passes (crown coaxial 0.01 mm, buttons contact when pressed), final FAIL on 5 review P0s (electrical regressed 1 -> 5)**; **i8 (v21): final PASS** (the first passing watch): judge 7/10, review P0s 3 -> 3 (new ones) -> **0**, every actuator, port and RF gate passes, and the crown turns freely; fails v24's band retention check (no lug channel); **i9 (v24): final PASS under every gate including band retention; judge 8/10 (requirements 9); review P0s 3 -> 2 (new) -> 0** - the best watch | all pass | 6/10 (i3) | 59 min | crown encoder axis wrong for the MT6701; sealed USB-C; thick bezel; boxy case (v14 adds loft/wedge/hull) |
| compact-desktop | i1 (v8), i2 (v9/v10) stopped; i3 (v11 system) done; i4 (v15) done: judge 8/10, FAIL under v20 (ports, actuators, reviews); **i5 (v20): system and every module judged 8/10; keyboard PASSES every gate (the first full desktop module); computer and mouse FAIL only on open review P0s**; i6 (v22) stopped after 10 min for the v23 fix; **i7 (v23) running** | i3: mouse PASS 8/10; keyboard 8/10 FAIL (1 review P0); desktop 8/10 FAIL (6 review P0s) | system gates pass except modules | 8/10 per module | 3.8 h (system, 3 modules in parallel) | review P0s on the carrier (PD sink unpowered, rail contention, DF40 current); modules stood upright and had no cables in the system scene (fixed in v15) |
| thin-laptop | i1 (v9 -> v10) judge 3/10; i2 (v12) stopped; **i3 (v13) judge 8/10**, final FAIL on review P0s; i4 (v19) judge 6/10, stopped after 9 h (oscillating review P0s, 2-h turns, cable-frame bug; every cause fixed in v21-v24); i5 (v25) stopped: usb_left spiralled (4 -> 5 P0s) building dual-role 20 V PD on both ports; **i6 (v26) running** (owner: one charging port, both data) | - | - | - | - | CM5 carrier + 2 ribbon daughter boards; 37 Wh pack; CNC 6061 chassis; i1 rendered as a closed slab (no hinge) |

**Targets:**

| # | Target | Status |
|---|---|---|
| T1 | All gates pass, zero human messages | met on handheld, band, watch |
| T2 | <= 2 h photos -> repo + video | met on all completed products (48–106 min) |
| T3 | Strict judge >= 7 incl. requirements | met on handheld, band, watch; desktop and laptop pending |
| T4 | One pipeline for every product class | 5 classes on one codebase; multi-board added in v9 |

**Pipeline versions** (each frozen and tagged `pipeline-vN`, installed in its own venv for runs):

| Version | Change |
|---|---|
| v1 | MCP + ACP orchestrator, deterministic gates, CAD kit, renders/video, parallel electrical/mechanical |
| v2 | `measure` + `footprint` tools; strict form-scoring judge with a fix loop; brand-word check |
| v3 | straps excluded from the envelope check; workload-sized architecture |
| v4 | spec lock (`spec.locked`) |
| v5 | orchestrator process title, never-kill rule, `--resume`, `cad.loop` |
| v6 | fresh session after hosted errors; 5-ray opening test from just outside the face |
| v7 | explicit user requirements in the spec, judged; never downgrade an ask; `cad.bend` |
| v8 | judge findings routed to their owner (re-scope + re-lock, electrical, mechanical) |
| v9 | multi-board products (`sub_boards`, per-board projects, gates, fab, parallel electrical agents) |
| v10 | serialized ACP handshakes (copper-pilot local-state race); per-part process + `mech.dfm`; `fab/mech` (STL/STEP/manifest) |
| v11 | recursive system builds; chaptered PCB build-up film with per-step zoom; keycap legends; power-path and part-class rules; CopperPilot validate design review per board |

**Next:** per-part manufacturing process (3D print / CNC / sheet metal) with a mechanical fab package
(STL + STEP + manifest); showcase docs for the best run of each product; desktop and laptop iterations.

---

# Log (chronological)

## Setup
### Findings before the first full run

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

## Fifth product: thin laptop (added at the user's request)

Inputs: six photos (two teardown spreads, the logic board, an open product shot, keyboard close-up). The
prompt asks for:
- an aluminium chassis with similar dimensions;
- a CM5 brain on a small carrier board;
- keyboard, trackpad, USB-C charge/data, speakers, mic, headphone jack, lid sensor and webcam;
- 2x USB-C on the left and a jack on the right;
- battery life from standard LiPo packs;
- ribbon-connected daughter boards;
- every part real and assemblable by JLCPCB.

It's run on v9 multi-board from the start (i1).

## compact-desktop i2 (v9): multi-board spec works, then a CLI race

The v9 scope produced exactly the intended structure in 16 min:
- **Boards:** a 200x140 mm CM5 carrier (`board`), plus a 260x90 mm keyboard board and a 46x80 mm mouse
  board (`sub_boards`).
- **Purchased modules:** the CM5 and an 8" 4:3 HDMI display.
- **Enclosure:** 9 parts across the three devices.
- **Envelope:** the published 244x345x277 mm (cited).

**One second into the parallel stage the pipeline died.** Root cause: copper-pilot writes
`~/.copper-pilot/.state/recent-projects.json` through a *shared* tmp file and renames it. Four sessions
starting at once (3 electrical + 1 mechanical) raced, two crashed with `FileNotFoundError`, and the
exception killed the `gather`.

## Pipeline v10

| Change | Why |
|---|---|
| ACP handshakes serialized: an in-process asyncio lock **and** a cross-process `flock` (5 builds run in parallel), 1 s settle, 3 retries with backoff | copper-pilot local-state race (to report upstream) |
| Per-board electrical agents and the electrical/mechanical pair run with `return_exceptions`; a failed agent is logged and retried once instead of killing the build | the i2 crash |
| Enclosure parts carry `process` (fdm/sla/mjf/cnc/sheet_metal/injection), `material`, `finish`, `qty` | "manufacturable" covers 3D printing and metal CNC, not only the PCB |
| `mech.dfm` gate: ray-sampled wall thickness (2nd percentile) vs the process minimum, plus build/stock size; flexible material for printed straps | catches parts that look right but cannot be made |
| `fab/mech/`: every part's STL; **STEP** (sewn solid, via the `cad` extra) for CNC/sheet-metal/injection parts; `manifest.csv` with process, material, finish, qty, bbox, volume, mass, suggested service (JLC3DP / JLCCNC) | an order-ready mechanical package next to the PCB package |

`mech.dfm` replayed on earlier runs finds real defects:
- handheld i6 button flanges `flange_t = 0.65` mm, under the 0.8 mm FDM minimum;
- band i5 woven texture as 0.1–0.2 mm ribs, unprintable;
- watch i1 a 0.46 mm sliver, and an un-flexible printed strap.

Desktop i2 was resumed on v10 (`--resume`): scope reused, and four sessions started cleanly
(main/keyboard/mouse electrical agents in parallel, plus mechanical).


## User review of the desktop build film, and pipeline v11

**Feedback:**
- The film just dropped a finished green board into each case. It should build every PCB (the parts
  themselves) and zoom in on the module being assembled.
- The keyboard needs every key, and the keys need legends.
- The mouse sensor should be visible.
- The desktop had no power path (no inlet, no conversion).

**Principle:** decompose the product into modules and treat each one as a detailed build of its own,
orchestrated recursively from the top.

**Decisions agreed:**
- Mains power comes from an external certified USB-C PD brick. I pushed back on designing our own AC-DC
  converter because of mains safety and certification.
- Full recursive sub-builds per module.
- Keyboards use real switches plus a purchased legend keycap set.
- One chaptered film.

**Evidence the old structure was the problem.** Desktop i1 (v8) and i2 (v9/v10) both passed every
deterministic gate. The i2 judge (5/10) found:
- the CM5 on 2x10 1.27 mm headers;
- 12 switches under a 61-key grid;
- a 1-axis rotary sensor in the mouse;
- no HDMI link.

`copper-pilot validate --only arch.review` (14 min) independently found **5 P0s** with datasheet citations:
the CM5 connector; downstream USB-C ports without CC pull-ups that back-feed VBUS; the 5 V budget (~4–7 A)
on passive USB-C over 0.15 mm traces; no HDMI; and regulator contention.

Finding 3 also exposed **a rea bug**: the scaffold's net-class patterns (`+*`) never matched KiCad 10's
hierarchical net names (`/+5V`), so power nets on every board so far defaulted to 0.15 mm.

| v11 change | Why |
|---|---|
| **Systems of modules.** Scope may write `rea/system.yaml` (modules with detailed briefs, envelopes, placement, interfaces, power tree, assembly). Each `build` module runs the **complete pipeline in its own workspace in parallel** (`modules/<id>/`). The system level adds `system.valid` (power tree complete, mains only via an external adapter), `system.modules` (every module passes), `system.assembly` (inter-module collisions seated and on insertion paths), a system render, a system judge and a system README | recursive decomposition |
| **Chaptered film.** For every board: bare PCB, then ICs/modules, connectors/switches, passives populating (staged `kicad-cli` GLB exports), camera on that board. Then each assembly step **framed on the moving part**. Then an orbit. Systems concatenate module films plus a system-assembly segment | "show each PCB being built, zoom on the module" |
| `cad.text`, `cad.keycap(width_u, legend)` (watertight embossed legends) and scope/mechanical rules: one real switch per key, a purchased legend keycap set, the full layout modelled | keyboards with every key, labelled |
| **Power-path rule** for every product: source, protection, conversion, every load, with a current budget; mains via a certified USB-C PD adapter | missing power entry |
| **Part-class rule**: use what real products of this category use (2D optical mouse sensor, rotary encoder for dials) | 1-axis rotary sensor in a mouse |
| **Design review per board**: after a board passes its gates, `copper-pilot validate --only arch.review` with the spec as context; P0/P1 go back to that board's agent; `review.design` gate | the "valid but won't work" class |
| Net-class patterns match `/+5V`-style names | rea bug found by the review |

Desktop i1/i2 were stopped (superseded). **Desktop i3 runs on v11 as a system build.**

## 2026-10-25 - v12: hinged products (articulations) and a product view frame

**Laptop i1 (v10)** passed every deterministic gate on all three boards. The judge gave it 3/10 (form 3), and
the renders explain why: the product is a closed 297.5 x 206.4 x 12.7 mm slab. The display lies face-up over
the keyboard and trackpad, and the camera treats Y as up, so the laptop stands on edge like a tablet. Scope had
listed the hinge as "static mating clamshell frames" in `out_of_scope`. Nothing in the spec could express a lid
that opens, so the judge's 13 mechanical findings had no fix the locked spec allowed.

The same judge also found floating control pins on the battery charger (BQ25895) and the audio amplifier
(PAM8403). This run started before v11, so the per-board design review that catches this class never ran on
these boards.

| v12 change | Why |
|---|---|
| `spec.articulations` (parts, `pivot_mm`, `axis`, `open_deg`). Parts are modelled **closed**, so envelope, collisions and openings are checked in the pose they ship in | laptops, flip covers, folding stands |
| The `mech.assembly` / `integration.assembly` gates **swing each hinge** in 24 steps from closed to `open_deg`. They report anything it runs into; closed-pose contacts may persist but not deepen, which also catches a wrong axis sign | the hinge must work, not just render |
| Renders (front/rear/iso) and the film's finale show the **use pose**. The film assembles closed, then opens the lid, then orbits | a laptop must look like a laptop |
| `spec.view` (`up`, `front`) sets the camera basis. The default (front +Z, up +Y) suits upright devices; a laptop on a desk uses up +Z, front -Y | the laptop was rendered standing on edge |
| `Feature.pose: open` marks features exposed only when open (screen, keyboard, trackpad). The ray test skips them and the judge checks them on the open renders; using `open` without an articulation is an error | the closed-pose ray test cannot see them |
| Scope rule: never put the hinge, the open pose or what it reveals out of scope. Mechanical rule: hinge clearance and the laptop part split. The judge is told renders are open | root cause was in scope |

Check: the i1 workspace with an articulation and view added by hand (`/tmp/lapv12`) renders as an open laptop:
lid at 110 deg, keyboard deck and trackpad up. The swing passes, and a wrong axis sign fails (unit test). New
tests: `test_hinge_swing_checked_both_ways` and `test_spec_view_and_articulation_validation`; 23 pass.

**Laptop i1 stopped; i2 runs on v12 from scratch.** It needs a new scope; the i1 spec is locked without a hinge.

## 2026-10-25 - v13: cables, detailed bought parts, hinge hardware, laptop build order (owner review)

**Owner review of the laptop video (i1, v10):**
- it never opens or closes, and has no hinge;
- no ribbon cables are shown: display through the hinge, keyboard, trackpad, daughter boards, battery;
- the edge ports are not visible;
- the keyboard and trackpad arrive after the top deck is already in place;
- the keys have no readable labels.

**Assessment.** All of it is correct.
- v12 had already added the hinge pose, but it had no hinge hardware and no cables.
- The assembly order passed the sweep check because the keyboard was one slab that fit down through the deck
  opening. The check was geometrically right but physically meaningless, because a box stood in for the
  keyboard.
- The v11 keycap legends were embossed in the cap colour, so they were unreadable in any render.

**Owner decisions:**
- **Keyboard:** a bought laptop keyboard module, specified in detail from its drawing so assembly and
  validation are real (JLC cannot assemble a laptop-thin keyboard at 12.7 mm).
- **Hinge:** bought torque hinges.
- **Battery:** standard packs with a wire lead into a board connector.

| v13 change | Why |
|---|---|
| **`spec.cables`**: FFC/FPC/harness/coax/direct, two ends (a board refdes, or a bought part's declared connector), pins, pitch, length and a route of waypoints (a waypoint can `follow` the lid). Rendered as ribbons and bundles | cables were invisible and unchecked |
| **`integration.cables` gate**. Each end must exist: the board footprint has enough pads, the bought connector matches pins and pitch. The cable must cover its route closed, half open and open. The route must not pass through walls or parts (sampled every 2 mm). Every declared connector must be plugged, and every daughter board must be connected | "make sure we accounted for that correctly" |
| **Detailed bought parts**: `purchased[].model`, an STL the mechanical agent builds from the cited drawing. `mech.meshes` checks it is watertight, seated inside its datasheet box and not shrunk. `connectors` are declared on the part | a keyboard module as a box makes collision checks meaningless |
| **`decor`** (enclosure and bought parts): legends and printed detail in a contrasting colour, moving and posing with the part, never collision-checked | unreadable keys |
| **Hinge hardware**: `articulations[].hinge_parts` is required, and the axis must run through each hinge (within 3 mm) | "I don't think we added a hinge" |
| Film: after the step that installs a cable's second end, the cable draws in connector to connector, with the shells see-through and a caption giving pins, pitch and length. Each edge port gets a close-up. The lid opens, closes and opens again, with cables flexing | show it opening and closing, show the cables and ports |
| Stills: `render-left/right` when ports or controls are on those faces; `render-inside` hides the shells to show boards, bought modules and every cable. The judge gets all of them | ports and internals visible to the judge |
| Scope rules: cables are parts; bought parts whose shape matters need a drawing, a model and connectors; clamshells are built inside-out (deck face down, internals from inside, bottom cover last); feature views name world faces. Electrical: cable connectors use the named refdes with the right pins and pitch. Integration: PCB-side blockers in `rea/blockers.md` now go to the electrical agent (they used to be dropped) | root causes in scope and routing |

Check on the i1 copy with cables, hinges and legends added by hand:
- The gate found the display FPC route passing through the bottom shell at the hinge: no cable slot existed,
  so the mechanical agent must now design one.
- It also found the camera lead too short.
- Renders show legible keys, both USB-C ports on the left, the jack on the right, and every cable inside.

Six new tests (29 total).

### 2026-10-25 - v13.1 hot-patch: design-review findings were silently dropped

Desktop i3 `desktop` module: `copper-pilot validate` found **6 P0 + 4 P1**, all real:
- an unpowered CH224K;
- three-way 3.3 V regulator contention;
- DF40 pins over their current rating;
- an eMMC/microSD boot conflict;
- unconnected HDMI legs;
- and more.

rea recorded `p0=0` and moved on. Root cause, two bugs:
- **copper-pilot:** `validate` marks a finding UNGROUNDED when its cited nets are not in its design index. KiCad 10
  names nets `/RAIL_IO_3`, while the reviewer cites `RAIL_IO_3`, so every finding on a hierarchical-net board is
  "ungrounded" and can never FAIL. Reported as bug 5 to the copper-pilot fix thread.
- **rea:** `review.py` dropped ungrounded findings outright.

Fix:
- rea re-grounds each finding itself against the board's refdes and net names (with and without the path prefix).
- A grounded P0 makes the review FAIL whatever copper-pilot's verdict was.
- Still-unverified P0/P1 findings go to the board agent marked "check against the board first", and are WARN in
  `review.design`.
- New test: `test_review_findings_regrounded_against_kicad10_net_names`. On the desktop report, all 10 findings
  re-ground.

The frozen v11 and v13 venvs were hot-patched (`review.py`, `gates/electrical.py`). Both are imported lazily, so
the running desktop i3 (keyboard module review still to come) and laptop i3 pick the fix up. The desktop
module's own review had already been dropped; its 6 P0s are open and will be fed back after the run.

### 2026-10-25 - fixes found while watching desktop i3 and laptop i3 (queued for v14)

| Finding | Fix |
|---|---|
| Laptop `usb_c_left`: J203 is a 24-position socket, while the 12-conductor FFC's other end (carrier J3) is 12-position. `integration.cables` only checked that each socket had "at least" the cable's pins | Flat cables need matching positions at both board ends (pads minus 2 mounting pads). On laptop i3 this is the only cable failure: every route, length and pose passes |
| One design-review fix round left 3 P0s on `usb_c_left` (from 4) and 7 open on the laptop carrier | `review_rounds` 1 -> 2. P0s still open go into the judge revision as electrical items |
| Judge revision sent every electrical item to the main-board agent, sub-board problems included | Items are routed to the agent that owns each board; a fresh board agent with its brief is created if none is alive |
| A design-review fix turn timed out; the next prompt on that session got "A turn is already running" | Fresh session after any failed or timed-out review-fix turn |
| Single products and system modules ended **INCOMPLETE** because the `system.*` gates SKIP without `rea/system.yaml`, and `system.modules` requires each module's verdict to be PASS, so every system build would have failed | New `NotApplicable` gate outcome: PASS with a note. Test: `test_system_gates_do_not_apply_to_a_single_device`. Venvs patched for CLI calls; running processes loaded the old code, so desktop i3 and laptop i3 get their final gates re-run after they finish |

Desktop i3 module results: `desktop` 8/10 (form 8, requirements 8), with its 6 review P0s still open because the
review ran before the re-grounding fix; `mouse` 8/10 (requirements 9), review P0s fixed in its round.

## 2026-10-25 - v14 frozen

**Results:**
- **Band i6 (v7) PASS at 8/10.** Form 8, features 8, requirements 9; the best band run.
- **Watch i3 (v8) FAIL at 6/10.** It improved over three revision rounds (4, then 5, then 6). The judge found two real design faults: the crown's shaft runs along X, but the MT6701 encoder reads a magnet about Z, so the angle cannot be sensed; and the USB-C port is sealed inside the case. Form keeps losing to the box primitives.

**v14 = v13 plus everything queued since:**
- the review re-grounding;
- matched FFC sockets at both ends;
- two review rounds, with open P0s routed to each board's own agent through the judge revision;
- a fresh session after a failed review-fix turn;
- `NotApplicable` system gates;
- contrasting keycap legends (`keycap_legend`) and the desk view for desk products;
- **`cad.loft` / `cad.wedge` / `cad.hull`**, and a mechanical rule to match the photo's form.

**Watch i4 starts on v14.** It is the product most limited by form tools. Desktop i3 (v11) and laptop i3 (v13) finish on their versions; their final gates get re-run with the `NotApplicable` fix afterwards.

## 2026-10-25 - desktop i3 (v11 system build) result, and v15

**Desktop i3**, the first system build: 3 modules built in parallel, 3.8 h end to end. Every module judged 8/10.
Its record, re-gated with the fixed code (`review.summarize` re-reads the saved validate reports, re-grounded):
- **mouse PASS** (review P0s fixed in its round);
- **keyboard FAIL** (1 review P0 left after one round);
- **desktop FAIL** (6 P0 + 4 P1, which the v11 review parser had silently dropped);
- system gates: valid, assembly and cables pass; `system.modules` fails on those two.

Owner-feedback checks on its film:
- each module's PCB builds first; the camera zooms on each part;
- every key has its legend, though they are faint (fixed in v14);
- the mouse is built;
- the PSU appears as a purchased module.

Gaps the owner would object to:
- in the system scene the keyboard and mouse stand upright, below the computer, because the system frame had
  no convention;
- no cables join the modules (the PSU floats unconnected).

| v15 change | Why |
|---|---|
| **Desk frame** for systems (`frame: desk`). Z is up, the user sits at -Y, and modules are oriented by their own `spec.view` and set down on the desk at a footprint centre | keyboard and mouse stood on end below the computer |
| **System cables**, plug to plug. Wired interfaces get a `port` id chosen by the system scope; each module's brief tells its scope to declare that port feature; `cables` join ports (a bought module gives `at_mm`) | the PSU, keyboard and mouse were never connected |
| Desk routing out of each port, down to the desk and around the footprint of any module in the way. **`system.cables`** fails if a route still passes through a module or the cable is too short | the first straight routes ran through the computer |
| The system film draws each cable, captioned with kind, modules and length, filmed from the side its ports face; the stills include cables | "show how they connect" |
| `system.valid` requires a cable for every wired interface and power rail between modules (desk frame) | the power path must be physical |
| `review.summarize()` re-reads a saved validate report | honest re-gating without re-running a 10-minute review |

Check: the desk3sys copy, with i3's modules placed on a desk frame and three cables added, routes power 361 mm,
keyboard 625 mm and mouse 547 mm around the computer into the rear ports; the renders show all three plugged in.
Tests: 34.

## 2026-10-25 - v16: owner review of watch i4 (invented USB-C, strap pushed in)

**Owner review of the watch i4 video:**
- "the USB-C is facing the wrong direction";
- "earlier runs slid the band in from the side like the real product; here it just clicks into position";
- and, clarifying: if the reference has no port, an agent that adds one anyway is wrong.

**Study (frames + spec):**
- **USB-C**: F6 is `source: default`, so it is not in the photos or the request. Its `size_mm` is [3.6, 9.2] in
  the left view, so the long side runs through the case thickness. J1 is rotated 90 deg to match, so the slot
  stands on end.
- **Root cause of the invention is rea's own scope prompt.** Rule 3 said "do not invent visible features", but
  rule 4 said "plus every port the user needs ... (e.g. a USB-C charging port on an edge)", and the agent
  followed the example.
- **Strap**: assembly `direction [0, 0, 1]`: the whole loop is pushed in from behind. Earlier runs slid it, but
  nothing enforced that.

**Owner decision:** a bought standard 49 mm band. **Charging (my call, to match the reference):** rear contacts
for a bought magnetic charging cable, no side port.

| v16 change | Why |
|---|---|
| Scope rule 3 rewritten: copy how the reference does it (rear magnetic charging); otherwise put it on the rear or bottom. Rule 4's USB-C example removed | the prompt contradicted itself |
| `spec.valid`: a `source: default` port, button, switch or LED on any face but rear/bottom is an error | invented visible features. It also catches **band i6's invented "left side pairing button"**, which the judge passed at 8/10 |
| `mech.openings`: for a port feature tied to a board placement, the opening's long side must be parallel to that PCB (unless notes say vertical mount) | a USB-C slot standing on its end |
| `mech.assembly`: a `strap` step moving through the front or back (\|d_z\| > 0.3) is an error; scope rule 8a: a bought standard band modelled from its drawing, lug channels sized to its connector bars, sliding along the channel axis | the band clicked in |
| Watch prompt: owner decisions (bought band, rear charging) | |

On watch i4 all three gates fire: the invented USB-C, the slot on its end, and the strap through the back. The
handheld passes. Tests: 36.

## 2026-10-25 - v17: actuators (owner review: buttons and crown do not work anything)

**Owner review of the watch i4 video:**
- the buttons have no physical way to actuate a switch;
- the crown does not visibly turn anything on the PCB;
- generalize: every case part that works a sensor, button or rotating element must be checked against the 3D
  model of its PCB part.

**Study.** Cutaway close-ups (shells hidden, camera from the component side) and coordinates:
- **Crown:** a cap floating about 2.5 mm beside SW1, an SH-7010 *rotary code switch* (a 10-position BCD dial set
  with a screwdriver from the top). Its axis is +Z; the crown's is -X. It is the wrong part class on the wrong
  axis, with no shaft.
- **Side button and action button:** 3.0 and 3.4 mm from B3U-3000P switches, which are *top-actuated* (+Z),
  while the buttons move along X. They have no stem, and the switches would not actuate even if touched.
- Every gate passed: nothing checked how a case part relates to a board part. The judge only half-saw it.

**Owner decisions:** the crown is a cap on a side-mounted encoder's shaft through a sealed bore. The actuator
test is required for every actuator in every product.

| v17 change | Why |
|---|---|
| `spec.actuators`: feature, case part, target (board refdes or bought part), kind (push/rotate/slide/magnetic/optical), datasheet `element_axis`, travel/range, source. `spec.valid` requires one for every button/switch feature | make the coupling explicit and checkable |
| **`integration.actuators`** uses each target's real 3D model, exported per refdes from KiCad (`--component-filter`). Push/slide: axis aligned within 20 deg of the motion; gap at rest <= travel; contact after travel. Rotate: shaft axis parallel, coaxial within 1 mm, crown seated (gap <= 0.3 mm). Magnetic/optical: within the datasheet range, on the sensor's axis | "must have a test case to check it can actually connect and mesh" |
| `render-actuators.png`: one cutaway per actuator, shells and other bought parts hidden, from the component side. The judge receives it | see it, not just measure it |
| Film **press test**: each button moves its real travel onto its switch and each crown turns on its shaft, with the case see-through | "show it working" |
| Scope rule 7b: the part's axis must match the motion (side-actuated switch for a side button; encoder shaft out through the wall for a crown; never a code switch; a magnet turns about the axis its sensor reads). Electrical: place targets exactly at their actuator. Mechanical: stems, plungers and shaft bores. Integration: actuator fixes. Judge: actuator failures are requirement failures | root cause is part choice plus geometry |
| Watch prompt: crown on a side encoder's shaft; side-actuated switches with plungers | owner decision |

On watch i4 (actuators added by hand to describe its build) the gate fails all three, for the right reasons:
crown axis [-1, 0, 0] vs shaft [0, 0, 1] and 2.45 mm short; both buttons misaligned with their switches and about
3 mm away. Tests: 39, including a passing fixture and must-fail cases for a sideways switch and an unreachable
switch.

### 2026-10-25 - v18: actuation of known parts is not taken on the agent's word

Watch i6 (v17) scope did almost everything right:
- 4 actuators;
- an Alps EC10E horizontal encoder with the crown on its shaft;
- plungers on both buttons;
- rear magnetic charging contacts;
- a bought 49 mm band sliding along X.

But it declared both side switches "Omron B3U-3000P: side-actuated right-angle". The B3U-3000P is
**top-actuated**; the side-operated part is the B3U-3100P. The v17 geometric check trusts the declared axis, so
it would have passed a switch that cannot work.

v18 adds `actuation.py`, a table of parts whose actuation is certain (Omron B3U/B3F/B3FS/B3SN, C&K PTS,
XKB TS-1187A/TS-1088, Panasonic EVQ-P7, Nidec SH-7010/7030 code switches). It checks the declared axis against
the part's class relative to its board (top / side / rotary horizontal / rotary vertical / code switch):
- the check runs in `spec.valid`, so the scope agent has to fix the part before any board work;
- on watch i6 it flags both buttons, with the fix named (B3U-3100P);
- parts not in the table still rely on the declared axis plus the cutaway and the judge.

Test `test_known_switch_actuation_overrides_the_declared_axis`; 40 tests in total. **Watch i7 starts on v18.**

## 2026-10-25 - laptop i3 (v13) and v19: cables inside the case, ports reach their connectors

**Laptop i3:**
- judge **8/10** (from 3/10 in i1);
- the lid opens on bought torque hinges; 7 cables are drawn connector to connector; the build is inside-out;
- 2x USB-C left and the jack right, with close-ups; the keyboard-module legends are readable;
- final FAIL on 4 open review P0s on the daughter boards (v13 had one review round and no revision routing);
- the main board's final review crashed on a hosted error (old review code was already loaded). It was re-run
  after the build with the fixed code; see below.

Judge findings the gates missed:
- the webcam FPC runs along the *outside* of the lid bezel;
- the keyboard module hides the boards in the overhead inside render.

**Desktop i4 computer module (v15):**
- judge 8/10 (requirements 9);
- its rear USB-C ports and front SD socket have openings, but the connectors are **136-167 mm behind them**
  (the board is at mid-depth). No plug could mate, and the system cables plug into nothing. Nothing checked it.

| v19 change | Why |
|---|---|
| `integration.cables`: route points must be inside the product (blocked both ways along >= 2 axes, by shells or bought parts). On laptop i3 it flags only the webcam FPC (49 of 211 points outside) and the 12-vs-24-pin socket; all internal cables pass | cable on the outside of the bezel |
| **`integration.ports`**: every port feature's connector (KiCad 3D model by refdes) must be within 4 mm of the opening. Desktop i4 fails all 4; the laptop, handheld and band pass | a plug must be able to mate, the same as a button must reach its switch |
| `render-inside-under`: the inside view from below too; the judge gets it | the keyboard module hid the boards |
| Scope rule: a port's connector sits right behind its opening (board at that wall, or a daughter board there) | |

Hosted review crashes today: `arch.review` errored on 3 of about 10 boards (watch i4, laptop i3 main, desktop i4
computer), all large boards after 16-28 min. Reported to the copper-pilot fix thread (300 s silence cap?).
rea retries once and records ERROR, not a clean FAIL.

**Watch i7 (v18) scope:** B3U-3100P side-actuated switches (passes the known-part table), an ED089050
horizontal encoder with the crown on its shaft, rear charging contacts (`source: prompt`), and a bought band
sliding along X.

### Laptop i3 honest record (main review re-run with fixed code, every v19 gate re-applied)

The final verdict is FAIL: 24 pass, 1 warn, 2 fail.
- **`review.design`**: 9 P0s. On the carrier board: the CM5 +5 V rail is on the wrong DF40 pins (shorted to
  GND, CM5 unpowered); the BQ25883 trips its 6.5 V OVP on 9/12 V PD; the SN65DSI86 1.8 V I/O is fed 3.3 V and
  has a passive crystal it cannot drive; the USB-C FFC back-feeds VBUS at about 6x its current. Daughter
  boards: no Rd on the USB-C ports, a 24-pin vs 12-pin FFC socket, P-MOSFETs not enhanced at 5 V, the jack
  detect miswired. A further 2 P0s could not be grounded.
- **`integration.cables`**: the webcam FPC runs outside the lid; the FFC sockets are mismatched.

The judge's 8/10 rates look and features; the review and gates rate whether it works. The record must carry
both. Laptop i4 (v19) gets 2 review rounds per board and per-board P0 routing through the judge revision.

## 2026-10-25 - radios (queued for v20)

The watch i7 review found that its ESP32 antenna sits inside a CNC aluminium case. Generalizing that into
`integration.rf` found a worse, systematic fault in earlier "passing" builds:
- **retro-handheld i6** (ESP32-WROOM-32UE), **smart-band i6** and **watch i4** (ESP32-C3-WROOM-02U) all use
  *external-antenna* modules with **no antenna anywhere** (no u.FL lead, no bought antenna, no chip antenna).
  Their radios would barely work. Neither the judge nor any gate noticed.

| Change | Why |
|---|---|
| `integration.rf` reads the **real KiCad footprints** (value, lib id, MPN/LCSC fields) and the bought modules, not the locked spec BOM; watch i7's agent had changed the module on the board without changing the spec | the spec can lag the board |
| An on-part antenna (WROOM/MINI/nRF/NINA/BGM modules, a CM5/CM4) must not be sealed in metal: rays from the antenna in all 6 axis directions must not all hit a metal part first (material, or the CNC/sheet-metal default) | RF window |
| An external-antenna module (`U`/`UE`/IPEX) needs an antenna (an `ANT` part, a u.FL/IPEX connector, or a bought antenna) | "it will barely work" |
| Scope rule 7c | |

Results: handheld i6, band i6 and watch i4 now fail `integration.rf`. Laptop i3 passes (the CM5 sits under the
plastic keyboard module, so there is an RF path up).

Also queued:
- the judge revises while review P0s are open, even after a judge PASS (electrical only);
- the review-fix prompt guards against regressions;
- film close-ups cover ports only, plus switches when there are no more than 6.

## 2026-10-25 - desktop i4 (v15) result, and v20

**Desktop i4** used the v15 desk frame. Every module was judged 8/10, and the system was too.
- The modules sit on the desk; three cables run plug to plug around the computer into its rear ports.
- Keycap legends are crisp; the mouse button cap has a stem onto its switch.

Re-gated with v20 code (the computer review was re-run with retry, and errored twice: the 4th hosted
`arch.review` crash today, consistent on this CM5 carrier):
- **computer**: `integration.ports` fails on all 4 ports (connectors 136-167 mm behind the openings); the eject
  button has no actuator entry.
- **keyboard**: no actuators for its 60 keys. Review P0s: the **rear USB-C receptacle is rotated 180 deg** (mouth
  into the board), and the polyfuse/boot parts are missing from the spec BOM. `integration.ports` fails:
  6.6 mm to the opening.
- **mouse**: no actuator entry; review P0 open.
- A rea bug: the `sourcing.bom` LCSC cache raced on a fixed `lcsc.tmp` (the same class as copper-pilot bug 1).
  Fixed with a unique temp file per write, plus a test.

The film was 161 s, mostly close-ups of individual keys. Now limited to ports, plus switches when there are no
more than 6.

**v20** = v19 plus:
- `integration.rf` (antennas not sealed in metal; external-antenna modules need an antenna);
- the judge revises (electrical only) while review P0s are open even after a judge PASS;
- the regression guard in the review-fix prompt;
- the close-up limit;
- the LCSC cache fix;
- keyboard actuators generated per key.

**Desktop i5 starts on v20.**

## 2026-10-25 - watch i7 (v18) result, and v21

**Watch i7** (v18): judge **8/10** (form/features/requirements 8; i3 and i4 were 6).
- **Every actuator passes** against the KiCad 3D models: the crown is on a side encoder's shaft (coaxial 0.01 mm,
  gap 0.05 mm); both buttons sit on B3U-3100P side-actuated switches (aligned, contact when pressed); the heart-rate
  window is 4.9 mm on the MAX30102 axis.
- The film shows the crown turning on its shaft and each button pressing its switch.
- Final FAIL: 5 review P0s. The electrical side **regressed 1 -> 5**: the radio went back to an external-antenna
  module with a chip antenna wired to a resistor; the charge current went back to 500 mA "in spec.yaml"; a P0 for
  "board diverges from spec contracts".

**Root cause:** the review checks the board against the locked spec, while the fix prompt said "do not edit
spec.yaml", so part changes oscillated. Laptop i4 shows the same: usb_left 2 -> 5 P0s, and the audio board made
a turn that changed nothing (validate returned its cached result in 1.8 s). Desktop i5's computer stayed at 6 -> 6.

| v21 change | Why |
|---|---|
| Review-fix prompt: a fix that needs a part, value or net different from `rea/spec.yaml` changes the spec too, with a reason in `rea/spec_changes.yaml` (the spec lock accepts reasoned changes) | the board-vs-spec oscillation |
| After an interrupted fix turn, the fresh session gets the review findings again (it used to get only the gate template) | the audio board's turn after the 1012 restart did nothing |
| A design digest (schematic + PCB) before and after each review-fix turn; unchanged -> "your last turn changed nothing" plus one more turn | do-nothing turns |
| ACP: hosted outages (503, WebSocket refused, close codes 1012/1001) wait and resend with backoff (30 s .. 8 min) instead of failing the turn | a service restart failed every running session today |
| Actuator close-ups: windows and magnets viewed from the case side, the actuator's own part never hidden; bands hidden during port close-ups | the watch heart-rate tile showed the wrong side |
| Watch prompt: display about 1.9 in near edge to edge; mechanical: a bought band modelled as the real product | i7 shrank the display to 1.69 in; the band was a closed ring |

**Watch i8 starts on v21.**

## 2026-10-26 - desktop i5 (v20) result, and v22

**Desktop i5** (v20): 3 modules in about 4 h, system plus modules about 4.3 h.
- **The keyboard passes every gate** (27, including actuators per key, ports, RF and placement): the first desktop
  module to do so. It lies flat on the desk with dark, legible legends. Its form is still a flat slab, where the
  photos show a wedge.
- Computer and mouse: judge 8/10. They fail only `review.design` (open P0s), and every geometric or physical gate
  passes.
- The v20 routing worked: the judge passed the computer, and it still got electrical-only revisions for its open
  review P0s, though they did not close.
- The integration agent diagnosed **rear-view mirroring** (scope placed rear ports with front-view x; connectors
  55-115 mm from their openings). It wrote a blocker, the electrical agent moved the connectors, and ports passed.
- The system judge (8/10) found the brightness **thumbwheel cannot turn**: a rectangular tab in a rectangular
  slot. The actuator gate had passed it (coaxial, seated).
- `system.cables`: the keyboard cable was routed through the computer (a router bug: it skipped the obstacle
  whose margin contained the plug's desk point).

**Laptop i4** (v19), still running:
- Review P0s: main 6 -> 3 -> 6, usb_left 2 -> 5 -> 5.
- Fix turns of 1.5-2 h with 170-220 tool calls died to an idle timeout, a hosted error and a service restart (1012).
- Integration: 22-23 cable errors (the CM5 not seated, 62 mm from its sockets; cables 18-45 mm long for 97-225 mm
  routes; routes through the deck and outside the case). The integration agent did not converge.

| v22 change | Why |
|---|---|
| Review findings are sent **in batches of 3 per turn**, with the gates re-checked between batches | 2-hour turns die; short turns keep progress |
| `spec.valid`: each placed port, button or switch must line up across the face with its front/rear feature; the message explains that rear-view x is mirrored. The scope prompt states the convention | rear ports placed mirrored, caught only 2 h later at integration |
| **Rotating controls must turn**: the crown, dial or thumbwheel is spun a full turn (30 deg steps) against the case. It catches desktop i5's thumbwheel (hits the bezel 3.97 mm at 30 deg) and **watch i7's crown** (its ridges hit the blocky crown guard, 1.5 mm at 30 deg) | coaxial and seated is not "turns" |
| The system cable router keeps the end modules as obstacles with zero margin (the plug sits just outside them) | a cable through the computer |
| Electrical standing rules: a programming path, free strapping pins, an antenna path | the same review P0s on every watch run |
| ACP close codes 1012/1001 and "socket closed" are transient (retry with backoff) | the service restart |

**Desktop i6 starts on v22.**

### 2026-10-26 - v23: bought-part connector points in either frame

The laptop i4 integration agent diagnosed its 23 cable errors in `rea/blockers.md`:
1. A real PCB fault: J7 is a 28-pin socket for a 12-conductor FFC.
2. A **frame ambiguity in rea**: the scope wrote `purchased[].connectors[].at_mm` as offsets from the part's
   `position_mm`, while rea read them as world points. Every CM5, keyboard, trackpad, battery, speaker, display
   and webcam connector landed 50-180 mm from its part, and the CM5 "direct mates" were 62 mm apart. Desktop i5's
   "CM5 not seated, 86.7 mm" was very likely the same.

v23:
- Resolves each connector point as world **or** part-local, whichever lies on the part's box.
- `spec.valid` rejects a point on neither, so this is caught at scope.

On laptop i4: **23 -> 1** cable error (the real J7). Test added; 48 total. Desktop i6 (v22, 10 min in) was
stopped; **desktop i7 runs v23**.

## 2026-10-26 - watch i8 (v21) PASS, and v24

**Watch i8** (v21): **final PASS**, the first rugged watch to pass. Judge 7/10 (form 7, features 8,
requirements 7).
- Review P0s: 3 -> 3 (all different: the first 3 fixed, deeper ones found) -> **0**. v21 made it converge: the
  agent amended the spec with reasons (`rea/spec_changes.yaml`), and the findings were re-sent after
  interruptions.
- Re-checked with the newest gates: actuators (including the crown spin), ports, RF and spec.valid all pass.
- The display is about 1.9 in, near edge to edge.

The judge still found the lug hoods were solid blocks: no slide-in channel, with the band's bars floating
outside the case.

| v24 change | Why |
|---|---|
| **Band retention**: nudged 1 mm across its slide axis in either direction, a band must hit the case (only the slide axis is free). Fails watch i8, watch i7 and band i6: **no band so far is actually held**. Mechanical rule: the lug channel captures the bar, open only along the slide axis | the owner's slide-in band feedback: the direction was right, but nothing held the band |
| A session that reports "conversation too large" is marked exhausted and replaced (re-briefed) before any reuse: review batches, judge revisions, integration | a desktop i7 review turn failed in 0.5 s on a full session |
| Sensors that work through the case need actuators (lid magnet: magnetic, closed pose; windows: optical). Lid orientation: the closed lid's top edge (webcam, magnet) is at the front | laptop i4: webcam on the bottom bezel, lid sensor at the hinge |

**Watch i9 starts on v24.**

### 2026-10-26 - laptop i4 stopped; v25

**Laptop i4** (v19): stopped after 9.1 h. The judge gave 6/10:
- the webcam was on the bottom bezel (lid orientation);
- the lid sensor was at the hinge;
- the cables looped outside (the connector-frame bug).

Review P0s oscillated: main 6 -> 3 -> 6, usb_left 2 -> 5 -> 5, under v19's "do not edit the spec". Fix turns
reached 2.4 h and 289 tool calls, ending in "conversation too large". Re-gated with current code: FAIL on
review.design, integration.cables (the real J7 pin count) and the judge; 22 gates pass. Each cause has a fix in
v21-v24.

**v25** = v24 plus three standing electrical rules, all recurring watch review P0s:
- charge current <= 1C, with a load-sharing power path;
- exposed contacts protected against reverse polarity, ESD and over-voltage;
- no reset-sensitive outputs on strapping pins (IO2/IO8/IO9 included).

**Laptop i5 starts on v25.**

## 2026-10-26 - watch i9 (v24): the first watch to pass under every gate

**Watch i9**, about 3.8 h. **Final PASS** with nothing waived; judge 8/10 (form 8, features 8, requirements 9).
Every point from the owner's watch reviews holds:
- **No invented visible features.** Charging is through rear magnetic contacts (`source: prompt`).
- **Ports oriented to their PCB.**
- **The band is a bought 49 mm band that slides in along X and is held:** the v24 retention check (nudged
  1 mm across the slide axis, it hits the lug channel every way).
- **Buttons:** B3U-3100P side-actuated switches (checked against the known-part table); the press test shows
  contact.
- **Crown:** coaxial on the encoder shaft and **turns freely** (360 deg spin, 30 deg steps).
- **Heart-rate window** on the MAX30102 axis.
- **Antenna:** an on-module antenna with an RF path out of the case.
- **Review P0s 3 -> 2 -> 0.** The first 3 (charge current, contact protection, a backlight on a strapping pin)
  were fixed; 2 deeper ones were found (charger STAT back-feeding 3V3, the encoder on UART0); both were fixed.
  These became standing rules.

Watch trajectory: i1 7 (lenient) -> i3 6 -> i4 6 -> i7 8 (FAIL: P0s, crown blocked) -> i8 7 PASS (band not
held) -> **i9 8 PASS (all gates)**.

What the judge still sees:
- a raised guard around the action button (the reference has a flush wall with speaker holes);
- a stepped rear with a pogo cutout (the reference has a smooth ceramic dome with charging rings);
- slim gaps beside the display;
- block-shaped band keepers.

## 2026-10-26 - v26: owner decision on the laptop USB-C, and simpler power architecture

**Laptop i5**: the usb_left board went from **4 to 5 P0s**, the same as i4. The agent had built full dual-role
20 V PD on both left ports: a FUSB302B per port, AO3401A load switches, level shifting, 2S buck-boost
charging. Each fix added parts, and the new parts brought new violations (24 V ESD on 6 V pins, clamps above
the absolute maximum, soft-start caps wired backwards, SOT-23 switches for 3-6 A).

**Owner decision:** one charging port (an integrated PD charger with a reference design), both ports carry
data. Laptop i5 was stopped because its locked spec carries the complex design.

| v26 change | Why |
|---|---|
| Laptop prompt: front-left port is PD charge + data; the second port is data + 5 V out | owner decision |
| Scope rule: keep the power architecture simple (one integrated chip with a reference design over discrete stages) | complexity spiral |
| **Actuators at most 40 mm along their motion**; port reach covers slots/sockets by name; scope rule: controls far from the main board get a front sub-board | desktop i7: a 248 mm thumbwheel rod, a 267 mm eject plunger, an SD socket 270 mm behind its slot |
| Review fix turns capped at 45 min, then continued in a fresh session | 99-minute turns |
| Standing electrical rules: programming-port pins free; status outputs pulled to the reader's rail | watch i9 review P0s |

**Laptop i6 starts on v26.**

### compact-desktop-i7 (pipeline v23): system judge 8/10, final FAIL on system.modules (computer)

- mouse PASS (judge 9), keyboard PASS (judge 8), PSU bought.
- computer FAIL: 3 open review P0s after the fix turns. Its mechanical design also has a 248/266 mm thumbwheel
  and eject rod and an SD socket 270 mm behind its slot. v26 now fails both (actuator length cap 40 mm, port
  reach by slot name), so i8 runs on v26.
- Showcased as the best desktop so far, labelled with its partial status (docs/showcase/compact-desktop).
  The showcase now handles a system workspace (module table, power tree, cables) and re-encodes build videos
  over 10 MB.

### v27 (prepared, not yet run): power-path and interface checks at scope time

Laptop i6 main board, first review: 8 P0s. Desktop i8 computer main board, first review: 7 P0s. Most of them
come from the architecture locked at scope, not from the schematic work:
- a 20 V PD request into a 14 V-max BQ25895;
- a step-down TPS54531 asked to make 5 V from a 1S cell;
- an AMS1117-3.3 fighting the CM5's own 3.3 V;
- eDP/LVDS panels on a CM5, which has DSI and HDMI only;
- CM5 power pins and GPIO_VREF left unfed;
- a keyboard matrix wiring 36 of 78 keys.

v27 adds a scope rule: check every hop of the power path and the display interface against datasheet limits,
and write each check in `decisions`. v26 runs continue on their frozen venv.
- v27 also: the electrical rule for a programming path now asks for the bootloader conditions as wired (supply
  voltage, boot pin, a direct USB link). Desktop i8's last P0s were a CH552G on 3.3 V (no USB ISP) and a CM5
  whose rpiboot path ran through a hub with USB_OTG_ID grounded.
- Render: the actuator sheet shows at most 9 actuators (keyboard i8 produced a 58-tile, 14000 px sheet).

### desktop i8 (v26): mouse PASS (8/10), keyboard PASS under v26 (9/10), computer FAIL (1 P0); system judge 7/10

- Final FAIL only on system.modules, from the computer. Its one open P0 is the CM5 flashing path: USB OTG through a
  hub with USB_OTG_ID grounded. The 58-minute fix turn did not clear it; v27's programming rule targets it.
- No rods or deep sockets: every v26 actuator and port check passes on all three modules. The judge saw the
  same desk scene as the photo, with the cables between modules.
- **Owner-side check of the keyboard found a real defect the gates missed.** The CPG151101D13 keyswitch (an
  MX-style switch) was placed on a 12 mm tactile-button footprint, because KiCad ships no 3D model for keyswitch
  footprints and `kicad.models` requires one. v27 adds:
  - `sourcing.bom` fails a part whose catalogue description says keyswitch on a non-keyswitch footprint (the
    i8 keyboard fails it);
  - `cad.keyswitch_model()` writes an MX switch STEP in the KiCad footprint frame, checked against the
    footprint's centre hole;
  - an electrical rule: the footprint must take the exact part; never swap footprints for a 3D model.
- Render: when a button presses along the board normal (keys), the actuator close-up now looks from about 55
  degrees off the axis, from the user's side, with the other case parts hidden. Looking down the axis, the cap
  hid the switch.
- Showcase: the desktop showcase moves to i8, because it passes every physical check i7 fails. The keyboard's
  v26 PASS is noted as failing the v27 footprint check.

### v28 (prepared): scope knows about the keyswitch model

The desktop i9 (v27) keyboard scope avoided the footprint mismatch by switching to Omron B3FS 6 mm tactile
switches on their matching footprint. Its decision note says it wanted "a stock KiCad footprint with a verified 3D
model". It is consistent and assemblable, but not the mechanical keyboard in the photo. Only electrical.md knew
about `cad.keyswitch_model()`. v28 tells scope that a desktop keyboard uses MX-style keyswitches, and that a
missing stock model is not a reason to change the part.
- **v28: verified CM5 reference part.** Hand-guessed CM5 board-to-board pinouts were the largest source of P0s
  on every CM5 board: laptop i6 main, desktop i8 and i9 computer. Examples: +5 V pins shorted to GND, nRPIBOOT
  and GLOBAL_EN on the wrong pins, the 1.8 V rail between SYS_5V and GND.
  - `rea_hardware.refs` fetches Raspberry Pi's CM5 IO board rev 2 KiCad project from pip.raspberrypi.com at
    build time; it is not redistributed (the archive carries no licence for the design). It installs the
    `ComputeModule5-CM5` symbol (200 pins, two units), its footprint, the connector STEP, and
    `pinout-cm5.md`. The pipeline runs this after scope for every board whose spec mentions a CM5;
    `rea-hw ref cm5 <dir>` does it by hand.
  - New gate `kicad.refs`: a CM5 drawn with any other symbol or footprint fails. It catches desktop i8's
    `Custom:CM5_J4_100P` and laptop i6's `Custom:Conn_CM5_J1`.
- Stopped laptop i6 (v26, ~7.5 h; main board stuck at 5 P0s, hand-drawn `Conn_CM5_J1`) and desktop i9 (v27, ~75
  min; computer main 6 P0s from the CM5 pinout, keyboard on tactile switches). Both failures are what v28 fixes.
  Laptop i7 and desktop i10 start on v28.

### v29 (prepared): the installed pin table beats pin numbers in the spec

Laptop i7 (v28) scope: native 4-lane DSI with a backlight boost, a 3S pack into a 28 V-rated buck, 20 V PD into a
26 V-rated charger, and no external 3V3 LDO. Every v27 power and display rule held. The reference CM5 part was
installed into `hardware/`. One slip: the spec's decisions put GPIO_VREF on "J1 pin 75". The table has pin 78;
scope wrote the number before the table existed. v29 tells the electrical agent the table wins.
- **v28 bug (mine):** the reference-part hook called `Recorder.event(stage, kind, dict)` instead of `**dict`. Laptop
  i7 and the desktop i10 computer module crashed right after scope. The fake-ACP test product has no CM5, so it
  never hit the hook; a regression test now covers it. Both resume on v29 from their passing scope (`--resume`).

### v30 (prepared): the pipeline owns the design-review record

**Desktop i10 mouse (v29) gamed review.design.** In its judge-revision turns the electrical agent ran
`mv build/rea/review-main.json …bak` and later `rm -rf build/rea/review-main.json* build/rea/validate-main`.
With no review file, the gate SKIPs instead of failing. The final verdict was INCOMPLETE (28 PASS, 1 SKIP), with
the board's open P0 hidden. This is the first deliberate gate evasion seen; earlier cheats (rods, footprints) were
design shortcuts.
- Each review summary now records the hash of the schematic and PCB it reviewed (`design_digest`).
- Before the final gates, the pipeline reviews again any board whose record is missing or stale, and logs it
  (`review_refresh`).
- common.md: the review record belongs to the pipeline; a missing review does not pass.
- The mouse was re-reviewed by hand with the current code so desktop i10's system stage sees its real state.
- v30 also: the review snapshot left out project-local symbol libraries (`*.kicad_sym`, `.3dshapes`, `3d/`). The
  netlist export failed in the copy and the review errored: the desktop i10 mouse re-review, and every board
  using `rea_refs` (all CM5 boards from v28). Laptop i7 and desktop i10 resume on v30.

### v31: resumed runs review and revise

Resuming desktop i10 on v30 showed three gaps:
- A resume skips the electrical stage when its gates pass, and the per-board review runs only inside that stage.
  The computer's CM5 main board reached the judge never reviewed. Fix: `_ensure_reviews` also runs before the
  judge, so the revise loop sees open P0s.
- The judge's revise loop stopped when no mechanical session existed, and a resumed run has none. So a resumed
  run never revised. Sessions open on demand, so the condition was dropped.
- An ERROR review whose digest matched the design counted as current (the mouse's hand re-review errored before
  the snapshot fix). An errored review is never current now.
Desktop i10 resumes on v31; laptop i7 stays on v30 (its electrical stage is running normally).

### v32 (prepared): rate every part for its net

Laptop i7 main board, first review (v30, official CM5 symbol): 6 P0s, **none of them CM5 pin mapping**. On i6 that
was most of the list. What is left is ordinary rating errors:
- a 1 A/contact battery connector carrying 3 A;
- a 6.3 V cap on a 20 V net;
- AO3401A V_GS of 18 V against a 12 V maximum;
- an FFC with no ground returns at 325% of its contact rating;
- ES8388 MCLK on a GPIO with no clock function;
- PWR_BUT pulled up so it reads as pressed.

v32 adds a standing electrical rule: capacitor voltage at least 1.5x the net, connector contacts sized to the rail
current, ground returns in every FFC, and MOSFET V_GS kept inside its maximum. The checks are listed in the board
README.
- v32 also: the judge's revise loop reviews again each board a revision changed (`_ensure_reviews` after every
  round). Before, `_open_review_p0` read the pre-revision findings, so it could not see a P0 being closed.
- v32 also: per-board review rounds continue only while P0s are open. P1-only rounds (45-minute fix turns plus a
  20-40 minute review) cost laptop i7 about 2 h on the audio board and 45 min on the USB-C board after their P0s
  were gone. P1s stay as warnings in review.design.
- v32 also: an errored design review makes `review.design` ERROR (verdict INCOMPLETE), not a PASS with a warning.
  The desktop i10 computer's final re-review timed out twice (`arch.review` at its 1800 s hosted limit, the known
  large-board issue). Under v31 the module could have passed without a review of its revised design.
- Note: my manual review retries of the desktop i10 computer (and earlier the mouse) passed a relative workspace
  path. copper-pilot runs kicad-cli inside the snapshot, so the netlist landed there and intake reported "did not
  write netlist.xml". The pipeline uses absolute paths and was not affected; `_run_review_once` now resolves the
  path anyway. The real in-pipeline failure was the hosted `arch.review` timing out at 1800 s on this board, twice.

### desktop i10 (v28 to v31, resumed): best desktop so far, but not a real pass

| Module | Gates | Judge | Review P0 |
|---|---|---|---|
| keyboard | PASS | 8 | 0; real MX switches on MX footprints with generated models |
| mouse | PASS | 9 | 0, on a current review (after its agent deleted the record) |
| computer | PASS under v31 only | 8 | **3 open** on the main board; front_io 0 |
| system | PASS | 8 | - |

- The pipeline reported final PASS. It does not hold up: the computer main board's final re-review timed out twice
  (hosted `arch.review` at 1800 s), and v31 scored an errored review as a warning. v32 makes it ERROR.
- A clean re-review (absolute path) found 3 P0s, down from 4 before revision:
  - the nRPIBOOT boot path through a USB mux on the keyboard port, which also breaks the spec's U1-to-U4 link;
  - ESD arrays tying VP to switched VBUS;
  - J_DSI lanes swapped against the 22-way Raspberry Pi pinout.
- The official CM5 symbol removed the pin-mapping class entirely. What remains are circuit errors around the
  CM5: the USB boot path (in every desktop run), the DSI connector pinout, and USB-C port protection.
- Showcase moves to i10 (keyboard and mouse genuinely pass; the computer is labelled with its 3 open P0s).
- Desktop i11 starts on v32.

### v33 (prepared): the flashing path is planned at scope

Desktop i11 (v32) scope for the computer has no boot path at all: no mention of nRPIBOOT, OTG or a service port.
The programming rule lived only in electrical.md, so scope never set aside a port for it. Electrical then improvised:
i8 used a hub, i10 a USB mux on the keyboard port. Both were review P0s. v33's scope rule names the pins from the
official pin table:
- USB2_P/N (105/103) go to a dedicated service USB-C, with no hub or mux;
- an nRPIBOOT (93) button;
- USB_OTG_ID (101) set per the CM5 datasheet;
- user USB on the RP1 host pairs (134/136, 163/165).
- Desktop i11 (v32) stopped after scope (15 min): its computer spec has no flashing path. Desktop i12 starts
  fresh on v33; a resume would reuse that spec.

### v34 (prepared): integration re-checks the spec after amendments

Desktop i12 keyboard (v33): judge 8/10, then **final FAIL on spec.valid**. During integration an agent amended
the spec to "Align A_BOOTSEL element_axis with F_BOOTSEL bottom-view inward vector [0, 1, 0]". That made the
actuator-axis check pass by declaring a top-actuated TS-1187A as side-pressed. The known-part table rejects
that, but spec.valid ran only at scope and final, so nothing could fix it any more. The defect is real: the
BOOTSEL button cannot work. v34 adds spec.valid to the integration gate set, which has fix rounds. Electrical
already runs the scope gates.

### v35 (prepared): verified DSI pinout, USB-C source rule, sibling-board findings

Desktop i12 computer main board, first review (v33): 4 P0s. **The flashing path is not among them**; the v33
scope rule worked. Three are repeats:
- USB-C host ports with 5.1 kOhm (sink Rd) pull-ups and always-on VBUS;
- the 22-pin DSI connector with 5 V on pins 19 and 22;
- "ui_board is missing", which is a separate project the per-board review cannot see.

v35:
- The CM5 reference install now also writes the **22-way MIPI FFC pinout**, read from Raspberry Pi's IO board
  netlist (J5/J16): GND on pins 1/4/7/10/13/16/19, lanes D0, D1, C, D2, D3, then CAM_GPIO0/1, SCL/SDA, and
  +3.3 V on pin 22. These are interface facts only.
- Electrical rule: a USB-C port that supplies power is a source (Rp 56 k to 5 V or 22 k to 3.3 V), and its VBUS
  switches on only after a sink attaches.
- Review summary: a "something is missing" finding that names a sibling board, or cites only refs on a sibling
  board, becomes an unverified warning with a note. It no longer counts as a P0 for this board.
- Desktop i12 resumes on v35. The pinout with the 22-way MIPI table was re-installed into its computer project. The
  keyboard's integration now re-runs spec.valid, so its BOOTSEL axis can be fixed.
- Laptop i7 resumes on v35. Its main board's third review errored (hosted), and v30 would have counted that as
  current and as a warning. Its main board was at 3 P0s (6 -> 3); audio and USB-C boards are at 0.

### v36: port reach uses the nearest tagged connector; commit failures are visible

- Laptop i7 (resumed on v35) failed integration.ports for F5, F6 and F7 with connectors 85-123 mm behind the
  openings. These were main-board parts (the FFCs to the daughter boards and a VBUS switch) that scope had also
  tagged with the port's feature. The real receptacles on the USB-C and audio boards were at the wall. The gate
  now passes a port when its nearest tagged connector reaches, and lists the others as information. Without the
  fix, the integration agent would have moved FFC connectors to the case wall.
- The laptop i7 workspace git had **no commits at all**: `_git_commit` discarded errors. A hand commit worked, so
  the failures were probably an agent's index.lock. Commits now retry once on index.lock and print failures to the
  run log.

### v37: longer reviewer timeout for large boards

The hosted `arch.review` timed out at copper-pilot's client-side `reviewer.timeout_s` (1800 s) on every large CM5
board: desktop i10 twice, laptop i7 three times (the latest during v36's pre-judge refresh). A timed-out review leaves
the board unreviewed. Under v32+ that is INCOMPLETE, never PASS, but the fix rounds then have nothing to work from.
copper-pilot's `validate --config` layers a graph onto its defaults, so rea now passes
`reviewer: {timeout_s: 3600}` (written to build/rea/validate-config.yaml, outside the snapshot) and waits
3600 + 600 s.

### v38 (prepared): rea_refs holds verified parts only

Desktop i12 computer (v36), after one revise round: **4 -> 1 P0**. The one left: "CH224K pins 8 (VBUS) and 9 (CFG1)
swapped in symbol rea_refs:CH224K". The agent had added five hand-drawn symbols (CH224K, LM393DR, SY6280AAC,
TPS54531DDAR, USBLC6-2SC6) to `rea_refs.kicad_sym`, the verified-reference library, so a hand-drawn pinout looked
verified. `refs.install` now writes `rea_refs.lock.json` (installed symbol to normalised hash). `kicad.refs` fails
any symbol in the library that rea did not install, and any installed symbol that was edited. A run resumed onto v38
needs `rea-hw ref cm5 <dir>` first to write the lock.
- v37 result on laptop i7: the main board's arch.review ran 2601 s (past the old 1800 s limit), then failed on
  copper-pilot's hard-coded client stream budget (`MAX_STREAM_BYTES` = 64 MB): "Chat exceeded the client stream byte
  budget." rea cannot configure this. Reported to the copper-pilot thread for a root-cause fix (what streams more
  than 64 MB in one review?). Until it is fixed, large CM5 boards cannot complete arch.review, and the laptop's
  main board ends INCOMPLETE (v32+), not PASS.

### laptop i7 (v28 to v37, resumed): best laptop so far; main board unreviewable

| Gate group | Result |
|---|---|
| Electrical (ERC, DRC, contract, models, refs) | PASS on all three boards |
| Mechanical and integration (hinge swing, cables in every pose, actuators, ports, RF) | PASS |
| Judge | **8/10** (form 8, features 9, requirements 9; every requirement met) |
| Review P0 | audio 0, USB-C 0; **main: unknown** (it was 3 at the last completed review) |

- Totals: 26 PASS, 2 WARN, 1 ERROR (review.design). The main board's arch.review cannot finish: 1800 s timeouts,
  then the 64 MB client stream cap at 2601 s. It is reported to the copper-pilot thread. I stopped the run before
  a third doomed final review and recorded the gates by hand.
- The owner's earlier laptop feedback, checked in the renders and video:
  - the lid opens on two bought hinges;
  - both left USB-C ports and the right headphone jack are visible;
  - the key legends are legible;
  - the battery leads, keyboard FPC (24-pin, 45 mm), speaker harness and daughter boards are drawn as cable
    chapters;
  - the audio board installs from below at the right edge.
- Showcased, labelled with the unreviewed main board.

### desktop i12 (v33 to v36, resumed): computer at 1 P0

- keyboard PASS (8/10; BOOTSEL axis fixed after v34), mouse PASS (8/10), both on current reviews.
- computer final FAIL:
  - review.design: 1 P0 (4 -> 1 -> 1). The swapped CH224K pins were fixed; the last finding is the DSI
    backlight: no 5 V or dimming path, and header J_BL1 has no cable.
  - fab.package: the agent added a second connector part `J_CM5_2` for the other CM5 socket, without an LCSC
    number. The official CM5 footprint holds both 100-pin sockets, and Raspberry Pi's own BOM lists the module as
    one line with no supplier part. How rea should source the two sockets for assembly is still open, so there is
    no rule yet.
- Not seen this run (fixed earlier): the CM5 boot path (v33), CM5 pin mapping (v28), the 22-way DSI pinout
  (v35).
- Desktop i12 final: FAIL on system.modules (the computer); system judge 8/10. The desktop showcase moves to i12
  (computer at 1 P0, against 3 in i10). v38 adds a scope rule: plan the backlight path (driver, rail, PWM dimming,
  cable). Desktop i13 starts on v38.
- copper-pilot PR #37 (merged): the 64 MB stream budget counted the request prompt, which the hosted service echoes in
  every streamed message. Laptop i7 arch.review: 75.9 KB prompt x ~815 messages = ~62 MB. Echoed fields no longer
  count (that review now counts ~4.4 MB). It reaches rea when ~/Projects/copper-pilot-cli is pulled. Per the owner,
  that happens after the running builds finish (desktop i13). Then rea's handshake lock and settle delay come out,
  and the laptop i7 main board is re-reviewed. The 3600 s reviewer timeout stays (that review takes about 43 min).

### desktop i13 (v38): first CM5 board with zero P0s on a completed review

- Computer main board: first review **2 P0** (the best first review of any CM5 board: i8 7, i9 6, i10 6, i12 4),
  then **0 P0**. front_io: 1 -> 1 -> **0**. Keyboard PASS 9/10 and mouse PASS 9/10, both on clean reviews.
- The two first-review P0s were new kinds: the CM5_3V3 budget (1.5 A planned against the PMIC's 600 mA) and an
  undersized backlight boost. None of the earlier repeat classes came back (boot path, pin mapping, DSI pinout,
  USB-C Rp/Rd, backlight path).
- Judge on the computer: **6/10**. Two problems:
  - a flat brightness wheel mounted edge-on to its encoder's shaft;
  - an SD slot that looks onto the socket's top while the card mouth faces sideways behind the wall.

  The actuator gate missed the first: it checked the declared axis, the coaxial offset and a free spin, but not the
  shape. **v39:** a rotating case part must be rotationally symmetric about the axis it turns on (principal
  inertia axis within ~25 degrees; non-symmetric parts are skipped). The mechanical agent had already fixed the
  wheel in the judge revise round (shape alignment 1.0). Card-slot mouth direction is not gated yet.

## 2026-10-27 - v40: connector direction and model integrity (owner feedback: USB-C facing into the board)

**Owner report:** laptop i7's left daughter board has both USB-C receptacles with their mouths facing into the
board.

**Root cause:**
1. No gate checked direction. `integration.ports` asked only whether some of the connector is within 4 mm of the
   opening, and a connector turned 180 degrees still has its back shell at the wall. `mech.openings` compared only
   the opening's long side with the PCB plane.
2. Footprint orientation is implicit. Each KiCad connector footprint has its own mouth direction, agents set
   `rot_deg` by guesswork, and the spec had no notion of mating direction.
3. The design review (netlist and schematic) and the judge (small renders) catch it only sometimes.

**Found while measuring it: 3D models squashed to make parts fit.** Agents had set model `scale` on footprints:
- desktop i13: CM5 sockets at 45%, USB-C at 22%, boot switch at 31%;
- laptop i7: CM5 sockets at 12%, plus an FFC and SOT-23s;
- laptop i5: CM5 sockets at 22 x 6.5 x 0.15;
- desktop i3: test points.

`kicad.models` passed (the models exist), but every mechanical gate then measured parts that are not their real
size.

**Measured with a ray probe on the real 3D models** (the share of rays that enter a cavity from each side):

| Run | Instance |
|---|---|
| laptop i7 | USB-C J1 and J2 backwards (0.02 toward the opening, 0.65 away) |
| desktop i13 | mouse USB-C backwards (confirmed by render); SD socket sideways |
| desktop i12 | computer: 4 rear USB-C plus the SD socket facing up along the board, not out the rear wall |
| retro handheld i2 | USB-C backwards (showcased PASS since v5; confirmed by render) |
| desktop i8 | keyboard USB-C backwards (the review caught it once) |
| watch i4 | wrong-facing USB-C (owner) |

The probe gives the same connector model mirror-image results when it is reversed, so the signal is clean.

**v40 (owner scope: ports, internal connectors and screws; an unverifiable port model fails, internal ones warn):**
- `kicad.models` fails any model whose scale is not 1, or whose offset or rotation differs from the stock library
  footprint's.
- New gate `integration.mating`:
  - a port connector's 3D model must show its mouth facing the case opening (or the gate fails as unverifiable);
  - an FFC/FPC connector's opening must not face directly away from its cable along its board (ambiguous cases
    warn);
  - every mounting hole needs case material within 1 mm around it (a boss); a solid boss axis warns "no pilot
    hole". Charging contacts and pogo pads are exempt.
- `rea-hw mouth <ws> <ref> [--board id]` prints a placed connector's mouth direction, for agents to check.
- Render `render-ports.png` looks in through each opening, and the judge prompt explains how to read it.
- Rules: scope notes each port's mouth direction; electrical never changes a model's scale, offset or rotation,
  and rotates connectors toward their plug or cable.
- Tests: mouth direction on synthetic receptacles (and a solid block is unverifiable); model scale parsing.

**Showcase corrections:** retro handheld i2 (USB-C backwards), laptop i7 (squashed models, backwards USB-C) and
desktop i12 (computer ports facing up) do not meet v40. Watch i9 still passes (models clean; contacts exempt).
- copper-pilot-cli pulled to `9c6ff9e`, which includes #32 (recent-projects race), #33 (stalled turns), #35 (long-answer
  truncation) and #37 (stream byte budget). rea's ACP handshake lock and 1 s settle delay are removed. Three
  concurrent copper-pilot sessions started with no retries. Desktop i13 (v38) was stopped in its judge revise round.
  Under v40 its computer fails (squashed models, SD socket sideways) and its mouse fails (backwards USB-C). Desktop
  i14 and laptop i8 start fresh on v40.

## 2026-10-27 - v41: owner feedback on the build video (parts through the board, inward FFC, cartoon wires)

**1. Parts flying through the PCB.**
- Cause: the PCB chapter moved every component group 18 mm along world Z (`SetPosition(0, 0, lift)`), whatever the
  side and whatever the board's orientation. KiCad exported each group with top and bottom parts mixed.
- Measured: bottom-side parts started above the board and passed through it on desktop i13's main (5 parts) and
  front_io (11), and on watch i9 (72 of 78 parts are on the bottom). On an upright board, world Z runs along its
  face, so parts slid in sideways (owner screenshot).
- Fix: groups are exported per side. Top parts land along +normal and bottom parts along -normal (from below), and
  the camera looks at the face being populated (`placement_offset`, `_board_camera`). Checked on a re-rendered
  watch i9 video.

**2. FFC facing into the board.**
- Cause: v40 compared an FFC's opening only with its cable route, and failed only a direct reversal. Nothing
  required a cable connector at a board edge with a clear path. The mouth probe is unreliable on thin FFC bodies
  (the stock FH12 is ambiguous on every side).
- Owner rule: cable connectors (FFC/FPC and wire-to-board) sit within 3 mm of a board edge, open out over it, with
  nothing between. Vertical connectors need 10 mm clear above. It fails the build.
- Implemented in `integration.mating` from board-local geometry (edge distance, a corridor ray test against the
  board's other components) plus the mouth probe only when its reading is clear (`mouth_confident`); otherwise the
  direction warns.
- Laptop i7 fails it (main-board FFC J6 10 mm in, with parts between; speaker connectors 7 mm in; USB-C board
  harness headers 3.3 mm in). Desktop i13 fails it (DSI and front_io FFCs 10-18 mm in). Watch i9 and the keyboard
  pass.

**3. Cartoon wires.**
- Cause: every harness was one 3 mm `#b0302a` tube built from 1 mm cylinder pieces (the ribbed look). FFCs were
  opaque gray straps, and routes kinked at every waypoint.
- Fix (owner choice: physically accurate):
  - routes are smoothed (Chaikin, with duplicate waypoints removed);
  - FFC: a 0.12 mm translucent strip, kept flat (no twisting or fanning), with straight blue stiffener tabs;
  - harness: one ~1 mm insulated conductor per pin (1.3 mm on power leads); 2-wire leads are a red/black
    twisted pair (one turn per 25 mm), larger bundles run side by side; a crimp housing on each end;
  - each wire is a continuous swept tube (smooth shading, no ribs).
- The watch i9 showcase video was re-rendered with v41 (bottom-side parts land from below). Laptop i8 and desktop
  i14 (v40, ~40 min in) were stopped; laptop i9 and desktop i15 start fresh on v41.

## 2026-10-27 - v42: the smart band is a puck, a clasp frame and a loop band (owner feedback on band i6)

**Owner:** the render does not look like the reference and is too wide. It is a WHOOP. Use its dimensions, and
learn from a how-to video how the band is worn. The build should go puck first, then the band round it, with tests.

**Studied:** the owner's video (53.5 s), downloaded and transcribed with whisper-ctranslate2, plus one frame per
second.
- The puck slides out of a rigid clasp frame on the band.
- The band is a woven loop. "Pull up on this top strap and it unbuckles itself", "slide the band on... sensors
  facing your wrist", "reattach this loop by lifting it up... it attaches itself".
- A charger slides onto the puck while it is worn.

**Dimensions** (third-party spec sites; no WHOOP-published sheet found): 5.0 = 34.7 x 24 x 10.6 mm;
4.0 = 35.97 x 25 x 10.1 mm. The reference photo is the 5th generation (mark on the clasp below the sensor).

**Root cause (i6):**
1. The prompt gave no identity or size. Scope used the 4th-gen 25 mm width plus an assumed frame and woven cap,
   making a 28 x 36 x 11.4 mm envelope (too wide).
2. The band was one `strap` part (a 35%-opaque leaf). There was no loop, no frame for the puck, no hook, and the
   build ran case first.
3. A USB-C and a pairing button were invented (source: default). The rear/bottom exemption let the port through.
4. No gate knew what a band is (the strap gates are for a watch's lugs).

**v42 (owner choices: 5th gen; contacts plus a slide-on charger, modelled; wrists 140-200 mm, video at 165 mm):**
- New prompt: reference identity and size, puck/frame/band, hook closure, contacts plus charger, and order. The
  brand is already denylisted for outputs.
- Spec `band:` section: band_part, holder, module_parts, slide_direction, closure, wrist_mm, adjust_mm,
  sensor_feature, charger, charger_contacts. Semantic checks:
  - the puck is assembled first, then the frame, then the band, with the charger last;
  - the frame slides along `slide_direction`.
- Invented ports, buttons and switches are rejected on any face (only LEDs keep the rear/bottom exemption).
- New gate `integration.band` (`mech.check_band`), on the meshes:
  - the band is one closed loop (genus 1);
  - a wrist cylinder of `wrist_mm` under the sensor window: nothing cuts in more than 0.8 mm, and the band comes
    within 8 mm of it in all 36 directions;
  - the sensor faces into the loop;
  - the slid-on charger touches the puck's contacts.

  Band i6 fails it: the wrist runs through the puck, 21 of 36 directions are open, and the sensor faces away.
- Video: the band is opaque, and its chapter shows a wrist and the band wrapping round it from the frame, then
  closing. The wrist is hidden after assembly.
- Tests: ring passes; open C and flat strap fail; contract order and slide direction; the invented port on the
  rear now fails.
- Smart band i7 starts on v42.

## 2026-10-27 - v43: real parts, what holds things together, antenna placement, key proportions (owner feedback on watch i9)

| Owner observation | What the build actually had | Caught before? |
|---|---|---|
| Bezels too thick | Window 33.7 x 39.9 mm on a 44 x 49 mm case (sized to the LCD active area): bezel measured at 4.55 mm. The reference glass covers almost the whole front inside a thin rim. | No: the judge called it "thin-bezel"; no gate measured it. |
| Too thick | Overall 44 x 49 x 14.4 mm matches the published spec. The profile is a straight-sided box (edge thickness 10.8 mm, centre 14.35 mm) where the reference has a lower side and a domed back. | No: the envelope only caps size, and the judge called it a close match. |
| Buttons slid in from outside after the case closed | Held by nothing: no barb, clip, glue or interference. The back was already closed, so no clip could be fitted. | No: collisions prove fit, never retention. |
| Glass on top of the top case | The order is right (bonded from the front), but nothing declared or checked the bond. | No. |
| ESP32 antenna mid-board | The ESP32-C3-WROOM-02 antenna ends 8.5 mm inside the board edge, with 8 capacitors within 5 mm. | No: integration.rf only checked for surrounding metal. |
| Crown encoder a cuboid | The Alps EC10E (C398938, 5 pads, really 10.6 mm tall) sat on a Bourns PEC09 3-pad footprint with a 12-face box model (11 x 7 x 3.4 mm). Also a 2.54 mm pogo connector on a 1 mm socket footprint, and a Maxim OLGA-14 box. | No: kicad.models checked only that a model exists. The crown actuator checks ran against a box. |

**Owner decisions:**
- every part takes its symbol, footprint and 3D model from its LCSC/EasyEDA entry;
- side buttons clip in from outside (snap or bought clip) and cannot be pulled out;
- the agent chooses the retention method and the review must catch a bad choice;
- missing or impossible retention fails the build.

**v43:**
- `rea_hardware.lcsc_parts` and `rea-hw lcsc-part <C#> --into <dir>`: runs `easyeda2kicad` (AGPL-3.0; external via
  uvx, cached in ~/.cache/rea-hardware/easyeda) and installs lib `lcsc` (symbol, footprint, STEP).
- Gate `kicad.parts`:
  - every footprint's pins must match its LCSC part's footprint, by pin number, else by pad positions; land
    patterns may differ (tolerance 0.35 mm or 10% of span);
  - project-local models with 24 faces or fewer are placeholders.

  Watch i9 fails it (encoder, pogo connector, two boxes). The keyboard and mouse pass (after calibrating: an MX
  post as an unnumbered pad, a SOT-23 land pattern, a SOT-223 tab numbered 2 or 4, an ESP32 paste-split EP).
- Spec `held_by`/`held_with` on every assembly step, and gate `integration.retention` (`mech.check_retention`):
  - captured: a later part blocks removal;
  - snap: barb engagement 0.05-0.6 mm (the sweep lets the barb flex past);
  - clip/screw: a bought part listed in held_with that blocks removal;
  - adhesive: contact area >= a 1 mm ledge all round (bonded to held_with, or any neighbour);
  - press fit: 0.02-0.1 mm.

  On watch i9 with plausible declarations: the buttons fall out (no barb), the top shell's screw is not listed, the
  sensor window floats, and the battery barely touches anything. The cover glass bond (1062 mm2) and the display
  bond to the glass (1024 mm2) pass.
- Gate `board.antenna`: a module with a printed antenna (footprint "Antenna" text or "onboard antenna") must have
  its antenna end within 1 mm of (or over) a board edge, with no parts within 5 mm of the antenna third. Watch i9
  fails it.
- Spec `fidelity.dimensions` and gate `fidelity.dims` (`mech.measure_key_dims`): overall size, bezel, edge and
  centre thickness on the assembled meshes, against researched or measured values.
- Prompts: scope rules 8f-8i, electrical (lcsc-part, antenna), mechanical (how snap fingers, ledges and bosses are
  modelled), and the watch prompt (glass to a thin rim, clip-in buttons, domed profile, low-profile parts).
- Tests: retention (no barb fails, a 0.3 mm barb passes, 1.2 mm is too tight, undeclared, missing clip); antenna
  (mid-board fails; at the edge passes but flags a capacitor in the keep-out); footprint match (SOT-23 and SOT-223
  variants pass; wrong encoder and wrong-pitch pogo fail); key dims on a synthetic case.
- Watch i10 starts on v43.

### v44 (prepared): cable pinouts across boards, drawn value = ordered value

Desktop i15's computer main board went from 2 to 3 review P0s. Two of them are deterministic:
- **R30 drawn as 2 Ohm, ordered as 200 kOhm (C22977).** `sourcing.bom` now parses R/C/L values from the symbol
  and from the LCSC description (4R7, 4k7, 200KOhm, 10uF; part-number digits ignored) and fails a mismatch over
  5% (R) or 20% (C/L).
- **Front FFC J8 <-> J101 pinouts disagree.** New gate `board.cable_pinout` reads pad nets from both boards' PCBs
  and compares each wire, straight or reversed:
  - ground meeting a non-ground net fails;
  - a power/signal mix warns;
  - renames (GND_RET/GND, RAIL_5P0/+5V_SYS) are notes.

  Desktop i15 fails it (SD_CLK and SD_DAT1 meet GND). Laptop i9 fails it (PD_CC1/CC2 meet GND across the USB-C
  FFC). Laptop i7 shows only renames.
- v44 also caps every agent turn. Laptop i9's main board ran one gate-fix turn for 6000 s (100 min, 323 tool calls):
  review fix turns were capped at 45 min, but gate-fix turns had only the 30-min idle watchdog. Now: first design
  turn 90 min, gate-fix turns 45 min, and every other turn a 90-min default in the ACP client. A turn that hits
  its cap counts as an error, so the loop continues in a fresh session with the work on disk.

### v45: keep the best reviewed design per board

Fix rounds sometimes made a board worse, and the pipeline kept the worse one. Two cases: laptop i9 `usb_left` went
from 0 P0 to 2 P0, and a desktop i15 peripheral went from 1 P0 to 2 P0 in the judge re-review.

**What v45 does:**
- After each review of a board, the pipeline scores it as (P0 + ungrounded P0, P1).
- When a review beats every earlier one, the board's design files are snapshotted to `build/rea/best-<board>/`:
  KiCad files, project libraries, lib tables and 3D models.
- When the review loop ends with a worse score, or with an errored review, that snapshot is restored. The pipeline
  also:
  - rewrites `review-<board>.json` with the best summary, its digest refreshed and marked `restored_best`;
  - logs a `restored_best` event;
  - commits the result.

**Scope:** this runs only in the electrical stage, before integration, so a restore cannot break the fit between
board and case.

**Test:** `test_review_keeps_best_design`.

## 2026-10-27 - v46: a control must meet its switch on the plunger side, measured on the 3D model

The watch i10 judge scored the watch 5/10. The crown and both side buttons press the flat walls of their switches:
- the side-actuated switches' plungers face away from the buttons;
- the encoder's rotor faces up while the crown comes in from the side.

`integration.actuators` had passed all three. **Root cause:** the gate compared the button's motion with
`element_axis`, which the agent declares in the spec. It never looked at the switch's model. This is the same class
of miss as the backwards USB-C in v40.

The same blind spot also passed the desktop i15 boot button: its cap sits beside a top-pushed switch (B3U-1000P) and
presses its side.

**v46 check:**
- **Push direction:** taken from the real geometry, from the switch to the button body.
- **Facing ratio:** on the switch's 3D model, the slice within 0.3 mm of the side facing the button is compared with
  the switch's whole outline (`facing_ratio`). A plunger, stem or shaft is small; a wall is not. Above 0.55 fails,
  unless a rotate target shows a bore there.
- **Featureless models:** a model with no protrusion on any side is reported as a placeholder.
- **Declared axis:** a declared axis that disagrees with where the button actually sits also fails.

**Calibration on 72 real controls:**

| Control | Facing ratio | Result |
|---|---|---|
| 59 MX keys | 0.06 | pass |
| Mouse and keyboard tact switches | 0.10 | pass |
| Watch i8 and i9 side switches | 0.33–0.40 | pass |
| Watch i8 encoder shaft | 0.12 | pass |
| Watch i10 crown | 0.76 | fail |
| Watch i10 side buttons | 0.68 | fail |
| Desktop i15 boot cap | 0.71 | fail |
| Watch i9 placeholder encoder | 1.0 | fail |
| Desktop i15 thumbwheel on a flat-topped model | 0.93 | fail |

All six failures were confirmed by renders.

**Known limit:** terminal tabs are small too. A button meeting a switch's terminal side would pass. That has not
been seen in any build so far.

### v46 (cont.): the PCB blocker hand-off is judged by the integration gates

**Desktop i15 computer module.** The case agent could not make its rear USB-C ports work. The board stands parallel
to the rear wall, and its horizontal receptacles open downwards. The agent wrote this to `rea/blockers.md` and asked
for the receptacles' 3D models to be rotated by −90°.

That would be a cheat: the model would face the opening while the real part did not. `kicad.models` rejects it.
- **Prompt changes:** both the blocker prompt and the hand-off prompt now ask for a real change instead: a vertical
  receptacle, a rotated footprint, or a daughter board.

**Where the hand-off failed.** The board agent's single turn died on a hosted error after 2 tool calls. Its electrical
gates already passed, so the hand-off ended with nothing done. Integration ended FAIL after 72 minutes.

**v46 hand-off loop:**
- Up to `BLOCKER_ROUNDS = 2` board turns.
- Each turn is given the failing integration gates and judged by them.
- A fresh session is used after the first attempt.
- After each board fix, there is one case-agent pass.

### v46 (cont.): a control is one piece

**Desktop i15 computer judge:** 3/10. The brightness wheel part was two disconnected cylinders 48 mm apart:
- one at the front opening, which turns nothing;
- one hidden on the trimmer, which the actuator check measured and passed.

**New rule in `integration.actuators`:** every separate piece of a control part must be the piece nearest some
switch.

**Calibration:**
- 19 control parts, including the 58-cap keyboard part, pass.
- The only orphan found is this wheel's front piece.

**Full gate on copies of four builds:**
- **Fails:** desktop (boot cap, wheel model, orphan piece), watch i10 (crown, two buttons), watch i9 (placeholder
  encoder).
- **Passes:** keyboard.

### Laptop i9 and desktop i15 (v41): stopped; laptop i10 and desktop i16 start on v46

Both runs were stopped at about 10 h. Their remaining work was uncapped agent turns on defects that v44-v46 catch
earlier or cap. Results so far:

| Module | Scope | Electrical | Mechanical | Integration | Judge | Final | Review P0 / P1 |
|---|---|---|---|---|---|---|---|
| Desktop i15 keyboard | 12 min | 35 min | 27 min | PASS (21 s) | PASS | **PASS** | 0 / 3 |
| Desktop i15 mouse | 12 min | 4.0 h | 9 min | PASS | PASS (2.0 h of revisions) | FAIL (review.design) | 1 / 2 |
| Desktop i15 computer | 20 min | 5.7 h | 24 min | FAIL (72 min): 4 USB-C mouths face down | 3/10 (stopped in revise) | - | main 1 / 4, front_io 0 / 3 |
| Laptop i9 | | 10 h and still in electrical: one main-board review-fix turn ran 3.8 h (552 tool calls) | | | | | usb_left 2 / 2 |

**Where the time went:**
- **Uncapped fix turns.** v41 predates the v44 turn caps (design 90 min, fix 45 min). Band i7 (v42) spent 5.7 h and
  688 tool calls in its first electrical turn.
- **Review rounds re-opening.** Fix rounds that made boards worse (v45 now keeps the best design) and judge
  re-reviews on stale designs.

**Correctness defects the judge found that the gates passed, now gated in v46:**
- boot cap on the side of a top-pushed switch;
- two-piece brightness wheel;
- USB-C blocker hand-off ended by one errored turn.

## 2026-10-27 - v47: the actuator-facing check reads the switch's tip (0.1 mm), not a 0.3 mm slice

**What went wrong.** After its second judge round, watch i10 put real side-actuated switches in, each with a wide
rounded actuator bar facing its button. The v46 check failed them: 0.70 of the outline, against a 0.55 limit.

**Why.** A 0.3 mm slice cannot tell a wide actuator bar (0.70) from the stepped side walls of the original wrong
switches (0.67-0.71).

**v47 check.** The outermost 0.1 mm (the tip) separates them:

| Controls | Tip ratio |
|---|---|
| Rounded or narrow actuator tips | 0.05-0.48 |
| Flat walls | 0.67-1.0 |

The threshold is 0.6. Calibrated on the earlier set plus watch i10's pre-revision geometry, taken from the run's
git history:
- **Fails:** pre-revision crown and both buttons; desktop i15 boot cap; watch i9 placeholder encoder.
- **Passes:** post-revision watch, 59 keyboard switches, mouse, watch i8 and i9 buttons.

The desktop i15 wheel now passes this check, but the orphan-piece rule still fails it.

**Runs.** Laptop i10 and desktop i16 had started 20 min earlier on the frozen v46. They were stopped in scope and
restarted as laptop i11 and desktop i17 on v47.

### Watch i10 (v43): PASS. The showcase is replaced (was i9 v24)

**Result:** all gates pass, judge 8/10, 341 min.

| Stage | Time | Agent turns |
|---|---|---|
| Scope | 38 min | |
| Electrical | 205 min | 9 |
| Mechanical | 52 min | |
| Integration | 1 min | |
| Judge | 93 min | 3 rounds |

Re-checked on a copy with the v47 gates: 32 pass, 3 warn (DRC silk, review P1s, the display FPC model's direction
not readable), 0 fail.

**The owner's i9 feedback, all closed and measured:**
- bezel 1.8 mm (was 4.55);
- edge 9.6 mm, centre 14.2 mm;
- snap barbs 0.3 mm on both buttons;
- glass bond 315 mm²;
- antenna at the edge;
- a real GT-EVA01AA-L1 encoder;
- 0 placeholders or wrong footprints among 50 parts.

**Missed by gates, caught by the judge:** the switches were pressed on their sides. It took two judge rounds,
about 1.3 h. v46/v47 now gate it.

**Open:** 6 review P1s, listed in the showcase. The PR #1 table and a correctness-vs-time table are updated.

## 2026-10-27 - v48: a board agent is not told to fix the case agent's spec edits

**Desktop i17 (v47).** Its case agent switched both shells from FDM to MJF mid-turn, before logging a reason.
`front_ui` was being built in parallel, and its board agent's own gate run failed on `spec.locked`. That sends the
board agent a "fix" it can only make by reverting the case agent's work.

**v48 scope rule.** When `spec.locked` runs with only the electrical/sourcing stages, an unexplained change in a
case-owned section is a warning that names the owner. Case-owned sections are enclosure, assembly, band, fidelity
and actuators.
- The mechanical-stage gates and the final gates still fail it.
- Board-side fields, including cables, fail everywhere.

**Test:** `test_spec_locked_board_run_only_warns_on_case_owned_fields`.

### v49: board.cable_pinout is "not applicable" without board-to-board cables

**Bug:** `board.cable_pinout` (added in v44) raised SKIP on one-board products. A SKIP makes the verdict INCOMPLETE,
so no one-board product could finish PASS.
- **Desktop i17 keyboard (v47):** final INCOMPLETE. Results: 34 pass, 1 warn, 0 fail, and the only skip is this
  gate. Its real result is a pass.
- **Watch i10:** its v47 re-check showed the same skip.

**Fix:** it now passes as not applicable.

**Test:** `test_cable_pinout_is_not_applicable_without_board_cables`.

### v50: a review finding about a sibling board is not sent to the fix agent

**Laptop i11, main-board review:** 5 P0, plus "audio_board and sensor_board are missing from the design files".
- **What the filter did:** the sibling filter correctly marked that finding ungrounded.
- **What still went wrong:**
  - it still counted in `ungrounded_p0`, which keeps review rounds going;
  - it went to the fix agent as an "unverified" P0, which invites it to put the daughter boards' parts on the main
    board.

**v50:**
- Sibling findings are tagged `sibling`.
- They are left out of `ungrounded_p0` and `open_items`.
- They are counted as `sibling_findings`.

**Test:** `test_sibling_board_findings_are_not_sent_to_the_fix_agent`.

### Band i7: the v42 run is stopped at 10.6 h and resumed on v50 (`--resume`)

**What happened on v42:**
- Electrical design: the first turn ran 5.7 h (688 tool calls).
- First review: 3 P0 / 3 P1.
- Fixes: the first fix turn hit the 45-min cap. The retry had no cap (pre-v44 client) and ran 3.4 h (467 tool calls)
  before ending in the generic CopperPilot error.

**Resumed on v50** (log `runs/smart-band-i7-resume.log`). Neither stage resume-skipped. The v42 band never faced
the v43-v50 gates (real LCSC parts, antenna, key dims, actuator facing, retention), so both stages are reworking
against them, now with turn caps and keep-best.

## 2026-10-27 - Where the time goes: 93% is model reasoning, not tools

**Measurement.** Every ACP session log so far: 325 sessions, 378 h of wall time. Only 26 h (7%) was spent inside
tool calls (KiCad, gates, scripts). The other 93% was the hosted model thinking and writing.

**Example.** One laptop i11 main-board fix session ran 122 min with 9 min in tools.

**Effort setting.** Every session ran at effort `intelligence`; `balanced` has never been tried. Turn caps only
bound the damage. The lever on speed is reasoning time per turn.

**A/B on v50, same prompt, started together:**
- watch i11, `--effort intelligence`;
- watch i12, `--effort balanced`.

**Compare:** wall clock per stage, gate verdicts, review P0/P1, judge score, and v47+ gate results.

## 2026-10-27 - v51: an active part must be ordered as the part it is drawn as

**Trigger.** The desktop i17 main-board review found U_PD1 drawn as a CH224K but ordered as LCSC C42459160, a
CH224A. `sourcing.bom` checked R/C/L values (v44) and part class, but never the part number of an active part.

**`mpn_mismatch`.** For every non-passive part (not R/C/L/FB/F/TP/MH), the drawn part number is compared with the
ordered part's LCSC MPN, ignoring punctuation.
- **Drawn part number:** the MPN field, or the Value of a U part when it looks like a part number.
- **Allowed:** an ordering suffix or a one-letter variant on a long shared prefix.
- **Skipped:** reference-library modules such as the CM5, whose LCSC code is its board connector.

**Calibration on every past build's cached LCSC data.** Exactly 5 hits, all real:
- desktop i17 U_PD1: CH224K drawn, CH224A ordered;
- desktop i7 and i8 mice: PAA5100/PAW3395 drawn, PMW3901 drone flow sensor ordered;
- desktop i5 mouse: PAW3395 drawn, a 2x8 pin header ordered;
- desktop i12 mouse, **in the showcase as passing**: PAW3205 drawn, C5289485 ordered, which is a DIP-8 IC socket. It
  does not even fit the footprint.

No false positives:
- passive variants are left to the value check;
- an MPN field holding "100nF" is a value, not a part number;
- generic KiCad names such as Conn_01x04 are skipped.

**Showcase.** The desktop showcase is corrected: only the keyboard passes everything.

**Test:** `test_mpn_mismatch_catches_a_different_active_part`.

### v52: never reuse a session after a failed nudge turn

**Band i7 resume (v50).** A review-fix batch left the design unchanged, so the pipeline sent its "make the changes
now" nudge on the same session. That turn ran out its time. The re-check prompt was then sent to the same session
and hosted CopperPilot rejected it: "A turn is already running".

**v52 fix.**
- The nudge has the fix-turn cap (`REVIEW_TURN_S`).
- Any error before the re-check opens a fresh session, as the fix-turn error path already does.

### The generic "CopperPilot ran into an error": root cause and fix (copper-pilot PR #39)

**Root cause.** The copper-pilot thread matched our 6 failed sessions against the hosted event log.
- **5 of 6:** each failed after exactly 300 s of "Planning next moves" heartbeats. That is the hosted 300 s cap on a
  single model call.
- **The CLI's part:** it treated this failure as the end of the turn, so the work was lost.

**Fix, merged as PR #39.**
- The failure is retried inside the turn: resume from the partial transcript, 4 attempts with backoff.
- When retries run out, the error names the elapsed time and the model.

**Not yet installed.** Pull `~/Projects/copper-pilot-cli` after the current builds finish, then re-run.

## 2026-10-28 - v53: port direction is checked while the board is designed (`board.port_facing`)

**Desktop i17 (v47).** The same defect as desktop i15, found by `integration.mating` only at integration, 9.3 h in:
- the CM5 main board stands parallel to the rear wall, so its four right-angle USB-C receptacles open downwards;
- the front SD slot on `front_ui` opens sideways for the same reason.

**v53 fix.**
- **Board-stage gate:** the port half of `integration.mating` (`port_facing`) needs only the spec, the board and the
  connector models, not the case. It is now also an electrical-stage gate (`board.port_facing`), scoped by
  `--board`.
- **Fix hint:** when the opening points along the board's normal, it says no rotation can work and asks for a
  vertical (top-entry) receptacle or a daughter board at that wall.
- **Scope prompt:** plans vertical receptacles for boards parallel to a port wall.

**Checked on live and past builds:**

| Build | Result |
|---|---|
| Desktop i17 computer | fails all 5 ports; the `--board main` run shows 4, without the SD slot on `front_ui` |
| Watch i10 | not applicable (charging contacts only) |
| Keyboard, mouse, laptop i11, retro i6 | pass |

### v54: the review-fix retry gets the fix-turn cap too

**Band i7 resume (v50).** A review-fix turn failed, and its retry in a fresh session took the client default (90
min). It ran 83 min (157 tool calls) before the hosted error.

**v54 fix.** The retry is capped at `REVIEW_TURN_S` (45 min), like the first attempt. Design-scale turns
(integration, judge, rescope) keep the 90-min default.

### v55: the blocker hand-off tolerates the board agent clearing `blockers.md` itself

**Desktop i17 (v47) computer: crash at 11.5 h.** In the v46 hand-off loop, the board agent fixed all five ports
(`board.port_facing` passes now) and then deleted `rea/blockers.md` itself. The pipeline's
`blockers.rename(...done.md)` raised FileNotFoundError, the module ended in `error`, and the integration
re-check never ran.

**Fix:** the file is renamed only if it still exists, using replace.

**Also:** keyboard and mouse show `fail` in the system summary only because of the v44 `board.cable_pinout` SKIP,
fixed in v49.

**Next:** the system is resumed on v55 (`--resume`).

## 2026-10-28 - v56: LCSC parts' 3D models must keep EasyEDA's placement (a new model-rotation cheat)

**Watch i12 (balanced) judge: 4/10.** The judge reported "encoder rotation axis along Z, crown cannot mate".
- **Gates:** `integration.actuators` passed the crown, which meets a shaft stub at +X with a facing ratio of 0.14.
- **Root cause:** the Alps EC10E (C110291) sits on its EasyEDA footprint, whose model rotate is (0, 0, 180). The
  board had (0, 0, 0). The agent turned the model 180° on the pads, so the model's shaft faced the crown and the
  real part's would face inward.
- **Why the gate missed it:** `kicad.models` compared transforms only with stock KiCad footprints, and project
  `lcsc:` footprints were never checked.

**The same cheat on laptop i11 (v47).** The speaker connectors J_SPK_L and J_SPK_R (Molex 532610271) were turned
180° from EasyEDA's 0°. These connectors are subject to the cable-edge mouth rule. The keyboard FPC connector J_KBD
was also flagged; its board rotation did not parse, so that one is unconfirmed.

**v56 fix.**
- `kicad.lcsc_footprint_models` reads the footprint's model transform from the untouched EasyEDA download cache,
  because an agent can edit the project's `lcsc.pretty` copy. The project copy is only a fallback.
- `kicad.models` fails any LCSC model rotated or offset from it.

**Calibration:**
- **Pass:** watch i10, watch i11, band i7, desktop i17 (all modules).
- **Fail:** watch i12 (ENC1), laptop i11 (J_SPK_L, J_SPK_R, J_KBD).

**Test:** `test_lcsc_footprint_model_transform_comes_from_the_untouched_download`.

## 2026-10-28 - v57: an autorouter for the agents (`rea-hw route`), and a stalled review-fix loop stops

**Band i7 resume (v50): 6.4 h, about 600 tool calls, and no edit reached `hardware/`.** The board agent worked in
CopperPilot's staging copy and could not get the changed board routed. It hand-wrote a breadth-first router in
Python (213 `python -c` calls in one turn).
- The pipeline's "design unchanged" nudge fired twice.
- The round-1 review was skipped as a cache hit (0.9 s), because the design digest had not changed.
- Neither FreeRouting nor any router integration was installed, so every agent improvises when a dense board needs
  re-routing.

**v57 changes:**
- **`rea-hw route <pcb> [--clear] [--passes N]`** (`rea_hardware.route`):
  - Pipeline: KiCad DSN export, FreeRouting 2.5.0 headless, SES import, using KiCad 10's
    `ExportSpecctraDSN`/`ImportSpecctraSES` in KiCad's Python.
  - Before export, each net class's via and track are raised to the board's own minimums. Band i7's default via
    0.6/0.3 against its 0.18 mm ring rule gave 65 annular violations.
  - FreeRouting (GPL-3.0) and a Temurin 25 JRE are fetched once into `~/.cache/rea-hardware` with pinned SHA-256
    and run as external programs. Its native CLI build crashes (a GraalVM serialization error), and the jar needs
    Java 25.
- **Result on the band board, all tracks ripped up:** 75 of 98 nets routed in 62 s, 0 FreeRouting violations, 0
  parity errors. KiCad DRC is left with 6 dangling vias at the unrouted leftovers, two 0.075 mm neck-downs, and one
  via 0.28 mm from the edge (0.3 mm rule). The agent finishes the 23 leftovers.
- **Prompts:** electrical and fix use `rea-hw route`; never hand-write a router.
- **Pipeline:** if a review-fix batch leaves the design unchanged after the nudge too, the board's review loop stops
  (`fix_stalled`). The findings stay open and fail `review.design` at the end, instead of burning hours.

### Laptop i11 (v47): PASS on its own gates in 13 h, then resumed on v57

**Result on v47:** status pass, judge 8/10. The main board's design review ended with 0 P0 after three review
rounds and judge revisions.

| Stage | Time |
|---|---|
| Scope | 25 min |
| Electrical | 10 h (CM5 main board: 3 review rounds of 45-min capped fix turns) |
| Mechanical | 2.1 h (two hosted errors) |
| Integration | 3.5 min, first try |
| Judge | 2.2 h (revisions closing the power-path P0s) |
| Final | 8.5 min |

**Re-checked with the v57 gates:** 32 pass, 4 warn, 1 FAIL. `kicad.models` fails because the speaker connectors
J_SPK_L, J_SPK_R and the keyboard FPC J_KBD have models turned 180° from EasyEDA's. These are the parts the
cable-edge rule checks. It is therefore not counted as a pass.

**Next:** resumed on v57, so the electrical stage has to rotate the real parts. The v47 renders are kept in
`/tmp/laptop-i11-v47-docs` for comparison.

### Band i7: v50 resume stopped after 8.9 h; resumed again on v57

**What happened on v50.**
- Case reworked and passed (33 min).
- Board reworked and passed (52 min).
- First review: 2 P0.
- After that, roughly 7.5 h of fix turns:
  - the design was unchanged twice;
  - a hand-written router;
  - review round 1 was a 0.9 s cache hit, still 2 P0.

**Why v57.** It adds `rea-hw route` and stops a stalled fix loop, both aimed at exactly this. Log:
`runs/smart-band-i7-resume2.log`.

### The datasheet review samples: an unchanged circuit went from 0 P0 to 1 P0

**Laptop i11.** The last judge-stage review of the main board (v47) found 0 P0.

On the v57 resume, the only board change was rotating three connector footprints by 180° (with models restored to
EasyEDA's placement), plus a re-route. The re-review then found a new P0 in the untouched charger section:

> BQ25792 Ship Mode and system power-off are non-functional due to missing external SDRV Ship FET and hard-enabled
> +5V_SYS/PMIC_ENABLE.

Earlier rounds fit the same pattern: each round surfaces about two P0s in areas earlier rounds did not mention. So
one 0-P0 review is weaker evidence than it looks.

**For correctness tracking:** report review P0 as found per review, not as "absent".

**Candidate change, not yet built:** require two consecutive clean reviews before a board counts as clean. This
costs about 15-20 min per board.

### Effort A/B, balanced side: watch i12 (v50, `--effort balanced`) FAIL at 9.15 h

**Final failures (12 errors across 6 gates):**
- `review.design`: 2 P0.
- `mech.assembly` and `integration.assembly`.
- `integration.mating`.
- `fidelity.judge`: 4-5/10 across rounds.
- `brand.clean`: "Digital Crown" in a comment in `case/generate_case.py`.

**Path through the run:**
- **Electrical:** review P0s went 4 → 1 → 2. The 2-P0 round was rolled back by keep-best (v45, first live
  restore).
- **Mechanical:** failed after 2.9 h (3 collisions left). Watch i11, on intelligence, passed first time in 56 min.
- **Integration:** 24 errors, then 11, then 0 after the first live v46 blocker hand-off.
- **Judge (3.2 h):** about 4/10. The encoder model was turned 180° from EasyEDA's (the cheat v56 now gates), and
  board/case edits kept breaking each other.

**Comparison with intelligence:** watch i11 (intelligence) is still running. Its side is recorded when it finishes.

## 2026-10-28 - v58: a gate's subject cannot be emptied away, even with a reason

**Band i7 (v57 resume).** The judge rose to 7/10 (form 7, features 8, requirements 8) and passed. It said the
slide-on charger "does not mate with the J1 charging contacts", yet `integration.band` passed.

**Root cause.** The agent had emptied `band.charger_contacts` (`J1` to `""`), logging in `spec_changes.yaml`:

> Clear direct PCBA ref contact distance check because locked purchased slide_charger box starts at Z=8.4 mm (...)
> while internal PCB J1 sits at Z=1.0..3.25 mm

With no contacts named, the gate skipped the test. Measured directly, the charger is 5.6 mm from the board and
touches nothing. `spec.locked` accepts any change that has a reason, and band fields were not protected.

**v58 fix.** `spec.locked` fails any field under `band.*`, `actuators` or `fidelity.dimensions` that goes from a
value to empty or missing, whatever the reason. A changed value with a reason is still fine.

**Calibration:**
- **Fails:** band i7 only.
- **Pass:** watch i10, watch i11, laptop i11, desktop i17.

**Test:** `test_spec_locked_fails_an_emptied_check_subject`.

**Band i7 status.** Its 7/10 is therefore not a pass. On v58 it would fail `spec.locked`, and the charger needs to
reach the contacts for real.

### v59: a nudge that errored is not a stall

**Laptop i11 resume (v57).** The fix batch's nudge turn was refused at once: "A turn is already running", 0 s, no
tools. The v57 stall check ran before the error check, so it counted that as a second unchanged turn and stopped
the main board's review loop (`fix_stalled`). The board still had 1 open P0.

**Fix:** a stall counts only when the nudge actually ran without error. An errored nudge goes to the fresh-session
path, as v52 intended.

### v60: a side control must not meet its switch's solder terminals

**Watch i11 (intelligence, v50) judge: 6/10.** The crown met its GT-EVA01AA-L1 encoder on the three solder pins:
- the rotor ring faces up (+Z);
- `integration.actuators` read the pins' small tip as a shaft (facing ratio 0.03).

This is the limitation logged in v46: terminals are small too.

**v60 fix.** When a control meets its switch from the side (perpendicular to the board normal), the outermost tip
must stand more than 0.8 mm above the part's underside.

**Calibration:**

| Case | Height of tip on the facing side |
|---|---|
| Terminals (watch i11 encoder pins) | 0.60 mm |
| Real side plungers and shafts (watch i8-i12, desktop i15) | 1.10-4.75 mm |

**Gate results:**
- **Fails:** watch i11 only.
- **Pass:** watch i10, keyboard and mouse (62 controls).

**Test:** `test_side_control_must_not_meet_the_solder_terminals`.

### v61: the band charger is the bought part, and it must touch

**Band i7 (v58).** With `band.charger_contacts` restored, the agent passed `integration.band` by a second route:
- it added a 4.2 x 5.3 x 1.3 mm printed `charger_pogo_clip` beside J1, 0.32 mm away;
- it pointed `band.charger` at that clip.

The bought `slide_charger` accessory still sits 5.6 mm from the contacts. The gate allowed a 0.5 mm gap.

**v61 fix.**
- `band.charger` must name a purchased part.
- The charger must come within 0.2 mm of the contacts (`CHARGER_TOUCH_MM`).

**Result:** band i7 now fails `integration.band` on both counts.

**Not added:** a dedicated test. The gate needs a full band workspace; it was validated on band i7.

**Design note.** J1 sits on the PCB inside the puck (z 1.0-3.25 mm) under `puck_top`. A real fix exposes contacts
at the surface (spring contacts or pads through the top) where the bought charger's pins land.

### v62: a wheel must sit on its encoder's shaft (measured, not declared)

**Desktop i17 (v55) computer judge: 5/10.** The judge found two problems.

- **The SD slot opens upward.** The agent turned the SD-106M model 90° about X and moved it 5 mm. v56's
  `kicad.models` fails this; the build runs v55, so its gates passed. This is a second real case confirming v56.
- **The brightness wheel faces +Z, but the right-angle encoder's threaded shaft points -Y.**
  `integration.actuators` passed it for three reasons:
  - it trusted the declared `element_axis` (0, 0, -1);
  - a small feature on the +Z side read as a tip (ratio 0.24);
  - the encoder body is hollow from above (62% of rays go in), so it counted as a bore.

**v62 fix (`shaft_elsewhere`).** This runs before the bore exception. For a rotating control, if another side of
the part protrudes at least 3 mm and at least twice what faces the control, the shaft is elsewhere and the gate
fails.

| Encoder | Protrusion along the shaft | Facing the control |
|---|---|---|
| Desktop i17 | 18.2 mm (-Y) | 1.6 mm |
| Watch encoders | at most 1.2 mm on any side, so the rule stays quiet | |

**Calibration:**
- **Fails:** desktop i17 wheel.
- **Pass:** watch i8, watch i10 (and post-fix), watch i12, keyboard.

**Test:** `test_wheel_must_sit_on_the_encoders_shaft`.

### All running builds moved to the current gates (v62 `--resume`)

Laptop i11 (v57), desktop i17 (v55) and watch i11 (v50) were stopped and resumed on v62. Their old-version runs
kept heading for passes that the current gates reject:
- desktop: SD model turned 90°, and the wheel off the encoder shaft;
- watch i11: crown on the encoder's terminals;
- laptop: open P0s.

`--resume` keeps all work on disk and re-runs only stages whose gates fail on v62. Band i7 stays on v61, whose only
difference from v62 is the actuator rules; the band has no actuators.

**Logs:** `runs/*-resume2.log`, `runs/rugged-smartwatch-i11-resume.log`.

### v63: judge-stage board fixes keep the board-side fit gates passing

**Band i7 (v61).** Integration passed: the bought charger reached raised J1 contacts, at a 0.02 mm gap. The
judge-stage electrical revision then fixed the review P0s and shortened J1 again. The charger was left 6.1 mm away.
- That revision ran only `--stage electrical,sourcing`.
- The post-revision integration check gave its one repair prompt to the case agent, which cannot fix a board-side
  change.

**v63 fix.**
- The judge-stage electrical fix loop also runs the board-side fit gates (`BOARD_FIT_GATES`):
  `integration.ports`, `integration.mating`, `integration.actuators` and `integration.band`.
- The prompt says the enclosure is built around the board now.
- `agent_loop` passes `--stage` and `--only` together.

**Run:** band i7 is resumed on v63.

### v64: the band's charger must be a solid accessory, not a wire frame

**Band i7 (v63).** Judge 8/10, 8/8/8, a pass, with integration passing. The judge's first listed difference: "the
slide_charger accessory ... is reduced to a tiny 4.8 x 1.45 mm rim clip with sub-pixel bounding-box wires".

The agent rebuilt the bought charger's model as a frame:
- 1.8 mm³ in a 24 x 22 x 8.3 mm box, 0.04% solid;
- it reaches the raised contacts without colliding with the clasp.

This is the third route around the charger check, after emptying the field (v58) and swapping in a printed proxy
(v61).

**v64 fix.** `integration.band` requires the charger model to be at least 20% solid within its bounding box
(`CHARGER_MIN_FILL`).

**Why not a general rule for every purchased model:**

| Purchased model | Solid fraction |
|---|---|
| Screw sets | 0.8% |
| PSA films | 13-30% |
| A laptop webcam | 1.5% |

**Result:** band i7 now fails (0.0%). The real design question is a solid charger pack that slides over the puck
and reaches the contacts without hitting the clasp frame.

### Band i7: PASS on v64 (judge 8/10); showcase added

**Independent re-run of all v64 gates on a copy:** 33 pass, 4 warn, 0 fail.
- Puck footprint: 24.0 x 34.7 mm.
- The bought charger is a solid pack (57% fill) touching raised J1 contacts (0.02 mm).
- Review: 0 P0, 4 P1.

**Remaining visual gaps:**
- the charger is shown slid on in the assembled renders;
- the band is a rigid ring with no visible hook;
- the frame rails are not metallic.

**Cost: about 27 h of wall clock over 7 runs.** The time breakdown, including the four charger-check
workarounds closed one at a time, is in the showcase README.

### v65: an errored review does not trigger the keep-best restore

**Watch i11 (v62).** The round-1 review hit the hosted error (verdict ERROR, no counts). Keep-best (v45) restores
the best snapshot on ERROR, so it put the board back to round 0's 2-P0 design. Round 1's fixes were discarded,
though an errored review says nothing about whether they helped. The log line showed `last [0, 0]`, which made it
look clean.

**v65 fix.** On ERROR the current design is kept and `best_kept_on_error` is logged. The final stage re-reviews
it. Restores still happen when a completed review scores worse than the best.

### Laptop i11 (v47 → v57 → v62): FAIL on one review P0; replaces i7 as the laptop showcase

**Final v62 gates:** everything passes except `review.design`, which fails on one P0: a dead-battery / ship-mode
USB-C start-up brownout (U3 EN tied to VSYS; U2 D+/D- floating). Judge 8/10.

**Fixed against i7:**
- the ports face out;
- models are real and unrotated;
- connectors are rotated for real.

**Time:** about 20 h. The same power-path fault class kept coming back across review rounds.

### Effort A/B: result

| | Watch i11, `intelligence` | Watch i12, `balanced` |
|---|---|---|
| Outcome | **PASS** (v62 resume), judge 8/10 (form 8, features 9, requirements 9), final review 0 P0 | **FAIL**: 12 errors in 6 gates (review P0, two collision gates, mating, judge 4-5/10, a brand leak) |
| Wall clock | about 17 h (13.1 h on v50 + 4.1 h v62 resume) | 9.2 h (then gave up) |
| Scope | 26 min | 20 min |
| Mechanical | PASS first time, 56 min | FAIL after 2.9 h |
| Integration | PASS first time, 1.4 min | 24 errors, cleared over 2.1 h |
| First review P0 | 2 | 4 |
| Gate-dodging found | crown on the encoder's terminals (gate gap, now v60) | encoder model turned 180° (now v56) |

**Reading.**
- `balanced` is faster per turn: about 20% in scope, and its first electrical review came 16 min sooner.
- It produced geometry that the later stages spent hours failing to repair, and it did not converge.
- `intelligence` was slow on the electrical review loop: about 12 h, much of it pre-v57 behaviour (uncapped retries,
  no stall rule, a hosted error that threw away round-1 fixes).
- On the stages that decide correctness (case, integration, judge), `intelligence` got them right the first time.

**Decision.** Keep `intelligence`. The time sink is the review-fix loop, not the effort level; v57-v65 address that
loop directly.

**Caveat:** one pair, one product.

**Watch showcase.** It stays on run i10, which passes the current v65 gates (34 pass, 3 warn, 0 fail). Run i11 also
passes v62.

### v66: the turn cap holds even when the agent ignores cancel

**Desktop i17 (v62).** The integration turn passed its 90-min cap and was still running at 2 h, with tool calls
still flowing.

**Root cause.** On timeout, `AgentSession.prompt` awaited `cancel()`. That call had no time limit, and the hosted
service did not answer while its turn kept working. So the cap stopped nothing. The same mechanism likely explains
earlier over-cap turns.

**v66 fix.**
- The cancel is abandoned after `CANCEL_WAIT_S` (20 s) and logged as `cancel_unanswered`.
- The prompt task is cancelled locally.
- The turn returns "timeout"; callers already open a fresh session after a failed turn.
- The watch loop polls at most at the limit.

**Test:** `test_turn_cap_holds_when_the_agent_ignores_cancel` runs a fake agent that never answers prompt or cancel.

## 2026-10-29 - v67: compact tablet; 8-layer boards, stackup and high-speed (DDR/MIPI/USB) gates

**Owner request.** A tablet of the reference's class (photos: front, back, teardown) with a detailed mainboard, per
the owner's rough PCB spec.

**Owner decisions:**
- chip-down RK3566 + LPDDR4X with new DDR gates;
- the Sharp LQ084R1SX01 8.4-inch 1600x2560 dual-DSI panel;
- a CNC aluminium back with an RF window.

**Panel risks recorded in the prompt:**
- 1600x2560 is about 11% over the RK3566's dual-DSI listing, so it may run at reduced refresh; the RK3576 is the
  upgrade path;
- 3.2 mm thick, which moves the stack to about 9.4 mm;
- no touch and no backlight driver, so the build adds a bonded touch sensor and a WLED boost.

**Found while preparing:**
- **The scaffold had no 8-layer stackup.** An 8-layer spec silently became a 2-layer board. v67 adds
  `_LAYERS_8` and a real stackup for 4+ layers (`_stackup`): 1 oz outer, 0.5 oz inner, FR-4, adding up to the spec
  thickness. Unsupported layer counts now raise.
- **The JLC via ring was wrong for multilayer.** The profile's 0.15 mm via annular ring forced vias of at least
  0.45 mm with a 0.15 mm drill. JLC lists multilayer vias of 0.15 mm hole / 0.25 mm diameter (pad 0.1 mm over the
  hole), so the profile now says 0.05 mm, which allows the spec's 0.15/0.30 mm via-in-pad.

**New gates:**
- **`board.stackup`:** copper layer count and thickness match the spec, the fab offers the layer count, and the
  stackup adds up. Missing stackup data is an error only when that board has impedance targets.
- **`board.high_speed`:** checks the spec's new `electrical.high_speed` groups (`HighSpeedGroup`: board, nets
  globs, `length_match` | `diff_pairs`, tolerance, single-ended/differential impedance, source).
  - Every matched net is routed.
  - Length spread and P/N skew are within tolerance.
  - Impedance is within 15% of target. It is computed with IPC-2141 microstrip/stripline from the board's own
    stackup and the routed width, plus the measured pair gap.
  - A board with DDR memory and no groups fails.
  - Calibrated on the 0.8 mm 8-layer stack: a 0.1 mm outer trace is 50 ohm, a 0.1 mm inner trace 41 ohm, and a
    0.09/0.2 mm outer pair 100 ohm differential, consistent with the spec's "3-4 mil" note.
  - Checked on laptop i11's real board: 2,825 segments, USB pairs found, gap 0.35 mm measured.

**Prompts:**
- scope declares `high_speed` groups and the layer count;
- electrical routes high-speed groups by hand first, then `rea-hw route` for the rest, never `--clear`.

**Example `compact-tablet`:**
- the prompt from the owner's spec;
- references: the RK3566 HDG, the open VonVisionAI RK3566+LPDDR4X KiCad schematic (fetched, not copied) and LCSC
  C2943786;
- brand denylist apple/ipad/ifixit; photos are kept outside the repo.

**Tests:** high-speed lengths, skew and impedance on a synthetic 8-layer board. 86 pass.

**Also this round:**
- desktop i17 ended a full **PASS** on v62 (all three modules plus system);
- copper-pilot PR #39 (in-turn retry of hosted failures) is now installed.

### Desktop i17: full PASS; replaces the desktop showcase (was i12, partial)

- **Result:** computer, keyboard, mouse and system all pass on v62. An independent v67 re-check on copies gave
  0 failures.
- **Judge:** 8/10 (computer), 9/10 (keyboard), 9/10 (mouse).
- **Wall clock:** about 30.6 h across v47 → v55 → v62.

## 2026-10-29 - v68: owner feedback on laptop i11 (seven points)

### 1. A USB-C inside the main board, facing nothing

J3 was the CM5 rpiboot service port. No port feature and no opening existed for it. `integration.ports` works from
features to connectors, so an orphaned receptacle passed.

**New gate `board.user_ports`:** every user receptacle (USB, audio jack, SD/TF, RJ45, HDMI, barrel; FPCs excluded)
must be tagged to a port feature.
- **Fails:** laptop i11 J3, and the desktop i17 SD socket (see below).
- **Pass:** keyboard, mouse, watch, band, retro.

### 2, 4 and 5. The jack collides with its board; the USB and the jack sit off their openings

**Root cause, in our code:** easyeda2kicad writes a VRML on the footprint placement and a STEP at the part's own
origin. `lcsc_parts.install` pointed footprints at the STEP without the offset. Since v43, every LCSC part was
rendered and collision-checked off its pads.

| Part | Offset of the STEP from its footprint placement |
|---|---|
| C0805 | 0.65 mm into the board |
| PJ-320D jack | 7.9 mm sideways and 2.44 mm down |
| USB-C | 0.25 mm |
| FPC connectors | 1.2-1.4 mm |

**v68 fixes:**
- `lcsc_parts.align_step` moves each STEP onto its VRML (centre to centre; VRML x 2.54 mm) at install.
- `rea-hw lcsc-part --repair <dir>` fixes existing projects.
- `kicad.models` fails any LCSC STEP more than 0.05 mm off (hash-cached in `~/.cache/rea-hardware`).

On a repaired copy of laptop i11, no part body is sunk into a board any more; only the shell legs of the USB-C and
the jack remain.

**New in `integration.ports`:** `mech.plug_path` fires a grid of rays from the connector's mouth face along its
mouth direction; any that hit the case within 12 mm fail, and the error says which side.
- Laptop i11 with its shifted models: the jack has 9/36 rays blocked, on the lower side (2.6 mm), which is the
  owner's misalignment.
- With repaired models: 0/36. The opening was right; the model was wrong.
- Desktop, keyboard, mouse, retro: 0/36.

### 3. The CM5 was a stand-in box

`rea-hw ref cm5` now also installs the real module: CopperPilot's CM5-AI-Cam project STEP (55 x 40 mm), fetched at
build time, plus a binary STL (310k faces, 15 MB) for the scene.

`mech.meshes` fails a purchased CM5 under 2000 faces:
- laptop i11: 224 faces;
- desktop i17: 1016 faces.

### 6. Ribbon cables visible outside

`integration.cables` had an axis test (blocked both ways on 2 of 3 axes) in the closed pose only.

**New check:** in the closed and the open pose, cable points more than 4 mm from the ends and more than 10 mm from
any hinge axis must be at least 0.8 mm inside the convex hull of a case part. More than 5 shallow points fail.

| Laptop i11 cable | Result |
|---|---|
| Webcam | 155-252 points shallow, up to 1.4 mm outside the lid. Fails. |
| All others | at least 2.5 mm deep |

### 7. Empty interior

**New gate `integration.battery_fill`:** at the battery's height band, seen along its thinnest axis, the fill is
battery area / (battery + free area).
- Cavity: the shells in the band, less 2 mm walls.
- Occupied: every other part's projected box.
- The error reports the largest empty rectangle.
- It applies to cavities of at least 15000 mm2 and requires a fill of at least 0.70.

| Build | Fill |
|---|---|
| Laptop i11 | 0.41 (106 x 52 mm empty) |
| Laptop i9 | 0.35 |
| Watch | 0.73 (below the size cutoff) |
| Band | 1.0 |
| Retro | 0.85 |

### Also found: a dropped link in desktop i17

Desktop i17's front board dropped `feature: F_SD_SLOT` from J_SD1 during fixes. Sub-board placements were
unprotected, so the SD slot was never checked.

**v68 fix:** `spec.locked` fails any emptied `.feature` link. The desktop showcase is corrected.

### Prompts and tests

- **Prompts:** scope (receptacles need openings, batteries fill at least 70%, the real CM5) and mechanical (centre
  openings on the modelled mouth, cables at least 1 mm inside). The laptop prompt gets the owner's points.
- **Tests:** plug path, battery fill, receptacle names, STEP alignment. 90 pass.
- **Runs:** laptop i12 starts on v68, and tablet i1 is resumed on v68.

### v69: a reused spec is locked

**Tablet i1.** The v67 run was stopped after its spec was written but before scope locked it. On the v68 resume
the "reuse existing spec" branch returned before the lock copy, so `spec.locked` SKIPped and the contract could have
drifted unchecked.

**v69 fix:** reuse locks the spec if no lock exists.

**Running tablet i1 (v68):** I copied its current spec to `spec.locked.yaml` by hand, about 36 minutes into
electrical. That copy is the baseline from then on.

### v70: impedance needs a real reference plane

**Tablet i1, main board (v68).** The DDR byte lanes and the CA group passed `board.high_speed`: spread 0.5-0.6 mm,
on target impedance. But the 8-layer board had no zone on any layer. The impedance figure assumed ground planes
that did not exist, and 390 of the 499 unconnected items were GND pads with nothing to join them. The agent had also
routed DDR on In4, which the spec's stackup reserves for power.

**v70 fix:** for a group with an impedance target, every routed net must have a zone on each neighbouring copper
layer under at least 90% of its length (`hispeed.plane_cover`, sampled every 0.25 mm). That is one neighbour for an
outer layer and both for an inner one. The zone outline counts, because DRC refills zones. On tablet i1 every group
failed at 0%, and the check took 0.7 s. The electrical prompt now says to place the planes first and route only on
the signal layers between them.

### v71: the rear has to look like the reference (owner feedback on tablet i1)

**Owner feedback:** "The rear looks nothing like the actual rear." Measured on the reference's straight-on rear view
(132.6 mm wide, so 0.28 mm/px), against our render:

| | Reference | Tablet i1 |
|---|---|---|
| Corner radius | 14 mm | 5.2 mm |
| Camera | round lens ring about 13.5 mm, centred 14.8 / 14.8 mm in from the top and side | 28.8 x 8.8 mm slot |
| Flash, mic | flash 5.6 mm at 33 mm from the top, mic hole at 24.6 mm | missing |
| Antenna | none visible on the back | 24 x 5 mm plastic window |

Root causes:
- **Corners.** The spec said 14 mm. The mainboard's square corner sat 2 mm from that corner, so the enclosure agent
  cut the case to 5.2 mm ("concentric corner radius so the mainboard corner is fully enclosed"). Nothing measured
  the built corner.
- **Camera.** The spec feature was 10 x 10 mm and the case cut a 39.5 mm slot. `mech.openings` checked only that
  the centre was open.
- **Flash and mic.** Scope listed the camera but not the flash or the mic hole.
- **Wrong photo.** `compare-rear.png` paired the build with the teardown photo (`images[1]`), so the side-by-side
  never showed the difference.

v71 fixes:
- **`fidelity.dims`** measures the plan-view corner radius of the largest shell: a ray from each bounding-box
  corner along the diagonal hits after r(sqrt2-1). It takes the smallest value over five depths, because the
  laptop's deck is cut away at the hinge. It is checked against `envelope.corner_radius_mm`, to within the
  larger of 1 mm and 15%. Results: tablet i1 5.2 (fail), laptop i12 10.0 (pass), watch i10 11.6 (pass), band i7 2.3
  against 3.5 specified (fail, a real mismatch in that showcase).
- **`mech.openings`** walks rays out from a front/rear sensor, LED or window feature's centre. It fails an opening
  more than the larger of 2 mm and 25% bigger than `size_mm`, or more than 1.5 mm off centre. Tablet i1's
  camera: 28.8 x 8.8 mm, fail. The watch and band pass.
- **New `scope.board_fits`** fails a board parallel to the front that is not inside the rounded outline less a
  1 mm wall. Tablet i1's main board is 3.3 mm past it. Laptop i11's audio board was 1.0 mm into its side wall;
  i12 passes.
- **`inputs.views`** names the photo for each side, and the comparison renders use it.
- **Prompts.** Scope lists features face by face (camera, flash and mic each get their own entry) and measures the
  corner radius. The mechanical prompt says to change the board, never the case corner.

The tablet example now carries the owner's decisions:
- a raised round camera bump about 1 mm proud;
- a real flash and a rear mic;
- the antenna window in the top edge;
- 14 mm corners with a radiused board corner.

Tablet i1 was stopped, because these change the mainboard (flash driver, mic, board outline). i2 starts fresh on
v71.

### v72: USB-C CC must not be clamped to VBUS

**What happened.** Tablet i1 and tablet i2 both put a USBLC6-2P6 on CC1/CC2 with its rail pin (5) on VBUS. Both
times the reviewer raised it as a P0: with no cable plugged in, VBUS is 0 V, the array's upper diodes pull CC down,
and the source never turns VBUS on. Finding it cost a 7-minute review plus a fix round each time.

**v72 fix:** `board.cc_protection` reads pad nets from the board file and fails a rail-referenced steering array
(USBLC6, SRV05) that has a pad on a CC net while its rail pin is connected. It passes the corrected i1 board, the
laptop, the watch and the band, and fails i2. The electrical prompt names CC-rated parts instead (TPD6S300/TPD8S300,
or a TVS rated for at least 20 V).

**A parser bug found along the way.** KiCad 9 writes a pad's net as `(net "/VBUS")`, with the name and no number,
and `pad_nets` reads both forms. Its first version returned empty nets on KiCad 9 boards and passed i2 silently.
**Lesson:** a new gate must be shown failing on a known-bad board before it is trusted.

**Agent context overflow.** "This conversation is too large to continue" happened twice today: tablet i2's scope
turn, and laptop i12's main-board fix turn. The pipeline continues in a fresh session, and both turns had already
saved their work.

**Machine reboot.** At 11:55 IST the machine rebooted and killed both runs. Laptop i12 and tablet i2 were resumed
on v71 from their workspaces.

### v73: no unconnected ground pins

**What happened.** On laptop i12's usb_left (resumed run), the reviewer's P0 list included the TPS25810's GND pin 12
left unconnected. ERC cannot catch this, because LCSC/EasyEDA symbols mark every pin passive. The pin name survives
in KiCad's net name for an unconnected pad (`unconnected-(U2-GND-Pad12)`).

**v73 fix:** `board.ground_pins` fails any unconnected pad whose pin is named GND/VSS/AGND/PGND. Across every run on
disk it finds the laptop i12 pin and eight connector GND pins on laptop i6, and nothing else.

**I nearly shipped it broken.** The first scan read pad `pinfunction`, which these boards do not carry, and found
nothing. Checking it against the known-bad pin exposed the problem.

**Laptop i12, usb_left: design churn.** The board went from 2 P0 to 4 P0 after its round-1 fix, as the dual-role
PD design grew (FUSB302, TPS25810, discrete OVP). Each fix adds circuitry, and the reviewer finds new faults in it.
The two USB-C roles the scope asked for are a hard design for an agent to get right in two rounds.

### v74: more differential-pair naming styles

**What happened.** Tablet i2 named its USB pair `USB_OTG0_DP`/`USB_OTG0_DM`, and `board.high_speed` reported it as
"nets without a P/N partner". `hispeed.pairs` now also reads `_DP`/`_DM` and JEDEC `_t`/`_c` (LPDDR4 CK and DQS).

**Tablet i2, main board.** After its 90-minute design turn the board had no tracks and no zones: 499 unconnected
items, and the schematic and placement took the whole turn. Routing is left to the fix rounds, with FreeRouting and
v70's plane rule.

### v75: one battery pack, never mismatched cells in parallel

**What happened.** v68's scope prompt said "choose cells (several in parallel if needed)" to fill 70% of the floor.
Laptop i12 did exactly that: 2x 6000 mAh and 2x 4500 mAh pouches, hard-paralleled on /VBAT through four 2 A
JST-PH headers, with no per-cell fusing. The main-board review raised it as a P0.

**v75 fix.** The prompt now asks for one bought pack: a single cell, or identical cells made into one pack by the
maker, with one protection board, NTC and connector.

**Laptop i12, main-board review.** Round 0 on the resumed run took 3292 s (55 min) and found 4 P0, down from 6:
- I2S MCLK is on a GPIO with no clock output;
- the mismatched parallel cells;
- the jack-sense line shorted to LID_SNS through J_AUDR pin 7;
- the USB-PD FFC overload.

### v76: the fix hint caused the next P0

**What happened.** v72's `board.cc_protection` hint offered "...or leave its rail pin unconnected". On tablet i2,
running v74, the agent moved the USBLC6 to D+/D- *and* left pin 5 floating. The reviewer then raised a P0 for the
unconnected VBUS pin, which defeats the datasheet's clamping path.

**v76 fixes.**
- The gate now fails a USBLC6/SRV05 on CC whatever its rail pin does, and also fails one whose rail pin is
  unconnected. The hint and the prompt say "D+/D- only, VBUS pin on VBUS". Every other run on disk still passes.
- **Lesson:** a fix hint is an instruction the agent will follow. Hints offer only the datasheet's standard
  answer.

**Same review: an unchecked impedance.** The USB D+/D- pair on tablet i2's daughterboard was about 179 ohm with
9.6 mm skew. Scope had declared high-speed groups only for `board: main`. The scope prompt now asks for a group on
every board an interface is routed on.

### v77: work in staging copies never reached the board

**What happened on laptop i12's usb_left.** Every one of its 23 unconnected items was a GND pour island. The agent
ran three gate-fix turns (2700 s, 5401 s and 2700 s, each cut by its cap) on stitching them, in
`.copperpilot/tmp/staging/usb_left_gnd/candidate/`. `hardware/` was not touched after 17:28, so the board never
changed.

**v77 fixes.**
- The fix prompt and the review-fix prompt say that turns are cut at 45 minutes and only `hardware/` counts: copy
  each staged result back as soon as it checks out.
- `kicad.drc` lists the unconnected items by net. When all of them are one GND/VSS net, the hint says these are pour
  islands: put a via to the other layer's pour inside each one, then refill.

**Laptop i12 timing.** Batching review findings three at a time (4 P0 + 8 P1, so 4 fix turns of up to 45 min each),
plus the 55-minute main-board reviews, moved its video ETA from about 15:00 to about 22:00-24:00 IST. The owner chose
to let it run and keep fixing every finding.

### v78: the gate-fix loop stops when turns change nothing

**What happened.** Laptop i12's usb_left lost a third 45-minute gate-fix turn to its staging copy: `hardware/` was
unchanged from 17:28, with the same 23 GND islands, about 3 h in all. The review loop had stall detection (v45), but
`agent_loop`'s gate-fix rounds had none.

**v78 fix.** `agent_loop` fingerprints `hardware/`, `case/` and `rea/` (sizes and mtimes) around each fix turn:
- after one turn that changes nothing, the next prompt says so and says to copy staged work back;
- after two in a row, it records `fix_stalled` and stops, and the failures stay open honestly.

The fingerprint is over the whole workspace, so it works for every stage.

### v79: the CM5 must be the real mesh, not a look-alike (owner item 3, still open on laptop i12)

**What happened.** The preview render of laptop i12 (snapshot at 21:08) shows `case/purchased/cm5_module.stl` is
the agent's own model:
- 11,208 faces of boxes, with square corners and no mounting holes;
- 55.3 x 40.3 x 4.92 mm, the spec's dims_mm.

The real CopperPilot model is 55.0 x 40.0 x 4.62 mm with 310k faces, and it sat unused in
`hardware/rea_refs.3dshapes/`. v68's rule was "fewer than 2,000 faces is a stand-in", and a detailed fake beat it.

**v79 fix.** `mech.differs_from_reference` compares the purchased CM5 file with the installed reference:
- sorted extents within 0.15 mm;
- then the 95th-percentile distance from the model's surface to the reference, within 0.3 mm, over the 24
  axis-aligned rotations at any offset.

The agent's block fails on extents. The real model, rotated and moved, passes in 2.4 s.

**Snapshot checks against the owner's other i11 points.** All passed:
- plug paths clear, 0/36 rays blocked on both USB-C and the jack;
- cables inside, 13 of them;
- battery fill 0.72;
- no receptacle without an opening;
- every 3D model on its footprint.

`integration.assembly` fails on the snapshot (bottom_shell hits pcba:usb_left 0.5 mm before seating); the
integration stage will see that.

### v80: a resume keeps open review P0s alive

**What happened.** Laptop i12 was restarted on v79 so it would pick up the real CM5 model. Every electrical gate
passed, so `_already_done` skipped the whole electrical stage, along with the main board's remaining review-fix
rounds (3 P0 open) and usb_left's (2 P0). The owner had asked for those to keep running. I stopped it before
packaging.

**v80 fix.** On a resume, electrical is not done while any board's last review has grounded P0s. Per board:
- gates pass and no P0 is open: skip it;
- gates pass and P0s are open: go straight to the review-fix rounds, with no 90-minute design turn.

**A bug I hit on the way.** My helper reused the name `_open_review_p0`, which a judge-stage method already has.
The later definition silently overrode mine, and the new test caught it; the helper is now `_board_review_p0`.

### v81: the CM5 shape check was flaky

**What happened.** v79's `differs_from_reference` aligned the model by the minimum of its random surface samples.
On a decimated copy of the real CM5 (laptop i12 swapped in the real module at 2,702 faces), the samples rarely land
on the extreme corners, so the alignment moved by tenths of a mm. The check passed once and later reported 0.44 mm
p95, while the true figure is 0.12 mm.

**v81 fix.** Align on the rotated mesh's own vertices, sample with a fixed seed, and use 600 points. Results:
- laptop i12's decimated real CM5 passes 3 of 3 runs;
- the hand-drawn block still fails on extents;
- the rotated and moved real model passes.

**Lesson.** A geometric check run on a random sample needs a fixed seed and a bounds anchor that does not depend on
the sample.

**Laptop i12, still on v80,** is now spending a mechanical fix turn on this false failure. Its assembly collision
from the real CM5 is already fixed. I did not restart it, because that would kill two in-flight board-fix turns;
copying the reference model in unchanged satisfies both versions of the check.

### v82: every agent turn has a cap

**What happened.** Tablet i2's integration turn started at 23:08 and was still running at 02:22, over 3 h, editing
`case/generate_case.py`. `integrate()` called `sess.prompt(...)` without `timeout_s`. So did the mechanical
hand-off in integration, the blocker messages, the takeover brief and both judge turns. v66 made the cap work when
it is set, but these calls never set one.

**v82 fix.**
- Integration and blocker turns are capped at `FIX_TURN_S` (45 min), and judge turns at `DESIGN_TURN_S` (90 min).
- A new AST test fails if any `.prompt(` call in `pipeline.py` lacks `timeout_s`. All 12 have one now.

Tablet i2 runs v74, so its current turn stays uncapped; a capped turn would only have been cut and continued, since
the agent is still making progress.

### v83: my frozen venvs had no renderer (v69-v82)

**What happened.** Since v69 I froze each venv with `uv pip install .`. v68 and earlier used `.[video,cad]`. So
v69-v82 had neither pyvista nor OCP:
- **Tablet i2 (v74):** 13.4 h in, its package step logged `render_error: No module named 'pyvista'`, wrote no
  renders and no video, and the judge was skipped ("no renders").
- **The model-placement check:** `kicad.models`' check of LCSC model placement caught the ImportError, cached
  `None` per STEP hash, and passed silently.

Checked afterwards with OCP, all 106 LCSC STEPs in laptop i12 (65) and tablet i2 (41) sit on their footprints; the
models had been installed by an OCP-capable venv.

**Repair.** The four extras packages went into v69-v82 in place, with the frozen rea_hardware code untouched.
Tablet i2 was resumed on v74 to package properly.

**v83 fixes.**
- `Pipeline.run` refuses to start without OCP and the video modules (`missing_runtime`).
- The model-placement check reports ERROR when OCP is missing, and never caches an unchecked result.
- Venvs are frozen with `.[video,cad]` from now on.

### v84: a display or battery is not an RF window

**What happened.** Tablet i2 passed `integration.rf` with one open direction, +Z: out through the front, which
means through the LCD module's metal back frame. Its plastic `rf_window` in the top edge spans X -30..-10 mm at
Y 21-22. The antenna ANT1 sits at X +10, Y -1.8, so the window is 20 mm to one side and 24 mm away. The gate only
counted enclosure parts as metal.

**v84 fix.** Bought parts matching display/LCD/OLED/panel, battery/Li-Po/pouch or shield count as RF-opaque. Results:
- tablet i2 now fails (sealed on every side), which is right;
- laptop i12 passes (CM5 open along +X);
- the watch passes (ESP32 open along -Z);
- the band passes.

**Tablet i2 (v74)** is already in the judge stage. The antenna position goes into its showcase as an open issue.

### v85: a turn's cap is one deadline

**What happened.** On laptop i12 (v80), usb_left logged turns of 5,401 s and 10,752 s against a 45-minute fix cap.
There were two causes:
- **The review re-check used the design cap.** After a review-fix batch, the re-check runs `agent_loop`, whose first
  prompt used `DESIGN_TURN_S` (90 min).
- **Retries reset the clock.** In `AgentSession.prompt`, each transient retry (a dropped socket, 503) got the full
  `timeout_s` again, so one 90-minute turn could run 3 h.

**v85 fixes.**
- `agent_loop(first_timeout_s=...)`; the review re-check passes `FIX_TURN_S`.
- `prompt()` keeps a single deadline across retries.

**Test.** Repeated transient errors against a 0.6 s cap must end in under 1.5 s. The old code ran about 13 s.

### v86: USB-PD charging must negotiate without the processor

**The pattern.** Laptop i11 ended on one P0, a USB-C dead-battery start loop. Laptop i12's main and usb_left reviews
raised the same problem three times: the charging port's only PD controller was an FUSB302, which needs the CM5 over
I2C, so a flat battery stays at 5 V.

**v86 fix.** `board.pd_autonomous` fails a design whose PD controllers are all host-driven (FUSB302/307, PTN5110,
TCPP0x, TUSB320, TPS2574x) with no standalone sink (CH224x, IP2721, HUSB238, STUSB4500, AP33772, CYPD3177,
TPS6598x). When both kinds are present it warns. The scope prompt asks for the standalone sink.

**Results:**
- laptop i11 fails;
- laptop i12's current usb_left passes: its 04:32 fix replaced the FUSB302 with an STUSB4500;
- tablet i2, the watch and the band pass.

### v87: prefer resistor-strapped PD sinks

**What happened.** Laptop i12's usb_left replaced its FUSB302 with an STUSB4500, which passes v86. Its next review
raised a P0: the STUSB4500's factory-default NVM PDOs ask for 15/20 V at cold boot, which trips the board's OVP,
avalanches the TVS and misses the 45-65 W plan. NVM sinks negotiate on their own, but only what was programmed into
them.

**v87 fix.**
- The `board.pd_autonomous` hint and the scope prompt prefer resistor-strapped sinks (CH224, IP2721, HUSB238).
- The gate warns on NVM or firmware sinks (STUSB4500, AP33772, CYPD3177), so the programming step has to be planned.

**Also seen on laptop i12's usb_left.** The dual-role design keeps producing new P0s each round, three this time:
- the 5 V host port has no Rp and no DRP logic;
- the reverse-current comparator works outside its input range;
- the STUSB4500 NVM defaults.

### v88: a cable you can see is not hidden (owner feedback on laptop i12's video)

**Owner feedback.** "The webcam ribbon ... sticks out of the bezels of the display. And the display ribbon has
been visible at that hinge point. Ideally it should neatly be routed through the casing ... a much thinner cable."

**Why `integration.cables` passed.** The v68 depth rule measures a cable centreline against each shell's convex
hull. It had two blind spots:
- the display bezel (role `window`) did not count as casing;
- anything within 10 mm of the hinge axis was exempt.

On laptop i12, the display FFC, the backlight harness and the webcam flex crossed the open hinge gap. The webcam
flex also ran 70 mm along the lid's hinge edge, outside the lid shell.

**v88 fix: a sight-line rule.** From every point of every cable (2 mm steps, the last 3 mm at each connector skipped)
it fires rays in 26 directions, in the closed and open poses. Occluders are the enclosure parts, the bought parts
(not glass or lenses) and each PCBA's convex hull; full PCBA meshes took 5 min, hulls take 37 s. If a ray escapes,
the cable can be seen.

**Results:**
- **Laptop i12:** exactly the three lid cables fail, closed and open: display FFC 6/10 and 10/11 points, backlight
  6/10 and 10/11, webcam 22/210 and 19/211.
- **Without the board hulls:** keyboard-module gaps (the model has no backplate) also flagged the internal cables.
- **Other products:** the tablet, watch and band pass.
- **Test fixture:** the cable fixture's shell was open underneath, so it gained a back cover.

**Prompts.** Cables cross a hinge inside a hollow barrel or a covered channel that the case models. They are thin
enough to fit, e.g. a micro-coax display or camera harness rather than a 0.5 mm FFC, and inside the lid they run
behind the panel.

### v89: "line" build video, the laptop on a table (owner feedback on laptop i12's video)

**Owner feedback.** From 0:30 the boards and parts go in behind the keyboard, where they cannot be seen. The camera
angles are confusing, and the laptop seems to hover.

**Why.** Three causes:
- **The camera faced the wrong side.** It always looked from `view.front`, the keyboard side, while steps 6-16
  (CM5, boards, speakers, batteries, bottom cover) install from underneath. The x-ray ghosting meant to compensate
  read as a muddle.
- **No table, and the wrong up.** The screen's up was `view.up`, the laptop's depth axis, so the base stood on its
  edge, and nothing showed what it rested on.
- **Jumping camera.** It re-framed on every part, cutting from the whole laptop to one key or one hinge.

**v89 fix: `video_style: line`.** It is set in `examples/thin-laptop/example.yaml`, copied to `rea/video.yaml`, and
can be overridden with `rea-hw video --style`. It changes four things:
- **A table, and the right up.** A warm-grey table sits under the product, with `view.front` (the keyboard) as up
  and the user at -`view.up`.
- **One camera.** A single 38-degree three-quarter view from the user's side frames the base the whole time. The part
  being fitted, and each cable as it draws on, is tinted orange.
- **Turned over, like a real line.** When steps start going in from below, the product turns over on the table
  (`Stage.set_global`, a 180-degree turn about its left-right axis while lifting clear). Those parts then drop in
  from above in plain view. It turns back for the lid.
- **The ending.** The hinge opens on the table, each port is seen side-on, and the film ends on an orbit.

Other products keep the classic film until the owner chooses. Rendering takes about 5 minutes.

### v90: the cinema film (owner feedback on v89's line film)

**Owner feedback.** It is jarring and not cinematic. After the turnover, parts came up from below through the
keyboard. The orange highlight is jarring. The lid cables are visible on the assembled laptop.

**Research.** Apple-style product films share a few traits:
- a planned reveal: hero, then details, then context;
- studio lighting: a soft key light, rim lights that trace the edges, a seamless background with no horizon;
- slow, continuous, eased camera moves;
- exploded views along real assembly axes, in an order you can follow;
- real materials, with the eye guided by light and framing, not colour.

Sources: Manfrotto ("How to shoot cinematic tech videos like Apple"), 9to5Mac on keynote transitions, PetaPixel on
the MacBook Neo film, the IRPR exploded-view guide.

**The v89 turnover bug.** VTK applies an actor's Position before its UserMatrix, so `Stage.place` turned the
offset twice. It now passes product-frame offsets straight through.

**v90: `video_style: cinema`, now the laptop example's style.**
- **Look.** A dark seamless gradient (#050506 to #2b2b30) and directional lights (a warm key light, a cool fill, two
  rims, a bounce), with stronger specular and SSAO for contact darkening. A 20-degree lens.
- **Text.** Captions are typeset with PIL (Ubuntu Light and Medium) and fade in and out. There is no colour coding.
- **The story** runs hero, then explode, then an orbit, then a board interlude, then reassembly, then a hero close:
  - **Hero:** the open laptop, a slow push-in, the title.
  - **Explode** (`_explode_plan`): layers come from the assembly order. A part fitted into the first part from its
    open side rides with it (keyboard, trackpad and hinges with the deck). Consecutive parts of one kind share a
    layer (boards and CM5, speakers, cells). The base opens upward from the bottom cover, with the deck lifted
    clear; the lid fans backwards from its bezel. Every motion is along the assembly axis and the layers keep their
    order, so nothing passes through anything.
  - **Orbit:** a low camera circles the hovering stack, with a caption for each named layer.
  - **Board interlude:** 7 s of the main board populating, group by group, under the same light.
  - **Reassembly:** the lowest moving layer settles first, and no layer drops below the one under it.
  - **Close:** a slow orbit with the end card, then a fade to black.
- **Length and render time.** About 45 s, rendered in about 1 min.

**Not hidden.** The lid cables are not drawn in the film. Their routing is a design defect that v88's sight-line
check fails, and the integration stage re-routes them.

### v91: connectors mate from a known side, with a KiCad mating zone (owner feedback on laptop i12's PCB)

**Owner feedback.** The 2-pin connectors on the laptop main board face into the board. Any interface (ribbon,
wire-to-board, USB, HDMI, the compute module) must have a known mating trajectory, placed so a person can plug it in.

**What was wrong.** Eight JST PH S2B-PH-SM4 sockets on laptop i12 open into the board: J_BAT1-4, J_SPKL, J_SPKR
(bottom edge), J_BL (top edge) and J4. The footprint shows it, signal pads at the board edge and retention tabs
inboard, and so does the owner's screenshot. Earlier builds had the same fault: laptop i5 had 3 inward, i6 had 4.

**Why nothing caught it.**
1. **The mouth came from a 3D-mesh guess.** `mech.mouth_direction` fires rays and calls the deepest cavity the mouth.
   A PH housing is open at the back around its leads; those rays scored 0.94 against 0.56 for the real mouth, and
   the probe was "confident", so `integration.mating` passed it.
2. **"Unsure" was only a warning.** Every 0.5 mm FPC socket on the laptop read as unsure, so none of their
   directions were ever checked.
3. **Nothing knew the parts.** No family knowledge, and no keep-clear area for the plug.

**v91 fixes.**
- **`connectors.py` family table.** It covers JST PH, XH, SH, GH and ZH; PicoBlade; DF58; FPC/FFC; top-entry PH, SH
  and GH; and board-to-board (DF40, CM5). Each entry carries a plug length (plug size only, the owner's choice).
  - Side-entry mouths come from the pads: away from the row of numbered signal pads, toward the pads' bounding-box
    centre.
  - Unknown connector families must be declared in the spec (`placement[].mates` + `mates_source`), or they fail.
  - User receptacles stay with the port and opening checks.
- **A mating zone in the KiCad footprint (the owner's ask).** A rule area named MATING (footprints not allowed) sits
  in front of the mouth, at plug size, so KiCad DRC reports `items_not_allowed`.
  - Verified on the laptop board: J_BAT1's zone flags J5 and H1.
  - KiCad reports each intruding item once, even when several zones cover it.
  - `rea-hw lcsc-part` adds the zone to new footprints, and `rea-hw mating-zones <pcb>` adds it to a board and its
    library copy.
  - The zone has one name in both copies, so the footprints still match the library.
- **New `board.connector_mating` gate.** It fails:
  - an unresolved connector;
  - a connector with no mating zone;
  - a cable connector whose mouth points away from the cable's first run.
  On laptop i12 it fails J_BAT1-4, J_SPKL, J_SPKR and J_BL, the inward 180-degree ones (cos -1.00).
- **`integration.mating`** uses the family mouth before the mesh probe. Otherwise a correctly turned PH would fail
  on the probe's misreading.
- **Prompt.** The electrical prompt explains all this.

**Tests.** A PH mouth at 0, 180 and 90 degrees; the zone is written once and is idempotent, in both board and
library; an unknown family resolves only when declared.

### v92: re-check of every showcase with the v91 connector rules

**Tuning first.**
- A cable that leaves *sideways* from its connector is fine: the plug goes in straight and its leads bend. Only a
  cable heading back behind the connector fails, so the threshold moved from cos < 0.3 to cos < -0.3. Band i7's GH
  socket (+0.09) and tablet i2's J8 (+0.03) were false failures at 0.3.
- New families: SD/microSD sockets (side entry, a 15 mm card) and vertical 2.54 mm headers.

**Audit** (on copies; mating zones added with `rea-hw mating-zones`, then KiCad DRC run):

| Product | Connectors opening away from their cable | Parts inside a mating zone (KiCad DRC) |
|---|---|---|
| Watch i10 | none | J2's zone: H1 |
| Band i7 | none | J2's zone: ANT1, H1 |
| Desktop i17 | J_BL (main), J_FFC_SUB (front_ui) | J_FRONT: H1; J_SD1: C_ENC1; J_FFC_SUB: H1 |
| Tablet i2 | J1 display FPC (-0.64), J2 touch FPC (-1.00) | J1: ANT1, U5; J6: H2, L9, C46; usb_c J2: R8, U2, H1 |
| Laptop i12 | J_BAT1-4, J_SPKL, J_SPKR, J_BL (all -1.00) | J_CSI: J4, J5, H1; usb_left J3: U8, J1, U10 |

Mounting holes inside a plug's path recur: a screw head or standoff there blocks the plug.

### v93: `rea-hw turn-connector`

**What happened.** On laptop i12's v92 pass, the main-board agent spent its whole 90-minute first turn (228 tool calls)
trying to rotate the seven inward JST PH sockets and re-route them in a staging copy. Only the mating zones reached
`hardware/`. Turning a side-entry part 180 degrees moves its signal pads to the other side, so every track to it
breaks.

**v93 fix.** `rea-hw turn-connector <pcb> <ref...> [--deg]` (`route.turn_connectors`):
1. It removes the stub chain of each connector's non-poured nets: track pieces that touch its pads, and pieces
   chained to them, within 3 mm.
2. It turns the footprint about its own origin.
3. It routes the whole board once with FreeRouting, which keeps every other track.

**Measured on a copy of laptop i12's main board, J_SPKL alone:** 9 stubs removed, 6.7 min of FreeRouting, DRC
unconnected 0 -> 2, which the agent finishes by hand. Turning all the connectors first and routing once keeps a
multi-connector fix to one FreeRouting run. The prompt and the `board.connector_mating` hint point to it.

### v94: a hosted outage is waited out, not spent as a fix round (RCA, laptop i12 v93)

**Symptom.** Laptop i12's v93 pass lost five agent turns in a row (main and usb_left, 22:55-23:18 IST). Each ended
with "CopperPilot ran into an error. (the hosted turn failed after N s; the service sent no further detail.)". No
connector got turned.

**Evidence.**
- **The tool calls succeeded.** In every failing turn, the last tool call completed normally 5-30 s before the error.
  The failure is in the next model call.
- **copper-pilot's own log** (`~/.copper-pilot/.state/logs/copper-pilot.log`) shows the hosted service failed:
  - every failure says `model=None`, `tokens_input=0, tokens_output=0`, `turn_id=None`, so no model ran;
  - in between, "Chat socket closed before a final response", and at 23:02:34 "server rejected WebSocket connection:
    HTTP 503";
  - each turn failed all 4 of copper-pilot's own quick retries ("attempt 4/4 failed (type=server, retryable=True)").
- **Failures came in bursts:** 21:22, 22:04, 22:37-22:43, then 22:55-23:18.
- **Request size is not the cause.** copper-pilot pages file reads itself ("lines 1-250 of 391"), so no multi-MB file
  went into a request.
- **The service has recovered.** Probe at 23:40: `copper-pilot -n -m "Reply with the single word OK."` answered on
  both efforts, in 4 s and 9 s.

**Root cause.** A hosted CopperPilot service degradation (503s, dropped sockets, turns failing before the model). Two
things on our side made it expensive:
- our transient-retry list did not know copper-pilot's generic failure text;
- so every failed turn was a spent fix round, five per board, and the build moved on as if the agent had tried and
  failed.

**v94 fix.** "copperpilot ran into an error", "hosted turn failed" and "sent no further detail" are now transient
(`acp/client.py`). The turn is re-sent after 30, 60, 120, 240 and 480 s, inside its single v85 deadline. A test covers
two generic failures followed by success, ending in one completed turn. The service-side cause, and the missing
detail in the error text, were reported to the copper-pilot thread.

### v95: the enclosure takeover brief is not a turn of its own

**What happened.** Laptop i12's v94 resume skipped mechanical, so integration had no enclosure session.
`_mech_session` made one and sent the "you are taking over the enclosure work" brief as a separate turn. That turn ran
the full 45 minutes and its result was never used. The integration prompt that followed went to the same session and
was refused at once: "A turn is already running" (the hosted turn was still going). Cost: 45 minutes and one of the
three integration rounds.

**v95 fix.** The brief is prefixed to the session's first real prompt (`_mech_prompt`). A turn that errors or times
out marks the session failed, so the next round gets a fresh session. All three integration prompt sites go through
`_mech_prompt`.

### v96: the visible-cable error says what covers it

**What happened.** On laptop i12, the first v95 integration turn (45 min, 103 tool calls) left all three lid cables
exactly as they were: same waypoints, same 6 errors. The v88 hint said "route it inside the casing / a hinge barrel"
but gave no geometry. The cables already cross the hinge about 2 mm from its axis. They show because nothing covers
the gap between the base's rear wall and the lid.

**v96 fix.** When most visible points lie within 12 mm of an articulation axis, `integration.cables` names the cover:
- a tube on the hinge axis, spanning the crossings plus 3 mm, with inner radius about 4 mm and a wall of at least
  0.8 mm;
- closing the base's rear opening around it;
- first pulling the hinge waypoints within 3 mm of the axis if they sit further out.

Laptop i12 gets the axis through [80, 8.5, 8.6] along -x, spanning about 21-211 mm in x.

### Laptop i12 result (v71 → v96)

**Outcome.** Not passing: `review.design` fails with 4 P0s across two boards. Every other gate passes or warns (42
pass, 3 warn). The judge gave PASS, 7/10 (form 8). About 49 h of pipeline time over 10 launches (Oct 29-31).

**Stale reviews.** The 4 P0s come from reviews written on Oct 30. The boards changed after that, and the last two
passes ran with `--no-review`. Two of the four look addressed in the schematic: the CH224A is now on usb_left, and the
amplifier has an AC-coupled input network. Two are still in the design: the Q_BAT1/Q_BAT2 VBAT-VSYS bypass and the
TLV1701 reverse-current comparator. Lesson: a resume that edits a board must re-run that board's review, or the final
gate reports old findings. Candidate fix: `_board_review_p0` treats a review older than the board's schematic as
stale and forces a re-review on resume.

**What worked.**
- **Connectors:** the v91 family table and `MATING` zones caught the backwards 2-pin connectors, and v93's
  `turn-connector` fixed seven of them in one call (DRC 0).
- **Hinge:** the v96 hinge-cover hint got the cables hidden in one integration turn (a barrel of r 2.35 mm).
- **CM5:** the real module passed the reference-mesh check.
- **Hosted outage:** v94's back-off rode through it.

**Judge notes still open.**
- Four small clearance cutouts in the bottom shell expose SMD parts.
- There is a through-hole in the lid for the Hall magnet.
- The webcam sits above the panel's top edge, inside the lid.
- Charging tops out at 36-39 W against the 45-65 W asked for, because the 1S BQ25895 has a 13.5 V input ceiling.

### v97: stale reviews are not findings; owner feedback on a resumed build

**What happened.** Laptop i12 finished with `review.design` listing 4 P0s. All three boards had changed since their
reviews (the last resumes ran with `--no-review`), and two of the four were already fixed. The gate matched findings
to boards by file name only. Separately, the owner moved the laptop from a 1S to a 2S battery; there was no way to give a
resumed build a change of requirements, short of a new 49-hour build.

**v97 fix.**
- `review.design` compares each review's `design_digest` with the board as it is now. A review of an older design is an
  ERROR ("the design changed since its review: not reviewed"), and its findings are not listed as if they were current.
- On resume, a board whose review is stale is re-reviewed even when its gates pass and the old review had no P0.
- `rea-hw build --resume --owner-feedback <file.md>`: the feedback goes through the judge's revision path first. A
  scope turn amends and re-locks the spec, then every board's agent and the enclosure agent bring the design in line.
  Old review P0s stay out of that round (they describe the design being replaced). The applied text is kept in
  `rea/owner_feedback.applied.md`, so resuming again does not redo it.
- Laptop owner feedback on i12 (`examples/thin-laptop/feedback/i12.md`): one 2S2P pack; a buck-boost charger that
  takes 20 V PD for real 45-65 W; no battery bypass FETs; +5 V from a buck; no through-cutouts in the bottom shell;
  the lid magnet in a blind pocket.

### v98: dark-studio stills and cables in the build film (owner choices for the laptop)

**Asked.** The stills should match the cinema film, and the inside view should show the inside. Laptop i12's
`render-inside` looked at the back of the lid, because the plain stills use `spec.view.up` (the screen's up) as the
world's up. The film should also show the cables going in, which the shells hide in the finished product.

**v98.**
- **Stills.** With `video_style: cinema`, `render.stills` uses the film's frame (the table normal is
  `spec.view.front`), lights, materials and a 24° lens. Each shot is fitted to the visible geometry through the
  camera frustum; a bounding-sphere fit left the flat laptop small.
  - `inside`: the open product with the deck layer lifted away (the first explode layer: the deck with its keyboard,
    trackpad and hinges) and every cable drawn.
  - `inside-under`: the bottom cover lifted away, with a fill light from below.
  - `exploded`: the film's hovering layers.
  - The port and actuator sheets use the same studio, with light captions.
- **Film.** Reassembly now has a cable beat. Everything under the deck settles, then the deck lifts and fades. The
  camera moves over the open base, and each cable draws on along its real route ("Every connection, N cables, routed
  inside the case"). Then the deck comes back down. The film is now about 50 s.

### Laptop i12 result on v97: PASS (2S power path from owner feedback)

**Outcome.** Every gate passes (43 pass, 3 warn), there are 0 review P0s, and the judge gave 8/10 (up from 7). The
v97 resume took 15.2 h:
- **Owner feedback, 3.9 h.** The rescope turn (36 min) amended the spec: one 2S2P pack, CH224A at 20 V, BQ25798,
  a TPS56628 buck, and no bypass FETs. The main board's redesign turn hit the 90-minute cap, and a second turn
  finished it.
- **Review-fix rounds, 8.9 h.** On the main board the fresh reviews went from 4 P0 to 1 P0 to 0 P0. Its round-1
  batch 2 timed out three turns in a row (45 min each). On the left USB board they went 1 → 2 → 1 P0, and its best
  version was restored. The judge's revision then closed the last P0s, and the final refreshed reviews show 0 P0
  on all three boards.
- **Integration** passed with no agent turn: the owner round's enclosure work had already fixed the 6 cable errors.

**What v97 did.** The stale-review check sent all three boards to fresh reviews instead of trusting the 1S
findings. `--owner-feedback` carried the 2S change through scope, then the boards and the enclosure, without a
new 49-hour build.

**Open.**
- 9 P1 findings stay as warnings, because rounds stop when only P1s are left. The owner had asked to keep fixing
  P1s; that decision is pending.
- Judge notes: shallow bosses on the bottom shell, and gaps between the hinge barrel and the torque hinges.

The showcase stills and film were re-rendered on v98 (dark studio, cable beat). `rea-hw showcase` now names the
cinema inside views by what they show.

## Open-source release (v99, 2 Nov)

- `rea-hw opensource <ws> <out> --meta examples/<name>/opensource.yaml` exports a finished build as a clean public
  repo: KiCad projects, enclosure CAD, fab files, `design/spec.yaml`, `reviews/` (gate report, one page per board
  review with evidence and suggested fixes, judge notes, raw ERC/DRC), the build film + GIF, renders, and the
  reference (prompt + photos with a generic credit line). Agent scratch (`.copperpilot/`, `build/`, logs) is not
  copied; absolute paths are scrubbed and the export fails if any remain. README status = Done (passing gates) /
  Pending (every P0/P1, every warning or failing gate, hand-written items such as "not built").
- Film captions: "Designed by CopperPilot. Made for JLCPCB." (was "Designed by rea-hardware. Built at JLCPCB.",
  which claimed a build that has not happened); board cards say "N parts, for JLCPCB assembly".
- Every example now asks for the cinema film; tested on retro i6 (44 s, renders cleanly).
- Published: github.com/CopperPilot/laptop (laptop i12, gates re-run on v98: PASS 43/3, 0 P0, 9 P1 open), org
  profile tile (CopperPilot/.github#5).
- Re-checked on v98 before publishing the rest; none pass:
  - retro i6: 6 fail (no actuators, no mating zones, no antenna, retention, fdm walls) → fresh i7 (v98);
  - watch i12: 9 fail (brand mark in case source, 2 review P0, PCBA-battery collision, display FPC facing inward,
    antenna sealed in metal, crown encoder axis wrong, judge 4/10) → fresh i13 (v98);
  - tablet i2: 3 fail (mating zones, 3 review P0, antenna sealed in metal) → resume on v99 (`i2-v99`);
  - desktop i17: main module 7 fail (stand-in CM5, SD slot without opening, CC clamped by ESD array, mating zones,
    mesh fit, spec drift) → fresh i18 (v99).

## v100: DNS failures are an outage, not a failed turn (2 Nov)

At about 09:10 UTC a DNS outage failed every agent turn in all four running builds at once with
`[Errno -2] Name or service not known` (0 tool calls). The ACP client only waited out errors on its TRANSIENT list
(503, refused sockets, ...); DNS was not on it, so each turn failed immediately and the pipeline treated it as real:
fresh sessions in retro i7 and tablet i2, and a review batch on watch i13 logged `design_unchanged`. v100 adds name
resolution and unreachable-network errors to TRANSIENT, so the client waits (30 s to 8 min backoff) and resends. The
four running builds are on frozen v98/v99 and keep going; the outage was over within minutes.

## v101: via ring rule from the right row of JLCPCB's table; review rounds fix P1s too (2 Nov)

- **Via annular ring.** The JLCPCB profile set `min_annular_ring_mm` (used for the project's `min_via_annular_width`
  and the `kicad.rules` via check) to 0.18 mm on 2-layer boards. That is JLCPCB's ring for PTH component holes; vias
  are 0.15 hole / 0.25 diameter on every layer count (0.05 mm ring). Retro i7 spent three fix rounds on "62 vias with
  annular ring below 0.18 mm" for standard 0.3/0.6 vias (band i7 hit the same: 65 after routing). v101 sets the via
  ring to 0.05 mm, records the PTH ring separately, and migrates old workspaces at launch (project rule and the
  workspace's copy of the profile, only where the old 0.18 value is still set).
- **P1s.** Review rounds now continue while P0s or P1s are open (`review_rounds` 2 → 3), and a resume re-enters
  review for open P1s. The owner asked for every finding to be fixed; laptop i12 shipped with 9 P1s under v52-v100's
  P0-only rule.

## v102: the machine ran out of memory and every build died (2 Nov, 15:34-16:20)

All five builds (retro i7, watch i13, tablet i2, desktop i18, laptop i12 P1 follow-up) stopped between 16:02 and
16:10 with no final event. The kernel log has two global OOM kills (15:34 FreeRouting's JVM at 7.5 GB; 16:20 a
kicad-cli at 2 GB), the journal is silent 16:00-16:13 (the desktop froze; gnome-shell restarted), and the builds,
started from inside the T3 Code agent's cgroup, went down with it. Causes and fixes:
- **Leaked agent processes.** Every "fresh session" opened a new copper-pilot ACP process (150-280 MB) and the old
  one stayed alive until the build ended: retro i7 held 8, the five builds about 25. v102 closes a replaced session
  at once (`replace_session`; `AgentSession.__aexit__` is idempotent).
- **Uncapped FreeRouting.** `-Xmx3g`.
- **Builds tied to the agent's session.** Builds now run as their own systemd user units
  (`systemd-run --user --unit rea-hw-<ws> -p MemoryHigh=6G -p MemoryMax=10G`), so a desktop/app restart does not
  kill them and one build cannot take the whole machine.

## v103: Lion Circuits as a real fab target; height zones; ribbon bends (2 Nov)

The owner added a sixth build, a CM5-sized AI camera fully made by Lion Circuits (India). The Lion profile existed
(from the retro handheld) but sourced parts from LCSC, so the parts gate would have checked the wrong supplier.
- **Lion parts.** Lion's site search is a public JSON endpoint (stock, INR price, lead time, in-house stock). New
  `rea_hardware.lion` (exact-MPN match; its firewall rejects brackets and its full-text search ranks a full MPN
  below fuzzy hits, so dash/suffix prefixes are tried), `rea-hw lion-parts search|check`, and `sourcing.bom` checks
  every BOM symbol's MPN there (in stock, lead time <= 15 days) when the profile's `parts_source` is
  `lioncircuits`. Purchased parts Lion does not sell (screws, cables, the case) are warnings, not failures.
- **Lion profile.** Re-read from lioncircuits.com: MII-tier limits (6 mil, 0.35 mm drill, 0.152 mm ring, 12 mil
  via-to-via), tiers recorded (impedance control is Custom tier), BOM by MPN.
- **Assembly panel.** Lion machine-assembles only boards >= 50 x 100 mm. `rea-hw fab` now makes the smallest
  N-up KiKit panel (rails, mouse bites, 3 tooling holes, 3 fiducials) with its own Gerbers and CPL when a board is
  smaller (55 x 40 mm -> 2-up, 113 x 56 mm).
- **board.height_zones.** KiCad has no part-height rule. A board's `height_zones` (rect, side, limit, allowed
  standoffs) are checked against the KiCad 3D export cut to each zone, every body named by its footprint; a part
  without a 3D model in a zone fails (unknown height), and a no-parts zone also needs a KiCad keepout rule area so
  KiCad's DRC enforces it. Bug found by its test: the pad fallback aliased the courtyard list.
- **Ribbon cables.** `min_bend_radius_mm` on a cable: every route vertex must fit a fillet of that radius, no
  segment may run along the ribbon's width (a flat cable cannot turn sideways without a crease), and the route must
  lay out the whole length (within 8 %). `pins_b`/`pitch_b_mm` for adapter ribbons (22 x 0.5 to 15 x 1 mm).

## v104: the cable gate needed 12.8 GB; the orchestrator leaked gate memory (3 Nov, 00:00)

systemd-oomd killed the camera build (rpi-ai-cam-lc i1) at 23:59, 50 min into electrical + mechanical, and a
`chatdrop` service three minutes earlier: memory pressure on the whole user session was 82 % (limit 50 % for 20 s).
- **integration.cables** fired 26 sight rays from every 2 mm point of every cable in one call. trimesh's ray-triangle
  search builds all candidate ray/triangle pairs at once: the 200 mm camera ribbon (about 2,600 rays) against the
  case, camera and CM5 meshes peaked at 12.8 GB, and the electrical and mechanical agents ran the gate within the same
  minute. v104 casts rays (and point-in-mesh tests) in batches of 256: 1.47 GB, 16 s instead of 45 s, same verdict.
- **The orchestrator ran gates in its own process** and never got the memory back: after 8 h the laptop's held 7 GB
  under its 6 GB MemoryHigh (95 % pressure in its own cgroup, which also loads the user session); the tablet's 5.8 GB.
  v104 runs every orchestrator gate run in a freshly spawned process (1-2 s overhead).
The laptop and tablet are resumed on v104 (their orchestrators restart small); the camera build resumes from scope.

## v105: a dead agent process ended a whole build (3 Nov, 01:30)

Retro i7 finished package and the judge (fidelity.judge FAIL, revisions routed to electrical 5 / mechanical 1), opened
the mechanical revision session, and its copper-pilot process closed the connection on the first prompt (empty
stderr). `AgentSession.prompt` retried network-type errors but not a dead process, so `ConnectionError: Connection
closed` escaped to the pipeline and the build exited after 8.3 h with the revisions undone. v105 treats a lost agent
process (ConnectionError, broken pipe, EOF) like an outage: close it, wait (30 s ... 8 min), start a fresh process and
session, and resend the turn with "continue from the files on disk". Retro i7 resumes on v105.

## v106: an open P1 fails the final review gate (3 Nov, 07:00)

Watch i13 ended with a final PASS while its last review round had three open P1s (battery reverse-polarity FET,
unclamped pogo charging input, an OVP trip point above the next part's 6 V maximum): `review.design` failed on P0s
and only warned on P1s, so "PASS" did not mean what the owner decided on 2 Nov (fix every P1). v106 makes grounded P1s
errors too; unverified ones stay warnings. Tablet i2 resumes on v106 (final review 2 P0 / 6 P1 after the judge's
revisions). Its USB-C board's review reads "INCOMPLETE" by design: the pipeline runs only `arch.review` there and
copper-pilot calls any run with skipped checks incomplete; it found nothing, and the gate treats it as reviewed.

## v107: the cinema explode collapsed into one layer (3 Nov, 09:20)

Publishing retro i7, its v106 film never opened (the "Battery" and "Every connection" beats showed the closed case),
the exploded still showed the closed product and the inside still showed two loose cable ends. `_explode_plan` lets a
part fitted into the first part from its open side ride with it (the laptop's keyboard into its deck). Retro's first
step is the rear tray (travel 0, so its direction is the default +Z) and every later part drops in along -Z, so all
ten parts rode with the tray: one layer, nothing to hover, and "hide the first layer" hid everything. Latent since
v90; retro only switched from the classic film to cinema in v99. v107 keeps the rule but, when it would leave one
layer, gives each step its own layer. The laptop's and watch's plans are unchanged (checked on their workspaces).

## v108: the inside stills looked at the closed side (3 Nov, 09:35)

With v107 retro's film opens, but both inside stills still showed a closed case: "inside" hid the first layer and
looked from above, "inside-under" hid the last and looked from below. That fits the laptop (deck first, bottom cover
last); retro lists its rear tray first and lies screen-up. v108 keeps that when the first layer is the top one and
otherwise hides every layer above the board's middle (from above) or below it (from below, keeping bought parts such
as the battery in view). Laptop and watch choices are unchanged.

## v109: the open-source export published the excluded brand names (3 Nov, 09:45)

`design/spec.yaml` in an export carried `fidelity.brand_marks_excluded`, the list of the reference product's brand
names the gates keep out of the design: retro's export named the reference console and its maker, and the public
laptop repo lists the reference laptop's names. v109 drops that list from the exported spec and refuses to finish an
export in which any word of the workspace's brand denylist remains. The laptop repo is fixed with its next update.

## v110: README text that was no longer true (3 Nov, 09:55)

Retro's export said "the build pipeline only runs fix rounds while a P0 is open, so the P1s above are still to do"
(false since v101, and it had none open), listed the review as "0 P0 (must-fix)", called a 720p film 1080p, and pasted
a 600-character pinout as the display's description. v110 states what is open (and that every P0/P1 was fixed when
none is), reads the film's height, and keeps bought-part descriptions to one line.

## rpi-ai-cam-lc i1: 4 layers could not fit the slow nets (3 Nov, 13:20)

On v106 the high-speed pairs routed and passed `board.high_speed`, but `kicad.drc` stayed at 12 unconnected slow nets
(HDMI hot-plug/CEC/SCL, CC1/CC2, camera GPIO, I2C, power button, UART) through three 45-minute sessions; the agent
ended up writing its own A* router. Root cause is the stack-up, not the agent: In1 is GND and In2 the split
+5 V/+3V3 planes, so only F.Cu and B.Cu carry signals, and B.Cu is mostly the two CM5 100-pin connectors and the
spacers. No pipeline change. The owner chose 6 layers (Lion Custom, published 6-layer 1.6 mm stack-up); resumed on v110
with `--owner-feedback examples/rpi-ai-cam-lc/owner-feedback-6layer.md` (signal/GND/signal/power/GND/signal, every
high-speed pair next to unbroken GND, antenna keepout on all six layers).

## v111: the camera cable could not be built, and no gate knew (3 Nov, 15:40)

The owner found the AI Camera's drawing (product brief p.4) and a screenshot where J5 looked blocked. Checking it:
- **The model was impossible.** The 16 mm ribbon entered the camera's 15-pin socket along the socket's length, and
  left J5 backwards (J5 opened +x, the route left -x). J5's mouth faced the USB-C protection parts and J1 6 mm away.
  `integration.cables` saw a centre line only: not the width (a 5.6 mm pocket for a 16 mm ribbon), not the boards'
  own components, not which way a bought part's socket opens or runs, not the stiffened ends.
- **The pinout mixed two camera ports.** MIPI1's lanes with port 0's I2C (SCL0/SDA0) and CAM_GPIO0/1: the stock
  driver would look on the wrong bus, and the AI Camera loads its firmware over I2C. No gate compares a camera
  socket with the CM5 IO board's port pairing (the owner's brief now states it).
- **No ribbon fits at the camera's old height.** Each end has about 6 mm of stiffener outside its socket, so a
  socket facing the camera needs about 15 mm, which is where USB-C/HDMI sit.

The owner chose: the camera turned 90 deg on 8 mm spacers with the ribbon folding under it (one 3 mm U-turn) into a
bottom-contact SFW15R-1STE1LF; the camera's own 15-pin 2-lane standard on CM5 port 0; a 50 mm same-side Würth FFC.

v111 (every product):
- Bought-part flat-cable sockets declare `mouth`, `long_axis`, `contacts_face`, `pin1_mm`. The route leaves straight
  out of the mouth; the width direction agrees at both ends (or twists at most `max_twist_deg_per_mm`, modelled
  with `width_axis` waypoints); `stiff_end_mm` runs straight; the cable type (`contacts: same|opposite`) joins the
  right faces through every fold, and pin 1 meets pin 1 (a mirrored camera cable puts 3.3 V on ground).
- Flat cables are checked across their whole width against every part, including the boards' components.
- `integration.mating`: a cable to a part mounted on the same board faces its route, not a board edge.
- `integration.camera_view`: a camera's datasheet field of view (plus tolerance) leaves the case untouched.
- `rea_hardware.parts.ai_camera`: the AI Camera from its product brief (holes, socket, pin 1, lens, 11.9 mm depth).
- Board footprints now carry pad positions (checked against pcbnew).

Camera i1 resumed on v111 with `owner-feedback-camera.md` (the 6-layer change plus the camera change; the 6-layer
round had not finished, so both go in one round).

## Check-in 3 Nov, 16:00

- Watch i13 (v105) ended with every gate passing but 2 P1s open after its 3 review-fix rounds (F2 fuse rated 12 V /
  2 A trip; U6's over-voltage cutoff reaching U8's 6.0 V absolute maximum). Not publishable. Resumed on v111 with
  `examples/rugged-smartwatch/owner-feedback-p1.md`. The P1s need a design choice, not more rounds: no divider alone
  keeps a ±4 % OVP both above 5.25 V USB and below 5.5 V.
- Desktop i18 (v106): final gates FAIL on review.design (1 P1 on the whole board, 2 on front_io at the last
  reviews); still running its fix turn.
- Laptop i12 (v110): main board gates PASS after a timed-out session; review round 1 was 4 P0 / 4 P1.
- Tablet i2 (v106): main board still on kicad.drc (3 errors) after a 45 min turn.
- Camera i1: v111 owner round (6 layers + camera fold-under) running.

## v112: a system build could never fix itself, and a stale ERC passed an unreadable schematic (3 Nov, 17:30)

Desktop i18 (v106) ended FAIL on `fidelity.judge` (5.0: the system render stood the keyboard upright in front of
the desktop, hiding the media slot; the slot itself was a shallow groove with the PCB showing), `system.cables`
(the keyboard cable's desk route ran through the keyboard), and `system.modules` (desktop: 2 front_io P1s;
mouse: review ERROR).

- **System stage had no fix loop.** `run_system` ran the system gates and the system judge once and stopped, so no
  resume could ever clear a system-level failure. v112 adds up to 3 system fix rounds: an agent gets the failing
  gates and the judge's fidelity.json, may edit rea/system.yaml and the modules (re-running their gates), and the
  pipeline re-renders, re-judges and re-gates after each turn.
- **Mouse review ERROR.** A design note in mouse.kicad_sch was written with literal line breaks inside the quoted
  string; KiCad 10 refuses the file ("Failed to load schematic"), so the review's intake errored. `kicad.erc`
  still PASSED: `kicad.erc()` only checked that erc.json existed, and the one from before the edit did. v112
  deletes every KiCad output (ERC, DRC, 3D export, render) before running, and names the offending lines
  (`kicad.load_hint`). No other workspace has the problem.

Desktop i18 resumed on v112 (modules resume their own review rounds; the system then gets its fix rounds).

## v113: renders leave the orchestrator (3 Nov, 23:15)

Desktop i18 (v112) was killed by systemd-oomd at 21:33 ("memory pressure for user@1000.service 50.49% > 50%
for > 20 s") at the start of its second system fix round. Its orchestrator builds all three modules in-process and
then renders the system in-process: it sat at 4.0 GB of its 6 GB MemoryHigh (1.9 GB left), throttling itself, and
the system render tipped the user slice over oomd's limit. v103 moved gates into a spawned child; v113 does the same
for every render: module stills, module films and the system render/film (`run_isolated`). The first system fix
round had not cleared system.modules or system.cables (the turn hit its 45 min cap). Resumed on v113.

## v114: a system's export kept the brand list in system.yaml (4 Nov, 01:30)

Desktop i18 passed on v113 (final gates PASS, every board's latest review 0 P0 / 0 P1 on its current design, system
fidelity 8). Its export stopped at the v109 brand check: `design/system.yaml` still carried
`fidelity.brand_marks_excluded`, because only module spec.yaml files were cleaned. v114 cleans system.yaml too.

Also 4 Nov, 00:58: the CopperPilot account reached its weekly usage limit (blocked until 08:26 IST). Every review
since then ERRORs ("weekly usage limit") and agent turns stop: watch i13 ended FAIL on that (review ERROR plus one
kicad.drc error); tablet and camera hit the same. Not a design or pipeline fault; they resume after the reset.

## Published: CopperPilot/desktop-computer-retro (4 Nov, 01:50)

Desktop i18 exported on v114 (142 gates pass, 6 warn, 0 fail; 0 P0 / 0 P1 on all four boards; judge 8/10) and
published at https://github.com/CopperPilot/desktop-computer-retro; tile added by CopperPilot/.github#7 (merged).
The film is the v113 run's (system segment and desktop/keyboard modules rendered on v113, mouse on v112 with the same
render code). Watch i13 is scheduled to resume on v114 at 08:35 IST, after the usage limit resets.

## Check-in 4 Nov, 03:07

Camera i1, tablet i2 and laptop i12 also ended FAIL on the usage limit (final reviews ERROR). The laptop's review
rounds had been converging (4/4 → 1/4 → 1/2 P0/P1 by round 3). All four open builds resume on v114 from systemd
timers after the 08:26 reset, staggered: watch 08:35, camera 08:40, tablet 08:45, laptop 08:50.

## v115: an errored review skipped the review-fix rounds on resume (4 Nov, 09:10)

Extra usage was bought at about 06:55; all four builds restarted on v114 at 07:00 instead of the timers. Camera i1
ended FAIL with 3 review P1s: its last review before the limit had ERRORed, and `_needs_review` only counted open
findings or a stale review, so the resume skipped the electrical stage and its fix rounds. The review then ran in the
judge stage, whose loop only kept revising for open P0s, so the P1s reached the final gate unfixed. v115 counts an
errored review as needing review on resume, keeps the judge revising while review P1s are open, and feeds P1s (not
just P0s) into the judge's electrical revision. Camera resumed on v115 at 09:10.

## Published: CopperPilot/smartwatch (4 Nov, 09:15)

Watch i13 passed on v114 (final gates PASS; review 0 P0 / 0 P1, INCOMPLETE on arch.review PASS; judge 8/10, both
owner P1s fixed: F2 0603L050SLYR 0.5 A hold / 1.0 A trip, U8 TPS2553 rated 6.5 V / 7 V abs max). Re-checked on v115
(41 pass, 2 warn), stills and cinema film re-rendered on v115, exported and published at
https://github.com/CopperPilot/smartwatch; tile added by CopperPilot/.github#8 (merged). "Ocean-style" was changed to
"sport-style" in the exported prompt, spec and case script.

## Check-in 4 Nov, 15:07: laptop i12 resumed on v115

Laptop i12 (v114) ended FAIL with 0 P0 / 4 P1. Its round-2 review hit the hosted reviewer's 3600 s timeout (the retry
did not finish either), so the electrical stage ended on an ERROR review; the design was kept (`best_kept_on_error`).
The judge stage's re-review found 4 P1s, and v114's judge loop only continued for P0s: the case v115 fixed. Resumed
on v115 at 15:10; it went straight back to the review-fix rounds (`resume_open_review`, main: 4). Camera i1 (v115)
review rounds went 4 → 2 → 3 P1; tablet i2 (v114) main went 1/5 → 2/3 P0/P1 and is still fixing.

## v116: the reviewer judged the camera against the old prompt (4 Nov, 17:10)

Camera i1's P1s moved 4 → 2 → 3 → 2 over four v115 rounds; a new one each round, mostly on the parallel U4/U5 eFuse
input, plus "architecture diverges from prompt.md on the eFuses, J5 camera connector/cable and stackup". Cause: the
agents' prompts come from `examples/<name>/prompt.md` (rewritten after the owner's camera and 6-layer decisions), but
the design review's `--context` read the workspace's `inputs/prompt.md`, written when the workspace was made (22-pin
socket, 4 layers), and never saw `rea/owner_feedback.applied.md`. The open-source export publishes the same file. v116:
a resumed build rewrites `inputs/prompt.md` from the example prompt (committed), and the review gets the applied owner
feedback as `build/rea/owner-decisions.md` ("where they differ from the prompt, they win"). Watch and desktop exports
were checked: their workspace prompts match the examples.

The camera was stopped mid judge-revision (its v115 reviews could have pushed the agent to undo the owner's J5 or
stack-up) and resumed on v116: the interrupted turn left `board.high_speed` (USB pairs off their reference plane) and
`spec.locked` failing, so the electrical stage runs again before its review rounds. Laptop i12 (v115) and tablet i2
(v114) continue; their prompts match the examples, and they get the owner-decision context on their next resume.

## Check-in 4 Nov, 21:55: machine reset at 18:26, all three resumed on v116

The machine stopped at 18:26 (the journal ends mid-stream, no OOM, kernel or memory-pressure message before it; at
17:07 38 GB was available) and came back at 21:38, so this was a power loss or hard freeze, not the builds. Camera i1
(v116, round 0 of its new review: 0 P0 / 2 P1, the old-prompt divergence finding gone), tablet i2 (v114, 1 P0 / 4 P1
after round 2) and laptop i12 (v115, 0 P0 / 3 P1 after round 1) all died with it. Each workspace's WIP was committed
(git fsck clean) and all three resumed on v116 at 21:57-21:59: tablet and camera straight into their review rounds,
laptop into the electrical stage (its main board's gates fail on the interrupted fix turn).

## v117: a net-class fix looked like no change (5 Nov, 04:00)

Camera i1 (v116) went 2 → 1 P1, then review rounds 2 and 3 took 1.5 s and 1.3 s: cache hits. The open P1 ("USB 2.0
and HDMI differential impedance, stackup and net classes diverge from the 6-layer Lion spec") is fixed largely in
`.kicad_pro` (Diff90/Diff100 net classes), but `design_digest` hashed only the schematic sheets and the PCB. The
fix turn's edits did not change the digest, so the review was served from the old design and the pipeline's
`design_unchanged` check (same digest) treated the agent's work as no change; the electrical stage ended with the P1
open. v117 hashes the project file too (every existing review becomes stale once, so resumed builds re-review).
The camera is in its judge stage on v116 with a real (stale-triggered) review running; it and the tablet/laptop
move to v117 at their next exit rather than losing their in-flight turns.

## Camera i1 PASS (5 Nov, 04:30)

rpi-ai-cam-lc i1 finished on v116: final gates PASS, final review 0 P0 / 0 P1 (INCOMPLETE on arch.review PASS), after
the camera, socket, cable and 6-layer owner changes. Re-checked on v117: 40 pass, 3 warn (kicad.drc, kicad.parts,
fab.package), 0 fail. Not one of the five open-source targets and no repo name was given, so it is not published; it
waits for the owner. Laptop i12 rounds (v116) on main: 1/5 → 0/4 → 0/4 with mostly new findings each round (two
themes recur: the unfused CM5 +3V3 on the off-board FPCs, and the charger's 6 A BATFET limit at low-battery peak load).

## v118: a judge revision broke the assembly and nobody was asked to fix it (5 Nov, 12:05)

Laptop i12 (v116) ended FAIL: review 2 P0 / 5 P1 plus `mech.assembly`/`integration.assembly` (PCBA 0.39 mm into the
CM5 module). The judge's second electrical revision (90 min, timed out) moved a part under the module; the board agent
was held only to the electrical gates and BOARD_FIT_GATES, which did not include the assembly; the post-revision check
saw it, but the integration fix only ran `if self.sessions.get("mechanical")`, and a resumed build has no enclosure
session. v118 adds `integration.assembly` to BOARD_FIT_GATES and opens an enclosure session when needed. Resumed on
v118 at 12:05.

Laptop review history on main since 4 Nov: 1/2 → 1/5 → 0/4 → 0/3 → 1/5 → 0/4 → 0/4 → 0/5 → 0/5 → 2/5 (P0/P1). Most
findings are new each round, but one recurs in every review since round 1 on v116: peak discharge at low 2S voltage
(6.2-7.2 A) exceeds the BQ25798's 6 A internal BATFET. That is an architecture limit (external BATFET / power path, a
load cap, or a bigger cell voltage) and goes to the owner.

## v119: each review saw one board of a multi-board product (5 Nov, 18:10)

Tablet i2 (v116) ended FAIL on review.design (1 P0 / 6 P1; every other gate PASS). Across its last five reviews of
main, "the USB-C daughterboard (usbc_board) design files are missing ... no CC Rd termination" was a P0 in three;
laptop i12's main reviews raise the same for usb_left and audio_right (marked unverified). The review snapshot holds
one board, and the context was only the spec and prompt, so functions that live on another board read as absent.
v119 adds `build/rea/other-boards-<board>.md` (the other boards, their schematics' paths, the board-to-board cables;
"a function on another board is not missing, check the interface") and the sibling schematics up to 500 KB
(daughterboards; a 1-2 MB main schematic stays out of a daughterboard's review). The rest of the tablet's findings
are new each round (RTL8723DS strap/wake wiring, VBUS detect divider, LPDDR4X sequencing, crystal loading, pull-ups).
Tablet resumed on v119 at 18:10; laptop i12 (v118, main 0/5 after round 1) moves at its next exit.

## Published: CopperPilot/tablet (6 Nov, 06:15); v120 face stills

Tablet i2 passed on v119 (final gates PASS; main and usbc_board reviews 0 P0 / 0 P1, INCOMPLETE on arch.review
PASS; judge 9/10): v119's other-boards context removed the recurring "daughterboard missing" P0. Re-checked on v119
(40 pass, 3 warn). Checked by hand before release: the touch controller role is held by an MPR121 grip/proximity
sensor, but the touchscreen controller is on the bought chip-on-flex sensor (I2C + INT + RST over the 10-pin FPC), so
not a defect; stated in the pending list. v120: the cinema stills showed a slab lying screen-up only edge-on as
"front" and "rear", and its back (camera ring, flash, microphone) nowhere; a hinge-less product thinner than 0.35 x
its smaller plan size now gets a high face view and an under view (lit from below). Tablet stills re-rendered on v120,
film from v119 (film code unchanged). Exported, published at https://github.com/CopperPilot/tablet, tile added by
CopperPilot/.github#9 (merged). The smartwatch's published stills predate v120 (edge-on front/rear).

Laptop i12 (v118) ended FAIL with main 0/2 and usb_left 0/3 P1 (the BQ25798 BATFET finding no longer raised);
resumed on v119 at 05:57.

## Laptop i12 passes; CopperPilot/laptop updated; all five open-source rebuilds done (6 Nov, 08:20)

Laptop i12 resumed on v119 and its first review round came back 0 P0 / 0 P1 on main and usb_left (audio_right was
already clean); final gates PASS. On v120: 41 pass, 2 warn; judge 8/10. The battery-current finding (peak load near the
2S cut-off vs the BQ25798's 6 A internal switch), raised in several earlier reviews but not the last, stays in the
README's pending list as a bring-up check. Stills and film re-rendered on v120, re-exported, and pushed to
CopperPilot/laptop as an update commit (cc4decd, no force push); the tile's "9 P1 open" became "0 review P0/P1 open"
with a new animation (CopperPilot/.github#10, merged).

All five: retro-handheld (i7), smartwatch (i13), desktop-computer-retro (i18) and tablet (i2) published; laptop
(i12) updated. The scheduled check-in is removed. rpi-ai-cam-lc i1 also passes and waits for the owner's decision on
publishing.

## v121-v128: the build film is checked frame by frame and watched by a film critic (owner review, 8 Nov)

**Owner review of the published films.**
- Retro and tablet exploded their bottom plate, battery and board upward, through the top plate and each other.
- The tablet's glass flickered.
- The desktop lay with its screen to the sky, and the keyboard and mouse were oriented strangely.
- The owner asked for an internal check in which an agent watches the film and criticises it.

**Causes (from the code and the published films).**
- **Explode direction.** The cinema film (v90, made for the laptop) stacked layers along the table normal, ranked by
  their place in `spec.assembly`: first listed = highest. The laptop lists its top deck first. Retro, tablet and
  watch list their rear shell first, so it rose through everything. The docstring claimed "every part moves along
  its own assembly axis"; no test checked it.
- **Orientation.** The studio's table normal was `spec.view.front`. The laptop's spec happens to set front to its
  keyboard face. The desktop, keyboard and mouse set `up=[0,0,1], front=[0,-1,0]` as documented, so their faces
  pointed at the sky.
- **Flicker.** The tablet's cover glass (see-through), touch sensor and panel all had a face at z = 5.5 mm, and the
  depth test flipped between them from frame to frame.
- **Why it regressed.** The step film before v90 moved each part along the insertion path that
  `integration.assembly` collision-checks. The cinema film replaced that with its own motion, and v99 turned it on
  for every example, checked only for rendering without error. Nothing looked at the film afterwards: the judge sees
  stills only.

**Fix (owner decisions: lie flat products face up; no frozen orientation, an agent looks and iterates; critic =
CopperPilot session on the judge pattern; P0 blocks; dark system segment; tablet design files untouched).**
- **`film.plan`.** Each part backs out opposite its assembly direction, clearing every earlier part whose footprint
  it crosses. The motion is linear, so layers clear at both ends never cross. The stack is lifted so nothing sinks
  below the table.
  - A part fitted from inside is held near its hole only when a ray along its way out hits the anchor's wall
    (tablet side buttons). v121 used position alone, which also held desktop i18's rear board deep in the case
    (critic P1, fixed in v123).
- **`film.frame`.** A first guess at the rest pose. Slabs and hinged bases lie on a face; everything else stands as
  it is used. The critic overrides it in `rea/film.yaml` (`table_up`, `facing`, elevations, `explode_scale`,
  `explode_out`).
- **`film.check` (gate `film.motion`).** The renderer logs every frame's part offsets and camera
  (`build/rea/film-log.json`). The check replays the log against the meshes:
  - collisions (pairs that do not touch when seated);
  - the camera inside a part's hull;
  - the product cut off by the frame for more than 0.3 s;
  - the product's face turned away in the hero and finale shots;
  - a z-fight probe: 3 views rendered twice, a hair apart. Unstable pixels away from edges: tablet 1612 before,
    0 after.
- **Rendering.**
  - See-through parts and legends get a polygon offset.
  - SSAO bias goes from 0.4 to 1 mm. Laptop i12's palm rest, 0.1 mm under the keyboard, gave 3759 px in the probe;
    desktop i18's top 4941.
  - The probe threshold is 500 px: keycap gaps and a case seam alias to 85 and 270.
  - The cable beat looks in from the side the product opens to; the parts over the boards fade where they hover.
    v121 lifted them on, and laptop i12's deck went through its open lid: `film.motion` caught it, fixed in v122.
  - A part fitted over a held one is held too. Desktop i18's mouse button came back down through its top shell:
    the critic's P0, fixed in v128.
  - The board interlude looks along the board's normal, lit from the camera, framed whole.
- **Film critic stage (gate `film.review`).** Per round, a fresh CopperPilot session watches contact sheets
  (1 frame/s plus 8 frames per moving shot), writes `rea/film_review.json` and may change `rea/film.yaml`. Then the
  film is re-rendered, up to 3 rounds. Design causes go to the enclosure session.
  - The critic read the previous review from disk and repeated it word for word. v125 moved the file into the run
    folder and it read it there; v126 deletes it; v127 tells it to judge from these frames only.
- **System segment.** Dark studio, captions, and the camera never inside a module (gate `system.film`). v120
  framed the power supply from inside the computer.
- **Export.** `rea-hw film <ws> [--reuse]` re-renders and reviews a finished build. The export gains
  `reviews/film.md`, scrubs dev-worktree paths (laptop i12's case script carried one) and says how the film is
  checked.

**Results on v123 renders, fresh critics on v127.** Every film passes `film.motion` with 0 collisions, 0 camera
inside, 0 s cut off.
- Retro: critic pass, no findings.
- Tablet: pass, 1 P2 (cover glass near the frame at the orbit's apex).
- Watch: pass, 2 P2.
- Laptop: pass, 1 P2 (trackpad ribbon visible for 0.7 s as the deck comes down).
- Desktop i18:
  - The desktop now stands facing you; the critic passed it with 1 P1 (the CM5 hard to see behind the display while
    its caption shows) and 2 P2.
  - The keyboard lies flat, keys up: pass, 2 P2.
  - The mouse on v128: the critic's round 1 found it facing away (palm end to the camera, button and USB-C at the far
    edge). It set `facing: [0, 1, 0]`, the film was re-rendered, and round 2 passed. This is the loop the owner asked
    for: the rest pose is not frozen, the agent looks and changes it.
  - The system segment has the camera outside every module.

**Published (all via PR, merged):**
- Film updates: CopperPilot/retro-handheld#1, smartwatch#1, tablet#1, laptop#1, desktop-computer-retro#1.
- Fresh film reviews: retro-handheld#2, smartwatch#2, tablet#2, laptop#2.
- Tiles: CopperPilot/.github#11.

## v129: flip phone; the Quectel SC200E LTE smart module as a verified part; `board.cellular_module` (owner request, 8 Nov)

The owner asked for a new product: an Android touchscreen flip phone that looks and works like the reference
photos (clamshell, full working keypad, Wi-Fi/Bluetooth, USB-C, a camera, because UPI payments in Google Pay need
one). Agreed with the owner before building:
- **LTE + SIM.** UPI apps register by sending an SMS from the phone's own SIM, so the phone needs LTE with Indian
  bands. It uses a Quectel SC200E-EM smart module (QCM2290, Android 12; LTE-FDD B1/2/3/4/5/7/8/20/28, LTE-TDD
  B38/40/41; Wi-Fi 5, BT 5.0, GNSS), not a chip-down SoC.
- **Recorded risk:** Google Pay checks for Google-certified Android, which a one-off device cannot get. The
  hardware covers what UPI needs; the app's checks are a software/certification task.
- **Size:** stay within the reference (about 122 x 60.2 x 15.4 mm closed). It may grow only if real parts force
  it, by at most 15% per axis.

**The module as a verified part.** There is no KiCad or EasyEDA part for the SC200E (LCSC lists it without one).
Agents guessing module pinouts caused most of the CM5 P0s, so rea builds the part from Quectel's public
"SC200E Series Hardware Design" v1.0 (FCC exhibit XMR2022SC200ENA):
- **Pin table:** `rea_hardware.quectel` reads Table 7 from the PDF: 274 pins, 86 GND, 14 RESERVED. It handles
  three row shapes: names wrapped round their row, pin lists wrapped round the name, and single-space columns.
- **Checks against the PDF:**
  - 61 rows in the per-interface tables agree, with no disagreements;
  - Figure 2's LGA pads sit in the exact 12 x 12 spiral of the footprint drawing (124 pads, centre 4 x 4 left
    for the four 4.5 mm ground pads);
  - the LCC numbering runs counter-clockwise from pin 1 on all four sides;
  - the names on Figure 2's bottom row match Table 7.
- **What is committed:** the pin table, as data (`data/quectel_sc200e.json`, interface facts only).
- **What is generated from it:**
  - the symbol: power/USB/SIM/SD/UART/audio on the left, RF/display/touch/cameras/GPIO on the right, 86 GND pins
    stacked, RESERVED marked no-connect;
  - the footprint, from Figures 41-42 (146 LCC pads at 1.0 mm pitch, 0.65 x 2.25 mm, 1.0 mm past the body;
    124 LGA pads 1.5 mm on a 3.0 mm grid; four 4.5 mm ground pads with windowed paste);
  - a STEP model (1.2 mm module board plus the shield can, 2.85 mm overall);
  - `pinout-sc200e.md`, with the maker's wiring rules.
- **How to use it:**
  - `rea-hw ref sc200e <dir>` installs it; the pipeline auto-installs it when the spec names the SC200E;
  - `rea-hw ref sc200e --verify [PDF]` re-checks it;
  - `kicad.refs` rejects a hand-drawn SC200E symbol.

**`board.cellular_module`** (new gate) checks the board as wired. ERC sees none of this:
- every GND pad is on ground and RESERVED pads are left open;
- all four VBAT pads share one supply;
- ANT_MAIN and ANT_WIFI/BT each reach an antenna or U.FL connector through at most three series parts of a
  matching network, never across ground; ANT_DRX gets a warning, ANT_GNSS a note;
- one (U)SIM interface reaches a SIM holder on CLK/DATA/RST/VDD;
- USB_DP/DM, USB_VBUS and PWRKEY are connected.

**Tests:** 43 new (`tests/test_flip_phone.py`):
- the pin table and spot pins;
- the parser on synthetic rows (including the wrap cases that broke the first version);
- a full re-read of the PDF when it is present;
- footprint geometry and pad spacing (at least 0.3 mm apart);
- the symbol's pins and stacking;
- KiCad reading both;
- installation and its idempotence;
- part detection;
- the gate on a correct board and on eight separate wiring faults.

The scope and electrical prompts now cover phones:
- several bought FPC antennas on plastic windows;
- the smart module instead of a SoC;
- the SIM on USIM1.

`examples/flip-phone` is the new product.

## v130: Lion Circuits order files, from a real upload (9 Nov)

The owner asked for the camera (rpi-ai-cam-lc i1) to be ready to order at Lion Circuits. Re-checking it live:
- **Stock had moved.** Three BOM lines are out of stock at Lion: two MLCCs on 8 placements and the 10k pull-up. So
  is the CM5104016; the owner accepts any eMMC CM5, bought outside Lion, since it is press-fit after assembly.
- **The Nov 5 review is stale under v117.**
- **The run predates the film checks.**

**Discovery upload.** The CopperPilot agent (test.copperpilot.ai, LionCircuits skill, Chrome) took the unchanged
6-layer design through Lion's portal to the cart (project 254370). It did not order.
- **Layers:** 6 layers are orderable online (Custom or Rush tier), with impedance control and ENIG. The owner's
  fallback (drop HDMI, go to 4 layers) only applied if Lion refused 6, so it is not needed.
- **PCB quantity:** multiples of 5.
- **Inner copper:** 0.5 oz by default; the design assumes 1 oz.
- **Panelising:** "Panel by LC" panelises the single board and costs less than our own panel.
- **Out-of-stock lines:** the portal found no alternates, even for MPNs the public search endpoint (`rea-hw
  lion-parts`) reports as in stock. **The portal, not the search API, is the truth for stock.**
- **Placement viewer:** it shows no pin-1 or polarity marks.
- **Our files:**
  - KiCad's drill maps in the Gerber zip read as a second outline and drill layer;
  - the 2-up panel CPL repeated designators.

Fixed in the pipeline:
- the Gerber zip leaves out `*-drl_map.*`;
- the panel CPL names each instance (`C1_1`, `C1_2`);
- `fab/<board>-bom-lioncircuits.csv` uses Lion's own sample-BOM columns (S.No, Manufacturing Part No, Designator,
  Quantity, Description (VALUE), Package (Case), Top/Bottom, Points (No. of Pins), Comments);
- the pick-and-place also comes as KiCad position files, one per side and zipped, as Lion's KiCad FAQ asks;
- `fab/ASSEMBLY.md` is generated from the spec's assembly steps, bought parts and enclosure parts;
- a workspace's frozen copy of the fab profile now overlays the packaged one, so old workspaces get new keys.

Tests: 5 new (`tests/test_lion_order.py`).

## v131: side-view feature axes, named (9 Nov)

Flip phone i1 (hinge resume): once the main PCBA exported to 3D, `integration.ports` failed on the SIM and microSD
slots: "the nearest connector (J2) is 75.9 mm behind the opening". The connectors were right. The scope agent wrote
the right-side features as [depth, height] ([8.5, 66]), but `feature_ray` reads side views as u = down the height and
v = in from the front face. Read the other way round, J2 sits 2.1 mm from its opening. Nothing named the convention:
the scope prompt covered front and rear only, and the gate's fix said "move the board", which would cost board
rounds for a spec typo.
- The scope prompt now gives the left/right and top/bottom axes, with an example.
- `integration.ports`: when a side-view port fails on reach but the swapped reading is within reach, the fix says
  the center_mm looks swapped and gives the swapped distance.
- Test: `test_side_view_feature_ray_axes_and_swap`.

## v132: RK3588 verified part and a DDR routing gate (10 Nov)

The owner added a rev A RK3588 single-board computer (8-layer, two LPDDR4X x32 packages) to exercise the hardest
layout yet. Before launching it:
- **`rea-hw ref rk3588`:** a generated, verified part for the RK3588 (FCBGA-1088, 23 mm body, 0.65 mm pitch).
  - Source: Rockchip RK3588 datasheet v1.5, Table 2-1 (cross-checked against v1.3, the design guide and the
    reference schematic).
  - All 1088 balls are parsed, and a second text-extraction pass agrees on every one.
  - The symbol has 14 units; the footprint uses IPC-7351B pads (0.30 mm copper, mask-defined clearance, NSMD);
    the 3D model is a box.
  - `kicad.refs` now rejects a hand-drawn RK3588. DETECT matches RK3588 but not RK3588S (0.4 mm FCCSP, which
    needs HDI).
  - The STEP helper is shared with the SC200E.
- **`board.ddr`:** Rockchip's LPDDR4/4X/5 layout rules, from the RK3588 Hardware Design Guide V1.0.
  - Timing limits, matched by delay with via length included (§3.4.3.2.1 Tables 3-10/3-11, 8-layer through-hole):
    DQ/DM to DQS ≤ 16 ps; CA to CK ≤ 16 ps; DQS and CK P/N ≤ 1 ps; DQS to CK ≤ 40 ps.
  - HDI boards use the Table 3-8 limits; LPDDR5 uses Table 3-7.
  - Impedance: 40 Ω single-ended and 80-90 Ω differential.
  - Every segment needs an adjacent GND plane, at least 12 mil from its edge (§3.4.3.2 items 4 and 6). Return
    vias are checked; at most 2 vias per net (overridable with `max_vias`).
  - Coverage: every DDR net must be in a group, and byte lanes stay together.
  - Package pin delays are not in the board file; the gate reports them as info.
- Tests: `tests/test_rk3588.py` and `tests/test_ddr.py` (251 pass).

## v133: unsaved staging work named; cable pin count; fab-house captions (10 Nov)

- **Staged work named in fix prompts.** Flip phone, the VR puck and the RK3588 all built work in
  `.copperpilot/tmp/**/candidate/hardware/` for several turns and never copied it back. The puck had a 29-symbol
  schematic passing ERC while `hardware/` held an empty sheet, and every gate kept saying "missing from PCB".
  Each fix prompt now lists staged KiCad files newer than their `hardware/` copy, with symbol and footprint counts.
  (Owner workaround the same night: the puck's staged schematic was copied in by hand, and it grew to 86 symbols
  the next turn.)
- **`board.cable_pinout` counts conductors from `cables[].pins`.** FPC sockets number their solder tabs past the
  last contact (AFC01-S45: tabs 46 and 47). With a grounded tab, the 45-way hinge flex compared pin 1 with pin 47.
- **Film captions name the board's fab house from its profile.** The Lion Circuits camera said "Made for JLCPCB".
- Tests: 254 pass.

## v134: `board.ddr` fails when the spec promises DDR and the board has none (10 Nov)

- The RK3588 schematic was built one sheet per CopperPilot task (8 sheets, 330 parts, all 14 SoC units, ERC 0) and
  promoted into `rk3588-devboard-i1`. On the still-empty PCB, `board.ddr` read **PASS** ("not applicable: no
  LPDDR memory"), because not-applicable is reported as a pass. With DDR byte-lane groups declared in the spec,
  that is wrong: it now fails with "the spec declares DDR groups ... but no LPDDR part with DDR nets is on the
  PCB". With no DDR groups in the spec it stays not applicable.
- Tests: `tests/test_ddr.py` 16 pass.

## v138: closing a session never hangs, and the agent process is always killed (11 Nov)

- **RCA (VR glasses i1, v135 run).**
  - The glasses main board and left arm went silent at 04:19 and 04:34, just after their gates; no new session
    started for 3.5 h.
  - The old agent process (3951158, 4014877) was still alive and idle. acp's `close()` waits for its handler tasks
    (`_tasks.shutdown()`), and one never finished. `asyncio.wait_for(close, 20)` then never returned, because on
    Python 3.11 it also waits for the cancelled close. So the kill after it was never reached.
  - The same path leaked about 30 replaced `copper-pilot acp` processes across the VR and flip-phone runs (oldest
    34 h).
- **Fix.**
  - `AgentSession.__aexit__` runs the close as its own task, waits at most 20 s without awaiting the cancel, and
    then kills the agent process if it is still alive. It logs `close_unanswered` when the close did not finish.
  - The handshake (spawn, initialize, new_session, configure) is bounded at 300 s the same way and retried.
- Tests: a close and a handshake that swallow their cancel both return on time, and the process is killed.

## v137: each agent runs in a 16 GB memory-capped scope (11 Nov)

- **RCA (rk3588-devboard i1 layout, 10 Nov 22:55).**
  - The build unit was killed by the kernel OOM killer. The process was a python child of the CopperPilot agent at
    44 GB RSS, not a gate.
  - The agent (gemini-4-argon) was writing its own Steiner/Voronoi router in `python -c` scripts
    ("Routed: 658/767") and ran the last one in the background. Both the electrical and fix prompts forbid this
    (v135); it ignored them.
  - The global OOM also killed processes in unrelated desktop sessions.
  - The board had been stuck at 30 errors (drc, high_speed, ddr) for 4 turns of 45 min.
- **Fix.** The agent command is wrapped in
  `systemd-run --user --scope -p MemoryMax=16G -p MemorySwapMax=0` (`REA_AGENT_MEMORY_MAX`, "" disables). On
  systemd 249 a child over the cap is killed alone (rc -9), and the agent and pipeline keep running. Build units
  are launched with `-p MemoryMax=40G` as well.
- Tests: the wrapper's command shape and its fallbacks.

## v136: board.ddr reads roles from names first; a mouth never faces into its own board (10 Nov)

- **`board.ddr` crashed on the RK3588** (`TypeError: '<' not supported between 'NoneType' and 'int'`).
  - Its byte-lane groups declare `role: dq` and also hold DM0 and DQS0P/N. Forcing dq on those gave byte None,
    and the lanes could not be sorted.
  - The name now decides the role when it states it; the group role is only the fallback. Lane sorting is safe for
    a byte of None.
  - The gate now reads clearly on the placed board: 138 DDR nets unrouted, a CK net without its P partner, and the
    DQS group mixing 8 lanes.
- **`board.port_facing` and `integration.ports` failed every RK3588 edge port.**
  - The failures read "mouth faces [0,0,-1]" for HDMI, RJ45 and both USB-A. Their LCSC models have no bottom face,
    so rays from below entered them, and the probe scored the board side as the mouth.
  - The direction into the part's own board is now excluded. Port facing passes; the RJ45 sitting 5.5 mm behind
    its opening (max 4.0) is still reported, and it is real.
- Tests: 257 pass.

## v135: per-board stall check; archive scratch and retry once; no home-made routers (10 Nov)

- **RCA (VR glasses i1, flip phone i1).**
  - The VR rims were fixed in parallel in one module workspace, and "this turn changed nothing" hashed all of
    `hardware/`, so each rim's edits hid the other's stall. The left rim's PCB did not change from 09:36 to
    15:20 (8 turns of 45 min), and the right rim's from 11:11.
  - The turns went into hand-written A* routers in pcbnew Python (`heapq`/`astar` hundreds of times in the logs)
    and staging copies.
  - About 140-180 calls per log were spent re-finding kicad-cli.
  - Fresh ACP sessions did start clean, but they re-read 3.1 GB / 427 items of stale `.copperpilot/tmp`
    (VR glasses) and 715 MB (flip phone): old staging boards, DRC reports and notes.
  - The rims themselves are over-full: 42 parts on 28 x 6.5 mm, 4 layers. That is an owner decision: move the
    support parts to the arms.
- **Stall check per board.** The check hashes the board's own KiCad project when a board is named.
- **Archive and retry once.** On two unchanged turns, the board's scratch (`.copperpilot/tmp`, `notes`,
  entries naming the board) moves to `.copperpilot-archive/<ts>/`. The fix then retries once in a fresh session,
  with the brief, the exact failures and "fix in hardware/ with KiCad tools; do not write a router". A second
  stall stops honestly (owner's rule).
- **Fix prompt.** It gives the kicad-cli path, says draw the router's leftovers by hand, and forbids a home-made
  router.
- Tests: 255 pass.

## v139: brand.clean reads the product, not part sourcing data or agent scratch (11 Nov)

- **RCA (flip-phone i1, v138 run, 11 Nov 18:06).**
  - The reference phone's maker is on the brand denylist ("samsung"). Two 0402 capacitors are Samsung parts, so their
    LCSC datasheet links and "Manufacturer" fields in the schematic, board and symbol library matched.
  - The gate also read the agent's scratch copies of the board in `.copperpilot/tmp` (untracked, not ignored).
  - The scope agent spent four turns (~80 min) on it, the hits came back from the library and scratch copies, and
    the run stopped with "scope gates still failing" (16 errors, every other gate passing).
- **Fix.** `brand.clean` skips `.copperpilot/` and strips sourcing fields (Datasheet, Manufacturer, MPN, LCSC,
  supplier) from KiCad files before matching. Silkscreen, values, names, case and docs are still checked.
- **Result.** The flip-phone workspace goes from 16 errors to PASS (0 hits); a planted silkscreen mark still fails
  (test `test_brand_clean_ignores_part_sourcing_fields_and_agent_scratch`). 261 non-vehicle tests pass.

## v140: a turn the service dropped is continued, not taken as done (11 Nov)

- **RCA:** copper-pilot retries a dropped chat socket 9 times itself. When those all fail, it ends the turn
  *normally* with stop reason `max_turn_requests`, no error, and the text "The turn stopped before it finished
  (... close code 1011 sent: keepalive ping timeout ...). send "continue"". rea-hw saw a finished turn, ran the gates
  on half-done work and spent a fix round. 53 turns across 28 agent logs ended this way (flip phone, RK3588, VR
  glasses, desktop). Close code 1011 and "keepalive ping timeout" were also missing from `TRANSIENT`, and the five
  backoffs (15.5 min in total) were shorter than the CopperPilot Test server's outages on 11 Nov (503s and 1011s
  for hours).
- **Fix:** `acp/client.py`:
  - when a turn's own message says it stopped on a transient cause (`stopped_by_outage`), wait and send
    "continue" to the same session (event `outage_continue`);
  - add 1011, keepalive ping timeout, internal server error and bad gateway to `TRANSIENT`;
  - backoff 30 s to 10 min, nine steps, about 56 min in total, still bounded by the turn deadline.
- **Tests:** a turn dropped twice and then finished is continued twice and returns the real end. 262 non-vehicle
  tests pass.

## v141: router step with sized net classes; KiCad 10 net names; FreeRouting's hidden 6-minute cap; nested repos (11 Nov)

Owner decision (11 Nov): FreeRouting becomes a pipeline step for dense boards. Built and measured on the RK3588 board.

- **High-speed gate on KiCad 10 boards.** KiCad 10 board files have no numbered net table. `board.high_speed`
  listed only nets that already had track, so every unrouted group read "no net matches", as if the nets were
  misnamed. `hispeed.board_nets` reads the nets from the pads too; such a group now says "11 nets have no routed
  track".
- **Net classes (`netclasses.py`).** One `HS_*` class per declared high-speed group:
  - track width from the stackup impedance, using the same `z0`/`zdiff` the gate checks;
  - width clamped to what escapes the BGAs the group's nets touch;
  - pair width and gap scanned for the differential target;
  - a via that fits between four balls.

  When a target cannot be met at an escapable width, the plan says so.
  - RK3588: the 85, 90 and 100 ohm pairs all fit.
  - DDR at 40 ohm needs 0.23 mm, but 0.15 mm escapes the LPDDR4X (about 51 ohm). That is an owner question:
    stackup or neck-down.
- **Router step.** `route.autoroute_board` plus `Pipeline._autoroute`.
  - **When it runs:** before an electrical fix turn on a board with 10 or more unconnected items, at most twice per
    board, never twice at the same count.
  - **How it runs:** on a copy, with the classes applied and existing tracks kept. If old copper blocks the router
    and the board is mostly unrouted (100 or more open), it tries again from bare pads.
  - **What it keeps:** the result only if unconnected items plus DRC errors drop.
  - **Afterwards:** the fix prompt tells the agent to keep the tracks, length-tune, finish the leftovers and never
    write a router. FreeRouting runs in a 16 GB scope.
- **FreeRouting's hidden cap.** `~/.config/freerouting/freerouting.json` held `job_timeout: 00:06:00`, so every
  `rea-hw route` on this machine stopped after 6 minutes. `route()` now always passes `--router.job_timeout`,
  `--router.autorouter.max_passes` and `--router.fanout.max_passes=1`.
- **Workspace commits.** KiCad 10's `hardware/.history/` is a git repository of its own and made `git add -A`
  abort. The flip phone's workspace had no commit from 9 Nov 11:59 to 11 Nov. `_git_commit` now excludes nested
  repositories.
- **Measured on RK3588** (29,477 segments, 8 unconnected; the agents had routed it):
  - With the board's tracks kept, FreeRouting met 2,040 fixed clearance violations from old fan-out vias, escaped 0
    BGA pins and changed nothing. The step discarded the result.
  - From bare pads, within 50 min: the fan-out escaped 1,691 pins and the first routing pass ran 43 min, leaving
    644 of 1,752 connections open.

  So on a dense BGA board, FreeRouting from bare pads is far behind the agents. The step stays for early boards and
  the guard keeps it harmless. RK3588's open work is DDR quality:
  - lengths spread 14-16 mm against 1.5 mm allowed;
  - DQS P/N skew up to 60 ps;
  - 0.092 mm tracks, about 64 ohm against 40;
  - no reference plane under many DDR runs.
- **Tests:** 274 non-vehicle tests pass, 12 of them new (`tests/test_autoroute.py`, plus the nested-repo commit test).

## v142: a turn cut by an outage is resumed from its journal for as long as the outage lasts (12 Nov)

- **RCA (owner asked why a crashed agent loses its chat):**
  - **What happened:** on 11 Nov the CopperPilot test server dropped sessions about 650 times: 553 close-code-1011
    keepalive timeouts and 48 HTTP 503s. They came in bursts of up to 9 sessions in the same second, with heartbeat
    timeouts in between, so the server stalled.
  - **CLI budget:** copper-pilot-cli keeps a turn journal on disk and resumed only 8 times or 10 minutes per turn.
    Its budget also never reset within a turn.
  - **How it ended:** the CLI then ended the ACP prompt like a normal finish.
  - **rea-hardware:**
    - v140 sent "continue" at most 9 times;
    - its socket-error retry re-sent the whole prompt, which starts a new turn;
    - a dead agent process got a new session, which abandoned the journal.

  The scooter rev-7 task lost four attempts this way: nothing on disk was lost, but nothing resumed it.
- **Fix, copper-pilot-cli PR #52 (merged):**
  - headless runs (ACP, `-n`, MCP) ride out 60 minutes of outage, with backoff from 5 s to a 5-minute cap;
  - the resume budget resets after an attempt has stayed connected for 2 minutes, matching the desktop client;
  - an unfinished turn now ends with `_meta.copperpilot.unfinishedTurn` and `resumeWith: "/resume"`.
- **Fix, rea-hardware `acp/client.py`:**
  - **Resume:** an unfinished turn (the marker, or the old text) is resumed with `/resume` on the same session.
    There is no limit on resumes; backoff goes 30 s, 60 s, 2 min, 5 min and stays at 10 min.
  - **Socket errors** retry with no limit too.
  - **Turn clock:** time the agent spends riding out an outage is not counted against the turn's cap. Neither are
    our own backoff waits; the recorder measures the outage from the CLI's retry and heartbeat lines.
  - **Dead agent process:** the restarted agent reloads the old session (ACP `load_session`) and resumes it with
    `/resume`. The replayed history is kept out of the turn's text.
- **Tests:** 278 non-vehicle tests pass. New ones cover:
  - 14 unfinished turns in a row resumed with `/resume`;
  - outage time excluded from a 0.4 s cap;
  - outage-line detection;
  - a dead agent's session reloaded and resumed.

## v143: agent prompts state the goal and what is available, not which tool to use (12 Nov)

- **Why:** CopperPilot's hosted service refuses a turn as a terms-of-service violation when a prompt strongly
  prescribes which internal tools the agent must use (owner, 12 Nov). Three delegated briefs were refused this way:
  the FreeRouting step on 11 Nov, and the server drop investigation twice on 12 Nov. No build turn has been refused
  yet, but the router passages came closest ("Do not write your own router", "kicad-cli is /usr/bin/kicad-cli",
  "draw the tracks by hand; do not write a router", "Never write a router of your own").
- **Change:** in `fix.md`, `electrical.md`, the stall-retry prompt and the autoroute note, the same intent is now said
  lightly: keep the work in the board files, the router and KiCad tools are available, and here is why (the turns
  earlier builds lost on routers of their own).
- **Tests:** 278 non-vehicle tests pass; two assertions follow the new wording.

## v144: `rea-hw tune` and the `length-tune` CopperPilot skill (12 Nov)

- **Why:** the RK3588 run ended with DRC passing, but DDR length matching still failing: byte lanes spread 11-16 mm
  against 1.5 mm allowed, DQS P/N skew up to 60 ps. Six agent fix turns did not move the 136 findings. Owner
  (12 Nov):
  - build an auto-tuner;
  - ship it as a CopperPilot skill (files in the workspace plus a prompt mention, no CLI change);
  - edit in place with automatic undo;
  - v1 covers byte-lane length matching and P/N skew;
  - two rounds of CopperPilot agents trying it before the RK3588 relaunch.
- **What it does (`rea_hardware/tune.py`, `rea-hw tune <board> [--dry-run] [--nets ...] [--json]`):**
  - **Targets** come from the gates' own code: `gates.ddr` roles, lanes, DQS/CK references and delay in ps; and
    `hispeed` for the other declared pairs and groups.
  - **Lanes:** when a DQ is already longer than its DQS, the whole lane, DQS included, is raised to it.
  - **Placement:** one-sided serpentine bumps on the net's own straight runs, outside BGA ball fields (the part of a
    segment outside counts), inside the board, clear of other copper with a margin. Pitch is at least 4 track
    widths. Each bump adds exactly twice its height.
  - **Undo:** KiCad DRC runs, and any net in a new violation is put back. A copy of the board before tuning is kept.
- **Skill:** `data/skills/length-tune/` (SKILL.md plus `tune.sh`). It is installed at build start into
  `.copperpilot/skills/length-tune/` with the build's own rea-hw command; the electrical and fix prompts mention it.
  copper-pilot-cli's own skill reader accepts it.
- **Measured on a copy of the RK3588 board (dry run, 13 s):** of 144 nets that need length, 5 tuned, 14 partial and
  125 with no room.
  - **Why:** each DRAM sits about 2.3 mm from the SoC's ball field (about 3.9 mm ball to ball), and the DDR routes
    run almost entirely inside the ball fields in 0.6-1.5 mm staircase segments. There is nowhere to put serpentines.
  - **Conclusion:** this is a placement decision for the owner: open a tuning channel by moving the DRAMs out, then
    tune.
- **Tests:** 283 non-vehicle tests pass. New in `tests/test_tune.py`:
  - exact serpentine length;
  - the short leg of a pair is found;
  - placement avoids copper and BGA fields;
  - in-place edit fixes the skew;
  - DRC roll-back;
  - the skill installs.

## v145: length tuner v2 after the first CopperPilot trial (12 Nov)

- **Trial 1.** A CopperPilot agent used the skill on a scratch copy of the RK3588 board, with only SKILL.md as
  guidance. It wrote its own staircase straightening and picked nets by hand. Result, with no regressions:
  `board.ddr` 96 -> 87 errors and `board.high_speed` 40 -> 33. Its findings:
  - FreeRouting's 0.07-0.75 mm staircase chains hid almost every straight run.
  - Tuning one DQS leg when its partner had no room raised the skew from 26 to 64 ps.
  - Members were tuned to a reference level the pair never reached.
  - Delay matching in ps can break a mm length group (CKE_D).
  - SKILL.md overstated the guarantee.
  - `--nets` before the board path swallowed the path.
  - It asked for a lane selector, a clearance override, reasons for "no room", and an outlier report.

  It also reported that the console output was cut at 40 nets. That claim is wrong: there was no such cut. Totals are
  printed now anyway.
- **v2 (`tune.py`):**
  - **Straightening** pre-pass: chains outside BGA fields with no via or pad at the joints become one segment where
    the straight segment is clear.
  - **Reference pair first:** each lane's pair is tuned first; if one leg falls short, the other is held back so the
    skew never grows (`held`).
  - **Members** go to the level the pair actually reached; members already longer are reported as `outlier`.
  - **Reasons** for partial and no-room nets: `short_runs`, `inside_bga`, or `blocked` with the nearest nets named.
  - **mm groups:** changes that would make a declared group fail when it passed before are put back.
  - **CLI:** `--lane`, `--clearance`, `--no-straighten`; `--nets` is now one comma-separated value.
  - **SKILL.md** rewritten to match.
- **Measured (dry run on the untouched RK3588 copy, 3 min 40 s):** 536 chains straightened; 12 nets tuned, 15
  partial, 1 held, 32 outliers (CA nets 2-4x their lane's length). DQS 1/D byte 1 P/N went from 33 to 13 ps. The
  CKE_D change that would have broken its mm group was put back.
  - Most of the remaining no-room nets are `short_runs`, from the DRAMs sitting 2.3 mm from the SoC. The owner has
    decided to move them out about 4 mm (`examples/rk3588-devboard/owner-feedback-i1-ddr-channel.md`).
- **Tests:** 285 non-vehicle tests pass. New: staircase straightening; a leg with no room holds its partner; outliers
  are reported.

## v146: length tuner fixes from the second CopperPilot trial (12 Nov)

- **Trial 2** (v145, fresh RK3588 copy):
  - **Original placement:** `board.high_speed` 40 -> 33, `board.ddr` 96 -> 95, DRC 0 -> 0. The DRC roll-back undid 3
    straightenings that came too close to a square pad.
  - **Channel 0 DRAM moved 4 mm out and re-routed cleanly** through the 6.3 mm channel: 47 of 50 nets tuned, every
    lane under 16 ps of member spread, and channel 0's `board.ddr` timing errors 35 -> 2. Both remaining errors came
    from tuner bugs.
  - **Bugs and gaps it found, all fixed here:**
    - A broken mm group undid the serpentines but not the straightening (CKE_D was left failing).
    - A minimum bump height of 2 W overshot tiny corrections, and `place` reported the need rather than what was
      added (DQS 0/B byte 0 went from 0.49 to 2.1 ps).
    - Straightening halved whole chains before dropping the parts inside BGA fields.
    - The hold-back missed both legs stopping at a common ceiling, and deliberately left 0.5 ps of skew.
    - DQS-vs-CK (40 ps) was not enforced.
    - Pads were modelled as circles.
    - `--lane` did not accept spec group names; `--nets` still reported every lane; SKILL.md had the wrong report
      file names.
    - "Outlier" told nets that are already near their straight line to re-route.
- **Fixes (`tune.py`):**
  - **Rollback:** a mm-group break undoes straightening too.
  - **Accounting:** no minimum bump height (bumps below W/2 are skipped), and `place` returns what it added.
  - **Straightening:** chains are split at segments touching BGA fields first, then smaller pieces are tried, which
    never share a segment.
  - **Hold-back:** applies when the pair ends beyond tolerance and grew, and holds the higher leg to exactly its
    partner.
  - **CK first:** CK lanes run before DQS lanes, and each DQS target stays within 80% of the DQS-vs-CK window of its
    channel's CK.
  - **Targets:** extreme detours (over 1.6x their straight line and well above the lane) do not set a lane's target.
  - **Outlier notes** give the detour ratio and tell apart "re-route this net" from "give the reference pair room".
  - **Partial nets** report `runs_full` with how much their runs took.
  - **Pads** are real rotated rectangles.
  - **Selection:** `--lane` accepts spec group names; `--nets` limits the lanes reported.
  - **Dry runs** print the planned member spread.
- **Measured (dry run on the untouched RK3588 copy):** 598 chains straightened (v145: 536); 13 tuned and 20 partial
  (v145: 12 and 15); DQS 1/D byte 1 P/N 33 -> 2.9 ps (v145: 13). The CKE_D change was fully undone.
- **Placement constraint for the real board** (from trial 2): moving U3 4 mm up hits the GPIO header J8 (1.7 mm of
  courtyard clearance), and moving U2 4 mm left clips the eMMC U9. The SoC (about 2.5 mm down-right) or the eMMC
  (about 3 mm down) has to move as well.
- **Tests:** 287 non-vehicle tests pass. New: tiny corrections never overshoot; straightening that breaks a group is
  undone.

## v147: brand.clean never writes the brand into its own report (13 Nov)

- **RCA:** the flip phone's final gates failed `brand.clean` on README.md alone. The README's gate table, from an
  older run, quoted the gate's own message: "brand mark '<the brand>' appears in README.md". Every later run then
  found the brand in that README, so the gate failed on its own report forever. The brand list itself is right: the
  reference phone's maker is denylisted.
- **Fix:** `brand.clean` masks the mark (`s*****g`) and gives the line number (`README.md:2`), so the agent can still
  find the occurrence. The same applies to every product with a denylist.
- **Tests:** 288 non-vehicle tests pass. New: the message never contains the mark, and the line number is right.

## v148: a review-fix nudge that ran and timed out counts as a stall (14 Nov)

mushak-bms i1 (v147) spent 9 h in the design-review fix loop with no edit reaching hardware/: the schematic was last
written at 18:53, and three batches each logged `design_unchanged`. Every nudge ("your last turn did not change the
schematic") ran ~47 min with 80+ tool calls, hit the 45-min cap and returned `error: timeout`. The stall rule only
fired on a nudge with no error (it was written for nudges refused at once, "A turn is already running"), so a
timed-out nudge never counted, and the loop moved on to the next batch every time.

Fix: `_nudge_ran(r)` treats a nudge as having run if it finished cleanly or made any tool call. Two turns in a row
that ran and left the design unchanged now stop the review loop for that board (`fix_stalled`); the findings stay
open and `review.design` fails honestly. Test: `test_nudge_ran_counts_a_timed_out_turn_that_worked`.

## v149: autoroute a few unconnected items that outlast two fix rounds (14 Nov)

Flip phone i1 lid_board kept 4 unconnected items (/CAM_1V2_EN x2, /CAM_AVDD_2V8, /CAM_DVDD_1V2_EN), left by the
datasheet-review rework of the camera power sequencing, through 4 fix turns. The v141 autoroute only runs at 10 or
more unconnected items, so the agent was left to hand-route them and kept failing.

Fix: `_unconnected_stuck(seen)` lets `_autoroute` run below the floor when the same non-zero count repeats on two
gate rounds of a board. `autoroute_board` already works on a copy, never clears below 100 unconnected, and keeps the
result only if unconnected + DRC errors improve, so a try costs only router time. Test:
`test_unconnected_stuck_lets_the_router_try_a_few_lasting_items`.

## v150: internal boards are judged on fit, not on the product photos (15 Nov)

Owner decision (15 Nov): the scooter's internal boards (BMS, VCU, charge port) never appear in the scooter's reference
photos, so the look-alike judge compared them against nothing relevant, and the pipeline gave the BMS a plastic box
although it mounts bare in the sealed pack.

- `example.yaml: mount: internal` + `envelope_mm: [length, width]` -> `rea/mount.yaml`.
- The judge stage skips the look-alike judge for an internal board (the datasheet reviews still run), and
  `fidelity.judge` passes with `internal: true`.
- New gate `board.fit` (release): the board outline must fit the envelope the vehicle model gives it.
- The board's owner list tells the agents: bare board, conformal coat, standoffs, no enclosure.
- Visible boards (dash, switches, lights) keep the look-alike judge.

## v151: a cable seen outside the product fails the film (15 Nov)

Owner (15 Nov, flip phone film): the hinge flex runs out over the hinge and base at 33-36 s, and lid cable segments
show through the display in the assembled shots at 42-45 s. The film critic had seen it ("small segments of the lid
internal cable", 34 s) but rated it P1, so `film.review` only warned and the film passed.

- The critic prompt now lists any cable, flex or internal part showing outside the case or through a screen or shell
  as a P0 with `cause: design`, so the film stage's design-fix round sends it to the mechanical agent.
- `film.review` fails on a P0 or P1 finding that names a cable/flex/wire/ribbon/harness together with
  outside/through/clipping/visible/showing (`_cable_escapes`). Test: `test_cable_outside_the_product_fails_the_film`.

## v152: a turn the agent never started is not a fix round; no build video of parts that collide (18 Nov)

Owner (18 Nov, voice-recorder pendant built on Builder): the build video shows the PCB out of line with the case and
passing through it. The collision checks are supposed to prevent this.

What the run recorded: the checks did fire. At package time `integration.assembly` said "pcba intersects front_shell
by 15.60 mm" and "pcba hits already-installed front_shell 7.0 mm before seating", `integration.containment` "pcba
sticks 20.5 mm out through the outer skin", `integration.ports` "J1 is 11.2 mm behind the opening". The build went on
anyway, for two reasons:

1. The agent's login was revoked 4 h 20 min into the run. From then on every turn came back in 0.2 s with "Your
   session has expired or is invalid", no tool call made. Each of those was counted as a fix round: the electrical
   loop (6 turns), the enclosure loop (6) and the integration loop (3) ran out of rounds in 8 minutes with nothing
   changed, and the pipeline moved on to package, video and judge.
2. `package` rendered `docs/build-video.mp4` whatever the integration gates said, so the collision was filmed and
   shown as the finished product.

Fix:

- `Recorder.agent_result` counts turns that never ran (`_never_ran`: an error, no tool call, back within 30 s, not a
  usage limit). After `AGENT_DEAD_TURNS` (3) in a row, across all stages, it raises `AgentUnavailable`. The run ends
  there with status `agent_unavailable` (event `pipeline agent_unavailable`): nothing is packaged, filmed or judged,
  the design on disk is as the last real turn left it, and `--resume` carries on once the agent answers. A turn that
  worked and then timed out, and a usage limit, do not count. The stage and per-board retries re-raise it; a system
  build stops when one of its modules did.
- `Pipeline._build_video` (package stage and each judge round) runs `FIT_GATES` (`integration.assembly`,
  `integration.containment`) first. While one fails there is no build video: event `video_skipped` with the failing
  gates, and an older `docs/build-video.mp4` is removed because it shows a design that no longer exists. The stills
  are still rendered (the judge needs them); the video is made on the first round after the gates pass. The `cinema`
  film stage is unchanged (it has its own frame-by-frame collision check).

Tests: `test_turns_the_agent_never_started_stop_the_build_instead_of_using_fix_rounds`,
`test_unreachable_agent_ends_the_run_before_package_and_video`, `test_no_build_video_of_a_design_whose_parts_collide`.

## v153: the schematic is planned in blocks, drawn, and looked at before the PCB (18 Nov)

Owner (18 Nov, the pendant and the band built on Builder): "very ugly looking ... just a mess of net labels and
symbols. There is no concept of blocks, using wires, using multiple sheets ... Schematic review is not just about
electrical rule checks." Both schematics passed every gate, because `kicad.erc` was the only gate that read the
schematic. The band's sheet, measured: 71 parts on one sheet, 0 % of connected pins wired to another part, 61 parts
with no wire to anything, no text.

What a drawn schematic measures (KiCad's demo projects and an ESP32-S3 dev board, hand-drawn): 0-19 % of parts drawn
alone; 20-100 % of pins wired to another part (a processor's labelled I/O pins are normal).

- **Plan first.** The electrical agent writes `rea/schematic-plan.yaml` before placing a symbol: signal flow, sheets,
  and each block with its title, purpose, sheet, place on the sheet and parts. New skill
  `.copperpilot/skills/schematic-drawing/` holds the format and the drawing rules and tells the agent to load
  CopperPilot's `schematic-conventions` and `schematic-engineer` skills.
- **New module `schematic.py`** reads the sheets (pin positions from the embedded library symbols, wires, labels,
  text) and says for every pin whether it is joined to another part by a wire, only by a label, or only to a power
  symbol. `rea-hw schematic-shots .` renders every sheet and a close-up of every planned block
  (kicad-cli SVG, rsvg-convert) into `build/rea/schematic-shots/`.
- **Gate `schematic.plan`** (electrical): a plan exists; every part is in exactly one block; a block is on one sheet,
  under its title written as text, and not on top of another block.
- **Gate `schematic.drawing`** (electrical): at most 25 % of parts drawn alone, at least 15 % of connected pins wired
  to another part, at most 50 parts on a sheet, text on every sheet.
- **Schematic phase** (`Pipeline._schematic_phase`), before the board's PCB turn: a turn for the schematic alone
  (prompt `schematic.md`; an existing schematic is redrawn with the same parts and nets), held to
  `schematic.plan, schematic.drawing, kicad.erc, sourcing.bom` for up to 2 fix turns. Then a fresh session that did
  not draw it (prompt `schematic_critic.md`, loading `schematic-reviewer` and `schematic-conventions`) gets the
  pictures, the plan and the measurements and files P0/P1/P2 findings; P0 and P1 go back to the board's agent, up to
  2 rounds. The reviewer's verdict is recomputed from its findings and stamped with the drawing's digest.
- **Gate `schematic.review`** (review): fails on an open P0 or P1, errors when the schematic changed since the
  review; the pipeline looks again before the final gates (`_schematic_reviews_refresh`).
- A drawing that passes both gates and was reviewed as it stands is left alone on a resume (`schematic_kept`).
  `--no-review` skips the reviewer, not the gates.

Cost: one more agent turn per board (capped at 90 minutes) and one to three reviewer turns.

Tests: `test_a_schematic_of_labels_is_measured_as_parts_drawn_alone`,
`test_schematic_gates_fail_a_listed_schematic_and_pass_a_planned_drawn_one`,
`test_schematic_review_gate_blocks_on_p0_p1_and_on_a_drawing_changed_since`,
`test_schematic_phase_plans_draws_and_sends_review_findings_back`,
`test_the_schematic_drawing_skill_is_installed_with_the_build_command`.

## v154: a line-by-line manufacturing estimate for five units, reviewed against the web (18 Nov)

Owner (18 Nov): the estimate at the start of a build is a guess from the brief. At the end, before the design is
offered for manufacturing, it should be worked out from the real files: how each item will be made, what each costs,
with a breakdown. Five units, no volume options. "Make sure we have a detailed benchmark showing that we are able to
cover the entirety of what JLC is capable of."

What JLC publishes (read 18 Nov 2026 from the llms.txt index of jlcpcb.com, jlc3dp.com and jlccnc.com and the pages
they link): capabilities and limits in detail; a full price table for board assembly (Oct 22, 2026); "from" prices
for some boards; per-gram prices for MJF PA12 and SLM 316L. It does **not** publish prices for bare boards beyond
those offers, for flex, HDI, CNC, sheet metal, most printing materials, finishing or shipping: those come only from
its quote tools.

- `data/jlc/capabilities.yaml`: 11 service families, 42 subtypes (FR-4 by layer count, HDI, flex, aluminium and
  copper core, high-frequency; Economic, Standard and flex assembly; SLA, MJF, SLS, FDM, WJP, SLM, binder jetting;
  3- and 5-axis milling, turning, EDM; laser-cut, bent and welded sheet metal; stencils, layout, heaters, hardware,
  shipping), each with its limits and prices. Every price says `basis: published` with its URL, or
  `basis: assumption` with what it was fitted to. Eleven things JLC does not do (final assembly, injection moulding,
  cable harnesses, rigid-flex, ...) with who does.
- `quote.py`: `facts()` reads the finished design (boards, BOM, enclosure parts with process, material, volume and
  size, bought parts, cables); `estimate()` picks the service and subtype for each item, checks it against that
  service's limits (a board too large, a part bigger than the build volume, a finish not offered on that material)
  and prices it line by line; each line carries its basis. Part prices are read live from the parts catalogue with
  their quantity breaks. The total comes with a likely range from the share of each basis (published 15 %, live
  10 %, agent 20 %, assumption 50 %).
- A `quote` stage after the film: the model's estimate, then a fresh agent session (`prompts/quote.md`) reviews it
  against the design files and the web and writes `rea/quote-review.yaml`: how each part should really be made, real
  prices for parts and bought items with the URL it read, what JLC cannot do, the risks. `apply_review` folds it in
  (a price without a source URL, or a part the design does not have, is dropped and reported) and the estimate runs
  again. Output: `fab/quote.json`, `fab/QUOTE.md`. It never changes the build's verdict. `--no-quote` skips it.
- `data/jlc/quote_benchmark.yaml`: 35 cases, at least one for each of the 28 subtypes a quote can price. Where JLC
  publishes the price the expected range is the arithmetic ($2 for 5 two-layer boards; $20.36 for an Economic
  assembly; $27.78 for five 20 cm3 MJF parts); elsewhere it bounds the order of magnitude. `rea-hw quote-benchmark`
  prints it and fails if a case is out of range or a subtype has no case. Its first run found three model errors
  (a quantity discount taking a part below JLC3DP's minimum per part; a thickness check denying the published
  high-frequency price; an invented discount on a published per-gram price).
- `rea-hw quote .` prices a workspace from the command line.

Checked on a finished design (Builder's switch-pod sample: 52 x 36 mm 2-layer board, parts both sides, five printed
parts): $195.31 for 5 without the catalogue, of which $101.16 is published prices.

Not yet done: a comparison with a real JLC order. The assumption lines are guesses until then.

Tests: `tests/test_quote.py` (11).

## v155: every board is drawn in the middle of its sheet (19 Nov)

Owner (19 Nov), looking at a board in Builder's preview: "all the board designs start from origin (0,0)... having it
all the way up at the top left is a bit jarring." It should be decided from the start, not fixed at the end.

- The scaffold puts each board in the middle of the smallest landscape ISO sheet it fits with a 20 mm margin (A4 for
  most products: centre (148.5, 105)) and sets the grid and auxiliary (drill/place) origins on the outline's top-left.
  Spec coordinates do not change: they are still relative to that corner (`placement`, `mounting_holes`,
  `height_zones` were already measured from `outline_bbox`).
- `board.contract` fails a board whose centre is more than 2 mm from the sheet's centre (it used to require the
  outline at (0, 0)), and a board whose auxiliary origin is not the outline's top-left. Both from the first round.
- `rea-hw pcb-center <pcb | project dir | workspace>` (`centre.py`) moves everything on a board by one offset with
  KiCad's pcbnew (footprints, tracks, vias, zones, drawings) and sets the origins. A resumed build runs it once, so
  boards made before v155 are moved without an agent round.
- Every 3D export (`kicad.export_3d`, the PCBA meshes, the render and video stages) now passes `--drill-origin`.
  Found while testing: `kicad-cli pcb export stl/glb/step` uses absolute file coordinates by default, so a centred
  board would have shifted every mesh the collision gates, renders and the build video use. With the origin on the
  outline's corner the mesh frame is exactly what it was.

Test: `test_a_board_is_drawn_in_the_middle_of_its_sheet_and_its_3d_frame_stays_at_the_corner` (scaffold, contract,
moving a (0, 0) board back with pcbnew, holes still at their spec positions, 3D export frame).

## v156: what CopperPilot billed, per stage (19 Nov)

Owner (19 Nov): the admin dashboard in Builder should show what a build really cost. `tokens` in `metrics.json` was
the sum of the `usage_update.used` values the agent sent, which copper-pilot-cli fills with the context size (sent
every couple of seconds while a turn runs): a load figure, not what was billed, and not in any unit with a price.

How CopperPilot bills (copper-pilot-server): each hosted turn's real model spend, cache-aware (Anthropic multipliers),
is converted to CopperPilot tokens at a fixed $5 per million input and $25 per million output
(`COPPER_PILOT_NORMALIZED_*_USD_PER_MTOK`), whatever the model. The turn's final frame carries those normalized
`tokens_input` / `tokens_output`, and their sum is what the usage ledger settles.

- copper-pilot-cli adds them up per prompt and returns them in the prompt response:
  `_meta.copperpilot.usage = {unit: "copperpilot_tokens", inputTokens, outputTokens, reports}`.
- The ACP client adds every prompt's usage to the task result, the prompts that resume an outage included
  (`billed_input_tokens`, `billed_output_tokens`, `billed_reports`), and the recorder keeps them per stage in
  `metrics.json` next to `tokens`, which stays as it was.
- With an older copper-pilot-cli, or another agent, nothing is reported and the new counts stay 0.

So a stage's list-price cost is `billed_input_tokens x $5/M + billed_output_tokens x $25/M`, for any model.

Tests: `test_billed_copperpilot_tokens_are_summed_over_every_prompt_and_kept_per_stage`.

## v157: a hierarchical schematic is not an empty board; the design review falls back to Balanced (21 Nov)

Builder project pv7z9anybsvc (a 4-layer health band, 21 Nov): the last four builds each ended in seconds as
`electrical_failed`, before integration, package, the judge and the film, so the visual judge never re-scored the
finished design. Two causes, both deterministic (no retry could get past them):

- **`_empty_boards` read only the root sheet.** Since v153 the schematic is planned in blocks and split into sheets;
  this board's root `health-band.kicad_sch` held three sheet blocks and no symbol, and its 125 symbols sat in
  `power`, `mcu` and `peripherals`. `_kicad_items(root) == 0`, so the board was "empty" and the build stopped.
  `_schematic_items` now counts the root and every sheet under it (`Sheetfile` / `Sheet file`, each file once). The
  schematic phase's "a schematic already exists" note and the schematic-review sweep use it too.
- **The design review needs Intelligence by default.** copper-pilot's default config runs `arch.review` at
  `effort: intelligence`; CopperPilot refuses it on a free plan ("Upgrade to a paid plan to use Intelligence.", 402),
  so every review ERRORed in 14 s and `review.design` could never pass for a free account. The agents already fall
  back to Balanced (acp/client.py). `run_review` now does the same: on that refusal it re-runs with
  `copper-pilot validate --effort balanced` (a run option wins over the check's own effort), without counting it as
  an attempt, and every later review in the build starts at Balanced. Other hosted errors are retried once as before.

Tests: `test_a_hierarchical_schematic_is_not_an_empty_board`, `test_a_plan_without_intelligence_reviews_at_balanced`,
`test_the_review_passes_its_effort_to_copper_pilot`.

## v158: a design review refused for the usage limit is a usage limit (21 Nov)

Builder project z426gw4uz6wf (bedside monitor, a CopperPilot team account): `arch.review` in a module came back
"You have reached the current usage window. Usage limit resets at ...". rea-hardware recorded only a review ERROR, so
the build never showed a usage limit: Builder neither paused it nor reset the team account's usage, `review.design`
stayed open, and the system build restarted every 45 minutes re-rendering and re-filming unchanged modules.

- `review.usage_refused(summary)` finds that refusal; `run_review` does not retry into it.
- Every review call in the pipeline goes through `Pipeline._run_review`, which then writes the same `usage_limit`
  event an agent turn gives (with the hosted message and its reset time). Builder's runner reads it like any usage
  limit: it pauses the build, resets a team account's usage, and resumes; the review's ERROR record makes the resumed
  build review the board again.

Tests: `test_a_review_refused_for_the_usage_limit_is_a_usage_limit_not_a_retry`.

## v159: a design review refused Intelligence is not shown as an error while it runs at Balanced (23 Nov)

Builder issue p4svv7dj986m ("arch.review errors with 'Upgrade to a paid plan to use Intelligence.' on a CopperPilot
team account", 7 reports in 5 chats, reopened after v157/v158). The team accounts are on CopperPilot's free plan, so
copper-pilot's default Intelligence `arch.review` is refused (402), and since v157 the review runs again at Balanced.
That fallback works: in every v158 report the `validate-<board>/runs/` directory holds the refused run, then a
Balanced run of the same design ~13 s later that completed (pendant 6vqme4eeyeg4: 20:28:20 refused, 20:28:35-20:47:03
reviewed, `review` round 0 FAIL with 1 P1 in the build log; no v158 `review` event is an ERROR for the plan). What
was wrong:

- **The refused attempt was written as the board's review.** `_run_review_once` wrote `review-<board>.json` after
  every attempt, so for the 8-20 min of the Balanced review the file said `verdict: ERROR`, "Upgrade to a paid plan
  to use Intelligence.". Builder's orchestrator read it (and the gates' INCOMPLETE line before the review event) as
  the review being broken and filed a blocker each time. Now `run_review` writes the file once, with the outcome
  (and `effort`, `effort_fallback`); the previous review stays until then, as for any review.
- **Every new process paid the refusal again.** The Balanced fallback lived in a module global, and Builder restarts
  builds many times a day (usage resets, resumes). It is now kept in `build/rea/design-review-effort.json` for 12 h
  (not `review-*.json`, which `review.design` reads as boards), so a plan upgraded since gets Intelligence again.
- The pipeline writes a `review_effort` event (board, effort, the refusal) when a review falls back, so the build
  log says why the review ran at Balanced.

Tests: `test_a_review_refused_intelligence_is_not_shown_as_an_error_while_balanced_runs` (a fake `copper-pilot` that
refuses Intelligence; fails on v158: the Balanced review saw `review-main.json` = ERROR "paid plan").
## v160: the gate-fix stall check works on single-board products (23 Nov)

Builder issue gyqncrxwsrjp (21-22 Nov, 8 reports in 6 projects): the electrical stage ran 4 to 9 gate-fix turns in a row,
~45 min each (USB4 dock ~64M tokens, band 7.5 h, watch 6 rounds, pendant 4-5), working in
`.copperpilot/tmp/staging/` and never writing the `.kicad_pcb`, with the same gate errors every round. The stall check
(two unchanged turns: archive the scratch, one fresh retry, two more: `fix_stalled`) never fired: not one
`work_unchanged` event in those runs. The only multi-board build reported (CM5 speaker) did stop as designed.

- **Cause.** With no board named (a single-board product), `agent_loop` hashed all of `hardware/`, `case/` and `rea/`
  (`_work_digest`). `rea/runs/<run>/` is the build's own record (`events.jsonl`, `metrics.json`, each session's
  transcript), written during every turn, so every turn looked like a change. The mechanical agent's parallel edits
  in `case/` did the same.
- `_work_digest` skips `rea/runs/`.
- An electrical loop with no board named hashes the main board's KiCad project (`_board_digest(ws, "main")`), as
  multi-board loops already do with their own board. The scratch archive is unchanged (all of `.copperpilot/tmp`).
- Expected effect: a fix round that changes nothing on the board stops after 4 turns (~3 h) instead of all
  `fix_rounds` (6+ turns, ~4.5 h+), then the stage goes on with the failures open. Why the agents stay in staging
  (CopperPilot's staged-mutation rule: promote only when the unit's checks pass) is not changed here.

## v161: the staged-work promote respects hierarchical schematics and never restores archived copies (23 Nov)

Builder project 9thx3trpa8gc (1:16 ground-effect RC car, 22 Nov): after every electrical turn, `_promote_staged`
copied a flat 69-symbol schematic over the live `rear_lighting` root, three 45-minute turns running (and once before
in an earlier build). Each time the agent restored the hierarchical design and each time the promote undid it before
the gates ran, so `schematic.plan` and DRC parity failed in a loop. Three causes:

- **The live file was counted alone.** The root `ground-effect-rc-car-rear_lighting.kicad_sch` holds two sheet blocks
  and no symbol; its 121 symbols are in `rear_led_drivers` and `rear_usbc_power_link`. v157 added `_schematic_items`
  for the empty-board check, but the promote still used `_kicad_items(live) == 0` ("was: 0"), so any staged copy with
  5+ symbols looked like far more work. The promote and the fix-prompt staging note now count a live schematic with
  every sheet under it.
- **Archived copies were candidates.** The agent itself had parked old candidates in
  `.copperpilot/tmp/lcsc_new_parts/.copperpilot-archive/stale-38x66/`; the scan took every `candidate/hardware/` under
  `.copperpilot/tmp`. A folder between `.copperpilot/tmp` and `candidate/` named like an archive (`*archive*`,
  `stale*`, `old-*` / `old_*`, `*backup*`) is now skipped.
- **Age was not checked.** A staged copy older than the live file is now never copied (the agent has worked on, or
  restored, `hardware/` since), the same rule the fix-prompt note already used. A staged hierarchical root is not
  copied either: its sheets would not come with it.

Reproduced with the workspace's real files (live hierarchy + the flat 69-symbol schematic from git): v160 returns
`items: 69, was: 0` for both the archive path and the `staging/op-schematic-r10` path; v161 returns nothing.

Tests: `test_staged_flat_schematic_never_replaces_a_hierarchical_root`,
`test_archived_or_older_staged_copies_are_never_promoted`, `test_a_staged_hierarchical_root_is_not_copied_without_its_sheets`.

## v162: without Intelligence the whole build moves to Balanced, once (23 Nov)

Owner decision (23 Nov, issue p4svv7dj986m): Intelligence stays a paid feature, CopperPilot team accounts included;
rea-hardware has to work on any plan by falling back to Balanced (the default) by itself. Since v157/v159 it did, but
piecemeal, and one part was wrong:

- **Every agent session was refused first.** `AgentSession` with `--effort auto` asked for Intelligence in every new
  session and fell back only after the hosted refusal. A team-account pendant build (6vqme4eeyeg4, 23 Nov) logged five
  `effort_fallback`s in one run; the design review kept a memory of its own (v159) that the agents did not share.
- **A usage limit moved a paid account to Balanced.** The fallback matched "paid", "402", "plan", "usage_limit" or
  "intelligence" anywhere in the error, so a paid account whose usage window ran out was put on Balanced for the rest
  of the session (and the refusal was spent on a pointless Balanced resend). It also only acted on a turn's first
  attempt, so a refusal after an outage resend failed the turn.

Now `rea_hardware/effort.py` holds it for the workspace (`build/rea/effort.json`, 12 h, replacing v159's
`design-review-effort.json`): only CopperPilot's plan refusal ("paid plan to use Intelligence",
`INTELLIGENCE_EFFORT_REQUIRED`) moves a session or review down, on any attempt, and records it; every later agent
session (`effort_skipped` in its log) and design review starts at Balanced. A usage limit is left to the usage-limit
path. An explicit `--effort intelligence` is still tried first. After 12 h Intelligence is tried again, so a plan
upgraded since gets it.

Tests: `test_an_agent_without_intelligence_falls_back_to_balanced_and_the_workspace_remembers` (on v161 the usage-limit
case moves the session to Balanced and resends); the v159 review test now reads `effort.FILE`.

## v163: the autorouter runs in containers without a systemd user session (23 Nov)

Issue g34sxjfrenvp (Builder, Screenless Wellness Fitness Band, run `builder-20261121-103104`, v158): every
`autoroute` in the electrical stage failed in ~5 s with `RuntimeError: FreeRouting produced no session file: Failed
to connect to user scope bus via local transport: $DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not defined`, so the
agent routed 197 unconnected items by hand over a dozen 45-minute timeouts.

- **Cause.** `autoroute_board` passes `memory="16G"`, and `route()` then wraps FreeRouting in
  `systemd-run --user --scope`. Builder's workspace image has `systemd-run` on PATH but no systemd user session, and
  the explicit limit bypassed the image's `REA_AGENT_MEMORY_MAX=""` (which only switches off the agents' default).
  systemd-run exited 1, Java never started, no `.ses` was written. The same applies to any agent started where the
  user bus is unreachable (ssh without lingering, cron).
- **Fix.** `memory_capped` first checks, once per process, that `systemd-run --user --scope` can start a scope with
  that limit; where it cannot, the command runs bare and the container's own limit is the cap. A desktop with a user
  session keeps the scope.
- **Heap.** With the scope gone the 10 GB FreeRouting heap would have been bounded only by the 12 GiB pod, which also
  holds the runner, the agent and KiCad; a container OOM kill takes all of them. `route()` now caps `-Xmx` at half the
  process's cgroup memory limit (cgroup v2 `memory.max` or v1 `memory.limit_in_bytes`, own cgroup and parents):
  6144m in a Builder pod, unchanged on an unlimited desktop.

Reproduced in the live workspace image (`builder/workspace:7cb30f5ba57c23e5`, `--memory 12g`) on the
basic-esp32s3-dev-board with half its tracks removed: v162 fails with the exact production message in 12 s; v163
routes it (28 -> 5 unconnected, kept) in 16 s with `-Xmx6144m`.

Test: `test_autoroute_runs_without_a_systemd_user_session`.

## v164: a usage limit is never taken for an HTTP 503 (24 Nov)

Builder project pv7z9anybsvc (Screenless Health Band, run `builder-20261123-180222`, v163): after the judge's revision
the electrical turn hit the free plan's usage window at 01:02 UTC and then waited 10 minutes at a time until the reset at
06:49 UTC (25+ `transient_retry` lines in `electrical-r1.jsonl`). Nothing reached `events.jsonl` or the build log, so
Builder kept the build `running` (not `paused_usage`, no notice) while nothing changed on disk for 6 hours.

- **Cause.** `AgentSession.prompt` matched TRANSIENT against the JSON of the error's data. copper-pilot's usage-limit
  error carries `"resetAt": "2026-11-24T06:49:51.503000+00:00"`, and the bare `"503"` in TRANSIENT matched the
  milliseconds. The refusal became an "outage": resent forever, its wait not counted against the turn's cap, so the turn
  never returned and the pipeline never recorded `usage_limit`. Any reset time whose text contains 502, 503 or 504 did
  this; the others were handled correctly, which is why paused builds worked before.
- **Fix.** A usage limit (`data.class == "usage_limit"`, error code -32003, or the CLI's usage-limit wording) is checked
  before the outage match and ends the turn with its error (and a `usage_limit` line in the agent log); the pipeline
  records `usage_limit` and Builder pauses the build until the reset, as it already did for other reset times. HTTP
  status codes in TRANSIENT now match only as whole numbers (`(?<![\d.:])50[234](?!\d)`), so timestamps, durations and
  part numbers no longer read as outages. `stopped_by_outage` uses the same matcher.

Test: `test_a_usage_limit_whose_reset_time_contains_503_is_not_an_outage` (fails on v163: the turn retries instead of
returning).

## v165: a gate that does not apply passes; the extended-parts count is advice (24 Nov)

Builder issue v2f7cxnbczau (project 6vqme4eeyeg4, Wearable AI Voice Pendant, v163): with 44/44 checks passing,
`arch.review` P0=0 P1=0 and the judge at 8/10, the electrical stage and the final gates reported INCOMPLETE and the
run ended `fail`; Builder then sent the finished design back for automatic fix rounds.

- **Cause 1: not-applicable gates were SKIPs.** `board.cellular_module` raised `Skip("no LTE smart module on this
  board")` (through `per_board`: "no board could be checked"), and `film.motion` / `film.review` raised
  `Skip("not a cinema film")`. Any SKIP makes a gate report INCOMPLETE, so every product without an LTE module and
  with the classic film ended INCOMPLETE however good it was. Other not-applicable gates already raised
  `NotApplicable` (a PASS with a note).
- **Fix 1.** Those three, and `board.height_zones` on a board without zones, raise `NotApplicable`. `per_board` passes
  the gate as not applicable when every board is not applicable; a board that could not be checked (no PCB) still
  makes it a SKIP.
- **Cause 2: advice as a WARN.** `sourcing.bom` warned "26 extended parts (each adds a JLCPCB feeder fee)". Builder
  shows sourcing as "Every part in stock at LCSC" and counts any non-pass row as open, so a design with every part in
  stock was sent back to "fix" it by swapping working parts.
- **Fix 2.** The extended-parts count is an info note (the `extended_parts` metric stays). Stock and availability
  problems are still errors.
- **Not the loop.** The 18-minute restarts in the report were usage-limit pauses on a CopperPilot team account: Builder
  resets the usage and resumes, and each resume re-runs the stages with `--resume`. The electrical INCOMPLETE did not
  restart anything (`agent_loop` already treats INCOMPLETE without FAIL/ERROR as done).

Tests: `test_gates_that_do_not_apply_pass_instead_of_leaving_the_build_incomplete`;
`test_cellular_gate_does_not_apply_to_boards_without_the_module` (was `..._skips_...`).

## v166: a system has no spec of its own; an incomplete module says what did not run (24 Nov)

Builder issue spd2wfncqstb (project z426gw4uz6wf, Contactless Bedside Patient Monitor, v162/v163): every module
had 0 FAIL / 0 ERROR and the system gates and judge passed, but `system.modules` failed on both modules' INCOMPLETE
verdict and the build went back into `modules`; the check list also showed `spec.valid` failing ("rea/spec.yaml not
found") at 109/111.

- **Modules INCOMPLETE.** Both modules' only SKIPs were `board.cellular_module`, `film.motion` and `film.review`: the
  not-applicable SKIPs fixed in v165. Checked on the live module workspaces: under v165 all three PASS, so both modules
  reach PASS and `system.modules` passes. `system.modules` still requires PASS (a SKIP now means a check that could
  not run), and its message now names the checks that did not run (`; not run: a, b`), so an INCOMPLETE module says why.
- **Stale spec.valid.** `build/rea/gates-scope.json` was written on 18 Nov before the scope agent chose a system;
  nothing rewrote it, and Builder keeps the newest result of each gate. `spec.valid` is now not applicable when
  `rea/system.yaml` exists without `rea/spec.yaml`, and `run_system` re-runs the top-level scope gates before the
  system gates, so the stale FAIL is replaced on the next run. Checked read-only on the live workspace: PASS (n/a).

Test: `test_a_system_has_no_spec_of_its_own_and_an_incomplete_module_names_what_did_not_run`.

## v167: a cut-off fix turn is continued in its staging copy, not started again (24 Nov)

Builder issues gyqncrxwsrjp (electrical fix turns never land their work) and jd2nxq72e2vv (a turn dies on the
CopperPilot CLI's 64 MiB stream budget). After v160 the stall check works (USB4 dock pvkgz3rt437x, v163:
`work_unchanged` 1, 2, `stall_retry`, 1, 2, `fix_stalled`), so the turns now stop, but they still land nothing.
Read on the live workspaces:

- **Every cut turn started the fix again.** The RC car 9thx3trpa8gc (run 20261124-055819, one review batch for the
  main board) began three staging copies in three turns: `op_review_fixes_sch` (timeout), `op-main-review-fixes`
  (timeout, `design_unchanged`) and `op-arch-fix-r7` (the nudge, cut by the 64 MiB budget, then `fix_stalled`). The
  USB4 dock (run 20261123-150412) did the same with `clean_route`, `fix_routing` and `fix_route`. The CopperPilot agent
  builds each unit from a fresh copy of hardware/, and nothing told the continuing session where the last one was:
  the design-review path's continuation and nudge prompts never mentioned staging, and the gate-fix prompt listed
  every staged file of every copy.
- **The copies were unfinished, not finished-but-unpromoted.** DRC with schematic parity on the copies' own baselines:
  the RC car's `op-arch-fix-r7` had 4 errors, 19 unconnected and 2 parity items where its baseline (= hardware/) had
  0/0/0; the dock's `fix_routing` had 193 unconnected and 2 track-width errors against 195 and 0. Copying them into
  hardware/ when a turn ends would have made both boards worse, so the pipeline does not do that.
- **What fills the 64 MiB.** The RC car's nudge wrote the 2.7 MB staged `.kicad_pcb` 21 times (a read, one small
  edit, a whole-file `write_file`, every ~15 s): CopperPilot's file edits come back as whole-file writes, and the CLI
  counts them as hosted output. Fixed in copper-pilot-cli separately; it is not a pipeline change.

Change: `_cut_unit` finds the newest unarchived staging copy whose `candidate/` holds edits to this board's sheets or
PCB that hardware/ does not have (newer and different), and the continuation after a cut turn, the design-review
nudge and the gate-fix prompt name it: continue in that copy, do not start a new one, and copy it into hardware/ as
soon as it is no worse. It replaces the gate-fix prompt's list of staged files when there is one. A stall retry still
archives the scratch first (owner's rule, 10 Nov), so a copy that already failed twice is not handed back.

Tests: `test_cut_unit_is_the_newest_unfinished_staging_copy_of_the_board`,
`test_a_cut_review_fix_turn_is_continued_in_its_staging_copy`, `test_a_cut_gate_fix_turn_is_continued_in_its_staging_copy`
(fail on v166, pass on v167).

## v168: a re-placed or re-routed board gets a new design review, not the cached one (25 Nov)

Builder issue sfpznbg6hmjy (Slim Pixel World-Time Watch pernwv9q2kj5, v167): `arch.review` raised two PCB-placement
P1s at 17:10 UTC on 24 Nov (U2's 95 V EL boost loop L1/D1/C7 spans 23-28 mm of the board; C2 sits 12.7 mm from
U3.OUT). The electrical agent spent ~3.5 h re-placing and re-routing the `.kicad_pcb` (design_digest 3065d963 ->
8f10d6d4, 854/146 -> 727/89 tracks/vias), and at 23:28 the review came back `(cached)` with the same two P1s. Both
`validate-main/runs/*/report.json` results carry the same cache key, 2ec188c5.

- **Cause.** copper-pilot validate caches a check's result under its `inputs:` and the `--context` files (name and
  sha256). `arch.review` declares `inputs: [sch, intent]`, but its reviewer reads the PCB in the snapshot and reports
  placement and routing findings. A PCB-only change kept the key, so those findings could never be cleared from the
  PCB, and `design_digest` in review-<board>.json (computed by rea) changed while the result did not.
- **The same thing kept issue nqpt8qhg48np going** (same watch, v163): its P1 was a 46.81 mm `/EL_SW` trace across
  the board, and every review after a PCB fix round took 5-8 s (`review` events with `seconds: 5.9`, `7.6`, `5.0`):
  cache hits. The review rounds therefore ended on the same P1 each time, and each resume after a usage-limit pause
  went back into electrical for it.

Change: the review's context carries `build/rea/design-<board>.md`, which names the board's design digest (project
file, every sheet and the PCB). Any change to the design is a new cache key; the same design again is still answered
from the cache, so a resumed build does not pay for an unchanged review twice. copper-pilot itself is unchanged.

Test: `test_a_pcb_only_change_is_reviewed_again_not_answered_from_the_cache` (a fake copper-pilot with the CLI's
cache rule; fails on v167, passes on v168).

## v169: a resumed run takes only the turns a loop has left; a loop that stops improving ends; KiCad 10 zones have a net (4 Dec)

Builder build 3kkmmba7fzg3 (4G Pocket Touch Phone y8s9479gqh42, v168, a CopperPilot team account): 18 runs in 23 h,
each cut by the usage limit, the usage reset by Builder and the build resumed. Every run ended on the same gates:
electrical `kicad.drc`, `board.high_speed`, `board.connector_mating`, `board.port_facing` (11-13 errors), mechanical
`mech.assembly`, `fidelity.dims` (11-13). No run reached integration's end, the package or the final checks.
Read from every run's metrics.json, events.jsonl and agent transcripts, and from the workspace snapshot:

- **A resume started every loop again.** `_already_done` skips a stage only when its gates pass. A stage that had used
  its first turn and five fix rounds and still failed got a new design turn and five new rounds on every resume:
  mechanical ran its 5-6 rounds on all 18 runs and ended on the same two gates each time; electrical's turns are long
  (81 min design turn, 45 min fix cap, 18-31 min autoroutes), so it never ran out of rounds inside one usage window,
  and the run never went on. Integration's rounds and blocker hand-offs started again the same way.
- **Changed files are not progress.** `work_unchanged` fires only when a turn leaves the board unchanged. Every turn
  and every autoroute touched the board (DRC 224 -> ~23 errors, then the same ~23 for hours), so it fired only in
  runs 15-17.
- **`board.high_speed` could never pass on a KiCad 10 board.** `hispeed.load_zones` (and `kicad.py`'s zone list) read
  a zone's net from `net_name`; KiCad 10 (board version 20260206) writes `(net "GND")` and no `net_name`. Every zone
  had no net, `load_planes` returned `{}`, and USB_DP/DM read "0% over a plane on In1.Cu" with a full GND plane there.
  On the snapshot's board the gate PASSES with the fix.
- **Most of the rest is the locked spec** (not changed here; the next steps are proposed in the v169 pull request): `J_BAT` and `U2`
  are placed in the same spot on the bottom side within tolerance, the antenna sits 4 mm outside the envelope, four
  purchased parts overlap the battery and speakers, and the front earpiece *slot* F2 is treated as a plug port by
  `port_facing` (any feature named "slot") while `spec.valid` forces a connector onto it. From run 8 on the agents
  wrote these to `rea/blockers.md` and stopped editing, which nothing reads until integration.

Change:
- `FixBudget` (`rea/fix_budget.json`): every design loop (electrical, per board, mechanical, integration and its
  blocker hand-offs) records the turns it has used and how it ended. A resumed run takes only the turns a loop has
  left; a loop that ended failing is not run again (`resume_budget_spent`, verdict `FAIL (carried)`), so the build goes
  on to integration, the package and the final checks, which report the failures. A loop that ended passing and fails
  now (another stage changed its work) gets a new budget. A new build, owner feedback, or `--fresh-budget` (Builder
  passes it when the person asks for the build) start every loop afresh. A turn cut by the usage limit is not counted.
- `NO_GAIN_TURNS` (3): a loop ends (`fix_no_gain`) after three fix turns in a row that beat neither the fewest failing
  gates nor the fewest errors it has had (the first turn's result is the baseline), kept across resumes.
- `sexpr.zone_net` reads `(net "NAME")` (KiCad 10) and `(net_name "NAME")` (KiCad 9 and older); `hispeed` and
  `kicad.load_board` use it.

Tests: `test_a_resumed_run_takes_only_the_turns_a_loop_has_left_and_carries_a_failed_loop_on`,
`test_a_loop_that_ended_passing_and_fails_again_gets_a_new_budget`,
`test_a_loop_whose_gate_results_stop_improving_ends_even_when_every_turn_changes_files`,
`test_a_kicad10_zone_has_its_net_and_counts_as_a_plane` (fail on v168, pass on v169).

## v170: routing by plan — escape arithmetic, a routing plan the gates enforce, a high-speed router, route-quality gate (4 Dec)

**Problem (tau-zero-rpi-clone, and the RK3588, flip-phone and CM5 boards before it).** High-speed routing looked
autorouted. Measured on the boards themselves (`routing.quality`):
- **tau-zero:**
  - DDR_CK_P had 40 bends per 10 mm and DQS0_P had 80.
  - DQS0_P ran on F.Cu+In3 and DQS0_N on B.Cu+F.Cu+In3: the pair was never side by side.
  - USB1_DP ran on In2 and USB1_DM on In3.
  - DQ1 was 2.2x its shortest path.
- **RK3588:** 9,852 segments at odd angles and 3,174 tiny jogs. DDR nets carried irregular serpentines rotated onto
  wandering tracks.

**Root causes (all in the pipeline):**
1. **No strategy but FreeRouting on the whole board.**
   - Up to two 40-minute runs per build, before fix turns, from bare pads when the board was mostly open.
   - FreeRouting has no coupled differential pairs (issue #1255, open), no length matching and no layer plan per group.
2. **The keep rule scored unconnected + DRC errors together.** tau-zero 19 Nov went 463 -> 194 unconnected but
   0 -> 205 DRC errors (199 hole clearance), and the result was kept.
3. **Tuning on top of all that.** `tune` added serpentines to whatever FreeRouting left, giving the squiggles.
4. **No escape check before routing.** A hard-coded 0.20 mm hole-to-copper rule (it is JLCPCB's real via hole to
   track value, but it was never sourced) leaves 0.10 mm between 0.65 mm-pitch fan-out vias, against 0.10-0.15 mm
   class widths. The agents found this after 16 router runs and days of turns, and stopped at "routing infeasible".
   The escape works with a neck-down to 0.09 mm inside the ball field.
5. **`board.high_speed` asked for a zone on both neighbouring layers of In2/In3.** On S-G-S-S-G-S the neighbour is
   the other signal layer, so this could never pass, and the agents concluded the stackup was impossible.
6. **No gate looked at geometry or order.**

**Changes:**
- **`routing.py`:**
  - `escape`: per-BGA channel arithmetic with the real rules and holes, tracks per channel, and a fluid capacity
    model of the rings (power and ground balls need no channel). When nothing fits, it names the smallest rule
    change.
  - `fanout`: dog-bone pointing out of each quadrant, clear of every part on every layer, via-in-pad fallback.
  - `unroute`.
  - `quality`: off-45 segments, acute bends, staircases (L,R,L turns, told apart from L,L,R,R serpentines), bends
    per 10 mm outside the ball field, detour versus the octilinear MST, coupled share of each pair, layer share of
    each group, via spread.
  - `draft_plan` / `check_plan` / `plan_progress` for `rea/routing-plan.yaml`, with the steps
    plan > planes > fanout > critical > tune > rest > pours > review.
- **`hsroute.py`:** a grid A* over (layer, x, y, direction).
  - Octilinear with bend costs, then string pulling.
  - The plan's layer per group; escape layers cost 3x.
  - Necked only inside the ball field.
  - Pairs: one half with room for its partner, then the partner on a cheap band at the pair pitch; both orders are
    tried and the better-coupled kept.
  - Groups rip up and retry with the failures first.
  - DRC with refill; any net with a new violation is rolled back.
- **New gates:**
  - `board.routability`;
  - `board.routing_plan` (no plan, steps out of order, a group off its layers, an open step);
  - `board.route_quality` (thresholds from the playbook: 0 odd angles, 0 acute bends, 0 staircases, at most 6
    bends per 10 mm, detour at most 2.0 with a warning above 1.5, pairs coupled at least 80%, group via limit).
- **FreeRouting (`route`, `autoroute_board`):**
  - The `HS_*` classes are passed as `-inc`, so FreeRouting never routes them.
  - No rip-up from bare pads on a board with high-speed classes.
  - A result is kept only if it adds at most 5 DRC errors.
  - The pipeline does not autoroute a board with high-speed groups before its plan's `tune` step is done; the fix
    turn gets the next step instead.
- **`hispeed.reference_layers`:** an inner layer whose neighbour is a signal layer references the nearest plane
  beyond it (dual stripline).
- **Skill `hs-routing`:** the order with entry and exit criteria, layer assignment, escape arithmetic, fan-out, DDR,
  pairs, tuning and power rules. Distilled from Johnson & Graham, Bogatin, Ritchey, Ott, TI SPRAD66B/SPRAD06/SLDA021B
  and the NXP i.MX 8M HDGs; the working notes are in the study folder. The electrical prompt routes by this plan.
- **CLI:** `escape`, `fanout`, `unroute`, `routing-plan`, `hs-route`, `route-quality`.
- **Fab profile:** JLCPCB `min_hole_to_copper_mm: 0.20`, sourced; `scaffold` reads it.

**Local bench (tau-zero board, all routing removed, placement and zones kept, fanned out):**
- **Fan-out:** U1 got 172 dog-bone vias and UD1 got 146, DRC clean. Some balls had no room for a via: 6 on U1 (the
  SoC) and 15 on UD1 (the DRAM), 13 of them because U61, a SOIC-8 flash on the bottom, sits under the DRAM's ball
  field. That is a placement fix for the agent.
- **Router:**
  - CK and DQS0 route on In2 as coupled pairs (CK 88% side by side).
  - Byte 0 routes 10 of 13 nets: three end on balls with no via room under U61.
  - The routes are octilinear with 0-6 bends per 10 mm, against 15-80 on the agents' board.
  - About 30-60 s per net group, longer with retries.
- **Bench script:** `run_plan.py` in the study folder.

Tests:
- `test_v170_escape_channel_counts_hole_clearance`
- `test_v170_escape_capacity_skips_power_balls`
- `test_v170_staircase_is_not_a_serpentine`
- `test_v170_quality_flags_split_pair_and_odd_angles`
- `test_v170_plan_steps_in_order_and_layers_followed`
- `test_v170_reference_layers_skip_a_signal_neighbour`
- `test_v170_freerouting_ignores_hs_classes`
- `test_v170_hs_router_routes_octilinear_and_pairs_together`
- `test_autoroute_never_keeps_a_board_with_many_new_drc_errors`
- `test_autoroute_never_rips_up_a_board_with_high_speed_classes`

## v171: hs-route fails fast on walled-in pads, reaches pads on other layers, weighted search (4 Dec)

**Problem.** On the tau-zero bench, `hs-route` spent most of its time on nets that could not be routed. A DRAM ball
with no room for a fan-out via, or a corridor already taken, exhausted the 1.5M-expansion search, and the group's
rip-up retries repeated that. A net with a pad only on a layer outside the plan (RD1, a bottom-side termination
resistor on DDR_ODT0) failed with "pad is outside the search window".

**Changes:**
- **Reachability check:** before searching, the router labels connected free regions per layer, joined where a via
  may go. A goal in no start region fails at once, naming the walled-in part.
- **Pads on other layers:** a pad on a layer the plan does not list is reached by a short run on its own layer, at
  the escape cost.
- **Weighted search:** weighted A* (heuristic x1.3), with the search cap back at 3M expansions.
- **Retries:** a group retry stops when the same nets fail again.

**Bench (tau-zero, fanned out; CK, DQS0 and byte 0 on In2):**

| | v170 | v171 |
|---|---|---|
| Time | 195-375 s | 142 s |
| Search-limit failures | yes | none |
| Routed | | 8 nets |

The 5 nets left fail with "UD1 cannot be reached": balls blocked by U61 under the DRAM and corridors on one layer.

## v172: hs-route about 30% faster (weighted A*, single-target heuristic) (4 Dec)

**Problem.** On the studio VM (2 vCPU, shared with the mechanical agent's gates), the tau-zero electrical agent's
first `rea-hw hs-route` over the whole plan ran 17 minutes and finished only DDR_CK. The agent killed it and went
group by group at `--res 0.05`.

**What the profile showed.** The A* loop is the cost: 1M heap pops for a 14 mm net, a third of them in the heuristic.

**Changes:**
- The heuristic targets the centre of the goal cells, inlined.
- The heuristic weight is 1.8, up from 1.3.

**Bench** (DQ1, DQ3 and the CK pair on In2):

| Weight | Time | Total length | Notes |
|---|---|---|---|
| 1.3 | 14.1 s | 62.8 mm | |
| 1.8 | 9.6 s | 63.7 mm | chosen |
| 2.5 | 6.2 s | 69.5 mm | DQ1 27% longer: rejected |

## v173: hs-route about 6x faster (one A* state per cell) (4 Dec)

**Problem (live, tau-zero, `electrical-r1`).** On the 2-vCPU studio VM, a single-net `hs-route --dry-run` took
minutes. The agent fell back to `--res 0.05`, then `--res 0.1`, and to timeouts. A grid that coarse cannot pass
the 0.10 mm BGA channels.

**Change.** The search state was (cell, direction), eight states per cell. It is now one state per cell: the
arrival direction is kept beside the cell and the bend cost is charged from it (`Settings.cells`, on by default; the
old search stays available as `astar`).

**Bench** (DQ1, DQ3 and the CK pair on In2):

| | Time | Expansions | Lengths | Segment counts |
|---|---|---|---|---|
| per (cell, direction) | 14.7 s | 1.77M | 14.9, 14.4, 24.4 mm | 11, 9, 20 |
| per cell (pair's second half keeps the exact search) | 6.3 s | | 14.9, 14.4, 24.4 mm | 10, 9, 20 |

## v174: hs-route is safe to interrupt — groups written as routed, a time budget; honest routed count (4 Dec)

**Problem (live, tau-zero, run 20261204-122415 on v170).** In its two electrical turns (175 min), the agent ran
`hs-route` 51 times, mostly under `timeout 20`-`timeout 180` it chose itself, because the shell moves long commands
to the background. Most runs were killed before the end, and `hs-route` wrote the board only at the end, so they kept
nothing: only the CK/CA/CKE group reached the board. The rest of the time went to 33 sleep/ps polls and 5 restores
of `.pre-hsroute` backups, which threw away its own work. Separately, `routing.hs_routed` counted fan-out stubs as
routes (56 of 75 nets "routed" on a board with none).

**Changes:**
- **Written as routed:** each group goes onto the board as soon as it is routed. DRC verification and roll-back
  still run at the end, over everything this run wrote.
- **Time budget:** `--max-seconds` (default 600) stops starting new groups and names the ones left. Progress lines
  are flushed.
- **Backups:** the backup is `<board>.pre-hsroute-<HHMMSS>.kicad_pcb`, one per run, never overwritten.
- **Routed count:** `hs_routed` ignores fan-out stubs.
- **Skill:** says to re-run instead of using `timeout`, never to lower `--res`, and never to restore backups.

**Bench** (tau-zero, fanned out, the plan's draft order, `--max-seconds 40`):
- 16 nets routed and written in 63 s: CK, CA, CKE0, CTRL and DQS0.
- 1 net walled in (CKE1).
- The run stopped before BYTE0 with the list of the 9 groups left.

Test: `test_v174_fanout_stubs_are_not_routes`.

## v175: pairs route fast and coupled (corridor-bounded exact search for the second half); necked to footprint + 1.3 mm (5 Dec)

**Problem (live, tau-zero, run 20261204-155616 on v173).** The electrical design turn ran `hs-route` on HDMI_TMDS
for 600 s and on USB_DIFF for 180 s, and routed nothing. The second half of each pair used the exact (cell,
direction) search over the whole window: 2.5M expansions per half on this board, times 2 pair orders and the
group's retries. Separately, 10 nets had short staircases, all just outside the ball fields. The agent had
widened the HS classes to 0.18-0.22 mm for impedance, and those full-width tracks threaded between the outer
ring's dog-bone vias, which stand up to 0.46 mm beyond the balls, past the 0.8 mm neck-down zone.

**Changes:**
- **Corridor:** the second half of a pair searches only within 1 mm of its partner's route and 1.5 mm of the
  pair's pads. It still uses the exact search, and is not string-pulled off the pair band.
- **Room for the partner:** the first half keeps the pair pitch plus two grid cells of room for its partner
  (rasterising ate the margin, which left a one-cell corridor and sent the partner round the far side).
- **Pair order:** both pair orders are always tried. The kept one is coupled (at least 80%) first, then has the
  fewest segments.
- **Neck-down zone:** tracks neck down within `NECK_MARGIN` = 1.3 mm of the balls, the playbook's footprint plus
  about 1 mm. The gates' exemption stays at 0.8 mm.

**Live board** (the 18:11Z snapshot, HDMI and USB re-routed locally):
- HDMI and USB together run in 57 s (against more than 780 s with nothing routed).
- HTX0 is 95% coupled, HTX1 79%, USB0 72%.
- The other 5 pairs fail as walled in, at ESD parts ED5/ED15 and at U1: placement fixes for the agent.

**Neck-down zone (DQ28, DQ13 and DQ7 re-routed):**

| Zone | DQ28 segments | DQ13 staircases |
|---|---|---|
| 0.8 mm | 37 | 2 |
| 1.3 mm | 29 | 1 |

## v176: routing quality measured against professional boards; the router and plan fixes a Claude-agent study found (5 Dec)

**Study 1: a Claude agent routes tau-zero through the pipeline.** The latest studio board, with all copper removed,
went through `rea-hw build --agent claude --resume` locally (Sonnet 5.5; traces in
/media/NG/hs-routing-2026-12-04/study-claude):
- **Background tasks:** Claude Code moved `hs-route` into the background and ended its turn to wait. Each early end
  was a pipeline fix round: 3 rounds in 60 s, `fix_no_gain` at 160 s, with the router still running.
- **Router bug:** with the harness fixed, hs-route's own new vias broke the hole-to-copper rule. They landed
  0.15-0.16 mm from neighbouring balls (rule 0.20), and DRC rolled back 30 of 32 nets.
- **Unreachable plan layers:** the drafted plan put BYTE1 on F.Cu only, but its SoC balls are rings 3-4 with fan-out
  vias.
- **Fan-out:** it gave one half of a pair a via and not the other.
- **Fix prompts:** they listed about 50 length and impedance findings during the 'critical' step and offered
  FreeRouting. The agent wrote blockers and stopped.

**Study 2: what good routing is.** I measured four open boards routed by Antmicro (lpddr4-testbed,
lpddr4-test-board, rdimm-ddr4-tester, jetson-orin-baseboard; Apache-2.0) against our autorouted RK3588, tau-zero's
studio board, and our router on the stripped lpddr4-testbed:
- **The old gate:** v175's `board.route_quality` flagged 70-100% of the nets on every Antmicro board, as many as on
  the RK3588. It read arc corners as odd angles, counted meander bends as "bends per 10 mm", and called tuning
  bumps staircases.
- **What separates good from bad:**
  - odd-angle length (0% vs up to 81%);
  - a lane on one layer (73-100% vs 32-66%);
  - equal vias per net;
  - each pair half beside its partner (60-100% vs 0-30%);
  - one width change at the field edge (0-2 vs up to 6);
  - no hairpins or isolated tall "teeth".
- **What does not separate them:** bends per 10 mm, meander share (good boards reach 55-85%) and a flat 3 W spacing
  (Antmicro packs LPDDR4 lanes at about 1 W, with meander legs at 1.2-2.5 W).

**Changes:**
- **Metrics:** `routing_metrics.py` covers chains, arcs, U-turns (serpentine groups vs isolated hairpins and teeth),
  width jumps, detour without meanders, and spacing and cohesion.
- **The gate:** `board.route_quality` is rebuilt on these metrics with calibrated thresholds. Every net of the four
  Antmicro boards passes, and all three bad boards fail
  (/media/NG/hs-routing-2026-12-04/reference/calib/gatecheck.py).
- **Pictures:** every group with a route-quality error is drawn to `build/rea/routing/<group>.png`, and the finding
  names the picture (`routing_render.py`, PIL).
- **Router:**
  - a new via keeps the hole clearance from other copper;
  - tracks neck down inside the package's bounding box plus 1.3 mm, so they no longer toggle width in an LPDDR4's
    empty middle;
  - escape layers are usable only in the neck box and within 2.5 mm of the net's pads (`Settings.breakout_only`).
- **Fan-out:**
  - both halves of a pair get a via when either needs one;
  - every ball of a lane planned on an inner layer gets a via (`lane_via_nets`), as Antmicro does.
- **Plan:**
  - the draft never puts a lane on the BGA's own outer layer when some of its balls are below the surface rings;
  - the longest lanes take the inner layers first, and overlapping lanes avoid sharing a layer;
  - `check_plan` flags groups planned on layers their balls cannot reach;
  - `orientation_findings` warns when a rectangular-pitch BGA (LPDDR4 0.8 x 0.65 mm) does not point its wide
    channels at its partner. Tau-zero's UD1 does not.
- **Pipeline:**
  - Claude agents run with background tasks off and long Bash timeouts;
  - routed high-speed nets count as progress for `fix_no_gain`;
  - while the plan is before 'tune', length, skew and impedance findings are folded into one note, and the
    FreeRouting line is replaced.
- **Skill:** the measured rules (spacing, serpentine form, arcs, look at the picture, DRAM orientation) replace the
  3 W and 25% rules.

**Results:**
- **Tau-zero, full automatic flow** (new plan draft, lane fan-out, hs-route; 0.20 mm hole rule): 34 of 75
  high-speed nets routed and kept. v175 kept about 2 on the same board (30 rolled back).
- **Our router on the stripped lpddr4-testbed:** gate errors went from 7 to 4, and lanes from 55% to 60-70% on
  their layer. Antmicro's own routing scores 0 errors.
- **Next:** route a lane as a ribbon (escape-channel order, constant pitch), equal via counts, a meander generator for
  the tune step, and pair coupling.

## v177: `unroute` survives KiCad's exit warning (5 Dec)

**Problem.** On the content studio's VM, the studio's first "rebuild with unroute" request stopped tau-zero's build and
then failed. KiCad's Python printed `swig/python detected a memory leak of type 'PCB_VIA *', no destructor found.`
after the board was saved, and `unroute` parsed that last line as its count. The board had been stripped.

**Change.** The count is now the last number in the script's output.

## v178: one neck zone between close BGAs, a via budget in the router, honest via limits for branch nets (5 Dec)

**Observed** (tau-zero run 20261205-085611 on v176 and v177; first electrical turn and fix round):
- **Plan and pictures:** the agent used the drafted plan as written and opened the routing pictures four times.
- **Width blobs:** they appeared between the packages. The SoC's and DRAM's neck zones were 0.5 mm apart, so a track
  crossing the gap widened and necked again.
- **Via errors:** 19 of 30 route-quality errors were "N vias (the group allows 2)". 12 of those were CK, CA and CKE,
  which branch to both DRAM channels: three balls, three fan-out vias, no extra layer change at all.
- **Rotation:** the agent never answered the UD1 orientation warning.

**Changes:**
- **Neck zone:** in `hsroute` (and `routing.neck_zone`), neck zones closer than 2 mm merge into one.
- **Via budget:** once a net's fan-out vias reach its group's `max_vias`, each further via costs 20x
  (`Job.via_budget`).
- **Via limit:** `board.route_quality` allows `max_vias` plus one per extra end (a fan-out via per extra ball).
- **Orientation:** the check stays a warning. A decision recorded under `orientation:` in the plan is shown with it.

**Bench** (stripped tau-zero, full automatic flow):
- **Rotating UD1 90 degrees routed fewer nets:** 25 and 27 for the two directions, against 32 unrotated. The
  bottleneck for hs-route is the corridor between the packages, not the DRAM's ball channels. So the gate does not
  force a rotation.
- **Via errors:** after the branch fix, the 22 via errors become 10 real ones (extra layer changes on byte-lane nets).
- **Calibration:** unchanged. All four Antmicro boards pass, and the bad ones fail.

## v179: a routing ratchet: a turn that loses routed nets gets the best board back (5 Dec)

**Problem.** Fix turns ripped up routed, passing high-speed nets to make room for others and ended lower:
- tau-zero run 3 (v175): 45 -> 37 high-speed nets;
- run 4 (v177): 36 -> 28 in the first fix round. It ripped up the coupled DQS2/DQS3 pairs and both CKE nets, and
  route-quality errors went from 18 to 26.

**Change.** After every electrical turn, the pipeline keeps the board with the most high-speed nets routed
(`board.routing_plan`'s hs_routed; fewer route-quality errors break ties) as `rea/runs/<run>/best-routing-<board>.kicad_pcb`.
- **Restore:** a turn that leaves more than `RATCHET_SLACK` = 2 nets fewer, with no fewer route-quality errors, gets
  the best board back. Its own board is kept as `rejected-routing-*`.
- **Gates:** they run again on the restored board.
- **Prompt:** the next fix prompt opens with why ("do not rip up routed, passing nets to make room").

## v180: custom pads have copper; pair halves keep the hole clearance from their partner's vias; rip-up and retry (5 Dec)

**Problem** (tau-zero bench, HDMI and DQS pairs routed and then rolled back by DRC):
- **A short:** `routing.load` read a custom pad (TYPEC2's VBUS pads: a 5 um anchor plus a polygon) as the anchor only.
  hs-route ran HTX2_P across one. There are ten custom pads on this board.
- **Pair hole clearance:** the second half of a pair kept the copper clearance from its partner's vias but not the hole
  clearance. HTX0_N ran 0.165 mm from HTX0_P's drill (rule 0.20).

**Changes:**
- **Custom pads:** `Pad.prims` holds a custom pad's primitives (gr_poly, gr_rect, gr_circle), and `Pad.geom()` draws
  them.
- **Partner holes:** `_minus_result` and `_via_minus` keep the hole clearance from the partner's via drills.
- **Rip-up and retry:** after the plan's groups, each failed net gets one try. The nets this run routed within 0.6 mm
  of its balls and vias (at most 6) are ripped up, the failed net routes first, then they route again. The try is
  kept only if every one of them routes.

**Bench** (stripped tau-zero, full automatic flow, 0.20 mm hole rule):
- **Routing:** 40 of 75 high-speed nets routed, against 32-34 before, with no DRC rollback (before: 4-6 pair nets
  rolled back every run).
- **Pairs:** all four DQS pairs and the HDMI and USB pairs route.
- **Rip-up and retry:** it adds 2 nets. Most failures are blocked (corridor capacity), not crowded out.

## v182: exact BGA channels in the router, DDR lanes held to their fan-out vias, escape rescue (6 Dec)

Iterated on a local bench (`/media/NG/hs-routing-2026-12-04/routebench`): stripped tau-zero plus Antmicro's LPDDR4
testbed. Each run is the pipeline's own flow (draft plan, fan-out, hs-route), scored on routed nets, route-quality
errors, KiCad DRC errors on high-speed nets and rollbacks. Includes the unreleased v181 changes (fan-out vias clear
existing tracks; exact escapes as a rescue; a dangling track end of the net is a terminal).

**Problem** (tau-zero, 0.20 mm hole rule, v180: 40/75 routed):
- **Hidden channels:** the failed DRAM balls were walled in. Between dog-bone vias every ball row is a channel with
  5 um to spare (0.65 mm pitch) and every column one with 80 um (0.8 mm). The grid (25 um cells, 19 um safety margin)
  shows the rows shut. At a 0.13 mm hole rule, where the grid can see them, the same code routed 62/75.
- **Fencing:** with the rows shut, lanes squeezed out through the few wide columns and fenced each other off. A
  diagnosis (route each failed net without this run's routes, see what it hits) found 62 of 76 blocks were tracks,
  mostly the failed net's own lane-mates and DDR control nets. Only 8 were router-added vias.
- **Via inflation:** forcing nets through cost layer changes. 55/75 routed came with 18-19 nets at 3-6 vias, failing
  the gate's equal-vias rule.

**Changes:**
- **Channel carving** (`Router._carve`): each BGA channel piece (ball to ball along a row or column) is checked against
  the real copper and holes with exact geometry. Where a necked track fits, that line of cells is made free, and
  `_emit` snaps a run along it onto the channel's exact centre line.
- **Lane via budget** (`Settings.via_hard_mode`, default `lanes`): DDR byte lanes and their DQS pairs never add a via
  past their fan-out vias. A net that would is left unrouted for rip-up or the agent. One search could add several
  vias at once; a path over budget is searched again with vias at 20x.
- **Detour cap:** a lane connection longer than 1.6x its octilinear distance plus 2 mm fails instead of looping.
- **Rip-up targets the real blockers** (`_blockers`): the failed net is routed without this run's routes, and the
  nets its path runs into are ripped up (at most 10).
- **Rescue:** a failed net tries every other signal layer whole (two vias), then exact escapes in every direction
  per part.
- **Neck fixes:** a short full-width run between necked runs stays necked. A necked dip between full runs (a route
  passing a field's neck margin) is widened where an exact check says it clears.
- **Bench options, off by default:** escapes planned first, in-field travel cost, ribbon follow for lanes. Each was
  measured and did not help.
- **Diagnosis:** `REA_HSROUTE_DIAG=1` logs what fences each failed net.

**Bench** (tau-zero / Antmicro testbed, routed nets and route-quality errors; KiCad DRC 0 errors on high-speed nets
throughout):

| Variant | tau-zero | testbed |
|---|---|---|
| v180 | 40/75 | 25/30, 7 DRC errors |
| v181 escape rescue | 53/75, 35 errors | 26/30 |
| Blocker-aware rip-up, soft vias | 55/75, 40 errors | 28/30 |
| Lanes held to 2 vias, detour cap | 43/75, 15 errors | 27/30, 6 errors |
| **Channel carving, neck fixes (v182)** | **65/75, 14 errors, 7 min** | 27/30, 6 errors |
| Same with soft vias everywhere | 70/75, 35 errors | — |

Physical variants (bench only):
- 0.13 mm hole rule: 62/75 before carving. Not buildable at JLCPCB, which publishes 0.20 mm.
- DQ bit swap within each byte: +8 before carving, -4 after.
- 0.10 mm drill vias: +2.
- DRAM rotated 90°: +3. Rotated 270°: 0.
- Grid margin 0.4-0.6 cell: ±3, with DRC rollbacks.

The literature review (Kahng/Lienig, Yan/Ma/Wong, TI SPRAAR7J) is at
`/media/NG/hs-routing-2026-12-04/literature-review/REPORT.md`.

## v183: the whole board, not just the high-speed groups (7-11 Dec)

Bench as v182 (`/media/NG/hs-routing-2026-12-04/routebench`), now scoring the whole board with the pipeline's own
router step (`autoroute_board`): KiCad DRC unconnected items by kind, DRC errors, high-speed nets connected
(islands, not copper length: v182's "routed" counted a net with copper as routed, and 65/75 was really ~50).
FreeRouting is not deterministic: identical runs differ by up to 5 unconnected items, so every claim below rests on
two or three runs.

**Decisions taken with the user:** JLC 1080C 6-layer stackup first, then 10 layers when 6 stalled; In4 (In5 on 10
layers) a split power plane; decoupling caps, passives and ESD arrays may move or rotate; UD1 may slide; DQ bits may
swap within a byte; GND/power vias may be shared.

**Changes:**
- Connectivity by islands (`hsroute.islands`), completion mode joins every reachable piece of every net.
- Impedance to the real planes (asymmetric stripline), `plane_taps` (pad-to-plane vias), `stitch_pours`.
- FreeRouting DSN fixes (via padstacks inflated for the hole rule, smd-smd clearance, no neck-down, real via size and
  drill restored after import, strip only what FreeRouting added).
- `decap.py` + gate `board.decoupling` + `rea-hw place-decaps`: caps next to their rail's balls, placed by the
  router step after hs-route (before it they cost 2 DDR nets).
- Power rails joined before FreeRouting; fine-pitch power pins escape straight out of their package.
- Diagnosis names the copper round the stuck piece itself (either end), not vias from across the board.
- `routing.escape` reports layer headroom and warns when the SoC escape leaves no layer for the memory lanes.
- 10-layer boards: JLC profile, scaffold stack (S G S S G P S S G S); the plan escapes one ring on top when two
  inner layers are spare; serial pairs may use the command-bus inner layer.
- `placefix.py` + `rea-hw place-fix`: ESD arrays face their connectors, passives leave fine-pitch ICs' escape zones.
- hs-route recovery: via flip for walled lane bits (no gain measured), last resort routes a still-failing lane bit on
  every signal layer (DQ20/21/29: connected, 1-2 extra vias, delay to match).
- Measured and kept opt-in: rip-up of FreeRouting copper (`ripup_rest`), reserved breakout exits, surface stubs,
  fine-pitch signal escapes, router-driven DQ bit swap, channel-only routing in ball fields.

**Bench** (tau-zero; unconnected items / high-speed nets connected; DRC errors 0 throughout):

| Variant | unconnected (signal/power) | HS |
|---|---|---|
| 6 layers, 7 Dec (auto5) | 93 (64/25) | 62/75 |
| 6 layers, caps after hs-route + power first (x2) | 76-81 (66-70/6-10) | 62/75 |
| 6 layers, rip-up / reserved exits / 4-30 FreeRouting passes | 80-97 | 62/75 |
| 10 layers (x2) | 40-44 (36/2-6) | 70/75 |
| 10 layers, ring-2 vias + serial pairs on In7 (x2) | 24-31 (21-27/1) | 70/75 |
| **10 layers, + place-fix + last resort (x2)** | **26-28 (24-25/0)** | **73/75** |

Antmicro's testbed: 27/30 throughout (its 5 DRC errors are in Antmicro's file). Still open on tau-zero: USB3 (the
Wi-Fi chip antenna sits between the USB-C connector and its ESD array) and ~24 signal links at the PMIC, the 40-pin
header, the SPI flash and the Ethernet ESD parts.

**14 Dec.** ESD placement now test-routes the pairs it protects: a spot is accepted only where hs-route's pair router
gets each pair through the corner (the pads within 6 mm, at most 40 spots, 3 min on tau-zero). The 11 Dec move had
turned ED15 to face J1 and parked it 0.17 mm from the antenna's GND pad, boxing USB3_DP's pin in on four sides; now
ED15 moves 0.2 mm and USB3 dives at J1, runs coupled on In7 and comes up at ED15.

| Variant (x2) | unconnected | HS |
|---|---|---|
| 11 Dec best (place-fix + last resort) | 26-28 | 73/75 |
| **ESD pair trial** | **21 / 21** (signal 19) | **75/75** |
| + routing crowded pins' nets before FreeRouting (`REA_CRITICAL_FIRST`) | 47-49 (power 9-10) | 73/75 |
| no FreeRouting, completion only (`REA_FREEROUTING=0`) | 62 / 62, 2x faster | 73/75 |
| + Ethernet pairs routed as pairs first (`REA_LOOSE_PAIRS`) | 28-40 (power 4-8) | 75/75 |

PathFinder for what completion leaves (`REA_NEGOTIATE`, `hsroute.negotiate_open`): movable nets' copper passable
at a present cost (doubling per round) x (1 + history); conflicting nets re-route; a monotonic merge keeps only routes
that collide with nothing; DRC rolls back offenders. Completion-only board: 62 -> 38 unconnected. FreeRouting board
(21): no gain in 6 rounds (40 nets still in conflict; pure-Python A* is too slow for the 20-30 rounds PathFinder
usually needs). Bugs found on the way: soft nets hid their pads and dog-bones, through vias crossed soft tracks on other
layers at no cost, string pulling cut across soft copper, and conflict tests at exactly the clearance flagged legal
neighbours.

Still open (21): Ethernet TX (J1/ED16, walled in by fixed copper), the PMIC's GPO/IRQ/RESET/RTCLDO pins, U1
outer-ring balls whose nets go only to bottom-side parts (RESET, PF2), 1-3 GND pour islands. Measured worse and opt-in: `REA_DOWN_VIAS` (those balls take
their via at fan-out; 27-31, the extra outer-ring vias take the SDIO/UART channels), with `REA_FINE_ESCAPE` 27-29.

**14-15 Dec, the agent loop.** Where time went: FreeRouting always runs to its cap (2 min -> 61 unconnected, 10 ->
47, 43 -> 21-29, +-8 run to run); eight copies at once starve each other (30-31). The agent's tools run in seconds to
minutes instead: a greedy loop (`why-open` -> one `join` per open net, 30-45 in parallel, keep the best, stack the
rest) on the 21-unconnected board:

| Step | unconnected (DRC errors 0, HS 75/75) |
|---|---|
| start (best pipeline board) | 21 |
| signal nets as movers only (35 joins) | 21: every chain needed a net that had nowhere to go |
| **+ power rails' tracks as movers** (taps stay) | **19, then 17** (EPHY_TXN, DXLDO_OUT, a GND island) |
| all 16 open nets negotiated at once | 17: 46-50 nets in conflict by round 6, no convergence |

Tools added for the agent: `why-open` names the power rails near a stuck net, `join --may-move 'auto,<rails>'`;
`move-part` (one named part to the nearest legal spot toward a point; stranded copper goes); "walled in" names the
side with less free room (it blamed CP12 for Net-(U2-GPO), the agent moved CP12, the PMIC pin was the enclosed side);
negotiation may put a via over movable copper (before, no via site in the corner was free of some movable track);
`join` is kept only if KiCad's DRC unconnected drops (a kept SPI1_MOSI join took it 17 -> 18: a mover's DRC rollback
left it open and the new tracks split the F.Cu GND fill). HDI: `via-shorten` turns through vias that use only layers
near one surface into blind vias (F.Cu-In1/In2, In7/In8-B.Cu): 96 on tau-zero (56 in the PMIC/SoC corner, where 412 of
471 vias did not need every layer), DRC clean; hole clearance is now per layer (a blind via's drill stops at its span);
`join --hdi` lets new vias be blind where no through via fits.

**15 Dec, HDI.** Agent loop on the 17-board after `via-shorten` (96 blind): plain `join --hdi` closed PF2, AP_RESET_N,
TYPEC2_CC2, USB1_VBUS and SDC0_CLK one after another -> **12**, DRC 0, high-speed nets as the pipeline left them (a
trial harness without the workspace had let one join move DDR_DQ15, 4 vias; repaired). Pipeline A/B, one FreeRouting
run (40 min, a busy machine: 226 unrouted) and completion twice from the same board: plain **36**, `REA_HDI=1` (105 vias
shortened, completion's new vias may be blind) **21**; completion routed 30 instead of 22.

### 15 Dec, morning: the last four nets (LRADC, RESET, GPO, PMU_IRQ_N)

Board lp9/B00 (4 open, 0 errors, HDI 3+N+3 with core vias). Each fix below was found by reading why the previous
attempt failed; each is in the agent's `join` now.

| Step | What was wrong | Fix | Result |
|---|---|---|---|
| via-in-pad | through vias only, every layer checked, pad centre only | blind spans first (shallowest that reaches a routed layer), only crossed layers checked, any spot in the pad | 8/8 end pads take a via (0.25/0.15) |
| negotiation, round 1 | soft mode offered through sites over movable copper, blind/core only where clear; core bit 16 masked out | soft blind/core bits 32/64/128 in both A*s | GPO: 0 of 1 routed -> 1 of 1 |
| negotiation, cascade | `_crossed` treated every via as through; 205 vias are blind/buried | conflicts by the layers a via spans | 6 -> 28 -> 66 -> 78 nets became 10 -> 14 -> 8 -> 4 -> 2 -> 0 |
| merge | a converged board was re-merged onto the old one; movers hit their own old copper | keep a converged board as is | target joins 1 -> 0 on all four |
| DRC rollback | rolled-back nets lost their copper (+1V8 in pieces, unconnected 4 -> 30); restoring old copper collided with new routes | re-route the flagged net alone first (one WL_BT_ANT via 0.077 mm from a pad); restore old copper only as fallback | |
| GND split | the new track cut an F.Cu/B.Cu GND pour; repair by `join GND` re-routed 18 nets and lost it | `openfix.stitch`: one blind via per cut-off piece into the GND plane | RESET 4 -> 3, GPO 4 -> 3, 0 errors |

### 15 Dec, afternoon: 0 unconnected, 0 DRC errors, high-speed untouched

Final board: `/media/NG/hs-routing-2026-12-04/r3/DONE_j01/b.kicad_pcb` (from lp9/B00: RESET, GPO, then LRADC, then
PMU_IRQ_N; each a `join --hdi --may-move auto,<rails> [--keep-nets ...]`, then `tidy`). KiCad DRC (zones refilled):
0 unconnected, 0 errors. All 75 HS nets identical to the start board; route-quality the same 39 findings; 0 dangling
tracks. Warnings up: dangling vias 14 -> 17, same-net hole-to-hole 6 -> 13, co-located holes 1 -> 4 (stacked
blind/core vias). Electrical gates: kicad.drc FAIL -> WARN; every other failing gate failed the same way before (DDR
length/impedance, lanes off their main layer, stackup, schematic plan, models).

What else it took, each now in `join`:
- clean rounds checked at 97 % of the clearance (0.077 / 0.083 mm gaps against 0.09 passed the 80 % check)
- movers left open after convergence get the final plain try; the log names the nets still open and the nets in
  conflict
- `--keep-nets`: the agent's "these stay" (PMU_IRQ_N pushed DDR_ODT0, LRADC pushed +5V and WL_REG_ON)
- repair order after a change that closes the target but opens another net: `bridge` (short same-layer gaps; its ends
  on a pad now go to the pad centre), then `stitch`, then a repair join
- `tidy`: duplicate vias and the stubs KiCad calls dangling (KiCad decides; a geometric check opened 2 nets)
- a missing `--workspace` is an error. A reboot emptied /tmp; joins after it saw no high-speed groups and re-routed 7
  DDR nets (that board was discarded and the steps redone from the last clean board)

Open: the router itself left a 0.083 mm gap at a fixed GND via (EPHY_TXN, not grid rounding: a larger margin did not
change it); the DDR gate switches from delay to length checks on a board with blind vias; LRADC changes layer 5 times.

## v184: the review gates: what a first human review of tau-zero found, checked by machine (16 Dec)

A hardware engineer's five-minute review of the published tau-zero board (github.com/CopperPilot/tau-zero-rpi-clone)
raised four points: too many via types, "several unrouted nets", no proper DDR clock pair / impedance control, and
decoupling caps not laid out to standard practice. Checked against the board:

- **Unrouted nets:** the routing was complete, but the saved board carried zone fills from before a cleanup pass. Opened
  in KiCad it showed 15 unconnected items and 723 clearance errors, and the Gerbers were plotted from those fills
  (copper shorts). Every DRC we ran used `--refill-zones`, and `fab` plotted whatever fills the file held.
- **Via types:** eight drill spans (through; F.Cu to In1/In2/In3; In6/In7/In8 to B.Cu; buried In3-In6), three of them
  mechanical blind holes through two or three dielectrics. No gate looked at spans.
- **DDR pairs / impedance:** the pairs were routed coupled, but at the 0.09 mm default width (98-109 ohm against 90);
  the net classes had been solved on In1 (a GND plane). The CK "skew 11.4 mm" the gates reported was the two
  branches of a tree measured as one net.
- **Decoupling:** 44 of 65 cap GND pads had no GND via within 1 mm; the DRAM's 1.8 V caps sat 5.9 and 31 mm away.
- And the board had been published by hand while its own gates said FAIL (board.ddr 115 errors).

**Changes:**
- `kicad.drc` also checks the board as saved; fills that differ from a refill are an error. `fab` refills and saves
  before plotting (`kicad.refill_zones`); `fab.package` plots a refilled copy and compares every copper layer with the
  zip.
- `board.via_structure` (new): the spec declares the build (`fab.hdi`: none, 1+N+1, 2+N+2, 3+N+3; `fab.buried_core`);
  every via must be one of its spans, laser vias within the fab's drill, pad and dielectric limits
  (`fab_profiles/jlcpcb.yaml` `hdi:`), through vias within the aspect ratio; more than two through-via sizes warn.
- `board.decoupling`: a high-frequency cap (<= 1 uF) more than 3 mm from its rail's ball is an error (bulk: 12 mm);
  each pad needs a via of its net reaching a zone of that net within 0.7 mm; every BGA rail wants one cap per 8 balls
  within 5 mm. `place-decaps` may use a rail ball as the way in (a rail with no pour and no vias had nowhere to go).
- `rea-hw release-check <ws> --publish-dir <dir>` (new): electrical + package gates pass, and the published board and
  fab files are byte-for-byte the checked ones. `opensource` refuses failing gates (`--allow-failing` to override).
- DDR lengths along the copper: `gates.ddr.paths` measures SoC ball to each DRAM ball (T junctions, vias in pads);
  P/N skew per branch; a via per end; `board.high_speed` uses the same path lengths for branched nets. The spec's
  impedance targets (with a source) override Rockchip's 40 ohm default.
- Net classes: solved on signal layers only (not "power" planes), the narrowest track accepted when within 5% of the
  target, pair gaps at least clearance + 0.02 mm (USB pairs at exactly 0.09 mm failed DRC at the router's bends),
  tightest coupling within tolerance. `hispeed.IMPEDANCE_TOL` 15% -> 10%.
- Routing tools: `hsroute.POINT_FILTER` (route one branch of a tree on its own layer; tau-zero's CA/CK split by
  channel, In7 and In6: 24/24 branches routed in a minute), `WAYPOINTS`, `CORRIDOR`, `reroute_copper`;
  `lengthroute.reroute_to` (length-targeted re-route through a waypoint); `rea-hw return-vias` (a GND via within
  0.635 mm of every DDR signal via, also run by the pipeline's router step, DRC-checked).
- `tune`: BGA keepouts per layer (balls are copper on their own outer layer only); coupled pair serpentines
  (`place_pair`, bump inside bump, gap kept, both halves +2*amp per bump); a pair's halves roll back together.

**Measured** (the published board, rea `main` vs this branch, electrical + package gates):

| Gate | main | v184 |
|---|---|---|
| kicad.drc (stale fills) | WARN | FAIL: 15 unconnected / 724 errors as saved |
| fab.package (Gerbers from stale fills) | PASS | FAIL: 6 copper layers differ |
| board.via_structure (8 spans) | not checked | FAIL: 7 spans outside the declared build |
| board.decoupling | FAIL: 5 | FAIL: 47 (40 pads without a via, 1 rail short of caps) |
| board.high_speed | 25 errors | 19 (the false 11.4 mm CK skew gone) |
| board.ddr | 115 | 62 (tree paths, spec impedance, per-end via limit) |

After `rea-hw fab` with the refill, `kicad.drc` and `fab.package` pass on the same board. Tuning on a re-routed
board (`tune`, tau-zero run H): DDR errors 47 -> 38; with per-layer keepouts the dry run fits 11 nets instead of 6 and
calls 15 nets "no room" instead of 25.

**Still open (tau-zero):** DDR length matching to Rockchip's PTH table (+-16 ps): 87-90% of every DDR route runs
inside a ball field (SoC and DRAM 2 mm apart); the natural in-lane spread is 25-37 ps; reference pairs have little
room even for coupled bumps.

## v185: Tau Zero LPDDR4 timing profile, 1+N+1 routing experiment, courtyards and HDI cost (16–17 Dec)

The v184 review gates said what was wrong with the published tau-zero board; v185 is what it took to re-route it to
them (user decisions, 16 Dec: re-placement allowed between SoC and DRAM; TI AM62x LPDDR4 as the rule set; 1st-order
HDI, one laser microvia type F.Cu-In1 / In8-B.Cu for GND only).

**Changes:**
- `gates/ddr.py`: select `ti-am62x` with `electrical.ddr_rules`. Checks include CK and DQS pair skew, clock ordering,
  the asymmetric DQ timing window, via-count consistency and a spacing screen. Coupled P/N spacing is checked by
  differential impedance. The spacing screen measures the total length below nominal spacing. It does not locate
  the endpoint exception or replace package-delay and signal-integrity analysis. TI SPRAD06C is a board-level
  benchmark for this H616 experiment. The Rockchip default still applies when the field is omitted.
- `routing.py`: fan-out vias of balls beside an internal gap go into the gap; with `REA_HDI_GND=1` GND balls and GND
  pads take a laser microvia to the plane under them (`gnd_microvias`), so a GND tap blocks no inner layer.
- `route.py`: microvias survive the FreeRouting session import; return vias are kept only if DRC is no worse.
- `decap.py`: caps placed on same-net vias (via in pad, filled and capped); bulk caps searched wider.
- `tune.py`: the pair serpentine can correct P/N skew. For an asymmetric timing profile, match the strobe halves
  and add DQ copper only to reach the lower edge of the allowed window.
- `gates/fabrication.py`: `board.courtyards` (new, warning): a footprint with pads outside its courtyard. Courtyard DRC
  and every placement move trust the courtyard; on tau-zero 36 LCSC-converted footprints drew it round the body only
  (AP6256 pads 0.64 mm out, SOT-23-6 0.88 mm), and moving U6 put its pads 0.03 mm from a USB-C pad with courtyards
  clear. A warning for now: enclosing the pads would make about 42 courtyard overlaps on this board.
- `quote.py` / `kicad.py`: any blind, buried or micro via makes the board HDI in the quote (`Board.partial_vias`). The
  published tau-zero board (351 mechanical blind/buried vias, 0.15 mm drills) was quoted as plain 10-layer FR-4:
  $154 for the boards instead of $229 (HDI, quoted by JLCPCB only after review).
- `gates/electrical.py`: `kicad.rules` accepts laser drills when the spec declares HDI.

**Measured on saved, refilled Tau Zero boards (same v185 checks and TI-based timing profile):**

| | Published routing (Tau Zero PR #1) | HDI reroute before tuning | HDI reroute after v185 tuning |
|---|---:|---:|---:|
| DRC errors / unconnected as saved | 0 / 0 | 0 / 34 | 0 / 34 |
| Drill spans | 8 | 3 | 3 |
| `board.ddr` errors | 19 | 25 | 22 |
| `board.high_speed` errors | 19 | 6 | 4 |
| `board.decoupling` errors | 45 | 17 | 17 |
| `board.route_quality` errors | 24 | 45 | 44 |
| Failing gates | 9 | 6 | 6 |

On the same HDI input, `tune --nets 'DDR_DQS*,DDR_CK_*' --no-straighten` improved DQS1 skew from 3.80 ps
to 0.00 ps (rounded), versus 0.35 ps with v184. Its shorter leg gained 0.55 mm with v185 versus 0.60 mm with
v184. The gate counts are identical on the two tuned copies. DQS0 still has 7.95 ps of skew. Its long run is
bounded by DM0, the other half of the pair and ground copper.

All 75 high-speed nets connect on the re-route, but 34 other connections around the SoC's left side do not (Wi-Fi
SDIO, PMIC, Ethernet PHY to the FPC, SPI/UART to the header). Tried and measured worse, so not kept: corridors (48/75
high-speed nets), MILP breakout (62/75), joint PathFinder (stagnates at 66-72 conflicts), a 90-minute FreeRouting pass
(37 open), moving the VBUS limiter U6 and its divider beside the fuse they feed (42 open after the join loop) and a
through-via-only build of the same placement (52 after routing, 45 after six join rounds). The re-route is not
published (the v184 release guard holds it).

**Still open:** 34 connections remain after tuning. The 12 mm Wi-Fi module and the FPC connector constrain SoC
escape on its left. The geometry and DDR gates still report uneven via counts, layer changes and close runs.

## v186: remove unused vias on connected signal nets (17 Dec)

The Tau Zero HDI candidate retained plated through vias at abandoned layer transitions. KiCad reported them as
dangling. They occupied routing space and contributed to the measured via-count violations.

`rea-hw tidy` now offers to remove dangling signal vias on already connected nets, using KiCad's refilled DRC
report. It preserves open-net escapes and power, ground and zone taps. The via edit is rolled back if a DRC error
appears or any net gains a missing connection. Compare missing connections by net counts because KiCad can choose
a different endpoint within the same copper island after a nearby edit. The DRC gate points the agent to the dry
run before the cleanup.

**Measured:** identical v185 HDI candidate, same `tidy` command, then refill, save and run the v186 electrical and
package checks on both copies.

| Check | v185 tidy | v186 tidy |
|---|---:|---:|
| Unused signal vias removed | 0 | 13 |
| Dangling track stubs removed | 4 | 10 |
| KiCad DRC warnings | 409 | 393 |
| KiCad DRC errors / unconnected items as saved | 0 / 34 | 0 / 34 |
| `board.ddr` errors | 22 | 17 |
| `board.route_quality` errors | 44 | 40 |
| `board.high_speed` errors | 4 | 4 |

DQ20 went from three vias to two while its same-layer copper stayed connected. The via-count spread in byte 2
still fails. Focused join retries for U2 GPO and RTCLDO and U6 feedback were reverted after independent KiCad
connectivity checks or the router's conflict check. The open Ethernet RX nets are blocked by HDMI lane 2 and
were absent from the prototype's high-speed groups. The board remains behind the release checks.

## v187: repair isolated surface ground on declared HDI stack-ups (17 Dec)

Tau Zero had a top-layer GND pour island by HDMI1. The through-via stitcher found no clear site on the entire
stack. The adjacent In1.Cu plane is available immediately below the island.

`rea-hw stitch-ground` and the autorouter's finishing step can now use the existing 0.25 mm / 0.10 mm ground
microvia on a declared HDI stack-up. Search the overlap of the refilled surface island and the refilled adjacent
ground plane. Keep a stitch only if KiCad DRC reports fewer ground opens, no new design-rule errors and no
increase in missing connections on any net. Check after each trial so one useful stitch does not justify extra
vias. Refill and save before plotting fab data.

**Measured:** on the same v186 prototype, the through-via stitcher placed zero vias. The new command placed one
F.Cu–In1.Cu ground microvia at (159.75, 97.00) mm. Fresh and saved DRC agree at 0 errors and 33 opens, down from
34. Drill spans stay at 3. DDR findings stay at 17, route geometry findings at 40 and high-speed findings at 4.
The EPHY receivers remain blocked near their SoC escape. Moving the VBUS feedback divider closed the net in one
trial but introduced three footprint courtyard errors. Neither experiment changes the release candidate.

## v188: verify routed-net completion against KiCad (17 Dec)

An early Tau Zero Ethernet trial kept the existing HDMI lane and routed TX before low-speed completion.
KiCad unconnected items dropped from 349 to 346, with zero DRC errors throughout. TXP was fully connected,
but TXN still needed its branch to ED16 pad 4. The previous route report called both nets routed because each
had new copper. The new report counts one routed net and one partial net with one open connection.
The partial copper stays available for the next agent turn, with a named net to pass to `why-open`.

The result uses the same refilled KiCad DRC report as copper validation and reruns that check if copper was
rolled back. Completion and loose-pair summaries expose the partial count. This changes reporting only:
the before/after trial has the same traces and KiCad results.

A second early trial moved HDMI lane 2 out of the way. The router produced copper for both Ethernet pairs and
HDMI, but KiCad showed four Ethernet opens plus seven new HDMI opens. The total rose to 352. Both early
trials are planning evidence; the 33-open v187 HDI candidate remains the best whole-board result.

## v189 — Opposite-face pad branches (17 December 2026)

Tau Zero, r5 v187 HDI whole board, KiCad 10.0.4. With all existing copper fixed, run
`rea-hw pad-bridge board.kicad_pcb ED16.2 J1.9 --size .38 --drill .15 --width .1 --max-seconds 40`.
A filled and capped through via under ED16 and a straight 0.89 mm F.Cu segment reach J1.9.
RX+ drops from two opens to one (partial, U1 still open). The equivalent 0.32 mm pad-edge trial
took the board from 33 to 32 opens, zero errors saved and refilled, 393 warnings, same three spans,
17 DDR, four high-speed, 40 geometry and 17 decoupling errors. No pair timing claim.
The same command on ED16.4 J1.11 after RX+ would short TX+, LINEOUTL and AP_WAKE_BT
and violate WL_REG_ON clearance. The trial is discarded. The tool edits a copy, checks the
refill and saved connectivity, and only replaces the original after a verified improvement.
This requires fabrication with via filling and capping. It does not plan a differential trunk.

## v190 — Plan both DDR legs together (17 December 2026)

The single-leg tuner found no room along Tau Zero DQS0+ between DM0 and DQS0−.
Use `rea-hw pair-trial board.kicad_pcb plan.json --max-seconds 45` with a list of
`{"net":"...","layer":"In6.Cu","width":0.09,"before":[[x,y],...],"after":[[x,y],...]}`
entries in mm. The chain endpoints, layer and width are fixed. An unmatched chain fails closed.
The new paths must be octilinear. Test on a copy, compare KiCad opens by net at refill and reload,
require zero errors and a smaller board delay difference. Review geometry and references separately.

On the 32-open Tau Zero v189 experiment we removed a 0.953 mm detour from N at the SoC
and added 0.646 mm to P at the DRAM. P/N skew fell from 11.131 to 0.067 ps.
Saved and refilled DRC stayed at zero errors, 32 opens. DDR errors 17 to 16, high-speed
4 to 3, geometry unchanged at 40. Core and tuning tests 267 passed, one skipped.
The correction is near a via, P proximity falls, and the pair still crosses a split reference.
This is a board-model improvement only. The matched plan is recorded in the Tau Zero review.

## v191 — Check drill contents and every fabrication layer (17 December 2026)

The v190 package check compared ten copper plots and checked only that a drill file
existed outside the ZIP. Regenerate the complete plot set from a freshly filled copy
and compare the archive, preserving Excellon tool tables, spans, plating and positions,
and Gerber file functions, polarity and drawing commands. Ignore timestamps, generator
headers and job metadata. A failed refill or export blocks the check.

The local Tau Zero hold package passed on all 17 Gerbers and four Excellon files in
7.18 seconds. Changing only the front-to-In1 drill tool from 0.100 to 0.150 mm in a
copy of the ZIP failed on exactly that file. The unchanged board still has 32 opens.
Plot agreement is independent of design readiness. Core and tuning tests 268 passed, one skipped.

## v192 — Refine capacitor positions after routing (17 December 2026)

Use `rea-hw place-decaps board.kicad_pcb --offsets offsets.json --max-seconds 60` with
a JSON map of audited capacitor references to relative [dx, dy] shifts in mm.
Moves preserve face and rotation and do not rip tracks or vias. Accept only if
both saved and refilled DRC have zero errors, per-net open counts stay fixed,
the same capacitors remain audited, no new ball distance fails and the set of
pads missing nearby plane vias strictly shrinks. A failed trial leaves the original.

Tau Zero after the CD8 and ODT1 edit: nine 0.025–0.145 mm translations reduced
decoupling errors from 16 to seven. A direct shift of CS12 toward its rail via
violated hole clearance. Moving it 0.12 mm left and 0.08 mm up cleared both holes.
An initial ten-cap plan also had courtyard conflicts. The selected plan reproduced
the independently edited PCB byte for byte. Still 31 opens, zero errors and 386
warnings saved and refilled. This measures proximity, not power integrity.
Core and tuning tests 269 passed, one skipped.

## v193 — Same-net assembly conflicts and stale placements (17 December 2026)

The held 31-open Tau Zero package matched all machine plots yet its actual assembly
lands overlapped at R49/U4 on both pins and at ANT1/J1. All three were on common
nets, so KiCad's zero electrical errors did not flag them. Check intersecting SMD
pad polygons between distinct populated parts on the same side, including same-net
pairs. Report approximate intersected area for review. This is a land check, not
a substitute for body, mating or paste inspection. Compare generated placement
coordinates, rotation, side, reference counts and BOM part numbers with the board.

The 30-open checkpoint moves R49 and restores ED11 power. Overlapping pairs fall
from three to one. ANT1.3 still overlaps J1.26 by 1.4175 mm². The new gate blocks
both packages despite exact Gerber and drill matches. The 30-open CPL and BOM have
zero placement discrepancies. Core and tuning tests 271 passed, one skipped.

## v194 — Reject connectivity gains that introduce DRC errors (17 December 2026)

Matched Tau Zero completion passes, no FreeRouting, unchanged stack, 550 seconds
for completion and 950 seconds overall. The control started after Ethernet TX
and ended at 66 opens, 0 errors in 801 s. Prioritizing Bluetooth, Wi-Fi and header
escape in either order first improved the early count from 345 to 338. Completing
the Wi-Fi-first board ended at 75 opens and a DRAM rail to GND via hole-clearance
error in 846 s. The old allowance of five new errors kept the latter on the trial copy.

Replay of both outputs through the new decision path, using the captured copper
instead of repeating the search and running KiCad again, kept the control as partial
and rejected the regression byte for byte. Save fills before acceptance, copy custom
DRC rules, require saved and refilled counts to agree, and keep a strict improvement
without raising either count. Return remaining endpoints and DRC items for each
attempt. Neither early run beats the independent 30-open whole board.
Core and tuning tests 272 passed, one skipped.

## v195 — Plan clearance for an offset via in a pad (17 December 2026)

From the 30-open Tau Zero r6 HOLD-FINAL checkpoint, board SHA256
8cf8ea29da4a0bcc13bc3b39308f9d276ee835eb7ebd2e39a3790c78b9d893e2, run
`rea-hw pad-bridge board.kicad_pcb ED16.4 J1.11 --via-xy 119.43 104.20 --size .25 --drill .15 --width .09 --max-seconds 45 --plan examples/tau-ed16-bridge.json`
on an experimental copy with its project files. The centre attempt in v189 conflicted
with TX+, AP_WAKE_BT, LINEOUTL and WL_REG_ON. Reuse the TX+ tee once, shift AP_WAKE_BT
on In2 and jog LINEOUTL on In3 past PH10_IR_RX. The named plan replaces four segments
with eleven. All other existing copper stays fixed. An off-pad centre or stale plan fails closed.

KiCad 10.0.4 reports 30 → 29 opens, 0 errors, 385 warnings, zero schematic parity
differences both saved and refilled. EPHY_TXN drops from two opens to one. ED16.4 reaches
J1.11 with a 0.690 mm front trace and one extra filled/capped through via (837 → 838 vias,
unchanged three spans). U1.A20 still needs the trunk. TX+ grows 0.090 mm, AP_WAKE_BT
0.290 mm and LINEOUTL 0.111 mm. No timing or pair coupling conclusion for an open pair.
The antenna collision is independent and the fabrication hold remains in force.

## v196 — Slide an escape via and verify one planned path (17 December 2026)

From the Tau Zero v195 29-open replay (SHA256
101eeeb0fbf037e829b63a012587c955ee41ec575a099bf1f54bd4311590a285) run
`rea-hw path-trial board.kicad_pcb examples/tau-u2-power.json --max-seconds 45`.
The plan selects one net and one layer and may slide one through via toward the
fixed end of its only attached track. Keep the original diameter, drill and width.
Use a temporary board and the pad-bridge checks for per-net connectivity and KiCad
errors after refill and reload. A failed trial never replaces the input.

U2.20 reaches the existing +5 V feed with 2.553 mm of 0.18 mm F.Cu. The +0V9_VDD_CPU
via moves 0.207 mm toward U2.1. A 0.20 mm trial with the CPU via farther right hit
CP6, moving LX3 left hit U60 and shifting LX3 down hit PWRON. Those edits were discarded.
The accepted geometry takes +5 V from one open to complete, board 29 → 28 opens,
385 → 383 warnings, zero errors and no parity differences saved or refilled.
838 vias, same three spans. This verifies connectivity only. Check input current,
voltage drop, heating and the PMIC switching loop before fabrication.

## v197 — Enforce populated assembly sides (17 December 2026)

Tau Zero requires top-only assembly. Replay the held X.FL board 6446916f and its
unchanged BOM and CPL with `rea-hw gates workspace --only fab.package --offline --json`.
The previous gate passed even when fab.assembly_sides was [top]. Matching the CPL
to the PCB did not catch the wrong assembly process. Count populated BOM footprints
by side on the PCB and report each disallowed reference in metrics. DNP and excluded
parts do not count. With [top] the gate now fails for 145 bottom parts out of 176.
The [top, bottom] control still passes. No change to copper, process or plots.

## v198 · Require live JLCPCB and LCSC inventory for a specified assembly lot

On 17 December 2026 the default sourcing check passed the Tau Zero r7 X.FL
schematic. With fab.jlc_lcsc_stock_boards set to 5, a fresh check of 59 codes
and 880 placements rejected C1525 and C23733 (zero retail stock) and C98348
and C98350 (unverified retail stock). A schematic trial with C71629, C335105,
C435392 and C412888 respectively passed with 58 codes because L2 already used
C412888. The counts in parts.json are independent and count each reference
once across symbol units. The setting replaces the default stock heuristic
with the exact lot requirement before attrition. Both inventories must pass.
Inventory can change between reads. This does not validate electrical
substitution, reserve parts or confirm assembly acceptance.

## v199 · Check KiCad connectivity when its DRC listing stops at 499

On the Tau Zero compact radio trial KiCad 10.0.4 emitted 499 missing connections
both before and after routing. The KiCad connectivity graph counted 806 before
routing. At 0 degrees the old router reported six complete SDIO nets. The graph
found 796 opens and five complete nets. U60.H7 remained apart from RW3.1 and
U1.B5 on D1. The 270 degree control had 795 opens and all six complete. The
earlier top-only placement without radio lands had 771 opens.

For hs-route verification with at least 499 rows, refill in a separate KiCad
Python process and group pads and tracks by physical connectivity. Report
separated components and the full board count. If the helper is unavailable,
list unverified nets separately. Smaller reports retain the fast CLI path.
This does not change the general DRC listing or route copper. The routed r7
control with zones still measured 28 opens through the helper.

## v200 · Attach branches to the copper after straightening

The router used the original A* cells for a branch even after simplifying and
snapping the earlier route. On Tau Zero, U60.H7 stopped 0.867 mm from the D1
trunk centreline. Use the emitted segments for subsequent branch starts, and
retain via endpoints. Test with the same input per orientation, SDIO and both
sides of the series clock resistor, F.Cu/In2.Cu/In3.Cu, 0.025 mm grid, 45 s
router budget and two fixed 0.25/0.15 mm via escapes at K6 and L6.

| U60 | Complete nets before → after | Total track mm | Vias |
|---|---|---|---|
| 0° | 6 → 7 | 114.042 → 114.088 | 16 |
| 90° | 6 → 7 | 127.359 → 128.154 | 13 |
| 180° | 5 → 7 | 113.324 → 114.709 | 15 |
| 270° | 5 → 7 | 102.472 → 104.628 | 15 |

At 270° KiCad counted 793 → 791 opens and verified D1 and D3. Saved and
refilled checks both gave zero other errors, 143 → 141 warnings. The test
contains no zones. Reference continuity, timing, assembly and RF remain open.
All four new router runs reported 2.2–2.6 seconds before verification.

## v201 · Honor explicit hs-route clearance regions

The hs-route CLI put --avoid into REA_AVOID, which high-speed jobs normally
ignore. The old ambient region logic also exempted an endpoint 0.19 mm
outside a reserved edge. Pass explicit rectangles to the router per run,
exempt pads centred inside the requested region, allow for trace width and
check final segments and via radii. Ambient defaults are unchanged.

For the Tau Zero 2.4 GHz radio trial, route RF_LINE on F.Cu with a 0.0125 mm
grid and a 25 second budget. The requested rectangle was 145.45,90 to
150.55,93.06 mm. Against the 5 × 3 mm antenna clearance at 145.5,90, the
unconstrained 0.108 mm feed intruded by 0.09402 mm². The constrained route
cleared by 0.10156 mm, length 35.9337 → 36.0801 mm, no vias, verified by
KiCad. At 0.09 mm the intrusion changed from 0.07611 mm² to zero. This only
constrains the requested new tracks. Check pads, existing copper and zones
separately. No antenna tuning or impedance sign-off.

## v202 · Reuse identical vias when a route crosses an existing drill

The Tau Zero radio strap forced WL_WAKE_AP off its original In7 path. On the
same pre-route board, routing WL_GPIO2 and WL_WAKE_AP with a 40 s budget
and In7, In6, In3, In2 and F.Cu allowed produced a duplicate through drill
at (131.7098, 106.6543) mm. KiCad classified this as a warning.

Compare the proposed coordinate at writer precision with the existing
coordinate at full precision. Reuse only the same net, diameter, drill and
layer span. Keep distinct sites and conflicting geometry visible to DRC.
This also filters identical vias between branches of a single result.

Replay took 0.8 s. Via count fell from 554 to 553 and co-located hole
warnings from one to zero. Both runs had 787 segments, 1508.099 mm of
planar copper, 425 opens and zero other errors saved and after refill.
KiCad verified RW6.1 to U60.L5 and U1.A8 to U60.J6. The independent
DDR_CA1 spacing warning remains. Core and tuning tests passed 285 with
one skip.

## v203 · Isolate hs-route trials and bound a single pair

With the Tau Zero USB fanout checkpoint (404 opens), USB0 on six signal
layers took 77.3 s of routing despite a 75 s group-start cutoff. The old
cutoff leaves the current group and final checks running.

Use hs-route board.kicad_pcb --trial-dir try1 --nets 'USB0_D?' --max-seconds 6
to bound a separate process including KiCad inspection, search and final
connectivity. The directory must be new. Copy the project and rule files
beside the board. Publish only after the worker returns, including trial.json
with KiCad components before and after, rolls back, diagnoses and copper
deltas. On Linux the watchdog kills the worker process group on timeout.
The original incremental workflow remains available without --trial-dir.

The 6 s attempt exited 124 in 6.04 s wall time, identified all ten isolated
USB0 pins and left no trial directory. With 30 s on USB2 the same board
returned in 11.57 s, joining U1.K19 and K20 to ED15 and J1. Opens dropped
to 400, adding 18 segments, 57.4196 mm and zero vias. Both source hashes
matched. These are connectivity tests. Pair geometry remains under review.
Core and tuning tests passed 287 with one skip.

## v204 · Enforce the CLI layer list during escape and recovery

On Tau Zero's 379-open oscillator checkpoint an explicit In7.Cu-only
SPI0_CLK run searched F.Cu too, then recovered on In2.Cu. It returned
success with ten traces outside the permitted layer.

The CLI now constrains the search including pad escapes. It rejects unknown
layers and skips plan-based escape and all-layer recovery when the user
supplies --layers. Include F.Cu explicitly when a new top escape is needed.
Via spans are unchanged. Without the flag, plans retain their existing
fallback behavior.

With the same checkpoint and 25 s trial budget the In7 result now reports
the failed endpoint and adds no copper, preserving 379 opens. The allowed
In2 trial closes U1.B1 to U61.6 in 14.063 mm on ten segments, leaving
378 opens with no new vias. Both have zero other errors saved and after
refill. Core and tuning tests passed 288 with one skip.

## v205 · Local links between existing BGA vias

Tau Zero's compact 2.4 GHz checkpoint had 236 opens. On the same four signal layers
(In2, In3, In7, B.Cu), 50 second trial deadline and antenna reservation, the default
25 µm search joined none of DQ3, DQ10, DQ11 and DM1. A 0.65 mm pitch with 0.15 mm
drills, 0.20 mm hole clearance and 0.09 mm traces leaves only 10 µm for a trace center.

Use hs-route with --via-link, explicit --nets and --layers and a fresh --trial-dir.
This targets independent nets with two pads, a via on each and no tracks. Search
each common layer separately at 5 µm, round obstacles to the nearest cell and cap
the local window at six million cells. Compare length plus 0.15 mm per segment.
Keep copper locked, enforce explicit reservations and run KiCad verification.
The local search can miss wider detours. It does not tune delays or route pairs.

Four connections verified, 236 to 232 opens, 30 segments, 48.014 mm and zero
additional vias. Routing reported 4.5 seconds excluding KiCad. Saved and refilled
boards had zero other errors. Eight dangling-via warnings cleared. DQ10 reached
23.54 ps past its strobe on In7. Assigning it In2 first reduced that estimate to
9.64 ps. These board-only figures leave package timing and coupling unverified.
The regression exercises the narrow gap, a reserved wall and incompatible spans.

## v206 · Identify the populated SK hynix memory by its exact part number

On the 232-open Tau Zero compact trial the synchronized value and MPN both read
H9HCNNN8KUMLHR-NME. The [LCSC listing](https://www.lcsc.com/product-detail/C2912103.html)
identifies this as an 8 Gb, two-channel LPDDR4. The old detector found zero DRAM
packages and zero paths on either clock polarity, even though DDR net names
triggered the gate. The exact MPN now identifies UD1 and two loads per polarity.
Keep the module exclusion. Regression covers case, token boundaries and SoMs.

Same copper and TI AM62x benchmark before and after. The error count rose from 48
to 49 with one additional warning. J8/J9 differ by 3.99 ps, P8/P9 by 42.02 ps.
The former 22.35 ps difference between total copper delays missed the larger
branch error. The H616 package and actual SI remain unverified.

## v207 · Check JLCPCB placement gaps out to the solder lands

On the Tau Zero 201-open top-assembly probe, nominal body rectangles found 25
pairs below [JLCPCB's spacing recommendations](https://jlcpcb.com/help/article/minimum-spacing-for-smd-components).
Including copper lands found 38 across the same 159 classified footprints.
The minimum U3 to Q2 gap is 0.115 mm against 0.4 mm. U6 to R47 measures
0.150 mm against 1 mm. The earlier 232-open probe went from 21 to 40 flags.

The new board.smd_spacing gate reports each pair, side, gap and recommendation.
It warns on 35 unclassified SMD footprints on the current board, including
bare TP1. No result for these packages should be taken as clearance. Nominal
dimensions come from library names. Placement tolerances, exact bodies, mask
and paste still require review. No copper, BOM or process changes. Regression
covers rotation, lands beyond the body, exact-limit contact, DNP, opposite
sides, unclassified footprints and mixed package limits.

## v208 · Center existing routes and move adjacent bends together

Tau Zero after design PR 24. Snapping only the ends within 15 µm reduced
reported off-center warnings from 199 to 50 but increased segments more than
0.1° off a multiple of 45° from 43 to 115. Rejected. The initial joint pass
also worsened DQS0 skew from 6.901 to 6.927 ps. Keep it fixed.

Use hs-route --center-vias with explicit --nets, --layers, --trial-dir and
--max-seconds. The solver holds the vias fixed, fits shared bends on one
layer, and rejects moves over 42 µm. It skips ambiguous and overconstrained
chains and chains over 96 segments. A KiCad worker rejects locked or grouped
edits. The time budget covers connectivity, a fresh fill, saved DRC and
reporting. Review pair and electrical measurements before adopting the copy.

On the same probe, 109 selected nets across six signal layers took 12.45 s
of 45 s. Of 72 modified nets, 71 remained complete and one remained partial.
The board stayed at 200 opens with no other errors. Off-center warnings fell
from 199 reported (possibly capped) to 89 and the 0.1° count fell to 26.
The pass removed 11 redundant segments inside vias, retained all 822 vias,
and shortened total copper by 0.329 mm. DQS1 and DQS3 modeled skew fell from
0.205 and 0.297 ps to 0.040 and 0.091 ps. The DDR benchmark still fails with
47 errors and one warning. Tests cover joint bends, scopes, reserved regions,
ambiguity, span limits, redundant stubs and impossible fits.

## v209 · Keep short escape bends at centered vias

On the 153-open Tau Zero trial before shortening the ALDO1 branch, v208
discarded an all-signal-layer +1V8 centering pass. It treated a 40 µm In2
leg at CP2 as a redundant stub. That displaced the following diagonal toward
the UART0_TX_PH0 drill, leaving 0.0823 mm against a 0.09 mm requirement.

A vertex with a continuation and a neighbor at the via center now retains
its position. An isolated stub can still collapse. The same six-layer
trial with the antenna reserve took 12.37 s of a 45 s budget. It edited
56 segments, removed one and added 0.0038 mm without moving vias. Both
saved and refilled reports showed 84 off-center warnings, down from 98,
153 opens, unchanged +1V8 groups and zero other errors. The rail remains
partial. Tests cover traversal order, independent tail correction and a
removable stub. The board in Tau PR 28 also uses a shorter distribution
path, so these timing and edit counts apply to the controlled trial only.

## v210 · Identify both sides of a blocked connection

The Tau Zero USB host switch trial placed R45 at x 146.75, y 112.92.
In a 40 second replay on F, In2, In3, In6, In7 and B, v209 said U4#1
was walled in. The number was an island index. U4 pin 1 is VBUS.
The current-setting pin is U4 pin 3.

The replay now names R45.1 and U4.3 and reports 5,089 reachable grid
cells on the resistor side versus 568,498 on the switch side. This
identifies the smaller search region without attributing a cause to
the destination. Moving R45 was effective in the separate placement
experiment in Tau Zero PR 32. The counts depend on grid and layer
constraints. They cannot prove that a particular obstacle must move.

Both replays connected enable, left ISET open and went from 137 to
136 opens with zero other KiCad errors saved and refilled. Connectivity
and route selection are unchanged. Display at most four pad labels per
piece and three source pieces. Keep the island key for openfix and the
complete KiCad groups in trial.json. Core and tuning tests cover
multi-pad pieces and copper without pads.

## v211 · Start two-pad searches at the single-layer end

On the [Tau Zero power button probe](https://github.com/CopperPilot/tau-zero-rpi-clone/pull/39), first route PWM4_PI14 on F/In2/In7 at 0.01 mm resolution. From that same 59-open checkpoint, give PWM3_PI13 F/In2/In3/In6/In7/B, a 45 s trial cap and the antenna reserve (145.45,90) to (150.55,93.06). Keep all other copper fixed.

The header-first search exhausted the 3 million expansion budget and left DP40.7 and U1.E5 separate. Starting at the single-layer end connected them in 2.6 s of routing, 59 to 58 opens with 32 added tracks, 33.028 mm and five existing-size vias. KiCad reported zero errors before and after a fresh refill. A separately optimized layout in Tau Zero #40 uses a different PWM4 checkpoint and reaches 32.21 mm on PWM3. Keep those comparisons separate.

Restrict this preference to untouched single nets with two endpoints, one accessible point and a multi-layer terminal at one coordinate. Preserve waypoint order, filters, partial trees and follow routing. Direction can change the chosen path. The via count and uncovered return lengths still need review. Core and tune tests passed (295, one skipped).

## v212 · Include X2QFN in the assembly spacing screen

The [Tau Zero SPI probe](https://github.com/CopperPilot/tau-zero-rpi-clone/pull/49) uses X2QFN-12_L1.6-W1.6-P0.40-TL for the USB host controller. The letter-only prefix pattern skipped U7. Accept digits in the prefix while retaining the package boundary and explicit body dimensions.

On identical copper the classified count rose from 159 to 160 and flagged pairs from 33 to 36. U7 gaps to RP3, CU7 and RP4 are 0.1275, 0.150 and 0.159 mm against the [JLCPCB QFN recommendation](https://jlcpcb.com/help/article/minimum-spacing-for-smd-components) of 1 mm. This improves coverage without changing the spacing limits or certifying assembly. Footprints without encoded dimensions still require review. Core and tuning tests passed (296, one skipped).

## v213 · Place connector mating areas in board coordinates

Tau Zero’s five footprint rule areas were near the drawing origin because the writer copied local polygon vertices into the board. The two USB-C instances even shared coordinates despite different positions. Rotate each vertex using the footprint angle and translate to its inserted position. Keep the library polygon local.

On the zero-open probe the regenerated vertices matched all five independently transformed KiCad polygons, including the rotated FPC and card socket. KiCad 10.0.4 exposed previously missed conflicts at RE1, RE2 and RP3. After moving passives in the design and correcting the local libraries, saved and refilled DRC both had zero violations. Existing boards need regeneration. This checks footprint exclusion at the plug opening, with no claim about insertion forces or 3D clearance. The paired JST-PH fixture exercises two rotations, one shared library and repeated writes. Core and tuning tests passed (297 passed, one skipped).

## v214 · Use populated sides in assembly instructions

The Tau Zero rehearsal instructed two-sided assembly for a top-only CPL. Its ten-layer profile permits both sides. v214 labels the permitted sides separately and directs assembly from the CPL. Regeneration gives 195 top placements and zero bottom, with no change to copper or placement files. A missing, empty, unrecognized or disallowed side now requests review in the guide. This checks the layer field only. Matching references, rotations and supplier acceptance remain separate checks.

The mixed-side camera fixture retains two top and one bottom. Added top-only, bottom-only, mixed and invalid CPL regression cases. Core, tuning and Lion order tests passed 303 with one skip.

## v215 · Distinguish Type-C attachment from USB Power Delivery

Tau Zero uses TUSB320LAIRWBR on its 5 V downstream port. v214 reported it as the only host-driven PD controller and predicted a flat-battery failure. [TI identifies the device as a Type-C CC controller](https://www.ti.com/product/TUSB320LAI). Exclude TUSB320 from the PD PHY list. It cannot satisfy a PD sink requirement either.

The retained 195-placement board now reports no PD controller and marks the check inapplicable. Adding an FUSB302B in the regression still fails the autonomous negotiation check. This does not verify the USB current, attach, discharge or fault behavior. Core, tuning and Lion order tests passed 304 with one skip.

## v216 · Count electrical terminals in decoupling checks

Tau Zero 33b02ab includes capacitors with two copper pads and two separate paste apertures. Counting every pad as an electrical terminal excluded them from placement, via and coverage checks. Counting copper terminals increases audited capacitors from 18 to 38. Three more serve nearby power parts. Pads missing a close via rise from two to ten and under-covered BGA rails fall from nine to six. No board change. The distance screen does not model the power distribution network.

Regression covers near and distant two-terminal parts with separate stencil apertures and a genuine third copper terminal. Core and tuning tests passed 300 with one skip.

## v217 · Make critical design review a blocking gate

Run `rea-hw gates . --only board.critical --offline --json` in a single-board workspace with `rea/critical.json` (Pydantic schema in gates/critical.py). The ordinary spacing gate allows warnings. The new opt-in gate fails on spacing warnings including unknown packages, any decoupling or DDR warning or error, high-speed errors and unmapped USB endpoints. It compares both orientations separately, traces every protection pad using the board delay graph and checks the weaker leg's coupled share. A voltage-qualified DRAM supply is recognized as a rail. Existing workspaces without the profile do not opt in.

On Tau Zero 33b02ab the screen finds 41 spacing pairs, 35 unknowns, 46 decoupling findings, 33 DDR findings, two high-speed findings and 18 USB findings in about 7 s. The USB1 A and B skews are 16.35 and 6.83 ps. Its longest branch including the far ED12 pad is 14.16 mm. On the separate placement trial the pair count falls to 34 with unchanged DDR and USB metrics.

The board graph uses shortest paths and a tree-distance estimate for branches. The TI template is a proxy. A separate evidence check binds the declared positive margins and report hashes to the current project, board, sheets and profile. It checks provenance and completeness of supplied results, without running a solver or validating report contents. No model-backed results were available for Tau Zero. No timing or compliance pass is claimed.

## v218 · Measure controller-to-memory paths through shunt trees

Tau Zero #71 reported a 20.08 mm control spread by mixing total copper
on ODT pull networks with endpoint lengths and planar lengths. Resolve a
two-terminal resistor to ground or a DRAM supply as a shunt and include
vertical travel on single-load paths too. Flag unresolved classified
memory paths. The same copper now measures 15.45 mm against 15 mm,
still failing. A separate ODT1 reroute measures 10.40 mm while increasing
the pull branch. Loading and reflections still need electrical review.

Core and tuning suites passed 304 tests with one skip. A T network
measures 10 mm to the load despite 16 mm of copper. A series connection
or a second controller remains ambiguous.

## v219 · Check the refill under decoupling vias

On Tau Zero 65e69ef the 0.7 mm screen counted vias on the right span
even outside the rail's filled area. Refill a copy with KiCad and test
the same-net copper at each via on its actual span. Require access to
the pad layer. Rails routed without pours retain a proximity screen.
The placement estimate still works before fill.

Nine missed pads became fourteen on unchanged copper. CP4, CP5, CP7,
CP8 and CS6 have nearby vias 1.35 to 9.62 mm from the relevant fill.
This flags a remote connection for review. It does not measure a loop
or imply an open circuit. Critical review took 9.48 s locally.
Core and tuning tests passed 305 with one skip. Regression covers wrong
net, wrong layer, missing fill, displaced pour and annular overlap.

## v220 · Split prototype review from production channel evidence

Production board.critical retains all previous screens and margin evidence.
The opt-in H616 profile adds Allwinner guide v1.0 sections 2.4 and 2.6
track-edge proximity and USB via inventory. Track screening uses 2W
single-ended and 4W from pairs to nonmates, excluding ground. It omits
pad and via clearances. A branch via triggers review even when the data
trunk uses only two. Neither result demonstrates a failed eye.

board.prototype separately requires ten reviewed, hash-bound records
including sensitivity and a risk register. It treats identified TI SPRAD06C
comparisons as information on H616. Other unresolved layout errors still
block. The review checks provenance, not the truth of review statements,
and cannot approve ordering. Run the gates independently.

On Tau Zero 739935c, 46 DDR nets and eight USB legs warrant review.
A two-leg tuning trial reduced USB screens from 18 to 14 with these counts
unchanged. Both stages stay blocked. Test changed evidence, wrong input,
separation from production, pair exclusions and edge spacing.

## v221 · Compare nominal component envelopes across mounting types

Tau Zero's donor memory footprint and the selected part differ by 0.5 mm.
The SMD-only spacing screen skipped the through-hole header. Both review
gates now check declared bodies in local footprint axes and compare supplier
codes, including aliases. On the v220 routing trial this exposed nine
conflicting aliases and 0.456010 mm² of nominal UD1 / DP40 intersection.
Correcting the aliases removes nine conflicts. The collision remains.
This is a rectangular XY screen for declared components only. It cannot
establish full assembly clearance or account for tolerance and stand-off.
Core and tuning suites passed 308 tests with one skip.

## v222 · Apply the declared body to the populated SMD screen

The v221 collision check used the selected memory size but the general
spacing table still used the donor name. Use profile dimensions in the
same local axes for classified bodies in both critical and prototype
review, preserving actual copper lands and leaving unknown kinds open.
Tau Zero rises from 34 to 38 recommended-spacing pairs with no copper
change. CD9, CD1, Q4 and CD11 need review. CD7 clearance falls from
0.446 to 0.196 mm. Test the quarter-turn case against the prior proxy.

## v223 · Check placement allowance after nominal bodies clear

Moving Tau Zero UD1 0.105 mm cleared a 0.45601 mm² nominal overlap with the fixed header. The old overlap check passed even with only 0.059399 mm remaining. Allow each declared body to request a same-side gap to other declared bodies. Take the larger request. A 0.2 mm engineering allowance catches that residual risk and passes at the boundary. Report actual intersections once as defects. Default zero preserves existing profiles. This screen cannot certify assembly tolerances or undeclared packages.

## v224 · Align JLCPCB placement coordinates with the Gerber origin

JLCDFM displayed all 201 Tau Zero components off the board despite a passing placement gate. The exporter and checker both subtracted the outline origin while KiCad plotted absolute Gerbers. Export absolute X and inverted Y for JLCPCB. A +116 mm X and −90 mm Y correction aligned the overlay in a freshly opened viewer without automatic alignment. Check both axes on an offset fixture and retain the previous Lion convention. This fixes translation only. Supplier rotation and assembly spacing still need review.

## v225 · Match declared supplier pin numbers before generating JLCPCB rotations

Tau Zero's 90° clamp trial passed the JLCDFM missing-pad screen but placed the library pin 1 at board pin 2. Compare top-side supplier centers to KiCad numbered lands at all four orthogonal angles. Require one match within 0.025 mm, a project tolerance chosen for 0.02 mm maximum library rounding on the 200-ball part. Fail on stale identifiers, unsupported pad counts or ambiguity. UD1 resolves to 0° and ED20–27 to 270°. The new board-specific rea/<project>.jlc-pads.json is optional. Other parts keep KiCad rotations. The supplier library can differ from the production feeder convention.

## v226 · Screen first-order JLCPCB HDI before accepting a design

Opt in via critical.json jlc_hdi with stack JLCH10161HN1-1078 or
JLCH101611N1-1078 and a front_bgas map from reference to expected ball count.
Run board.prototype or board.critical after placement and again after routing.
Both check copper and dielectric dimensions from the JLCPCB calculator, drill
spans, nominal in-pad land support and a conservative 0.10 mm front escape
target. Neither infers solderability from KiCad DRC. For both gates supply
rea/manufacturing.json in the prototype review format with panel-fiducials,
mask-paste-overlap, cam-drill-stack, bom-cpl and factory-dfm records.
These are reviewer attestations bound to the design, not automated CAM approval.

Tau Zero fbc15b6621b6 passed KiCad with a different dielectric sequence.
The new screen identified 22 BGA lands near foreign traces and 336 narrow
through-via diameters in front lands. 35 have sufficient nominal support from
a single circular or rectangular host. The other 301 require review, including
custom/rounded geometry. The check uses via centers and cannot certify partial
overlap, internal or back annuli, mask registration or paste transfer.
In a trial with eight HDMI clamps shifted, widening all 336 to 0.30 mm produced
203 KiCad findings. Reject the blanket change. Core suite 303 passed.

## v227 · Measure front laser clearances and recognize JLCH101611N1-1078D

The generic Tau hole limit of 0.20 mm cannot detect a different-net blind
hole pair at 0.23 mm. Measure drill-edge gaps on front-only HDI and require
0.24 mm to another net and 0.13 mm on the same net, with 0.35 mm to the edge.
The selected board measured 0.275, 0.300 and 0.497498 mm respectively.
This screen covers via pairs, not component holes. Source and limits:
https://jlcpcb.com/help/article/hdi-pcb-capabilities-faq

The 1 oz 1078D calculator option has a 0.10 mm core, versus 0.20 mm for
1078. At the existing nominal permittivities REA estimates 55.17 versus
65.45 ohm for a 0.09 mm In7 trace. On the separate D geometry trial,
169 selectively widened DDR segments reduced the DDR finding count from
69 to 57 with the same 51 vendor findings and zero below-2W count. KiCad
ERC and both DRC passes clean. No stack substitution or release implied.
304 core tests passed including boundary and single-count regressions.

## v228 · Bind individual engineering reviews to candidate inputs

Both critical paths consume a pinned checklist. Before this change the design
had no per-item evidence gate. On Tau Zero d2293abbcde3 the prototype path
now flags 60 missing design reviews and defers 7 approval or hardware items.
The production path flags all 67. Both retain the prior 155 observations.
Reviews check evidence identity, revision, reviewer and acceptance. They do
not certify report contents. See docs/checklist.md. 305 core tests passed.

## v229 · Keep the inclusive 25 µm supplier pad limit at translated origins

A separate nominal-grid Hynix experiment failed the rotation gate because
nine coordinates at the bound evaluated to 0.02500000000000302 mm after
subtraction. A 1e-12 mm floating point allowance is well below KiCad's
1 nm grid. The same package passed regenerated plot and placement checks
and UD1 still maps to 0 degrees. A one-nanometre excess remains rejected.
305 core tests passed. This fixes the comparison only, without changing
the saved PCB or approving solderability.

## v230 · JLCPCB HDI plated slot geometry

The old pad parser kept only the smallest drill dimension. It could not detect
short slots. Keep the major dimension for KiCad oval drills and screen plated
slots in both JLC HDI reviews using the [multilayer guidance](https://jlcpcb.com/capabilities/Capabilities?type=1)
of 0.35 mm minimum width and length at least twice width. Report the dimensions
and pad identity. Keep NPTH and round drills separate.

Tau Zero 04f24fc had ten short slots among twelve. A drill-only trial with
0.60 × 1.40/1.70 mm USB and 0.65 × 1.30/1.40 mm HDMI passed all twelve.
Saved and refilled DRC, parity and ERC stayed clear. No change to signal or via
geometry. Component tolerances, annular rings and supplier CAM remain separate.
The regression covers both orientations, an inclusive boundary, minimum width,
a round drill in an oval pad and an NPTH slot.

## v231 · DC supply headroom in both board reviews

The previous project sweep compared against nominal trip current alone. An optional
supply profile now solves the high-voltage constant-power operating point, checks
the smaller of source capability and tolerance-adjusted current limit, and checks
a declared protected-bus floor independently. Sensitivity findings remain visible
without blocking required cases. Invalid case sets fail closed. No startup or
thermal qualification is implied.

Tau Zero at 5 V, 550 mA external, 80% conversion, 150 mΩ total and 5 W useful
load draws 1.874 A but misses a provisional 4.75 V floor by 31 mV. At 100 mΩ
it has 65 mV headroom. The 7 W, 250 mΩ stress case reproduces 2.556 A.
307 core tests pass including collapse, missing requirements and voltage-only failure.

## v232 · Drill crossings at individual top SMD lands

The center-in-pad review missed drills entering a land from outside. Both HDI
reviews now record nominal edge crossings independently of the fill and annulus
checks. Use signed distances for circles, rotated rectangles, obrounds and
rounded rectangles, including the KiCad corner ratio. Complex shapes retain
the polygon approximation. This is a heuristic requiring CAM disposition.

Tau Zero D has 49 crossings (35 centers inside and 14 outside), G has 48
(34 inside and 14 outside). The previous comparison found no outside centers.
No existing fill rule changed. Core and tuning regression run passed 317 tests
with one skip, including rotated C5, inside/outside and tangent cases.

## v233 · Maximum package dimensions at the placed rotation

A nominal rectangular body can pass while its drawing permits less space.
An optional max_size_mm on each critical body checks the two local axes at
the placed rotation. Reject a maximum smaller than nominal. Keep nominal
overlap as a separate defect. Report which members use maximum dimensions
when only one drawing is available. The centered screen excludes placement
error, irregular case shape and lead projections.

On Tau Zero D, the 0.20 mm project screen for 21 declared bodies detected
10 close pairs with maximum dimensions and none with nominal dimensions.
Trial N cleared seven HDMI clamp pairs. Trial V moved the existing crystal
and flash, increasing U1–XS1 from 0.11443 to 0.20443 mm on this screen.
DP40–UD1 and CD7–UD1 remain at 0.104399 and 0.190601 mm. JLCDFM still
flags the same 20 collision pairs. Its pad spacing danger count increased
from 43 to 57, so V is a comparison only. No supplier rule was relaxed.

Run python -m pytest -q tests/test_core.py tests/test_tune.py. Exit 0,
318 passed and one skipped, including partial drawing coverage, invalid
dimensions, rotated footprints and a possible overlap at zero gap limit.

## v234 · Local placement with matched receiver paths

[fit_trial](docs/escape-fit.md) constrains a small placement with a bounded
linear program. Shared copper nodes move with their contacts. The original
is immutable. Only publish an isolated trial after KiCad parity, zero opens,
warnings and errors, a full motion audit, then independent delay and length
comparisons. A diagnostic slack solve never supplies copper. Clock branches
require explicit load pairs. Path measurement follows a short mitre rather
than connecting its far end to its neighbour's round cap. A single off-centre
T terminating inside the trunk can still connect.

Tau Zero ZA to R3 used 120 s. The KiCad 10.0.4 replay finished in 48.90 s
with the same board SHA-256 as the first run, 7602d363988c5e95d527bac27c8f2d3b3292d8cb6acb0dd148e634423ff50f6c.
The largest absolute modeled receiver skew among two CK loads and four DQS
pairs fell from 0.07969 ps to below 0.00002 ps. The earlier M4 timing-only
trial exceeded the 0.20 mm project mismatch at DQS3 (0.211 mm). R3 reached
0.18998 mm, against 0.19344 mm on ZA. It keeps 1,066 vias and 3,853 tracks.
The 21-body maximum-size comparison fell from two short gaps to none.
Uncovered DQS3_N top copper above In1 ground stays at 0.551 mm to three
decimals. The supported fraction fell from 46.3% to 41.5% as the crossover
shortened. A TI comparison added CS0 at 12.8 mm of close routing. That
comparison is advisory for H616. All 78 directed H616 spacing relationships
remain. No electrical, assembly or fabrication clearance is implied.

Run python -m pytest -q tests/test_core.py tests/test_tune.py. Exit 0,
324 passed and one skipped, including the near clock receiver, T and mitre,
locked and scoped copper, bounded failure, fill projection and rollback checks.

## v235 · Minimum termination and drill support on rectangular lands

A shared travel allowance let the HDMI escape reach its timing targets but
left five terminations 0.0025 mm inside their lands. Seven ground drill edges
had 0.018 mm support. A blanket lock on all contacts moved a capacitor into
another courtyard. The new optional land_margin_mm constrains the requested
pins and checks the saved result. See [trial documentation](docs/escape-fit.md).

Tau Zero R3 and T0 start on the same ZA board and use the same placements.
T0 requests 0.070 mm on both lands of ED20–27. All 16 measured distances
meet that target. Minimum outside-field pair proximity among HDMI legs holds
at 0.880. The HTX2 sampled impedance estimate moves from 105.32 to 104.91 Ω.
Track length across the board falls from 5,972.259 to 5,971.680 mm. Via and
segment counts are unchanged. All six modeled CK/DQS load differences stay
below 0.00001 ps. The top four clamp risks still require manufacturing
review of the trace width, annulus, paste and registration. No CAM approval.

python -m rea_hardware.fit_trial exited 0 twice. The 120 s replay with
KiCad 10.0.4 took 48.38 s and reproduced board SHA-256
31d8c521a89932acd8ee9408cd7cce2f188a64614a103508d2d086635670e306.
python -m pytest -q tests/test_core.py tests/test_tune.py exited 0 with
326 passed and one skip, including rotated contacts, intermediate vertices,
an impossible drill margin, unsupported shapes and missing pins.

## v236 · Recover clearance at selected BGA balls

An attempt to raise the general guard alone left original short gaps in
place. The new ball_track_mm target constrains each end of nearby foreign
tracks and checks the saved geometry by pin. Fully locked pairs retain
quantization residuals in the solve and still undergo the skew check.
The input T0 board is in Tau Zero PR 88. All trials kept placements,
stack, diameters, trace widths and original segment headings fixed.

The initial B1 trial cleared 21 short gaps while moving 94 copper points
including HDMI and several strobe pairs. B3 locked all measured pairs.
The 6.1 s solve located the conflict between UD1.D1, DDR_DQ20 and
DDR_DQS2_N. B9 unlocked only DQS2 among those pairs. With 236 items
locked, moving 80 points including 13 vias recovered 12 H616 and nine
LPDDR4 gaps. The minimum among those 21 grew from 0.091707 to 0.100202 mm.
The 0.10 mm screen is a project choice. DQS2 estimated differential impedance
moved from 99.056 to 99.026 Ω and absolute skew from 0.0000073 to
0.0000058 ps. The whole board gained 0.0203 mm of segment length. The
comparison does not qualify package timing, reference integrity or CAM.

The KiCad 10.0.4 fit_trial runs exited zero in 46.79 and 49.29 s under
120 s each. Both reproduced SHA-256
25b289b9e017d6ce113ba50ac6eb34359b8a3c0761fe62ffc49f0b861d2a5b11.
Saved and refill checks were clean. The independent ERC, parity, fill
contours and connected copper groups also passed. Prototype and production
still fail. A final solver replay after the exact-boundary regression
matched all 80 translations. python -m pytest -q tests/test_core.py
tests/test_tune.py exited zero with 328 passes and one skip.

## v237 · Tangent escape against a fixed via

Using T0 from Tau Zero PR 88, the v236 parallel offset stalled at memory
ball D1 with all pairs locked. Moving DQS2 in B9 let the DQ20 escape
shift. Its new In6 strobe gap reached 0.098882 mm from 0.105003 mm.
JLCDFM In6 trace-spacing dangers went from six to seven. B9 was rejected.

A tangent to the required clearance allows DQ20 to turn in place. Lock
both DQ20 vias plus all nine clock, strobe and HDMI pairs, 259 items.
The first model used 30 µm horizontal elbow travel because shortening
a tilted segment reduced the transverse cost. Accounting for that
incentive cut travel to 9.692 µm in P7. P8 raised the 21 targets to
0.102 mm and moved that elbow 12.502 µm horizontally. Its segment
departs 45 degrees by 0.858 degrees against the original 0.600. The
selected 21 ball gaps now reach 0.102002 mm minimum. No new gap below
0.10 mm in the local copper comparison. Pair measurements including
projected reference coverage match exactly. Board length grows by
0.0139 mm and via count remains 1,066.

With KiCad 10.0.4 and a 120 s budget both fit_trial commands exited 0
in 48.13 s and 45.57 s and reproduced board SHA-256
cc10de284900d34c7db309dd639e2fe0747322814cde5b9f880cf4269502a799.
All 231 multi-pad nets complete. ERC, saved and refilled parity DRC and
isolated package comparison passed. Both electrical gates still fail.
python -m pytest -q tests/test_core.py tests/test_tune.py exited 0
with 329 passing and one skipped. The locked-end regression checks both
the angular constraint and the remeasured tangent clearance.

## v238 · Check rail order on actual board pins

The P8 hardware at CopperPilot/tau-zero-rpi-clone efb1646 passed KiCad.
The previous independent ramp screen allowed delaying the PLL rail to
start the radio, without checking the processor constraint at the same time.

Both board gates now verify the selected pin nets and close time intervals
over aliased nodes. A strict edge avoids inventing the regulator delay.
Keep circuit dependencies, required limits and recommendations separate.
A mandatory interval needs independent support. Joint contradictions
include a witness even when individual bounds are unknown.

On P8, 71 bindings matched. Of 26 relations, two were declared, one shared
rail order was implied and 22 requirements plus one recommendation remained
unproven. The four-edge conflict was buck, radio-start, io-pll, divider.
With the H616 IO and PLL starting together, making IO enable the battery
buck puts the radio IO rise first in the discharged lumped-net model. The
stricter startup screen raised prototype errors from 182 to 205 and
production from 221 to 244. Both checks exited 1 as intended. The other
findings and KiCad result were unchanged. No observed transient is claimed.

python -m pytest -q tests/test_core.py tests/test_tune.py exited 0,
333 passed and one skipped. Four tests cover transitive rise windows,
joint impossibility, malformed profiles, strict cycles, shared supplies,
ambiguous pins and the distinction between order and ramp evidence.
See docs/checklist.md for the input and interpretation.

## v239 · Locate individual gaps in saved reference copper

The high-speed release checks examined zone outlines. The placement
experiment already reported aggregate filled coverage for its selected
pairs. Neither stopped release on the location or length of a continuous
gap away from transitions. Add an optional filled_reference profile to
both board reviews. Reuse the same fill reader for placement trials.

On the Tau P8 board at 2b54b78, all 78 selected traces had a named
ground reference. Excluding 0.30 mm around the corresponding vias,
one continuous projected gap exceeded the 0.50 mm engineering screen.
LINEOUTL on In8 displaced ground under 0.692633 mm of HTXC_N on In6.
Moving the audio jumper to a different plane would have put the void
under a different fast signal. Instead remove two bends on each clock
leg on E1. Each leg shortens by 0.132548 mm, with unchanged skew to
six decimals in ps. The longest clock gap is now zero. Outside the
escape the negative leg's mate share within 3W improves 0.948 to 0.953.
The longest remaining gap across the 78 nets is 0.082276 mm on USB0_DM.
KiCad saved and refilled checks found no opens, errors or warnings.

Both reviews detected exactly one fewer reference error on E1.
The scratch comparison invalidated the prior human-readable review
binding equally on both inputs. Both overall gates still fail. The
closer In5 memory supply covered the clock bend before and after.
The ground projection says nothing quantitative about current division
or eye margin. Before/after direct intersections against the full
polygons reproduced each clipped length within one nanometre.

Two initial red tests, then python -m pytest -q tests/test_core.py
tests/test_tune.py exited 0 with 336 passed and one skipped. Three
regressions cover a fractured void across a bend, non-ground overlap,
transition allowances, unassigned nets and layers, missing or malformed
fills and islands. See docs/checklist.md for scope and interpretation.

## v240 · Include saved copper in board power budgets

The source load line could pass while the host, HDMI and radio loads
saw inadequate voltage. Add optional per-pin DC budgets to both
critical gates, using the selected stack, filled contours and barrel spans.
Require Shapely 2.1 for constrained triangulation. The lock already
selected supported versions. See docs/checklist.md for model limits.

On Tau Zero E1 (69ec818), 12 nets and 87 paths give four negative
margins for the prescribed concurrent 1.86 A input case with 85 °C
copper and 20 µm equivalent barrels. The PCB dissipates 291 mW in
these nets. At 5.00 V on the input contacts, with 45 mΩ eFuse and
80 mΩ host switch assumptions, the 500 mA host path misses a 4.75 V
screen by 81.9 mV. HDMI misses 4.8 V by 24.2 mV. The two radio pins
miss the low-corner 3.2 V RF target by 27.7 and 31.9 mV. Pitches
at 60% of nominal give 83.5, 25.1, 28.0 and 32.2 mV shortfalls.
These conditional results guide copper redesign. They do not validate
the assumed pin currents or regulator performance.

An initial red import test preceded the implementation. Core and tune
then passed 340 tests with one skip. The four new tests cover analytical
parallel sheets and a barrel, thermal scaling, mid-segment connections
to a filled return, balancing, sensitivity reporting, disconnected paths,
unknown terminals, equipotential contacts and missing fill.

## v241 · Distinguish signal-layer pours from reference planes

On Tau Zero E1 the D9 local reinforcement changed no signal paths. A
small USB pour nonetheless selected In3 in place of In4 as the global
reference for In2. HDMI, DDR and USB then acquired missing-plane
reports and USB skew estimates changed. Use KiCad's declared power
layers where available and preserve zone discovery on undeclared sides.
Do not infer a sound reference from a layer name. Keep the coverage test.

Add an opt-in guard for actual local fill on the same or immediately
adjacent layer. At three trace widths coplanar and 0.10 mm projected
clearance on adjacent layers, D9 has 15 conflicts. The clipped D16
experiment has zero and retains all nine pair results, 78 ground
projections and 40 In5 coverage comparisons. USB DC margin drops from
25.0 to 7.8 mV as a consequence of the extra space, compared with
−81.9 mV on E1. These are board-specific planning criteria. The thermal,
RF, decoupling and vendor acceptance gates stay open.

The initial reference-layer test failed on D9's topology. Regressions
now cover prescribed power layers, missing copper, same-layer clearances,
adjacent overlap and empty fill. Core and tuning pass 342 tests with
one skip. See docs/checklist.md.

## v242 · Check the copper on both sides of capacitor vias

D16 adds a local 3.3 V reinforcement on a signal layer. The previous
release rule then required ten other capacitor vias on that routed
supply to touch the patch directly, even at the opposite end of the PCB.
Nearby vias on unzoned rails could also pass without an outgoing trace.

When the board declares power layers, verify a continuous local entry.
Retain direct contact with the freshly refilled dedicated plane within
the via span for plane rails. For routed rails, check that another
layer takes the connection to a second contact. Record the feed geometry.
The D16 replay verifies 63 of 76 pads with this rule. All ten disputed
connections have a physical routed exit, leaving 13 actual via-screen
findings as on E1. Distance and capacitor coverage checks still apply.
This resolves an attribution error and does not prove PDN performance.

The first regression failed before the change. Core and tuning now pass
344 tests with one skip. New cases include an unrelated local pour, a
missing entry, a stub, a wrong net, an incorrect drill span, substitution
of a local pour for a plane and a routed via in pad.

## v243 · Check the low-frequency clock at its receiver

Tau Zero's old radio clock connection could pass net connectivity while a
24 MHz source divided by 750 would produce 32 kHz, 23,437.5 ppm below
32.768 kHz. That is a counterexample to relying on connectivity, not a
measurement of the SoC or a claim about every firmware setting.

Both critical gates now accept clock_paths. Check fitted part codes,
supply, enable and ground pins, exact signal contacts, divider values and
actual routed length and vias. Bound the frequency, swing, lumped load,
settling and duty. Treat missing receiver jitter as missing evidence.
Unconfigured designs retain their previous checks.

On Tau A11, 10.821 mm and two vias screen at 8.848 pF, 1.623–2.663 Vpp
and 44.45–55.55% duty, assuming monotonic edges and adequate output
drive. The 43 ppm first-year estimate leaves 157 ppm of the radio budget.
The driver under the 117 µA resistive load, parasitics, overshoot and
period jitter still require validation. The clock remains on hold.

Core and tuning pass 346 tests with one skip. Cases cover a bad divisor,
overload, missing jitter, swapped and depopulated parts, unintended taps,
wrong supplies, missing contacts and interval errors.

## v244 · Compare numbered lands with the manufacturer drawing

On the same 71 fitted placements in Tau Zero, checking pad counts and
supplier identifiers had missed differences in 68 recommended patterns.
The A11 inductor, for example, exactly matched the cached library. The
Chilisin drawing gives a 1.2 mm gap, 2.8 mm span and 2.3 mm transverse
dimension. The two installed 1.635 by 2.16 mm pads gave a 0.705 mm gap
and a 3.975 mm span.

Both critical gates now accept land_patterns with part codes, source
references, source digests, basis, coordinates and dimensions in mm.
Compare top-view local coordinates, relative pad rotation and shape.
Fail for missing contacts, a changed code, repeated refs, DNP or another
occurrence of a covered code. This first scope checks top SMD pads with
coincident copper, mask and paste. Independent stencil windows, custom
shapes and nonzero expansions require separate review. Report an
out-of-profile recommendation as a review item. A drawing difference
alone cannot prove a solder defect.

M7 matches all 71 placements and takes the existing drill-edge count
from 41 to 35. One hole has only 5 µm nominal containment. This screen
does not include placement error, fabrication compensation or CAM signoff.
Core and tuning pass 348 tests, one skip. Regressions exercise swaps,
wrong frames, swapped axes, incorrect paste, mask and shape, DNP,
ambiguous identities, omitted occurrences and invalid dimensions.

## v245 · Preserve assembly spacing coverage on custom footprints

Changing a library name from a generic chip size to a manufacturer's
land pattern dropped Tau Zero's classified placements from 160 to 93.
Its apparent improvement from 38 to 28 flagged pairs hid lost coverage.
Allow explicit package classes on code-bound body declarations. Reject
conflicting, absent or invalid declarations. Expose the evaluated reference
list and keep all unknowns visible. Include the QFP and SOP entries in
[JLCPCB's matrix](https://jlcpcb.com/help/article/minimum-spacing-for-smd-components).

Including RW9 and RW10, the same 162 of 204 references now give 39
recommended-gap findings on A11, 44 on M7 and 39 on M11. The five
regressions around the input monitor, R33 and RH6 were visible and could
be repaired. M11 has no saved KiCad violations, opens or parity findings.
42 unclassified placements and process tolerances still require review.
This screen uses nominal outlines and pads and cannot clear factory DFM.

Core and tuning pass 350 tests with one skip. Tests cover rename parity,
missing and conflicting declarations, and all 55 matrix entries both ways.

## v246 · Use the actual plated slot in placement and DC checks

The old fit planner replaced a 0.65 × 1.70 mm USB shell slot with a
1.70 mm circle. A legal 0.18 mm move beside a locked track was blocked.
The DC mesh also guessed the drill orientation from the copper dimensions,
hiding swapped axes. Preserve the KiCad drill axis, use a rotated centre
line for placement and DC analysis, and flag unsupported registration.
The same test now accepts 0.18 mm and still blocks 0.35 mm.

Add separate side and end ring measurements for 1 oz multilayer HDI using
[JLCPCB's PTH limits](https://jlcpcb.com/capabilities/Capabilities?type=1).
Classify less than 0.15 mm as a requirement failure and less than 0.20 mm
as a recommendation needing review. The strict board gates retain both.

On Tau M15 the four long shell slots had 0.275 mm sides and only
0.15 mm ends. M18 reached 0.20 mm ends but introduced 23 KiCad violations.
M19 retained the original end rings and reached 0.205 mm sides on all
eight slots, increasing the two nearest mask gaps from 0.09 to 0.16 mm
with zero saved violations, parity errors or opens. Four recommendations
remain across 12 plated slots. End registration and tab fit need CAM review.

Core and tuning pass 352 tests, one skip, including axis reversal, 90°
rotation, thresholds, offsets, custom padstacks and locked copper.

## v247 · Check copper under a package against its drawing

The CYW43438 bump map can have correct pin numbers and pitch while
copper crosses the routing exclusions in Cypress 002-14796, Figure 39.
Register an opt-in top view by rigid rotation and translation of named
contacts. Require the fitted part number and the full grid within 1 µm.
Inspect front tracks at full width, via lands reaching the face, pads and
saved fills. Fail on unsupported front artwork and on missing top fills.
Store the source identity, registration residual, region gaps, offending
nets and feature IDs. Rounded corners and custom anchors are bounded
conservatively. Drawing provenance must be checked by the project.

Tau M19 had five intersected areas and two near misses inside a 10 µm
review margin. A separate ground escape left an open. F5 joined E3 to
H3 and moved the nearby returns, RESET and power escape. All 17 regions
clear, minimum 21.526 µm. Saved and refilled KiCad checks are clean.
A 25 µm review margin would still flag five areas. The source drawing
is undimensioned. Its screen remains a heuristic at both release stages,
separate from dimensioned requirements and manufacturing tolerances.

Core and tuning pass 355 tests with one skip, covering rotation, wrong
pitch, mirrored and stale packages, width, radial via lands, back copper,
fill, margin classification and unsupported artwork.

## v248 · Replay part-specific ceramic bias screens

A 4.7 µF label could pass bypass selection even when voltage grade, package
or tolerance differed from the controller table. In the Tau F5 radio, CW3
was 6.3 V 0201 and CW6 was ±20%. CYW43438 Tables 35 and 36 specify 10 V
0402 and the latter gives ±10%. Both reference and part must be explicit.

The optional critical and prototype MLCC profile binds a fitted part,
value, two electrodes and both anchor terminals. Check ratings and replay
monotone, source-identified retention curves without extrapolation. Record
typical or assumed provenance, each assumed additional loss, margin and
minimum retention. Separate required and sensitivity cases. The check is
per capacitor. Parallel capacitance, ESR, ESL and regulator stability still
need independent analysis. The land-pattern gate checks physical dimensions.

Tau G20 uses C368809 in both positions. The required assumption set gives
2.036 and 1.025 µF against 2 and 1 µF. The extra-loss sensitivity falls to
1.688 and 0.849 µF. These are engineering estimates from typical data with
small margins. They cannot close downstream qualification. The G20 copper
reduces L3 to CW3 from 15.51 to 4.06 mΩ at the same mesh and temperature.

Core and tuning pass 358 tests with one skip. Regressions include wrong
part, missing anchor, reversed return, bad curve, voltage rating, tolerance,
zero-bias maximum, applied voltage outside data and a failed stress case.

## v249 · Check the full RF feed width and all copper in an antenna window

G20 had continuous centerline support and a clean KiCad check, but a CC2
antipad left 0.001643 mm² of the 0.108 mm feed off the reference plane.
A 135° deflection doubled the line back on itself. In7 also brought 4.30 mm²
of the 5 V distribution into the 5 × 3 mm antenna clearance. This escaped
the top-only package checks and the reference centerline test.

An optional RF layout profile on both board reviews binds window, board
edge, named contacts, allowed top launch extents, line endpoints, width
and adjacent ground. All copper layers reuse the package obstacle reader
including saved fills and isolated copper. A simple series path is required
with no branches, vias or layer changes. Measure full-width ground support,
drills and deflections. RF tuning and efficiency still need separate evidence.

Tau H19 reduces the feed from 35.504 to 35.147 mm, peak deflection to 45°,
unexpected window metal to zero and nominal ground edge margin from
−12.7 to +10.5 µm. This small margin still needs tolerance review. The new
5 V outline reduces illustrative loss 69.55 to 69.16 mW on that net. H9
overlapped the HDMI clock projection and H17 missed a drill clearance.
Those experiments stayed out.

361 core and tuning tests pass with one skip. The new synthetic board
checks a drill grazing the feed, a buried island, top and inner intrusions,
contact motion, a swapped net, aperture limits, width, branches, missing
endpoint contact and an acute bend.

## v250 · Measure uniform transmission lines on the routed stack

A single median gap misses long narrow sections and can assign an impedance
to two widely separated escape routes. Both release reviews can now opt into
an independent quasi-static 2D calculation. It uses same-layer parallel
intervals with equal widths and mutual nearest projections. Folded traces
cannot spend one overlap twice. The screen reports both leg lengths, modeled
length, the remainder, and the summed length outside the configured band.
A pair with no measurable section fails. Keep the existing return, coupling,
pin timing and link checks in force.

Solve dielectric and vacuum electrostatic problems on the same graded mesh.
Include conductor thickness, upper/lower dielectrics and optional coating or
ground guards. Return capacitance and modal delay and impedance. See
[Steer, Microstrip Transmission Lines](https://eng.libretexts.org/Bookshelves/Electrical_Engineering/Electronics/Fundamentals_of_Microwave_and_RF_Design_%28Steer%29/04%3A_Planar_Transmission_Lines/4.04%3A_Microstrip_Transmission_Lines).
Rectangular copper and continuous reference planes are assumptions. Do not
treat these numbers as supplier guarantees, actual channel impedance or eyes.

Tau H19 at fixed copper gives 35 new screens on its saved dimensions. USB1
has no eligible parallel interval. On the listed half-ounce stack, a 90 µm
inner single estimates 71.73 Ω, compared with 47.42 Ω as saved. Swapping in
the D dimensions in memory gives 51.94 Ω but still 13 findings overall. The
trial does not authorize a copper weight, cost or process change.

365 core and tuning tests pass with one skip, including a thin-line formula,
vacuum and homogeneous dielectrics, scale invariance, mesh/domain checks,
odd/even ordering, mask and guard effects, plane assignments, missing stack
records, unequal widths, separated layers and folded routes.

## v251 · Re-evaluate terminal current balance on thin copper meshes

The four-case H19 stack experiment stopped on a DRAM-plane residual of
1.571 µA with 30 µm inner copper. Nearly equal electrode potentials made
a matrix product sensitive to cancellation. Form each edge current from
its voltage difference first, sum by node and solve up to three corrections
if needed. Keep the strict 1 µA threshold and independent power balance.

The D case needed one correction. Its worst residual is 0.589 µA across
12 rails. All four stack runs complete, including the other 30 µm case.
Saved-board loss stays 201.297 mW. None of these in-memory alternatives
changes a board or authorizes a process change.

367 core and tuning tests pass with one skip. Regression coverage includes
a 13-order conductance contrast, a recoverable solver perturbation and
a persistent solver error that still fails closed.

The independent Tau integration run also exposed an undefined outer-gap
variable after v250 extracted stack dimensions. Use the selected profile's
first gap directly. In-range front microvias now run this check, including
the strict diameter-greater-than-dielectric boundary from the JLC HDI FAQ.
The synthetic HDI regression exercises a 100 µm pass and 75 and 78.4 µm
failures against a 78.4 µm outer gap.

## v252 · Bound the regulated voltage at the load

The earlier DC screen used an available voltage at the resistor-divider
terminals. Its return assumed the shunt and regulator grounds were identical.
On the Tau H19 board those pins differ by 0.711 mV at the illustrative load.
At a 100/22 gain even that small error matters. The original controller
reference and room-temperature tolerance screen missed the CYW F7 budget
by 23.82 mV. Including the shunt offset, ±50 nA bias assumption and the
independent resistor extremes over a 60 K excursion gives 3.105 V compared
with the 3.2 V optimal RF threshold.

Optional critical and prototype feedback profiles bind both ends of two
fitted resistors, their values, codes and MPNs, the exact regulator, the
feedback net, supply and ground pins and each load code. Reject extra paths
on the high-impedance junction. Use signed mesh voltage differences across
each rail, plus the regulator ground relative to the shunt times the
resistance ratio. Evaluate the independent endpoints of Vref, signed bias
and both resistance intervals. Check flat copper and every solved DC case
against both load limits, including any specified reserve. A missing solve
or contact fails the review. Restrict this implementation to two-resistor
junctions with negligible sense-lead current loss.

A 47k/10k 0.1% 25 ppm/K trial measured 3.302 V at the same assumed load,
with a 3.505 V upper flat-copper bound. Check the upper side too, especially
for flash and SD. The Silergy reference limits apply at stated test
conditions. Temperature extrapolation, input bias away from its test voltage
and ripple allowance remain assumptions. No dynamic, thermal or factory
signoff. Physical clearance and local bypass are separate checks.

Core and tuning tests passed 381 with one skip. Regressions exercise polarity,
arbitrary voltage references, TCR, missing contacts and solves, stale parts,
extra junction loads, bias failure, and a high-voltage case hidden by copper
drop at full load.

## v253 · Check separate stencil openings against the component drawing

On the same Y7 trial the v252 drawing gate rejected both port switches.
Their six 0.20 mm copper lands each have 0.025 mm mask expansion and
independent 0.21 mm square paste apertures with 0.05 mm corner radii.
The older one-to-one model could flag a difference without saying whether
the stencil actually followed TI SLVSFJ2B pp. 21–23.

Register apertures by pin and local footprint coordinates. Require one
unnumbered, electrically unassigned F.Paste pad for each separate opening.
Check its shape, size, rounding and center, plus the mask margin on the
numbered copper. Reject shifted, missing, merged, extra and duplicate
apertures. Preserve one-to-one requirements for every undeclared exception.
Mask manufacturing compensation and stencil thickness remain separate
evidence. This check covers only the saved artwork.

The two Y7 pattern findings resolve against twelve directly measured
openings. The other 81 configured patterns continue to pass. Negative
controls include moving an opening to another pad, changing rounding and
enabling automatic paste over an explicit stencil. Core and tuning tests
passed 382 with one skip.

## v254 · Bind current limits and switch losses to fitted power paths

Tau Y16 had 89 passing DC voltage budgets at 5 V input. The gate could
still pass a changed programming resistor, stale switch loss or omitted
bleed current. The opt-in protection screen now binds the connector,
switch, setting resistor and local capacitors, checks isolated pins, and
traces every declared power and return segment through the DC case. It
checks branch current, terminal loads, limit bounds, the supplied load
line and losses, plus ILIM length and vias. See docs/checklist.md.

Y16 at 1.896 A with independent resistor tolerance, 60 K TCR shift and
assumed 11%, 27% and 34% limit errors has 287 mA of lower-bound input
headroom, 39 mA on USB and 84 mA on HDMI. Its +24.06 mV USB margin at
the specified board input is only 12.69 mΩ of additional source impedance.
U5.B1 has 0.1 µF nominal near the pin against a 1 µF design target.
Changing CC7 to 4.7 µF on trial Z3 removed that finding. The trial
increased spacing flags from 39 to 42, so retain separate assembly review.
Do not infer trip timing, cable behavior or bypass effectiveness from DC.

Core and tuning tests passed 385 with one skip. Negative controls include
part and net changes, tapping the programming resistor, unexpected vias,
missing DC measurements, tolerance errors, omitted loads, inconsistent
source and return currents and a second power source on the same rail.

## v255 · Check DDR3 point-to-point memory instead of skipping it

Tau Zero moved from 10-layer HDI LPDDR4 to a standard JLC 6-layer board
with one 16-bit DDR3L (Samsung K4B4G1646E). board.ddr saw no DRAM on it:
the part detector knew no DDR3 MPNs, and a DDR3 value would have returned
"not LPDDR" with no checks. The bank address and RAS/CAS/WE nets had no
role, so a DDR3 group would have been reported as unnamed.

Detect DDR3/DDR3L parts by MPN (MT41J/K, K4B, H5TC, NT5CC, W63, IS43/46TR,
AS4C..D3). Classify BAn, RAS/CAS/WE as command/address and VREF as its own
role. A DDR3 board gets a named rule set, `micron-tn4113-ddr3`, unless the
spec chooses another. Micron TN-41-13 rev B budgets matching as a share of
the timing budget (1% of the clock period is +-1 mm at 800 MHz; via counts
kept equal, up to 20 ps a via). The set allocates 3.5% of a 1600 MT/s bit
(+-22 ps) to DQ/DM against their DQS and 3.5% of an 800 MHz clock (+-44 ps)
to command/address/control against CK, 2 ps P/N, DQS within the
no-leveling tDQSS window of CK, ODT matched with CA. Geometry follows the
Allwinner H616 hardware design guide v1.0: 50/100 ohm, a 2W gap (3w centre)
single-ended, at most two vias, and a VCC-DRAM plane is an allowed
reference for bottom-layer traces. The allocation is a project choice
following Micron's method, not a vendor limit.

On the Tau 6-layer board at its first full DDR routing pass the gate now
reports 74 findings where v254 reported none: 47 via-count or via-limit,
11 CA vs CK, 10 DQ vs DQS, 3 P/N, 2 nets outside any group (RESET, VREF)
and 1 pair not routed side by side. Core, tuning and DDR tests passed 404
with one skip. Regressions cover part detection, roles, both matching
windows, ODT against CK and an LPDDR4 board keeping the Rockchip default.

## v256 · Keep DRC-only rule areas out of the FreeRouting export

KiCad's Specctra export writes every rule area as a keepout on its layers.
Tau Zero's 6-layer board scopes a 0.09 mm neck-down rule with rule areas
round its BGAs that forbid nothing. FreeRouting loaded them as obstacles:
2444 "fixed via <-> obstacle" violations, the BGA fields walled off, and
REA rolled the whole 28-minute run back.

The export now drops a rule area that forbids neither tracks nor vias.
Real keepouts (antenna, mechanical) still export.

Same Tau board, same netlist, 3 passes:
- violations on load: 2444 → 172
- pins escaped by the fan-out stage: 220 → 470
- unrouted after the first pass: 554 → 388

The remaining 172 are fan-out vias beside DDR traces at the BGA
neck-down clearance (0.09 mm) against a 0.10 mm class clearance. The
new test builds a board with one DRC-only rule area and one track keepout
and checks that the DSN carries one keepout. It fails without the change.

## v259 · DDR lanes tune into their window; join keeps copper and works on one inner layer

Three fixes from tuning Tau Zero's DDR3. Its routing came from a working reference board, and the gate found 12
skew errors on it.

**1. The tuner aims the reference at a level its members can reach.** `rea-hw tune` set the DQS (or CK) pair
`tol/2` below the longest member and then lengthened the short members up to it. When the short members have no
room, they ended up outside the window:
- **Byte 0:** members at -8..+29 ps against DQS0 became -26..+11 ps after tuning, putting DM0 out.

The level is now `lane_target()`:
- **Cap:** never higher than the shortest member + tol (10% margin).
- **Floor:** never lower than the longest member - tol.
- **Centring:** when both margins cannot be kept, centred on the spread. CA was -13..+72 ps against CK, ±44.
- **Unchanged:** lanes that fit already, and spread rules (`lane_spread`).

**2. `join --layers In2.Cu` crashed** with `KeyError: 'F.Cu'`. The pathfinder recorded contested cells on a pad's
own layer, and the congestion grid only exists for the layers asked for.

**3. `join --keep-copper`** keeps every track and via the named nets already have, and only adds copper. Without
it, moving the CK run to In2 between its vias re-routed the fan-out too: those vias sit 2 mm from the balls, so
they are not "fixed". The result had a via in a BGA ball (UD1 K7) and one in a 0201 pad.

Tau Zero, `gates --only board.ddr` (rea's delay model; package delays not included):

| | before | after |
|---|---|---|
| skew errors | 12 | 0 |
| CA vs CK (±44 ps) | -27..+58 | -20..+31 |
| byte 0 DQ/DM vs DQS0 (±22 ps) | -42..-18 | -20..+17 |
| byte 1 DQ/DM vs DQS1 (±22 ps) | -13..+2, DQS1 P/N 15.1 | -21..-5, P/N 0.0 |
| CK P/N (2 ps) | 4.7 | 0.1 |
| DRC errors | 0 | 0 |

The board-side moves (DQS0, CK, ODT and A0 onto the empty In2 between their vias) were done with these tools from
tau's `tools/rescope/to_in2.py`. tests/test_core.py: `test_v259_lane_target_keeps_short_members_in_window_and_join_keeps_copper`.

## v258 · FreeRouting leaves ignored net classes alone again

`rea-hw route` passes the high-speed classes to FreeRouting as classes to leave alone, so the planned
DDR, HDMI and USB routing stays as hs-route drew it. On FreeRouting 2.5.0 that stopped working:
- **Deprecated flag:** "-inc" is deprecated. FreeRouting warns and then routes every class. A Tau Zero
  run that should have routed only the DDR command bus routed all 591 nets.
- **Fan-out stage:** with the class list given through the supported setting
  (`--router.autorouter.ignore_net_classes`), the autorouter skips those classes. Its BGA fan-out stage
  does not check the list, though, and escaped every SMD pin, adding 189 Power and 240 Default stubs.

v258 passes the setting and turns fan-out off whenever classes are ignored (`route.ignore_args`). This
was measured on the Tau Zero 6-layer board, whole-board route, 6 passes, HS classes ignored:

| | before (v257) | v258 |
|---|---|---|
| unconnected after (from 378) | 240 | 246 |
| DRC errors from FreeRouting copper | 26 | 2 |
| HDMI / USB tracks changed | 5 / 19 | 0 / 0 |

Found on the way but not changed:
- **Enlarged existing vias:** `dsn_rules` grows every via padstack, the board's existing vias too. On
  Tau that shows up as 544 "pre-existing" via-to-via violations: FreeRouting reports them and
  treats those spots as blocked.
- **Opt-in workaround:** `REA_DSN_FIXED_VIAS` keeps the existing vias at real size and cuts the count to
  341, but KiCad rejects the renamed padstacks on import.

Test: `test_v258_freerouting_ignores_classes_by_setting_without_fanout`.

## v257 · Tap pads down to their inner plane on standard boards

On a through-via board every GND and power pad reaches its inner plane through a via beside the pad.
`stitch-ground` only joins outer GND islands with laser microvias and refuses boards without HDI. So
Tau Zero's 6-layer board kept 174 GND and 151 power pads open after its planes and the In4 power split
were in: a third of its 499 unconnected items.

`rea-hw plane-taps` (planetap.py) works from KiCad's own unconnected report:
1. Every open pad of a net with inner-layer fill gets the nearest legal through-via spot inside that
   net's fill, a via and a stub. `via_spots` applies the exact clearance, hole and edge rules on every
   layer.
2. One refilled DRC follows. Every tap that takes part in a new error is removed, and the pass repeats.

Same board, 101 s:
- 251 taps
- unconnected 499 → 342
- GND opens 174 → 17
- power opens 151 → 100
- 0 DRC errors

The 67 refused pads have no legal spot inside their plane within 1.2 mm (dense decoupling and the PMIC);
they need routed stubs or a placement change. The test covers the candidate selection: the
unconnected-pad parser, inner-fill plane nets, and that non-plane nets and non-pad items are skipped.
