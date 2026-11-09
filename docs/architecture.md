# Architecture

rea-hardware has three layers. Only the middle one uses an LLM.

```
MCP host (Claude Code / Codex / Cursor / Gemini)        rea-hw CLI
        \                                                /
         \-- MCP: hw_build_start, hw_gates, hw_parts_*, hw_measure, hw_delegate ... --/
                                   |
                         pipeline.py (orchestrator)
                                   |
        +-------------- ACP client (acp/) ---------------+
        |  copper-pilot acp  |  claude-agent-acp  |  codex-acp  |  gemini  |  cursor  |
        +-------------------------------------------------+
                                   |
      deterministic layer: spec.py, scaffold.py, gates/, mech/, cad.py, lcsc.py, measure.py,
                           fab.py, render.py, readme.py, kicad.py (kicad-cli + s-expr reader)
```

## Design rules

1. **One contract.** `rea/spec.yaml` is written once in the scope phase and validated by `spec.py`.
   Parallel agents never talk to each other; they both build against the spec. Gates check each one
   against it.
2. **Generate what can be derived.** rea writes the KiCad project (fab rules, stackup, outline, holes),
   the test suite, Makefile, fab package, renders, video and README. Agents only do the creative parts:
   circuit, layout, enclosure shape.
3. **Gates are the only evidence.** Every gate reads real files: the KiCad schematic and PCB, kicad-cli
   ERC/DRC JSON, KiCad's own 3D export, enclosure STLs, and the live catalog. Agents see the gate output
   in their fix prompts and can run gates themselves (`rea-hw gates`).
4. **Checks that can fail.** The collision engine self-tests on every run (planted overlap, planted
   gap). The repo's own tests include must-fail fixtures: wrong assembly order, a seated interference,
   a covered opening. A known-answer test runs the gates on the hand-steered reference build and expects
   its documented defects.
5. **Measured.** Every run writes `rea/runs/<run>/metrics.json` (stage times, agent turns, fix rounds,
   failing gates per round, fidelity) so pipeline changes are compared by data (`rea-hw bench`).

## Frames

| Frame | Used by | Origin / axes |
|---|---|---|
| Board | `board.placement`, KiCad PCB | outline top-left = (0, 0), x right, y down, mm |
| World | enclosure STLs, purchased parts, assembly directions, KiCad STL/GLB export | X = x, Y = -y, Z out of the board's front face; board at Z 0..t |
| Front view | `fidelity.must_match`, `rea-hw measure` | product top-left in the photo, x right, y down, mm |

`envelope.front_origin_world_mm` ties the front view to the world frame. That's how `mech.openings` ray
tests a photo feature against the enclosure.

## Pipeline stages

| Stage | Who | Exit gates |
|---|---|---|
| scope | 1 agent + photos | `spec.valid`, `inputs.present`, `brand.clean` |
| (scaffold) | rea | - |
| electrical | agent A | `kicad.*`, `board.contract`, `sourcing.bom` |
| mechanical | agent B (parallel with A) | `mech.meshes`, `mech.openings`, `mech.assembly` |
| integration | agent B | `integration.assembly` with the real KiCad PCBA |
| package | rea | `fab.package`, `video.build` |
| judge | independent agent | `fidelity.judge` |
| final | rea | all gates, pytest, commit |
