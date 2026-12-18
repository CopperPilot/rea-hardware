"""JLCPCB populated SMD spacing screen, dimensions in mm.

https://jlcpcb.com/help/article/minimum-spacing-for-smd-components (2026-09-09).
Use the nearer of nominal package body and copper land edges. The footprint
name is a proxy for the body. Actual tolerances and rework need supplier review.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal, get_args

from shapely import STRtree, box, unary_union
from shapely.affinity import rotate

from . import kicad, routing

SpacingClass = Literal["0201", "0402", "0603", "0805", "1206", "QFN", "QFP", "SOP", "SOT", "BGA"]

_CHIPS = {"0201": (0.6, 0.3), "0402": (1, 0.5), "0603": (1.6, 0.8),
          "0805": (2, 1.25), "1206": (3.2, 1.6)}


def _package(lib_id):
    name = lib_id.split(":")[-1].upper()
    chip = re.match(r"[RCL]_?(0201|0402|0603|0805|1206)(?:_|$)", name)
    if chip:
        code = chip[1]
        return code, *_CHIPS[code]
    kind = re.match(r"(?:[A-Z]*BGA|[A-Z0-9]*QFN|SOT)[-_]", name)
    size = re.search(r"_L(\d+(?:\.\d+)?)-W(\d+(?:\.\d+)?)(?![\d.])", name)
    if kind and size:
        return kind[0][-4:-1], float(size[1]), float(size[2])
    return None


def _minimum(a, b):
    if "BGA" in (a, b):
        return 2.0 if a == b else 1.5 if {"QFN", "QFP"} & {a, b} else 1.0
    if "QFN" in (a, b):
        return 1.0
    if "QFP" in (a, b):
        return 1.25 if a == b or "SOP" in (a, b) else 1.0 if "SOT" in (a, b) else 0.5
    if "SOP" in (a, b):
        return 0.5 if a == b else 0.4
    if "SOT" in (a, b):
        return 0.4 if a == b else 0.2
    if "1206" in (a, b):
        return 0.35 if a == b else 0.25
    return 0.18 if max(a, b) >= "0603" else 0.15


def screen(path, *, sizes=None, classes=None):
    """Return review pairs and coverage. Never infer clearance for an unknown package."""
    # Classify a custom footprint only with a declared body and package.
    # The critical gate separately binds each declared body to its part code.
    pending = dict(classes or {})
    pads = defaultdict(list)
    for p in routing.load(path).pads:
        if p.kind == "smd":
            pads[p.ref].append(p)
    sides = defaultdict(list)
    unknown = []
    for f in kicad.load_board(path).footprints:
        if f.dnp:
            continue
        lands = [p.geom() for p in pads[f.ref] if p.on(f.layer)]
        if not lands:
            continue
        package = _package(f.lib_id)
        if f.ref in pending:
            declared = pending.pop(f.ref)
            if declared not in get_args(SpacingClass) or not sizes or f.ref not in sizes:
                raise ValueError(f"Invalid spacing class or absent body for {f.ref}")
            if package and declared != package[0]:
                raise ValueError(f"Conflicting spacing classes for {f.ref}")
            package = (declared, *sizes[f.ref])
        if not package:
            unknown.append(f.ref)
            continue
        kind, w, h = package
        if sizes and f.ref in sizes:
            w, h = sizes[f.ref]
        body = box(f.x-w/2, f.y-h/2, f.x+w/2, f.y+h/2)
        shape = unary_union([rotate(body, -f.rot), *lands])
        sides[f.side].append((f.ref, kind, shape))
    if pending:
        raise ValueError("No fitted SMD lands for " + ", ".join(sorted(pending)))
    pairs = []
    for side, parts in sides.items():
        tree = STRtree([g for _, _, g in parts])
        for i, (ref, a, shape) in enumerate(parts):
            for j in tree.query(shape.buffer(2).envelope):
                if j <= i:
                    continue
                other, b, geom = parts[j]
                gap = shape.distance(geom)
                limit = _minimum(a, b)
                if gap + 1e-7 < limit:
                    pairs.append(dict(refs=sorted([ref, other]), side=side,
                                      gap_mm=round(gap, 6), recommended_mm=limit))
    report = {"checked": sum(map(len, sides.values())), "unclassified": sorted(unknown),
              "pairs": sorted(pairs, key=lambda p: (p["gap_mm"], p["refs"]))}
    if classes:
        report["declared_classes"] = dict(sorted(classes.items()))
        report["evaluated_refs"] = sorted(ref for parts in sides.values() for ref, _, _ in parts)
    return report
