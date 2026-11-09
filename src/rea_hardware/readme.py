"""README for a generated design repo, built only from files on disk (spec, gate reports, fab outputs)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .spec import load_spec

ICON = {"PASS": "PASS", "WARN": "WARN", "FAIL": "FAIL", "ERROR": "ERROR", "SKIP": "SKIP"}


def _latest_gates(ws: Path) -> dict | None:
    for name in ("pytest-gates.json", "gates.json"):
        p = ws / "build" / "rea" / name
        if p.exists():
            return json.loads(p.read_text())
    return None


def generate(workspace: str | Path) -> Path:
    ws = Path(workspace)
    spec = load_spec(ws)
    gates = _latest_gates(ws)
    out = [f"# {spec.product.name}", "", spec.product.summary, ""]
    out.append("Generated from photos with [rea-hardware](https://github.com/CopperPilot/rea-hardware): "
               "KiCad schematic and PCB, enclosure, manufacturing files, and a gated test suite.")
    out.append("")
    for name in ("front", "rear", "iso"):
        if (ws / "docs" / f"compare-{name}.png").exists():
            out.append(f"![{name}: input photo vs build](docs/compare-{name}.png)")
            break
    if (ws / "docs" / "render-exploded.png").exists():
        out += ["", "| Front | Rear | Exploded |", "|---|---|---|",
                "| ![](docs/render-front.png) | ![](docs/render-rear.png) | ![](docs/render-exploded.png) |"]
    if (ws / "docs" / "build-video.mp4").exists():
        out += ["", "**Build video:** [docs/build-video.mp4](docs/build-video.mp4). Assembly order and insertion "
                "paths come from `rea/spec.yaml`, the same ones the collision tests check."]
    out += ["", "## Verification", ""]
    if gates:
        c = gates["counts"]
        out.append(f"Verdict **{gates['verdict']}**: {c['PASS']} pass, {c['WARN']} warn, {c['FAIL']} fail, "
                   f"{c['ERROR']} error, {c['SKIP']} skipped (generated {gates['generated_at']}).")
        out += ["", "| Gate | Status | Detail |", "|---|---|---|"]
        for r in gates["results"]:
            m = r.get("metrics", {})
            detail = ", ".join(f"{k}={v}" for k, v in m.items() if isinstance(v, (int, float, str)))[:120]
            errs = [f["message"] for f in r["findings"] if f["severity"] == "error"][:1]
            if errs:
                detail = errs[0][:120]
            out.append(f"| `{r['id']}` {r['title']} | {ICON.get(r['status'], r['status'])} | {detail} |")
        out += ["", "Run them yourself: `pip install rea-hardware[video]` then `make test` (one pytest case per gate)."]
    else:
        out.append("Gates have not been run yet: `make test`.")
    bom = sorted((ws / "fab").glob("*-bom.csv"))
    if bom:
        rows = list(csv.DictReader(open(bom[0])))
        out += ["", "## Bill of materials", "", f"{len(rows)} lines; full file: `fab/{bom[0].name}`.", "",
                "| Designators | Part | LCSC |", "|---|---|---|"]
        for row in rows[:40]:
            out.append(f"| {row.get('Designator', '')[:40]} | {row.get('Comment', row.get('Value', ''))} | "
                       f"{row.get('LCSC Part #', '')} |")
    if spec.purchased:
        out += ["", "Off-board parts:", ""]
        for p in spec.purchased:
            src = p.url or p.datasheet or ""
            out.append(f"- **{p.id}**: {p.description} {p.mpn} {('(' + src + ')') if src else ''}")
    out += ["", "## Manufacture", "",
            f"Fab profile: `{spec.fab.profile}`, {spec.fab.layers} layers, {spec.fab.thickness_mm} mm. "
            "Upload `fab/*-gerbers.zip`, then the BOM and CPL CSVs for assembly. Print the enclosure STLs in "
            f"`case/out/` ({spec.enclosure.process}).", "",
            "## Rebuild", "", "```", "make all      # case, fab, renders, video, tests, README", "make test     # gates only",
            "```", "", "## Scope", ""]
    out += [f"- In scope: {', '.join(f.name for f in spec.fidelity.must_match)}"]
    if spec.fidelity.out_of_scope:
        out.append(f"- Out of scope: {', '.join(spec.fidelity.out_of_scope)}")
    for d in spec.decisions:
        out.append(f"- Decision: {d.question} -> {d.choice}" + (f" ({d.reason})" if d.reason else ""))
    out += ["", "Not affiliated with or endorsed by the maker of any product shown in the reference photos.", ""]
    path = ws / "README.md"
    path.write_text("\n".join(out))
    return path


def generate_system(workspace: str | Path) -> Path:
    """README for a system of separately built modules."""
    from . import system as S

    ws = Path(workspace)
    sys_ = S.load_system(ws)
    res = S.module_results(ws, sys_)
    out = [f"# {sys_.product.name}", "", sys_.product.summary, "",
           "Generated from photos with [rea-hardware](https://github.com/CopperPilot/rea-hardware) as a **system of "
           "separately built modules**: each module has its own KiCad project(s), enclosure, gates and build film; "
           "the system level checks how they fit and connect.", ""]
    for name in ("iso", "front"):
        if (ws / "docs" / f"compare-{name}.png").exists():
            out.append(f"![input vs build](docs/compare-{name}.png)")
            break
    if (ws / "docs" / "build-video.mp4").exists():
        out += ["", "**Build film:** [docs/build-video.mp4](docs/build-video.mp4) - one chapter per module "
                "(bare PCB, parts populating, module assembly) followed by the system assembly.", ""]
    out += ["## Modules", "", "| Module | Kind | Gates | Fidelity | Docs |", "|---|---|---|---|---|"]
    for m in sys_.modules:
        r = res.get(m.id, {})
        docs = f"[modules/{m.id}](modules/{m.id}/README.md)" if m.kind == "build" else (m.url or m.mpn)
        out.append(f"| **{m.name}** (`{m.id}`) | {m.kind} | {r.get('verdict', '')} | {r.get('fidelity', '')} | {docs} |")
    out += ["", "## Power", "", f"Source: {sys_.power.source}", ""]
    for rail in sys_.power.rails:
        out.append(f"- **{rail.name}**: {rail.voltage_v} V, up to {rail.max_current_a} A, from {rail.from_module} "
                   f"to {', '.join(rail.to_modules)}")
    out += ["", "## Interfaces", ""]
    for m in sys_.modules:
        for i in m.interfaces:
            out.append(f"- {m.name} -> {i.to}: {i.name} via {i.connector}" + (f" ({i.carries})" if i.carries else ""))
    if sys_.requirements:
        out += ["", "## Requirements", ""]
        for r in sys_.requirements:
            out.append(f"- **{r.id}** {r.text} -> {r.how_met}")
    if sys_.decisions:
        out += ["", "## Decisions", ""]
        for d in sys_.decisions:
            out.append(f"- {d.question} -> {d.choice}" + (f" ({d.reason})" if d.reason else ""))
    out += ["", "Manufacturing files live in each module: `modules/<id>/fab/` (PCB: Gerbers, BOM, CPL; mechanical: "
            "STL/STEP + manifest).", "",
            "Not affiliated with or endorsed by the maker of any product shown in the reference photos.", ""]
    path = ws / "README.md"
    path.write_text("\n".join(out))
    return path
