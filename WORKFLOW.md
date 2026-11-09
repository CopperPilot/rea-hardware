# Image → manufacturable hardware: the CopperPilot workflow

This is the generalized playbook for going from **one photo and a vague prompt** ("make me
this") to a repo that a fab house can build and an assembler can put together. It is derived
from the Game Boy-style handheld build ([case study](docs/case-study-retro-handheld.md)). Every
gate below exists because that build either succeeded *because of* it, or a human had to catch
its absence. The rules that apply across all phases are in [`GUARDRAILS.md`](GUARDRAILS.md).

```
 photo + prompt
   │
   ▼
 P0 Intake ─► P1 Observe ─► P2 Spec ──(human: approve spec)──► P3 Research ─► P4 Plan + tests-first
                                                                                 │
                                                       (human: approve plan) ◄───┘
                                                                                 ▼
 P5 Libraries ─► P6 Schematic ─► P7 PCB ─► P8 Mechanical + assembly ─► P9 Manufacturing package
                                                                                 │
                                                                                 ▼
                                              P10 Independent validation ─► P11 Release (PR)
```

Each phase has **inputs**, **artifacts** (files in the repo, never only chat text), and an
**exit gate**: a command whose output proves the gate. A phase is done when its gate command
passes. The agent saying so doesn't count.

---

## Fab profile (chosen in P2, used everywhere after)

The fab house is a parameter. Default: **JLCPCB + LCSC parts**. (The handheld used Lion
Circuits.) Before any layout:

- Write `fab/<house>.yaml` with:
  - board limits: min trace/space, min drill, annular ring, copper-to-edge, min board size or
    assembly panel size, layer count, finish;
  - assembly limits: supported part library (JLC Basic/Extended/consigned), BOM and CPL
    column formats, rotation conventions.
- Each number carries its **source URL and retrieval date**.
- Apply it to `.kicad_pro` / `.kicad_dru`, then **freeze**. Every later DRC is measured against
  this file, and a test asserts the project rules are no looser than it.

---

## P0: Intake and toolchain gate

| | |
|---|---|
| Inputs | Workspace, attached images, prompt |
| Do | **Workspace:** confirm the images, any existing `.copperpilot/` plan and the libraries exist *inside the working tree*. Commit them if a worktree may be created later. **Toolchain:** pin and record kicad-cli (version), KiCad Python/`pcbnew`, Java + FreeRouting jar (version matched to Java), Python env (`uv`), and the mesh stack (`trimesh`, `manifold3d`, `python-fcl`, `pyvista`). **Kernel smoke test:** one boolean difference that must produce a watertight mesh with the hole present. |
| Artifacts | `.copperpilot/oracle/toolchain.json` |
| Gate | Toolchain script exits 0. If anything is missing, **stop and report**. Don't search `$HOME` for substitutes. |

## P1: Observe the image (reverse-engineer the target)

| | |
|---|---|
| Do | **Identify the product:** model name, generation, published dimensions (web search). **Inventory** every visible feature: controls, ports, displays, indicators, fasteners, textures, logos. **Turn the photo into millimetres** using a known-size anchor: a USB-C port is 8.94 mm wide, a published body size, a standard button cap. Record each feature's position and size with how it was derived. **Mark brand marks and logos** for exclusion. |
| Artifacts | `.copperpilot/notes/observation.md`: feature table (feature, view, position mm, size mm, derivation, confidence). Annotated copies of the input images. |
| Gate | Every feature in the photo is either in the table or explicitly marked out of scope. |

## P2: Spec and clarifying questions

| | |
|---|---|
| Do | **Separate must-match from free:** form factor and control layout must match the photo; internals are free. **Ask only questions that change the architecture**, each with options and a recommended default. In the handheld this was: power source (removable LiPo + USB-C), MCU/display class, fab house, quantity and cost target, fidelity (look-alike vs. same-size). Pick defaults for everything else and write them down. **Give every requirement an ID and an acceptance test.** |
| Artifacts | `.copperpilot/spec.md` (requirements table: ID, requirement, source [photo / user / default], acceptance test). `fab/<house>.yaml`. `gates.json` clarification entry. |
| Gate | **Human approves the spec.** This is the cheapest place to be wrong. |

## P3: Research (parallel survey)

| | |
|---|---|
| Do | Fan out survey workers: (a) open-source reference designs per functional block; (b) part selection; (c) fab DFM/assembly capabilities; (d) mechanical, meaning bought-part drawings and enclosure approach. **Reference designs** are cloned, upgraded to the target KiCad, and logged with URL, revision, license and blocks covered. Copy proven circuits; don't invent them. **Parts:** every part gets an MPN, a **distributor part number checked live** (LCSC `Cxxxx` for JLCPCB, with stock and Basic/Extended), a datasheet URL, and a footprint and 3D model present in the library. **Bought modules** (display, battery, connectors) get a **datasheet-dimensioned mechanical model**: outline, thickness, connector position, pinout. |
| Artifacts | `references/<id>/{findings.md,reference.json}`, `oracle/provenance.jsonl`, `notes/architecture-and-pinout.md` (block diagram, power budget, every MCU pin assigned), `notes/library-audit.md`, `bom/parts.csv` (MPN, LCSC, stock, datasheet, footprint, 3D model, verified_at), `mech/purchased/<part>.yaml` (dimensions with datasheet page refs) |
| Gate | `pytest tests/test_sourcing.py`: every BOM line resolves at the distributor, is in stock, and has a footprint and 3D model that exist. The display/battery/connector dimensions in `mech/purchased` match the BOM MPNs. |

## P4: Plan, with tests written first

| | |
|---|---|
| Do | **Break the work into units:** library → schematic blocks → PCB setup → placement → routing → enclosure → assembly → manufacturing. Each unit has an intent, its oracle (reference/note), and an **exit criterion as a command**. **Write the pytest suite now, from the spec**, before any design exists. Tests start red. Expected values come from `spec.md`, `fab/*.yaml` and `mech/purchased/*.yaml`, never from the design under test. **Write the assembly plan** `mech/assembly.yaml`: ordered steps, each with part, insertion vector, travel distance and preconditions. It drives both tests and renders. |
| Artifacts | `plans/<name>.plan.md`, `tests/` (red), `mech/assembly.yaml`, `Makefile` skeleton |
| Gate | **Human approves the plan.** `pytest --collect-only` lists the planned tests. |

## P5: Libraries

| | |
|---|---|
| Do | **Stock KiCad parts first.** For custom parts, build them in the project library (`libs/<proj>.kicad_sym`, `.pretty`) from the datasheet, with a 3D model. Register them in the project `sym-lib-table`/`fp-lib-table`. |
| Gate | Every symbol, footprint and model in the BOM resolves. No stock footprint is modified. If a change is needed, copy it into the project library and record why. |

## P6: Schematic

| | |
|---|---|
| Do | **Work in staging:** `.copperpilot/tmp/staging/<unit>/{baseline,candidate}`, then promote. **Edit through a real s-expression library or the CopperPilot/KiCad APIs, never regex.** Parse the file back after every write. Add blocks one at a time, copying the reference design for each. After each block: ERC, a netlist export, and **netlist assertions** (each spec'd connection exists; no pin is on the wrong net). Render to PNG and look at it: overlaps, readability. |
| Artifacts | `.kicad_sch`, `build/erc.json`, schematic PDF |
| Gate | `kicad-cli sch erc` has 0 errors, **and 0 warnings or each warning listed as an exception the user approved**. Netlist tests are green. |

## P7: PCB

| | |
|---|---|
| Do | **Setup:** stackup and rules from the frozen fab profile. Outline, mounting holes and keepouts come **from the mechanical spec**, the same parameters the enclosure uses. **Sync** schematic to PCB. **Placement:** user-facing parts (switches, connectors, display connector) at the mm coordinates from P1/P3. Measure footprints before placing them. Respect antenna keepouts as specified. **Routing:** route critical nets first (USB diff pair, power), then autoroute the rest (FreeRouting skill). Pour zones and refill. If the planned stackup (for example a power plane) can't be kept, **stop and ask**. Don't quietly drop it. **Review:** `kicad-cli pcb render` top and bottom, then look at them. |
| Artifacts | `.kicad_pcb`, `build/drc.json`, renders |
| Gate | `kicad-cli pcb drc --schematic-parity --refill-zones` has 0 violations, 0 unconnected and **0 parity issues**. A test asserts the project rules are no looser than `fab/<house>.yaml` and that no rule severity was set to `ignore` without approval. Every footprint has a 3D model. |

## P8: Mechanical and assembly

| | |
|---|---|
| Do | **Enclosure generator:** one parametric script driven by the same mechanical parameters as P7. **The PCBA geometry is the KiCad export only:** `kicad-cli pcb export step`/`glb`/`stl`. Never a placeholder box. **Bought parts** come from the `mech/purchased` models. **Collision checks, both static and along each insertion path:** auto-generate **all pairs** of parts from the assembly plan. Check them (a) fully seated, with a minimum clearance per pair type, and (b) along each insertion path, sampled all the way to seated at a step no larger than half the thinnest wall, against everything already installed. Snap fits need an engagement-depth and deflection-strain check, not just bounding boxes. Check printability: wall thickness, overhangs. **Visual review:** side-by-side with the input photo (same viewpoints), and an assembly video rendered **from `assembly.yaml`**. Extract frames and assert that parts actually move between frames. |
| Artifacts | `case/generate_case.py`, `case/models/*.stl`, `case/models/<proj>_pcba.{step,glb}`, `docs/images/comparison_*.png`, `docs/images/assembly.mp4` |
| Gate | `pytest tests/test_case.py tests/test_assembly_e2e.py` is green. The suite includes **a deliberately broken fixture that must fail** (for example a keycap moved 1 mm into its switch), which proves the collision test can fail. |

## P9: Manufacturing package

| | |
|---|---|
| Do | Run `make fab`: Gerbers, drill, IPC-356, BOM and CPL **in the fab's exact column format**, assembly drawing PDF, STEP. Panelize if the board is under the assembly minimum. Check the BOM against `bom/parts.csv` (LCSC numbers, stock). Check the CPL against the PCB (every SMT part present, rotation offsets applied). |
| Gate | `pytest tests/test_manufacturing.py`: files exist and parse; BOM ↔ CPL ↔ PCB refdes sets are equal; every LCSC number is valid and in stock. Optionally, upload to the fab's quote/DFM preview and save the result. |

## P10: Independent validation

| | |
|---|---|
| Do | `copper-pilot validate --profile release --gate full --context .copperpilot/spec.md` runs read-only, independent reviewers. Use the fix loop: `--emit-fix-prompt`, fix only the cited finding IDs without loosening rules, then re-run the failing stage. Run the full `make all` (fmt-check, lint, ERC, DRC, test). |
| Gate | Validate exits 0 (PASS) and `make all` exits 0. Both reports are saved under `build/` and linked from the README. |

## P11: Release

| | |
|---|---|
| Do | **README generated from results:** test counts, DRC/ERC numbers and BOM come from the reports produced in this run, never typed. Include renders, the photo comparisons, the assembly video, the BOM, and the fab and order instructions. Publish design notes to `docs/`, not to gitignored `.copperpilot/`. **Open a PR** with before/after images and a section on deviations from the spec and plan. **Merging needs the human.** |
| Gate | **Human review of the PR.** |

---

## Definition of done (all must be green, with evidence files)

- [ ] ERC: 0 errors; warnings either 0 or approved
- [ ] DRC with schematic parity and refilled zones: 0 / 0 / 0
- [ ] Project rules ≥ fab profile; no unapproved `ignore` severities
- [ ] Every BOM line: distributor PN verified live, in stock, datasheet, footprint, 3D model
- [ ] Bought-part mechanical models match their BOM MPNs
- [ ] KiCad-exported PCBA + enclosure + bought parts: 0 collisions seated, 0 along every insertion path, clearances ≥ floors
- [ ] Assembly video rendered from the same `assembly.yaml` the tests use; frames inspected
- [ ] Side-by-side comparisons with the input photo
- [ ] Manufacturing package in the fab's format; BOM/CPL/PCB consistent
- [ ] `copper-pilot validate --profile release` PASS
- [ ] Spec/plan deviations listed in the PR
- [ ] Human approved: spec, plan, PR

## Test suite map

| File | Asserts | Expected values come from |
|---|---|---|
| `tests/test_sourcing.py` | Distributor PNs, stock, datasheet, footprint and model presence | `bom/parts.csv` vs. live lookup |
| `tests/test_schematic.py` | ERC; spec'd connections in the netlist; no stray pins on power nets | `spec.md`, `architecture-and-pinout.md` |
| `tests/test_pcb.py` | DRC + parity; outline/stackup; rules ≥ fab; key placements; 3D models | `fab/*.yaml`, mechanical spec |
| `tests/test_case.py` | Watertight meshes, wall thickness, cutouts actually present (ray test), snap engagement | mechanical spec |
| `tests/test_assembly_e2e.py` | All-pairs static and per-path collisions, using KiCad PCBA and datasheet parts; includes a must-fail fixture | `mech/assembly.yaml`, `mech/purchased/*.yaml` |
| `tests/test_manufacturing.py` | Gerbers/drill/BOM/CPL present and consistent | `fab/*.yaml` |
