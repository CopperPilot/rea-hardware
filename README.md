<div align="center">

# REA Hardware: Reverse Engineer Anything, for hardware

**Show it a product photo. Get back a manufacturable design.**

Photos + one sentence in -> KiCad schematic and PCB (JLCPCB/LCSC by default), a 3D-printable enclosure,
fab files, a gated pytest suite and a 3D build video out.

</div>

[REA](https://github.com/morluto/rea) gives agents the tools to take software apart. rea-hardware
does the same for physical products. It is an **MCP server** that any coding agent can use (Claude
Code, Codex, Cursor, Gemini). Internally it drives **ACP sub-agents** in parallel: the
[CopperPilot](https://copperpilot.ai) hardware agent by default, or Claude, Codex, Gemini or Cursor.
It holds every one of them to **deterministic gates** they cannot talk their way past.

```text
photos + "build me one of these"
        |
   scope agent  ->  rea/spec.yaml  (the contract: features in mm, parts with live LCSC numbers,
        |                           board placement, enclosure parts, assembly order)
        +-- rea writes the KiCad project: fab rules, stackup, outline, mounting holes
        |
   electrical agent  ||  mechanical agent        (in parallel, both against the contract)
   schematic + PCB       enclosure (manifold3d)
        |
   integration: real KiCad-exported PCBA vs enclosure, every pair, seated and along every insertion path
        |
   package (deterministic): Gerbers, drill, BOM + CPL in fab format, STEP, renders, build video, README
        |
   independent judge agent: renders vs the input photos
        |
   gates + pytest + git commit
```

## Results so far

Unattended builds from the bundled examples (copper-pilot, Intelligence effort, KiCad 10, JLCPCB).
Every run below had zero human messages, and every gate reads the real files. Full log, including the
failures: [`EXPERIMENTS.md`](EXPERIMENTS.md).

| Run | Product | Wall clock | Gates | Fidelity (strict judge) |
|---|---|---|---|---|
| i1 (v1) | retro-handheld | 61 min | 16/17 (brand-filter false positive) | 8* |
| i2 (v2) | retro-handheld | 52 min | 17/17 | 8 |
| i3 (v3) | retro-handheld | 48 min | 17/17 | 7 |
| i1 (v1) | smart-band | 56 min | 17/17 | 8* |
| i2 (v2) | smart-band | 75 min | 17/17, but the agent edited the spec (led to `spec.locked`) | 4 -> 7 |

\* lenient v1 judge; from v2 the judge scores silhouette/proportions separately.

The same photos were hand-steered to a design in about 1.5 days of sessions and three rounds of human
pushback, and the result still shipped 41 schematic-parity conflicts. The known-answer test in
`tests/` finds those automatically.

## Quick start

```bash
pip install "rea-hardware[video]"      # needs KiCad 10 (kicad-cli) on PATH
rea-hw doctor                          # KiCad, geometry kernel, ACP agents, copper-pilot login

# Register the MCP server with your agent host(s)
rea-hw setup claude codex cursor
```

Then ask your agent:

```text
Use rea-hardware to build the device in ~/photos/handheld/*.jpg: "a handheld retro console that
plays simple 2D games and charges over USB-C". Put it in ~/builds/handheld.
```

Or run it from the terminal:

```bash
rea-hw build ~/builds/handheld --images ~/photos/handheld --prompt "A handheld retro console that plays simple 2D games"
rea-hw build ~/builds/handheld --example retro-handheld            # bundled example
rea-hw build ~/builds/band --images band/*.jpg --prompt "..." --mech-agent claude
```

`copper-pilot` runs in **Intelligence** effort when your account allows it and falls back to
Balanced otherwise (`--effort` overrides). Log in once with `copper-pilot auth login`.

## What you get

```text
<workspace>/
  inputs/                 your photos (originals + agent-sized copies) and prompt
  rea/spec.yaml           the scope contract (features, board, parts, enclosure, assembly order)
  hardware/*.kicad_*      KiCad 10 project; every part has a live LCSC number
  case/generate_case.py   parametric enclosure -> case/out/*.stl (watertight)
  fab/                    gerbers zip, drill, BOM + CPL (JLCPCB columns), STEP, schematic PDF
  docs/                   renders, input-vs-build comparisons, build-video.mp4
  tests/test_design.py    one pytest case per gate (locked; the agents cannot edit it)
  rea/runs/<run>/         metrics.json, events, full agent transcripts
  README.md, Makefile     generated from the reports, never typed
```

## What it costs to make

At the end of a build `fab/quote.json` and `fab/QUOTE.md` give what five units cost to have made at JLC (JLCPCB, LCSC,
JLC3DP, JLCCNC), line by line: which service and subtype makes each board and part, whether the design fits that
service's limits, and where each number came from (`published` on a JLC page, `live` from the parts catalogue,
`assumption` where JLC only quotes on request, `agent` where the review found and cited a price). A CopperPilot agent
reviews the first estimate against the design files and the web before it is final, and says what JLC will not do
(final assembly, cables, moulding).

```
rea-hw quote .               # price a finished workspace
rea-hw quote-benchmark       # one case for every JLC service subtype
```
What JLC can do and what it costs is in `src/rea_hardware/data/jlc/capabilities.yaml` (every price with its source).
It is an estimate, not a quote: JLC publishes prices for board assembly and a few board and printing offers only.

## The gates

Everything an agent claims is re-checked by code reading the real files:

| Stage | Gate | Checks |
|---|---|---|
| scope | `spec.valid`, `inputs.present`, `brand.clean` | contract complete and consistent; no third-party brand marks anywhere |
| sourcing | `sourcing.bom` | every placed part has an LCSC number that exists **and is in stock** (live JLCPCB catalog) |
| electrical | `kicad.erc`, `kicad.drc` | ERC 0 errors; DRC **with schematic parity** and refilled zones: 0 / 0 / 0 |
| | `schematic.plan`, `schematic.drawing` | the schematic follows a written block plan (every part in one titled block); parts are wired to their neighbours, not hung on net labels; no crowded sheet |
| review | `schematic.review` | a reviewer that did not draw it looks at pictures of every sheet and block: no open P0 or P1 |
| | `kicad.rules` | project rules no looser than the fab profile, nothing silenced, real copper meets the minimums |
| | `board.contract`, `kicad.models` | outline, holes and user-facing parts where the spec says; every footprint has a 3D model |
| mechanical | `mech.meshes`, `mech.openings` | watertight parts, envelope size, a real opening for every display/button/port (ray test) |
| | `mech.assembly` | every pair of parts collision-free when seated, and along every insertion path in assembly order; self-test proves the checker can fail |
| integration | `integration.assembly` | the same, with the **KiCad-exported populated board** |
| package | `fab.package`, `video.build` | gerbers/drill/BOM/CPL consistent with the PCB; video exists and actually moves |
| release | `tests.integrity`, `fidelity.judge` | tests untouched; independent judge scores renders vs photos |

Run them any time: `rea-hw gates <workspace>` or `make test` inside a generated repo.

## MCP tools

| Tool | What it does |
|---|---|
| `hw_build_start` / `hw_build_status` | full background build and progress (stage timings, gate rounds) |
| `hw_gates` | run any gate subset and get the failing findings |
| `hw_parts_search` / `hw_parts_check` | live JLCPCB/LCSC lookup (in-stock, basic first) |
| `hw_spec_schema` / `hw_spec_validate` | the scope contract |
| `hw_kicad_project` | generate the KiCad project from the spec |
| `hw_package` | fab files, renders, build video, README |
| `hw_delegate` | hand one focused task to an ACP sub-agent (copper-pilot by default) |
| `hw_doctor`, `hw_workflow` | toolchain check; the workflow and guardrails |

## ACP agents

| Name | Command | Notes |
|---|---|---|
| `copper-pilot` (default) | `copper-pilot acp` | KiCad-native hosted agent; Intelligence if your plan allows |
| `claude` | `npx -y @agentclientprotocol/claude-agent-acp` | |
| `codex` | `npx -y @agentclientprotocol/codex-acp` | needs `codex login` or `OPENAI_API_KEY` |
| `gemini` | `npx -y @google/gemini-cli --experimental-acp` | |
| `cursor` | `cursor-agent acp` | override with `REA_HW_AGENT_CURSOR_CMD` |

Any ACP agent works: `--agent "my-agent --acp"` or `REA_HW_AGENT_<NAME>_CMD`.

## Examples

- [`examples/retro-handheld`](examples/retro-handheld): 4 photos of a vertical handheld console.
  The hand-steered build of the same photos is at
  [copperpilot-retro-handheld](https://github.com/CopperPilot/copperpilot-retro-handheld).
- [`examples/smart-band`](examples/smart-band): a screenless strap tracker (bring your own photos).

## How it was built, and how it is being tuned

- [`docs/case-study-retro-handheld.md`](docs/case-study-retro-handheld.md): the hand-steered build this
  tool automates: what worked, and what a human had to catch.
- [`WORKFLOW.md`](WORKFLOW.md) and [`GUARDRAILS.md`](GUARDRAILS.md): the playbook and the 33 rules the
  gates enforce.
- [`EXPERIMENTS.md`](EXPERIMENTS.md): the lab notebook. Every pipeline change is measured on both
  examples (time to green, fix rounds, gates, fidelity).

## Responsible use

Use rea-hardware to learn how products work and to build your own designs. Generated designs exclude
third-party logos and product names (`brand.clean` enforces this). You are responsible for respecting
patents, trade dress and the terms of the photos you use. Not affiliated with any product maker.

MIT licensed.
