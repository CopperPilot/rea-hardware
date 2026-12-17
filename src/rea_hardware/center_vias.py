"""Center existing traces on fixed vias in an isolated, time-bounded hs-route trial."""

import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

import numpy as np
from shapely import LineString, box

from . import hsroute
from .route import kicad_python

# Work in integer KiCad nanometers. A 25 um search grid can leave each axis
# 12.5 um off. Never pull distant copper into a via.
LIMIT = 42000


def _nm(p):
    return tuple(round(x * 1e6) for x in p)


def fit(tracks, vias):
    """Minimum displacement with fixed via centers and common 0/45/90 degree edges."""
    nodes, fixed, edges, redundant = {}, {}, [], set()
    if len(tracks) > 96:
        return {}
    # A bend inside the via annulus may set the clearance of a much longer
    # outgoing segment. Keep the bend when its neighbor already hits center.
    neighbors = defaultdict(list)
    for t in tracks:
        a, b = _nm(t.a), _nm(t.b)
        neighbors[a].append(b)
        neighbors[b].append(a)
    centers = {_nm((v.x, v.y)) for v in vias}
    for xy, adjacent in neighbors.items():
        i = nodes[xy] = len(nodes)
        near = [p for p in centers if math.dist(xy, p) <= LIMIT]
        if len(near) > 1:
            return {}
        if near:
            center = near[0]
            fixed[i] = xy if len(adjacent) > 1 and center in adjacent else center
    for t in tracks:
        i, j = nodes[_nm(t.a)], nodes[_nm(t.b)]
        if i in fixed and fixed[i] == fixed.get(j):
            redundant.add(t.uuid)
        else:
            edges.append((i, j))
    base = np.array(list(nodes), dtype=float)
    if not any(tuple(base[i]) != p for i, p in fixed.items()):
        return {}
    rows, rhs = [], []
    for i, p in fixed.items():
        for k in (0, 1):
            row = np.zeros_like(base)
            row[i, k] = 1
            rows.append(row.ravel())
            rhs.append(p[k] - base[i, k])
    for i, j in edges:
        dx, dy = base[i] - base[j]
        direction = round(math.atan2(dy, dx) * 4 / math.pi) % 4
        normal = np.array([(0, 1), (1, -1), (1, 0), (1, 1)][direction])
        row = np.zeros_like(base)
        row[i], row[j] = normal, -normal
        rows.append(row.ravel())
        rhs.append(-normal @ (base[i] - base[j]))
    mat = np.array(rows)
    delta = np.linalg.lstsq(mat, rhs, rcond=None)[0]
    if max(abs(mat @ delta - rhs)) > 0.1:
        return {}
    result = np.rint(base + delta.reshape(-1, 2)).astype(int)
    if np.linalg.norm(result - base, axis=1).max() > LIMIT:
        return {}
    edits = {}
    for t in tracks:
        a, b = (result[nodes[_nm(p)]].tolist() for p in (t.a, t.b))
        if t.uuid in redundant:
            edits[t.uuid] = None
        elif a == b:
            return {}
        elif tuple(a) != _nm(t.a) or tuple(b) != _nm(t.b):
            edits[t.uuid] = [a, b]
    return edits


def propose(board, nets, layers, regions):
    groups = defaultdict(list)
    for t in board.tracks:
        if t.net in nets and t.layer in layers:
            groups[t.net, t.layer].append(t)
    edits = {}
    reserved = [box(*r) for r in regions]
    for (net, layer), tracks in groups.items():
        vias = [v for v in board.vias if v.net == net and (v.layers == ("F.Cu", "B.Cu") or layer in v.layers)]
        touching = defaultdict(list)
        for t in tracks:
            for p in (t.a, t.b):
                touching[p].append(t)
        seen = set()
        for t in tracks:
            if t.uuid in seen:
                continue
            chain = [t]
            seen.add(t.uuid)
            for segment in chain:
                for p in (segment.a, segment.b):
                    for other in touching[p]:
                        if other.uuid not in seen:
                            chain.append(other)
                            seen.add(other.uuid)
            if any(not s.uuid for s in chain) or any(
                area.distance(LineString([s.a, s.b])) <= s.w / 2 + LIMIT / 1e6
                for s in chain
                for area in reserved
            ):
                continue
            edits.update(fit(chain, vias))
    return edits


def trial(board, bd, nets, args, before):
    edits = propose(
        bd, nets, [s.strip() for s in args.layers.split(",")], hsroute.parse_regions(args.avoid or "")
    )
    if not edits:
        raise SystemExit("No eligible near-via endpoints. Check selected layers and reservations.")
    worker = subprocess.run(
        [kicad_python(), str(Path(__file__).with_name("_apply_centers.py")), str(board)],
        input=json.dumps(edits),
        text=True,
        stderr=subprocess.PIPE,
    )
    if worker.returncode:
        detail = worker.stderr.strip().splitlines()
        raise SystemExit(json.dumps({"rolled_back": detail[-1] if detail else "KiCad edit failed"}))
    checks = {}
    for label, opts in (("refill", ["--refill-zones", "--save-board"]), ("saved", [])):
        report = board.with_name(label + ".json")
        subprocess.run(
            ["kicad-cli", "pcb", "drc", "--format", "json", *opts, "-o", str(report), str(board)],
            check=True,
            capture_output=True,
        )
        issues = json.loads(report.read_text())["violations"]
        errors = [v for v in issues if v["severity"] == "error"]
        if errors:
            raise SystemExit(json.dumps({"rolled_back": label, "errors": errors[:5]}))
        checks[label] = sum(v["type"] == "track_not_centered_on_via" for v in issues)
    after = hsroute._uncapped_connectivity(board, nets)
    changed = [n for n in nets if sorted(before["components"][n]) != sorted(after["components"][n])]
    if changed or before["board_opens"] != after["board_opens"]:
        raise SystemExit(json.dumps({"rolled_back": "connectivity changed", "nets": changed, "after": after}))
    affected = sorted({t.net for t in bd.tracks if t.uuid in edits})
    return after, {
        "modified_nets": affected,
        "complete": [n for n in affected if len(after["components"][n]) == 1],
        "partial": [n for n in affected if len(after["components"][n]) > 1],
        "edited": len(edits),
        "removed": sum(p is None for p in edits.values()),
        "off_center_reported": checks,
        "next": "compare path delay and reference coverage before adoption",
    }
