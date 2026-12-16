"""Release check (v184): nothing leaves the workspace unless the gates pass on exactly the files that leave.

tau-zero (16 Dec 2026): the board was published by copying files into a repo by hand. The gate run on the workspace
said FAIL (board.ddr 115 errors, board.high_speed 25, board.route_quality 24, board.decoupling 5), and the copied
.kicad_pcb and Gerbers were not even the checked state (stale zone fills). ``rea-hw publish`` refused failing gates,
but nothing stopped the manual route, and ``opensource`` exported regardless.

``check`` runs the electrical and package gates on the workspace and, given the directory about to be published,
compares every board file and fab archive in it with the workspace's own, byte for byte.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

RELEASE_STAGES = ["electrical", "package"]
COMPARED = ("*.kicad_pcb", "*.kicad_sch", "*-gerbers.zip", "*-bom.csv", "*-cpl.csv")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check(workspace: str | Path, publish_dir: str | Path | None = None, offline: bool = True,
          gates_report: dict | None = None) -> list[str]:
    """Problems that block a release; empty means go."""
    from .gates import run_gates

    ws = Path(workspace).resolve()
    problems: list[str] = []
    report = gates_report or run_gates(ws, stages=RELEASE_STAGES, offline=offline)
    for g in report.get("gates", report.get("results", [])):
        if g.get("status") in ("FAIL", "ERROR"):
            errs = [f.get("message", "") for f in g.get("findings", []) if f.get("severity") == "error"]
            problems.append(f"gate {g.get('id')} {g.get('status')}: {len(errs)} error(s), first: "
                            f"{(errs or [''])[0][:200]}")
    if publish_dir is not None:
        pub = Path(publish_dir).resolve()
        mine: dict[str, list[Path]] = {}
        for pat in COMPARED:
            for f in ws.rglob(pat):
                if "build" in f.relative_to(ws).parts or ".git" in f.parts:
                    continue
                mine.setdefault(f.name, []).append(f)
        for pat in COMPARED:
            for f in pub.rglob(pat):
                if ".git" in f.parts:
                    continue
                cands = mine.get(f.name)
                if not cands:
                    problems.append(f"{f.relative_to(pub)} is not a file of the checked workspace")
                elif _sha(f) not in {_sha(c) for c in cands}:
                    problems.append(f"{f.relative_to(pub)} differs from the checked workspace's "
                                    f"{cands[0].relative_to(ws)}: publish the checked file")
    return problems
