"""Try one straight connection from a filled through via to an opposite-face pad."""

import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import routing as rt


def opens(data):
    counts = Counter()
    for u in data["unconnected_items"]:
        names = {n for i in u["items"] for n in re.findall(r"\[([^]]+)\]", i["description"])}
        if len(names) != 1:
            raise ValueError("Cannot identify the open net")
        counts.update(names)
    return counts


def assess(before, after, net):
    old, new = opens(before), opens(after)
    errors = [v for v in after["violations"] if v["severity"] == "error"]
    keep = not errors and new[net] < old[net] and not (new - old)
    return dict(status=("partial" if new[net] else "complete") if keep else "rolled back",
                before=old[net], trial=new[net], errors=errors,
                remaining=[u for u in (after if keep else before)["unconnected_items"]
                           if any(f"[{net}]" in i["description"] for i in u["items"])])


def landing(pad, via_xy):
    from shapely.geometry import Point

    if via_xy is None:
        return pad.x, pad.y
    x, y = via_xy
    if not all(map(math.isfinite, (x, y))) or not pad.geom().contains(Point(x, y)):
        raise ValueError("Via centre must be inside the source land")
    return x, y


def bridge(pcb, source, target, size, drill, width, max_seconds, *, via_xy=None, plan=()):
    deadline = time.monotonic() + max_seconds
    pcb = Path(pcb).resolve()
    board = rt.load(pcb)
    a, b = ([p for p in board.pads if f"{p.ref}.{p.num}" == name] for name in (source, target))
    if len(a) != 1 or len(b) != 1:
        raise ValueError("Expected two uniquely identified pads")
    a, b = a[0], b[0]
    if not a.net or a.net != b.net or a.kind != "smd" or b.kind != "smd":
        raise ValueError("Expected SMD pads on the same net")
    layer = "F.Cu" if "B.Cu" in a.layers else "B.Cu"
    if layer not in b.layers or layer in a.layers:
        raise ValueError("Pads must be on opposite faces")
    if not (0 < drill < size and width > 0 and max_seconds > 0 and all(map(math.isfinite, (width, drill, size, max_seconds)))):
        raise ValueError("Invalid dimensions or budget")
    from shapely.geometry import Point

    from .pairtrial import replacements

    remove, add = replacements(board, plan)
    start = landing(a, via_xy)
    # End inside the receiving land, without a short diagonal to its centre.
    ends = [(start[0], b.y), (b.x, start[1])]
    end = next((q for q in ends if q != start and b.geom().covers(Point(q).buffer(width / 2))), None)
    if not end:
        return dict(status="rolled back", reason="No straight landing. Try a dogbone escape.")
    with tempfile.TemporaryDirectory(dir=pcb.parent) as tmp:
        trial = Path(tmp) / pcb.name
        shutil.copy2(pcb, trial)
        for ext in (".kicad_pro", ".kicad_dru"):
            path = pcb.with_suffix(ext)
            if path.exists():
                shutil.copy2(path, trial.with_suffix(ext))
        report = Path(tmp) / "drc.json"

        def check(*options):
            subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(report),
                            *options, str(trial)], timeout=max(0, deadline - time.monotonic()),
                           check=True, capture_output=True)
            return json.loads(report.read_text())

        try:
            before = check("--refill-zones")
            if remove and rt.remove_items(trial, remove) != len(remove):
                raise ValueError("Could not remove every matched segment")
            rt.insert_items(trial, add + [rt.via_sexpr(a.net, *start, size, drill),
                                    rt.segment_sexpr(a.net, start, end, width, layer)])
            result = assess(before, check("--refill-zones", "--save-board"), a.net)
            if result["status"] != "rolled back":
                saved = check()
                if opens(saved)[a.net] != result["trial"] or assess(before, saved, a.net)["status"] != result["status"]:
                    return dict(status="rolled back", reason="Saved board failed verification", errors=saved["violations"])
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired("pad-bridge", max_seconds)
                trial.replace(pcb)
            return dict(**result, net=a.net, layer=layer, length_mm=math.dist(start, end),
                        planned_nets=sorted({leg["net"] for leg in plan}),
                        planned_removed=len(remove), planned_added=len(add),
                        width_mm=width, via_mm=[size, drill], via_xy=start)
        except subprocess.TimeoutExpired:
            return dict(status="rolled back", reason="KiCad verification timed out. Increase --max-seconds.")
