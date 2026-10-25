"""Hosted design review: run `copper-pilot validate` on one board and summarise its findings.

ERC/DRC prove a board is drawn consistently; they cannot tell that a 20-pin header will not mate with a 200-pin
compute module, or that a USB-C port without CC pull-ups will never power up. CopperPilot's validate graph
reviews architecture, power tree and boot path against datasheets. rea runs it per board once the board passes
its deterministic gates, feeds P0/P1 findings back to that board's electrical agent, and records the result
for the `review.design` gate.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path

DEFAULT_CHECKS = "arch.review"


def _copy_board(project, dest: Path) -> Path:
    src = project.pro.parent
    for f in (project.pro, project.sch, project.pcb):
        if f.exists():
            shutil.copy(f, dest / f.name)
    for extra in ("fp-lib-table", "sym-lib-table"):
        if (src / extra).exists():
            shutil.copy(src / extra, dest / extra)
    for sub in src.iterdir():
        if sub.is_dir() and (sub.suffix in (".pretty",) or sub.name in ("libs", "lib", "3dmodels")):
            shutil.copytree(sub, dest / sub.name, dirs_exist_ok=True)
    for sch in src.glob("*.kicad_sch"):
        if not (dest / sch.name).exists():
            shutil.copy(sch, dest / sch.name)  # hierarchical sheets
    return dest


async def run_review(workspace: Path, project, board_id: str, checks: str = DEFAULT_CHECKS,
                     timeout_s: float = 2400) -> dict:
    workspace = Path(workspace)
    build = workspace / "build" / "rea"
    build.mkdir(parents=True, exist_ok=True)
    out_dir = build / f"validate-{board_id}"
    context = [str(p) for p in (workspace / "rea" / "spec.yaml", workspace / "inputs" / "prompt.md") if p.exists()]
    summary: dict = {"board": board_id, "checks": checks}
    with tempfile.TemporaryDirectory(prefix=f"rea-review-{board_id}-") as td:
        snap = _copy_board(project, Path(td))
        cmd = ["copper-pilot", "validate", str(snap), "--only", checks, "--gate", "full", "--out", str(out_dir)]
        if context:
            cmd += ["--context", *context]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            summary["exit_code"] = proc.returncode
            summary["log_tail"] = out.decode(errors="replace")[-1500:]
        except (FileNotFoundError, asyncio.TimeoutError) as exc:
            summary.update(verdict="ERROR", error=f"{type(exc).__name__}: {exc}")
            (build / f"review-{board_id}.json").write_text(json.dumps(summary, indent=1))
            return summary
    runs = sorted((out_dir / "runs").glob("*/report.json")) if (out_dir / "runs").exists() else []
    if not runs:
        summary.update(verdict="ERROR", error="validate produced no report")
    else:
        report = json.loads(runs[-1].read_text())
        findings = []
        for r in report.get("results", []):
            for f in r.get("findings", []) or []:
                if f.get("grounded") is False:
                    continue
                findings.append({k: f.get(k) for k in ("severity", "title", "detail", "suggested_action", "locator",
                                                         "evidence", "confidence")} | {"check": r.get("check_id")})
        sev = [f["severity"] for f in findings]
        summary.update(verdict=report.get("verdict"), p0=sev.count("P0"), p1=sev.count("P1"), p2=sev.count("P2"),
                       findings=findings, report=str(runs[-1].with_name("REPORT.md").relative_to(workspace)))
    (build / f"review-{board_id}.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary


def fix_prompt(summary: dict, rhw: str, board_flag: str) -> str:
    items = [f for f in summary.get("findings", []) if f["severity"] in ("P0", "P1")]
    lines = [f"- [{f['severity']}] {f['title']}\n  why: {(f.get('detail') or '')[:600]}\n  action: "
             f"{(f.get('suggested_action') or '')[:400]}" for f in items[:12]]
    return ("An independent datasheet-level design review of your board (CopperPilot validate, "
            f"{summary.get('checks')}) found these blocking problems. Fix every one in the schematic and PCB "
            "(different parts or connectors where needed; do not edit `rea/spec.yaml`, it is locked - the board "
            "placement in it stays as it is), keep the deterministic gates passing "
            f"(`{rhw} gates . --stage electrical,sourcing{board_flag}`), and reply with what you changed.\n\n"
            + "\n".join(lines))
