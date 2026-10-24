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
