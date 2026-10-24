"""rea-hardware MCP server: hardware reverse engineering tools for any MCP host (Claude Code, Codex,
Cursor, ...). Long builds run as background processes that drive ACP sub-agents (copper-pilot by
default); the host polls ``hw_build_status``. Deterministic checks are exposed directly so the host
agent can verify any claim itself."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import __version__

INSTRUCTIONS = """rea-hardware turns product photos plus a short prompt into a manufacturable hardware design:
KiCad schematic and PCB (JLCPCB/LCSC by default), a 3D-printable enclosure, fab files, a gated pytest
suite and a 3D build video.

Typical flow: hw_build_start(workspace, images=[...], prompt="...") -> poll hw_build_status every few
minutes -> read the README and gate report in the workspace. Gates (hw_gates) are the only evidence of
correctness: never report a design as working, sourced, collision-free or manufacturable unless the
matching gate passes. Use hw_parts_search/hw_parts_check instead of recalling part numbers. Never
loosen design rules or tests to pass a gate. Avoid third-party brand names in generated designs."""

mcp = MCPServer("rea-hardware", instructions=INSTRUCTIONS)


def _ws(workspace: str) -> Path:
    p = Path(workspace).expanduser().resolve()
    return p


def _compact(report: dict, max_findings: int = 6) -> dict:
    out = {"verdict": report["verdict"], "counts": report["counts"], "report_path": report.get("report_path"),
           "gates": []}
    for r in report["results"]:
        out["gates"].append({
            "id": r["id"], "status": r["status"], "title": r["title"],
            "errors": [f"{f['message']}" + (f" @ {f['where']}" if f["where"] else "") for f in r["findings"]
                       if f["severity"] == "error"][:max_findings],
            "metrics": {k: v for k, v in r.get("metrics", {}).items() if isinstance(v, (int, float, str))},
        })
    return out


@mcp.tool()
def hw_doctor() -> str:
    """Check the local toolchain: kicad-cli, geometry stack, video extras, ACP agents, copper-pilot login."""
    proc = subprocess.run([sys.executable, "-m", "rea_hardware", "doctor"], capture_output=True, text=True, timeout=120)
    return proc.stdout + proc.stderr


@mcp.tool()
def hw_build_start(workspace: str, images: list[str] | None = None, prompt: str = "", example: str = "",
                   agent: str = "copper-pilot", mech_agent: str = "", judge_agent: str = "", effort: str = "auto",
                   fab: str = "jlcpcb", video: bool = True, label: str = "") -> dict:
    """Start a full build in the background: photos + prompt -> spec -> parallel electrical/mechanical agents ->
    integration -> fab files, renders, build video -> fidelity judge -> gates. Returns immediately; poll
    hw_build_status. `agent` is any ACP agent (copper-pilot default; claude, codex, gemini, cursor).
    `effort` auto picks copper-pilot Intelligence when the account allows it, else Balanced."""
    ws = _ws(workspace)
    ws.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "rea_hardware", "build", str(ws), "--agent", agent, "--effort", effort, "--fab", fab]
    if images:
        cmd += ["--images", *[str(Path(i).expanduser().resolve()) for i in images]]
    if prompt:
        cmd += ["--prompt", prompt]
    if example:
        cmd += ["--example", example]
    if mech_agent:
        cmd += ["--mech-agent", mech_agent]
    if judge_agent:
        cmd += ["--judge-agent", judge_agent]
    if not video:
        cmd.append("--no-video")
    if label:
        cmd += ["--label", label]
    log = ws.parent / f".{ws.name}.rea-build.log"
    with open(log, "ab") as f:
        proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, start_new_session=True, cwd=str(ws.parent))
    return {"pid": proc.pid, "workspace": str(ws), "log": str(log), "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "next": "call hw_build_status(workspace) every few minutes"}


@mcp.tool()
def hw_build_status(workspace: str, events: int = 15) -> dict:
    """Progress of the latest build in a workspace: stage timings, gate verdicts per round, recent events."""
    ws = _ws(workspace)
    latest = ws / "rea" / "runs" / "latest"
    runs = sorted((ws / "rea" / "runs").glob("2*")) if (ws / "rea" / "runs").exists() else []
    run = latest.resolve() if latest.exists() else (runs[-1] if runs else None)
    if run is None:
        log = ws.parent / f".{ws.name}.rea-build.log"
        return {"status": "not started" if not log.exists() else "starting",
                "log_tail": log.read_text()[-2000:] if log.exists() else ""}
    metrics = json.loads((run / "metrics.json").read_text()) if (run / "metrics.json").exists() else {}
    tail = []
    if (run / "events.jsonl").exists():
        tail = [json.loads(line) for line in (run / "events.jsonl").read_text().splitlines()[-events:]]
    return {"run": str(run), "status": metrics.get("status"), "elapsed_min": round(metrics.get("elapsed_s", 0) / 60, 1),
            "stages": {k: {kk: v.get(kk) for kk in ("seconds", "verdict", "agent_turns", "score") if kk in v}
                       for k, v in metrics.get("stages", {}).items()}, "recent_events": tail}


@mcp.tool()
def hw_gates(workspace: str, stage: str = "", only: str = "", offline: bool = False) -> dict:
    """Run deterministic design gates (ERC, DRC with schematic parity, rules vs fab, board contract, 3D models,
    LCSC sourcing, enclosure meshes/openings, collisions seated and along insertion paths, fab package, video,
    test integrity, fidelity). `stage`/`only` are comma lists. Returns verdict + failing findings."""
    from .gates import run_gates

    stages = [s for s in stage.split(",") if s] or None
    gates = [g for g in only.split(",") if g] or None
    return _compact(run_gates(_ws(workspace), stages, gates, offline=offline))


@mcp.tool()
def hw_parts_search(query: str, limit: int = 8) -> list[dict]:
    """Live JLCPCB/LCSC catalog search (in-stock and basic parts first)."""
    from . import lcsc

    res = sorted(lcsc.search(query, limit=max(limit * 3, 20)), key=lambda p: (-p.basic, -p.stock))
    return [{"lcsc": p.lcsc, "mpn": p.mpn, "package": p.package, "stock": p.stock,
             "library": "basic" if p.basic else "extended", "description": p.description, "datasheet": p.datasheet}
            for p in res if p.stock > 0][:limit]


@mcp.tool()
def hw_parts_check(codes: list[str]) -> list[dict]:
    """Verify LCSC part numbers exist and are in stock (the only acceptable source for a BOM line)."""
    from . import lcsc

    out = []
    for c in codes:
        p = lcsc.lookup(c)
        out.append({"lcsc": c, "found": p.found, "mpn": p.mpn, "stock": p.stock,
                    "library": "basic" if p.basic else ("extended" if p.found else ""), "error": p.error,
                    "datasheet": p.datasheet})
    return out


@mcp.tool()
def hw_measure(image: str, width_mm: float = 0.0, height_mm: float = 0.0, out_dir: str = "") -> dict:
    """Measure a straight-on product photo: outline plus every contrasting region (screen, buttons, ports) with
    centre/size in the front-view frame, in mm when one real dimension is given. Writes an annotated image."""
    from .measure import measure

    known = {"width_mm": width_mm} if width_mm else ({"height_mm": height_mm} if height_mm else None)
    return measure(Path(image).expanduser(), known, Path(out_dir).expanduser() if out_dir else Path(image).expanduser().parent)


@mcp.tool()
def hw_footprint_info(lib_ids: list[str]) -> list[dict]:
    """Courtyard size, pad count and real 3D height above/below the board for stock KiCad footprints
    (e.g. 'Button_Switch_SMD:SW_SPST_PTS645Sx43SMTR92'), from one kicad-cli export."""
    from .footprints import info

    return info(lib_ids)


@mcp.tool()
def hw_spec_schema() -> dict:
    """JSON schema of rea/spec.yaml, the scope contract every phase builds against."""
    from .spec import json_schema

    return json_schema()


@mcp.tool()
def hw_spec_validate(workspace: str) -> dict:
    """Validate rea/spec.yaml (schema + consistency: board fits envelope, placements tied to features, assembly
    covers every part, purchased dims cited)."""
    from .spec import validate_file

    spec, problems = validate_file(_ws(workspace))
    return {"valid": spec is not None and not problems, "problems": problems}


@mcp.tool()
def hw_kicad_project(workspace: str, overwrite: bool = False) -> str:
    """Generate the KiCad 10 project skeleton from the spec: fab rules, stackup, outline at origin, mounting holes."""
    from .scaffold import create_kicad_project
    from .spec import load_spec

    ws = _ws(workspace)
    return str(create_kicad_project(ws, load_spec(ws), overwrite=overwrite))


@mcp.tool()
def hw_package(workspace: str, video: bool = True) -> dict:
    """Deterministic outputs: fab package (gerbers, drill, BOM/CPL in fab format, STEP, PDF), renders,
    reference comparisons, the 3D build video, and README."""
    from . import fab, readme, render
    from .spec import load_spec

    ws = _ws(workspace)
    out = {"fab": fab.build_package(ws, load_spec(ws).fab.profile)}
    out["renders"] = [str(p) for p in render.stills(ws)]
    if video:
        out["video"] = str(render.build_video(ws))
    out["readme"] = str(readme.generate(ws))
    return out


@mcp.tool()
async def hw_delegate(workspace: str, task: str, agent: str = "copper-pilot", images: list[str] | None = None,
                      effort: str = "auto", timeout_min: int = 60) -> dict:
    """Run one task with an ACP sub-agent in the workspace (copper-pilot by default) and return its final
    message. Use for focused work, e.g. 'fix the DRC errors in hardware/'; verify with hw_gates afterwards."""
    from .acp import run_task

    ws = _ws(workspace)
    log = ws / "rea" / "runs" / f"delegate-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    r = await run_task(agent, ws, task, images=[Path(i) for i in images or []], log_path=log, effort=effort,
                       timeout_s=timeout_min * 60)
    return {"stop_reason": r.stop_reason, "text": r.text[-6000:], "seconds": r.seconds, "tool_calls": r.tool_calls,
            "effort": r.effort, "error": r.error, "log": r.log}


@mcp.tool()
def hw_workflow() -> str:
    """The rea-hardware workflow and guardrails (read before driving a build by hand)."""
    root = Path(__file__).resolve().parents[2]
    parts = []
    for name in ("WORKFLOW.md", "GUARDRAILS.md"):
        p = root / name
        if p.exists():
            parts.append(p.read_text())
    return "\n\n".join(parts) or INSTRUCTIONS


def main() -> None:
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    mcp.run()


if __name__ == "__main__":
    print(f"rea-hardware MCP {__version__}", file=sys.stderr)
    main()
