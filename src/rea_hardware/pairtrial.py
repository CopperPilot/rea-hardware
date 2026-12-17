"""Apply an explicit plan to two routed DDR legs, keeping all other copper locked."""

import json
import math
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import routing as rt
from .gates import ddr
from .padbridge import opens


def replacements(board, plan):
    """Match entire old chains, including width, in either segment direction."""
    remove, paths = set(), []
    for leg in plan:
        net, layer, width = leg["net"], leg["layer"], leg["width"]
        old, new = [list(map(tuple, leg[k])) for k in ("before", "after")]
        if len(new) < 2 or len(old) < 2 or old[0] != new[0] or old[-1] != new[-1]:
            raise ValueError("Keep both chain endpoints fixed")
        for a, b in zip(old, old[1:]):
            matches = [t for t in board.tracks if t.net == net and t.layer == layer and t.w == width
                       and {t.a, t.b} == {a, b}]
            if len(matches) != 1 or not matches[0].uuid or matches[0].uuid in remove:
                raise ValueError(f"{net} on {layer}: stale or ambiguous segment {a} to {b}")
            remove.add(matches[0].uuid)
        for a, b in zip(new, new[1:]):
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            if not math.isfinite(dx + dy) or max(dx, dy) < 0.0001 or (dx and dy and abs(dx - dy) > 1e-7):
                raise ValueError("Use nonzero 0/45/90 degree segments")
            paths.append((net, a, b, width, layer))

    # A detour can follow an existing tee for one segment. Keep that copper exactly once.
    occupied = {(t.net, frozenset((t.a, t.b)), t.w, t.layer) for t in board.tracks if t.uuid not in remove}
    add = []
    for net, a, b, width, layer in paths:
        key = net, frozenset((a, b)), width, layer
        if key not in occupied:
            add.append(rt.segment_sexpr(net, a, b, width, layer))
            occupied.add(key)
    return remove, add


def measure(pcb, nets):
    b = ddr.load(pcb)
    legs = [ddr.measure(b, n) for n in nets]
    if any(m is None or not math.isfinite(m.ps) for m in legs):
        raise ValueError("Need two measurable DDR paths with a stackup")
    return {"delay_ps": [m.ps for m in legs], "length_mm": [m.mm for m in legs],
            "skew_ps": abs(legs[0].ps - legs[1].ps)}


def attempt(pcb, plan, max_seconds):
    deadline = time.monotonic() + max_seconds
    pcb = Path(pcb).resolve()
    nets = list(dict.fromkeys(leg["net"] for leg in plan))
    if len(nets) != 2 or not math.isfinite(deadline) or max_seconds <= 0:
        raise ValueError("Specify two nets and a finite positive time budget")
    remove, add = replacements(rt.load(pcb), plan)
    result = dict(status="rolled back", nets=nets, before=measure(pcb, nets))
    with tempfile.TemporaryDirectory(dir=pcb.parent) as tmp:
        copy = Path(tmp) / pcb.name
        for path in (pcb, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_dru")):
            if path.exists():
                shutil.copy2(path, copy.parent)
        report = Path(tmp) / "report.json"

        def check(*options):
            subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(report),
                            *options, str(copy)], capture_output=True, check=True,
                           timeout=max(0, deadline - time.monotonic()))
            return json.loads(report.read_text())

        try:
            baseline = opens(check("--refill-zones"))
            if any(baseline[n] for n in nets):
                return dict(result, reason="Connect both legs before tuning")
            rt.remove_items(copy, remove)
            rt.insert_items(copy, add)
            for opts in [("--refill-zones", "--save-board"), ()]:
                data = check(*opts)
                errors = [v for v in data["violations"] if v["severity"] == "error"]
                if errors or opens(data) != baseline:
                    return dict(result, reason="DRC or connectivity changed", errors=errors,
                                remaining=data["unconnected_items"])
            result["trial"] = measure(copy, nets)
            if result["trial"]["skew_ps"] >= result["before"]["skew_ps"]:
                return dict(result, reason="Skew did not improve")
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("pair trial", max_seconds)
            copy.replace(pcb)
            return dict(result, status="complete", removed=len(remove), added=len(add), opens=sum(baseline.values()))
        except subprocess.TimeoutExpired:
            return dict(result, reason="Time budget expired. Original board preserved.")
