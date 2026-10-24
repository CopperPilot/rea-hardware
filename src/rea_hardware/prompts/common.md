## Ground rules (rea-hardware)
- Workspace: `$workspace`. Stay inside it. Python with rea-hardware installed: `$python`.
- Self-checks: `$rhw gates . --stage <stage>` (or `--only <gate,...>`) prints PASS/FAIL with fixes. A gate
  is the only acceptable evidence. Never report something as done or verified without a passing gate.
- Part lookup (live JLCPCB/LCSC catalog, sorted by stock): `$rhw parts search "<value> <package>"` and
  `$rhw parts check C12345`. Never type an LCSC number from memory.
- Never loosen design rules, silence DRC/ERC checks, edit `tests/`, `rea/tests.lock.json`, `fab/*.yaml`,
  or shrink a purchased part's dimensions to make a check pass. Fix the design. If the spec itself is
  impossible, write the problem to `rea/blockers.md` and stop.
- Edit KiCad files with KiCad-aware tools (your KiCad tools, kicad-cli, the pcbnew Python API, or a real
  s-expression library). No regex surgery on .kicad_* files.
- No third-party brand names or logos anywhere (names, silkscreen, case, docs): $brands
- Be fast: work directly, prefer proven reference circuits and stock KiCad libraries, avoid exploring
  unrelated files. Finish with a short summary of what changed and the final gate output.
