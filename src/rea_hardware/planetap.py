"""Plane taps: connect SMD pads of plane nets to their inner plane with a through via and a short stub.

v257 (tau-zero 6-layer, 19 Dec 2026). On a standard (non-HDI) board every GND and power pad reaches its inner plane
through a via beside the pad. ``stitch-ground`` only joins outer GND islands with laser microvias, so the 6-layer
board kept 174 GND and 151 power pads open after its planes were in: a third of the board's unconnected items.

For every pad KiCad reports unconnected whose net has filled copper on an inner layer: the nearest legal via spot
(``openfix.via_spots``: clear of other nets' copper, holes and the edge on every layer) that lies inside that net's
inner fill, a via there and a straight stub on the pad's layer. Then one refilled DRC; every tap that takes part in a
new error is removed and the pass repeats. KiCad's connectivity decides what is still open.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

PAD_RE = re.compile(r"^Pad (\S+) \[(.+?)\] of (\S+) on (\S+)$")


def parse_pad(desc: str) -> tuple[str, str, str, str] | None:
    """'Pad 2 [GND] of C11 on B.Cu' -> ('C11', '2', 'GND', 'B.Cu')."""
    m = PAD_RE.match(desc.strip())
    return (m.group(3), m.group(1), m.group(2), m.group(4)) if m else None


def open_pads(drc: dict, nets: set[str]) -> list[tuple[str, str, str, str]]:
    """Unconnected pads (ref, number, net, layer) of the given nets, each once."""
    seen, out = set(), []
    for item in drc.get("unconnected_items", []):
        for it in item.get("items", []):
            p = parse_pad(it.get("description", ""))
            if p and p[2] in nets and (p[0], p[1]) not in seen:
                seen.add((p[0], p[1]))
                out.append(p)
    return out


def plane_nets(zones, inner: set[str]) -> dict[str, object]:
    """net -> union of its filled islands on inner layers."""
    from shapely.ops import unary_union

    by: dict[str, list] = {}
    for layer, net, poly, rule in zones:
        if layer in inner and not rule and net:
            by.setdefault(net, []).append(poly)
    return {n: unary_union(ps) for n, ps in by.items()}


def _uuid(sexpr: str) -> str:
    return re.search(r'\(uuid "([^"]+)"\)', sexpr).group(1)


def tap(pcb: str | Path, nets: list[str] | None = None, radius: float = 1.2, passes: int = 3,
        stub: float = 0.2) -> dict:
    from shapely.geometry import Point

    from . import kicad, openfix
    from . import routing as rt

    pcb = Path(pcb)
    project = kicad.Project(pcb.parent, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_sch"), pcb)
    placed, refused = [], []
    with tempfile.TemporaryDirectory(prefix="rea-plane-taps-") as td:
        report = Path(td) / "drc.json"
        for _ in range(passes):
            data = kicad.drc(project, report, parity=False, refill=True)
            base_errors = {tuple(sorted(i.get("uuid", "") for i in v["items"])) for v in data["violations"]
                           if v["severity"] == "error"}
            bd = rt.load(pcb)
            inner = set(bd.copper[1:-1])
            planes = plane_nets(rt.filled_zones(pcb), inner)
            want = set(planes) if nets is None else {n for n in planes if any(re.fullmatch(g.replace("*", ".*"), n)
                                                                            for g in nets)}
            todo = open_pads(data, want)
            if not todo:
                break
            pads = {(p.ref, p.num): p for p in bd.pads}
            new = []
            for ref, num, net, layer in todo:
                pad = pads.get((ref, num))
                if pad is None or pad.kind != "smd" or layer not in (bd.copper[0], bd.copper[-1]):
                    continue
                plane = planes[net]
                spots = openfix.via_spots(pcb, net, pad.x, pad.y, radius=radius, count=12)
                spot = next((s for s in spots if plane.contains(Point(s["x"], s["y"]))), None)
                if spot is None:
                    refused.append(f"{ref}.{num}")
                    continue
                via = rt.via_sexpr(net, spot["x"], spot["y"], spot.get("size", 0.3), spot.get("drill", 0.15))
                seg = rt.segment_sexpr(net, (pad.x, pad.y), (spot["x"], spot["y"]), stub, layer)
                rt.insert_items(pcb, [via, seg])
                new.append({"pad": f"{ref}.{num}", "net": net, "x": spot["x"], "y": spot["y"],
                            "uuids": [_uuid(via), _uuid(seg)]})
            data = kicad.drc(project, report, parity=False, refill=True)
            bad = set()
            for v in data["violations"]:
                if v["severity"] != "error":
                    continue
                ids = {i.get("uuid", "") for i in v["items"]}
                if tuple(sorted(ids)) in base_errors:
                    continue
                bad |= ids
            keep = [t for t in new if not bad & set(t["uuids"])]
            drop = [t for t in new if bad & set(t["uuids"])]
            if drop:
                text = pcb.read_text()
                for t in drop:
                    for u in t["uuids"]:
                        text = re.sub(r'\n?\s*\((?:via|segment)\b[^()]*(?:\([^()]*(?:\([^()]*\)[^()]*)*\)[^()]*)*'
                                      r'\(uuid "' + re.escape(u) + r'"\)\s*\)', "", text, count=1)
                pcb.write_text(text)
                refused += [t["pad"] for t in drop]
            placed += keep
            if not keep:
                break
        final = kicad.drc(project, report, parity=False, refill=True)
    return {"placed": len(placed), "refused": sorted(set(refused)),
            "unconnected_after": len(final.get("unconnected_items", []))}
