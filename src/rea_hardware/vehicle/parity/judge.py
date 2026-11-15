"""The side-by-side judge: a structured prompt plus the sheets, run through a pluggable judge.

The live judge is a CopperPilot session over ACP, the same client the film critic uses
(``rea_hardware.acp.AgentSession``: ``copper-pilot acp``, effort ``auto``).  The judge reads the sheets from the
workspace with its file tools and writes one JSON file per batch; we validate it.  Credentials are never read or
printed here: ``copper-pilot auth status`` is only checked for the server it is logged in to.

Judgement schema (one file per batch, ``judge/batch_<n>.json``)::

    {"views": [{"id": "<reference id>", "score": 0-10,
                "summary": "<one line>",
                "differences": [{"feature": "<name>", "description": "<what differs>",
                                 "severity": "major" | "minor",
                                 "deviation": "<Item of a DESIGN.md s12 row that covers it, or null>"}]}]}

A judge is any callable ``judge(prompt: str, images: list[Path], workspace: Path, out_name: str) -> dict``.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

JudgeFn = Callable[[str, list, Path, str], dict]

SCHEMA = """{"views": [{"id": "<reference id>", "score": <integer 0-10>, "summary": "<one line>",
  "differences": [{"feature": "<feature name>", "description": "<what differs, concretely>",
                   "severity": "major" | "minor",
                   "deviation": "<exact Item of the DESIGN.md section 12 row that covers it, or null>"}]}]}"""

RUBRIC = """Score each view 0-10 for how well OUR vehicle (middle panel) matches the REFERENCE (left panel) in
proportions, layout and packaging, not styling or colour:
- 10: same layout; every labelled feature sits where the reference has it, same size and orientation.
- 7-9: same layout; small offsets or size differences.
- 4-6: same kind of vehicle but at least one labelled feature is in a different place or orientation, or a major
  member is missing / extra.
- 1-3: a different layout (e.g. a truss where the reference has two rails, a laid-down shock where it is upright).
- 0: unrelated, or the camera does not frame the vehicle like the reference (then say so: it is a camera problem).
Ignore: background, lighting, materials, body panels that do not exist yet on a bare-chassis view, bought-part
styling covered by an approved deviation row, the labels' text.  Judge the boxes: a feature box on our side that is
far from the reference box is a difference."""


def build_prompt(views: list[dict], deviations: list[dict], measured_fail: list[dict], out_name: str,
                 workspace: Path) -> str:
    """views: [{id, view, caption, note, sheet (path), features, calibration}] for this batch."""
    rows = "\n".join(f"| {d['item']} | {d['reference']} | {d['ours']} | {d['why']} | {d['owner']} |"
                     for d in deviations) or "| (none) | | | | |"
    fails = "\n".join(f"- {c['title']}: {c['value']} (target {c['target']}, {c['tolerance']})"
                      for c in measured_fail) or "- none"
    vs = []
    for v in views:
        rel = Path(v["sheet"])
        try:
            rel = rel.resolve().relative_to(workspace.resolve())
        except ValueError:
            pass
        feats = ", ".join(f["name"] for f in v["features"])
        vs.append(f"### {v['id']} ({v['view']})\n- sheet: `{rel}`\n- reference caption: {v['caption']}\n"
                  f"- labelled features: {feats}\n- camera: {v['calibration']}" + (f"\n- note: {v['note']}"
                                                                                    if v.get("note") else ""))
    return f"""# Reference-parity judge: mushak-e-scooter

You are judging whether our scooter design matches the owner's reference images.  Each sheet has three panels:
the REFERENCE (left), OUR vehicle rendered from a camera matched to the reference (middle), and an overlay of the
reference edges (blue) with our silhouette (orange) (right).  Coloured boxes mark the same named features on both
sides.  Open every sheet image listed below with your file tools and look at it before you score it.

{RUBRIC}

For every difference, set "deviation" to the exact Item of the DESIGN.md section 12 row below that covers it, or
null if no row covers it.  Do not invent rows; an uncovered difference is fine to report and must be reported.

## DESIGN.md section 12, deviations from reference
| Item | Reference | Ours | Why | Owner |
|---|---|---|---|---|
{rows}

## Measured checks that already fail (context; do not re-score them, but name them when you see them)
{fails}

## Views to judge
{chr(10).join(vs)}

## Output
Write ONLY this JSON to `{out_name}` in the workspace (create the folder if needed), one entry per view above:
```
{SCHEMA}
```
Do not edit any other file.  Reply with one line when the file is written.
"""


# ---------------------------------------------------------------------------------------------- validation
def validate(d: dict, ids: list[str]) -> list[str]:
    errs = []
    vs = d.get("views") if isinstance(d, dict) else None
    if not isinstance(vs, list):
        return ["no 'views' list"]
    seen = set()
    for v in vs:
        i = v.get("id")
        seen.add(i)
        if i not in ids:
            errs.append(f"unknown view id {i!r}")
        s = v.get("score")
        if not isinstance(s, (int, float)) or not 0 <= s <= 10:
            errs.append(f"{i}: score {s!r} not 0-10")
        for k, df in enumerate(v.get("differences") or []):
            if not isinstance(df, dict) or not df.get("description"):
                errs.append(f"{i}: difference {k} has no description")
            elif df.get("severity") not in ("major", "minor"):
                errs.append(f"{i}: difference {k} severity {df.get('severity')!r}")
    for i in ids:
        if i not in seen:
            errs.append(f"{i}: not judged")
    return errs


def parse_text(text: str) -> dict | None:
    """A judgement embedded in a reply (fenced or bare JSON)."""
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S):
        try:
            return json.loads(m.group(1))
        except ValueError:
            continue
    i = text.find("{")
    if i >= 0:
        try:
            return json.loads(text[i:text.rfind("}") + 1])
        except ValueError:
            return None
    return None


# ---------------------------------------------------------------------------------------------- judges
def stub_judge(response: dict | Callable[[str], dict]) -> JudgeFn:
    """A judge that returns a fixed judgement (tests, or a judgement made outside this tool)."""

    def run(prompt, images, workspace, out_name):
        d = response(prompt) if callable(response) else response
        p = Path(workspace) / out_name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=1))
        return d

    return run


def logged_in_server() -> str | None:
    """The server copper-pilot is logged in to (from ``copper-pilot auth status``; nothing secret is read)."""
    try:
        out = subprocess.run(["copper-pilot", "auth", "status"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"Authenticated to (\S+?)\.?$", (out.stdout or "") + "\n" + (out.stderr or ""), flags=re.M)
    return m.group(1) if m else None


def acp_judge(agent: str = "copper-pilot", effort: str = "auto", server: str | None = "test.copperpilot.ai",
              timeout_s: float = 45 * 60) -> JudgeFn:
    """A CopperPilot (or any ACP agent) judge, via rea_hardware.acp.AgentSession like the film critic."""
    if agent == "copper-pilot" and server:
        got = logged_in_server()
        if not got or server not in got:
            raise RuntimeError(f"copper-pilot is logged in to {got!r}, not {server!r}; log in there first "
                               "(this tool does not touch credentials)")

    def run(prompt, images, workspace, out_name):
        from ...acp import AgentSession

        async def go():
            log = Path(workspace) / "judge" / (Path(out_name).stem + ".jsonl")
            async with AgentSession(agent, workspace, log, effort=effort, label="parity-judge") as s:
                return await s.prompt(prompt, images=[Path(i) for i in images], timeout_s=timeout_s)

        res = asyncio.run(go())
        p = Path(workspace) / out_name
        d = None
        if p.exists():
            try:
                d = json.loads(p.read_text())
            except ValueError:
                d = None
        if d is None:
            d = parse_text(res.text or "")
            if d is not None:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(d, indent=1))
        if d is None:
            raise RuntimeError(f"judge wrote no judgement ({res.stop_reason}; {res.error}; log {res.log})")
        d.setdefault("_meta", {}).update({"agent": agent, "effort": res.effort, "seconds": res.seconds,
                                          "tool_calls": res.tool_calls, "log": res.log})
        return d

    return run


def run_batches(judge: JudgeFn, views: list[dict], deviations: list[dict], measured_fail: list[dict], workspace: Path,
                batch: int = 5, parallel: int = 3) -> dict:
    """Judge the views in batches (parallel sessions); merged judgement + per-batch validation errors."""
    from concurrent.futures import ThreadPoolExecutor

    chunks = [views[i:i + batch] for i in range(0, len(views), batch)]

    def one(k_chunk):
        k, chunk = k_chunk
        out_name = f"judge/batch_{k + 1}.json"
        prompt = build_prompt(chunk, deviations, measured_fail, out_name, workspace)
        (Path(workspace) / "judge").mkdir(parents=True, exist_ok=True)
        (Path(workspace) / "judge" / f"batch_{k + 1}_prompt.md").write_text(prompt)
        try:
            d = judge(prompt, [v["sheet"] for v in chunk], Path(workspace), out_name)
        except Exception as e:  # noqa: BLE001
            return {"views": [], "errors": [f"batch {k + 1}: {type(e).__name__}: {e}"]}
        errs = validate(d, [v["id"] for v in chunk])
        return {"views": d.get("views", []), "errors": [f"batch {k + 1}: {e}" for e in errs],
                "meta": d.get("_meta", {})}

    with ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
        parts = list(ex.map(one, enumerate(chunks)))
    out = {"views": [], "errors": [], "batches": []}
    for p in parts:
        out["views"] += p["views"]
        out["errors"] += p["errors"]
        out["batches"].append(p.get("meta", {}))
    return out
