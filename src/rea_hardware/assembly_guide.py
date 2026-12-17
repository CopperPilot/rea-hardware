"""fab/ASSEMBLY.md: how the product is made, for the fab house and for whoever fits it together.

The assembly order, insertion directions and what holds each part already live in rea/spec.yaml (the collision and
retention gates check them), and the board package lists every soldered part. Owner, camera i1 (9 Nov): there was
no assembly document to hand to Lion Circuits or to the person doing final assembly; the steps were only in the spec
and the build film. This writes one from those same facts, so it cannot drift from what the gates checked.
"""

from __future__ import annotations

import csv
from pathlib import Path

DIRS = {(0, 0, 1): "+Z", (0, 0, -1): "-Z", (1, 0, 0): "+X", (-1, 0, 0): "-X", (0, 1, 0): "+Y", (0, -1, 0): "-Y"}
HELD = {"base": "The base the rest is built on", "captured": "Held captive by a part fitted later",
        "snap": "Snaps in", "clip": "Held by a clip", "screw": "Screwed down", "adhesive": "Bonded",
        "press_fit": "Press fit", "solder": "Soldered", "strap_lock": "Held by the strap latch"}


def _direction(d: list[float]) -> str:
    key = tuple(int(round(v)) for v in d)
    if key in DIRS and sum(abs(v) for v in d) < 1.01:
        return DIRS[key]
    return "along (" + ", ".join(f"{v:g}" for v in d) + ")"


def _placement_summary(cpl: Path, allowed: list[str]) -> str:
    counts = {"top": 0, "bottom": 0}
    if not cpl.is_file():
        return "**Review required.** The placement file is missing."
    with cpl.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            side = (row.get("Layer") or "").strip().lower()
            if side not in counts:
                return "**Review required.** A placement has a missing or unknown layer."
            counts[side] += 1
    populated = [side for side, count in counts.items() if count]
    if not populated:
        return "**Review required.** The placement file has no placements."
    if any(side not in allowed for side in populated):
        return "**Review required.** The placement file uses a side outside the fab profile."
    return (f"Assemble on {' and '.join(populated)}. "
            f"{counts['top']} placements on top, {counts['bottom']} on the bottom.")


def write(workspace: Path, spec, fab_log: dict) -> Path:
    ws = Path(workspace)
    fab_dir = ws / "fab"
    name = ws.joinpath("hardware").glob("*.kicad_pcb")
    pcb = next(name, None)
    stem = pcb.stem if pcb else spec.product.slug
    placement = _placement_summary(fab_dir / f"{stem}-cpl.csv", spec.fab.assembly_sides)
    purchased = {p.id: p for p in spec.purchased}
    enclosure = {e.id: e for e in spec.enclosure.parts} if spec.enclosure else {}
    lines = [f"# {spec.product.name}: manufacturing and assembly", "",
             "Generated from `rea/spec.yaml` and the board package; the collision, retention and cable gates check "
             "the same steps. Directions are in the product frame (+Z is up through the board's top side).", "",
             "## 1. Boards (fab house: PCB + assembly)", "",
             f"- Fab profile `{spec.fab.profile}` allows {' and '.join(spec.fab.assembly_sides)} "
             f"({spec.fab.layers} layers, {spec.fab.thickness_mm} mm).",
             f"- {placement} (`fab/{stem}-cpl.csv`)",
             "- Files:"]
    for f in fab_log.get("files", []):
        lines.append(f"  - `fab/{f}`")
    if fab_log.get("panel"):
        pn = fab_log["panel"]
        size = " x ".join(f"{v:g}" for v in pn.get("size_mm", [])) or "?"
        lines.append(f"- Assembly panel (`fab/panel/`): {pn.get('boards', '?')} boards, {size} mm with rails, "
                     "fiducials and tooling holes, for machine assembly of a board below the fab's minimum size.")
    lines += ["", "## 2. Bought parts fitted after soldering", "",
              "| Part | MPN | What it is | Where it goes |", "|---|---|---|---|"]
    for p in spec.purchased:
        lines.append(f"| {p.id} | {p.mpn or '-'} | {p.description} | {p.connects_to or '-'} |")
    lines += ["", "## 3. Final assembly, in order", ""]
    for i, step in enumerate(spec.assembly, 1):
        what = ("the assembled board (PCBA)" if step.part == "pcba" else
                f"{step.part} ({purchased[step.part].description})" if step.part in purchased else
                f"{step.part} ({enclosure[step.part].process or spec.enclosure.process})" if step.part in enclosure
                else step.part)
        how = "" if step.travel_mm == 0 else f": insert along {_direction(step.direction)} ({step.travel_mm:g} mm travel)"
        held = HELD.get(step.held_by or "", "")
        with_ = f" with {', '.join(step.held_with)}" if step.held_with else ""
        lines.append(f"{i}. **{what}**{how}." + (f" {held}{with_}." if held else ""))
        if step.note:
            lines.append(f"   {step.note}")
    if spec.enclosure and spec.enclosure.parts:
        lines += ["", "## 4. Enclosure parts", "", "| Part | Qty | Process | Material | File |", "|---|---|---|---|---|"]
        for e in spec.enclosure.parts:
            lines.append(f"| {e.id} | {e.qty} | {e.process or spec.enclosure.process} | {e.material or '-'} | "
                         f"`fab/mech/{Path(e.file).name}` |")
    out = fab_dir / "ASSEMBLY.md"
    out.write_text("\n".join(lines) + "\n")
    return out
