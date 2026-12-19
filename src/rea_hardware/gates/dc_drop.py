"""Estimate DC loss in saved KiCad sheet copper and plated barrels.

Linear triangular sheet elements, ideal contacts, isothermal bulk copper.
No device, solder, cable or package model. See docs/checklist.md.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Literal

import numpy as np
import shapely as sh
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve

from .. import sexpr as sx
from .reference import filled_planes


def _triangles(sheet, pitch):
    # Keep perimeter resolution on narrow tracks. Add interior vertices on
    # wide pours, without allowing triangles to cross holes or plane splits.
    pieces = sh.get_parts(sheet)
    if sheet.area > 4 and sheet.area / sheet.length > pitch:
        x, y, X, Y = sheet.bounds
        lines = [sh.LineString([(i, y - 1), (i, Y + 1)]) for i in np.round(np.arange(x + pitch, X, pitch), 9)]
        lines.extend(
            sh.LineString([(x - 1, j), (X + 1, j)]) for j in np.round(np.arange(y + pitch, Y, pitch), 9)
        )
        if sheet.area < 0.45 * (X - x) * (Y - y):
            # Clip each line before noding to avoid building empty cells outside
            # sparse pours. Extend each cut one nanometre through the boundary.
            parts = sh.get_parts(sh.intersection(lines, sheet))
            segs = parts[sh.get_type_id(parts) == 1]
            p = sh.get_coordinates(sh.get_point(segs, 0))
            q = sh.get_coordinates(sh.get_point(segs, -1))
            delta = np.sign(q - p) * 1e-6
            lines = sh.linestrings(np.stack([p - delta, q + delta], axis=1))
        boundary = sh.get_parts(sh.boundary(sheet))
        paths = sh.get_parts(sh.node(sh.multilinestrings([*boundary, *lines])))
        cells = sh.get_parts(sh.polygonize(paths))
        sh.prepare(sheet)
        pieces = cells[sh.contains(sheet, sh.point_on_surface(cells))]
    geom = sh.get_parts(
        sh.constrained_delaunay_triangles(sh.set_precision(sh.segmentize(pieces, pitch), 1e-9))
    )
    if not len(geom):
        raise ValueError("no sheet elements")
    pts = sh.get_coordinates(geom).reshape(-1, 4, 2)[:, :3, :]
    return np.round(pts, 9)


class Mesh:
    def __init__(self):
        self.size = 0
        self.ports = {}
        self.ties = []
        self.edges = []
        self.elements = []
        self.barrels = []

    def _port(self, name):
        if name not in self.ports:
            self.ports[name] = self.size
            self.size += 1
        return self.ports[name]

    def barrel(self, top, bottom, height_mm, diameter_mm, label):
        if min(height_mm, diameter_mm) <= 0:
            raise ValueError("invalid barrel")
        # Thin-wall approximation at nominal drill diameter, per um wall.
        g = math.pi * diameter_mm * 1e-3 / height_mm
        self.barrels.append((self._port(top), self._port(bottom), g, label))

    def sheet(self, layer, copper, thickness_mm, contacts, pitch_mm):
        if thickness_mm <= 0 or pitch_mm <= 0 or copper.is_empty:
            raise ValueError(f"invalid copper dimensions on {layer}")
        # Overlapping via and SMD contacts are one ideal electrode at this
        # layer only. The vertical resistance still appears below the pad.
        keys = list(contacts)
        shapes = list(contacts.values())
        regions = sh.get_parts(sh.union_all(shapes))
        ids = np.full(len(regions), -1, dtype=int)
        for i, j in sh.STRtree(shapes).query(regions, predicate="intersects").T:
            p = self._port(keys[j])
            if ids[i] < 0:
                ids[i] = p
            else:
                self.ties.append((ids[i], p))
        if (ids < 0).any():
            raise ValueError(f"bad contact on {layer}")
        sheet = sh.difference(copper, sh.union_all(regions))
        triangles = _triangles(sheet, pitch_mm)
        # Merge coincident vertices at sub-nanometre resolution.
        xy, inv = np.unique(triangles.reshape(-1, 2), axis=0, return_inverse=True)
        nodes = np.full(len(xy), -1, dtype=int)
        i, j = sh.STRtree(sh.points(xy)).query(regions, predicate="dwithin", distance=2e-9)
        if len(np.unique(i)) != len(regions):
            raise ValueError(f"missing contact boundary on {layer}")
        nodes[j] = ids[i]
        interior = nodes < 0
        nodes[interior] = self.size + np.arange(interior.sum())
        self.size += int(interior.sum())
        index = nodes[inv.reshape(-1, 3)]
        ab = triangles[:, 1] - triangles[:, 0]
        ac = triangles[:, 2] - triangles[:, 0]
        twice = np.abs(ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0])
        if not math.isclose(float(twice.sum() / 2), sheet.area, rel_tol=1e-7, abs_tol=1e-9):
            raise ValueError(f"mesh area mismatch on {layer}")
        keep = (twice > 1e-17) & (index.min(axis=1) != index.max(axis=1))
        index = index[keep]
        triangles = triangles[keep]
        # Cotangent stiffness of a linear, isotropic sheet triangle. One
        # off-diagonal edge weight is opposite each of the three angles.
        u = np.roll(triangles, 1, axis=1) - triangles
        v = np.roll(triangles, -1, axis=1) - triangles
        g = (u * v).sum(axis=2) * thickness_mm / (2 * twice[keep, None])
        self.edges.append(
            (np.roll(index, 1, axis=1).ravel(), np.roll(index, -1, axis=1).ravel(), g.ravel(), layer)
        )
        self.elements.append((layer, triangles, index))

    def tie_contacts(self, groups):
        """Apply external equipotential constraints only after checking the board path."""
        if not groups:
            return
        pairs = [(s, t) for s, t, _, _ in self.barrels] + self.ties
        a = [e[0] for e in self.edges]
        b = [e[1] for e in self.edges]
        if pairs:
            a.append(np.array([s for s, _ in pairs]))
            b.append(np.array([t for _, t in pairs]))
        i, j = np.concatenate(a), np.concatenate(b)
        adj = coo_matrix((np.ones(len(i)), (i, j)), shape=(self.size, self.size))
        _, components = connected_components(adj, directed=False)
        if len({components[n] for n in self.ports.values()}) != 1:
            raise ValueError("disconnected ports before external ties")
        for pins in groups:
            if set(pins) - self.ports.keys():
                raise ValueError("unknown equipotential contacts")
            self.ties.extend((self.ports[pins[0]], self.ports[k]) for k in pins[1:])

    def solve(self, currents_A, sense, temp_C, wall_um):
        """Positive currents draw from the net. Report drop relative to the sense land."""
        if (
            not currents_A
            or not all(math.isfinite(a) for a in currents_A.values())
            or abs(sum(currents_A.values())) > 1e-9
            or max(currents_A.values()) <= 0
        ):
            raise ValueError("expected balanced, finite, nonzero currents")
        missing = (set(currents_A) | {sense}) - self.ports.keys()
        if missing:
            raise ValueError(f"unknown terminals {sorted(missing)}")
        if not (-60 <= temp_C <= 180) or not (0 < wall_um <= 100):
            raise ValueError("bad copper conditions")
        rho = 1.7241e-5 * (1 + 0.00393 * (temp_C - 20))  # ohm mm
        group = np.arange(self.size)
        if self.ties:
            left, right = zip(*self.ties, strict=True)
            links = coo_matrix((np.ones(len(left)), (left, right)), shape=(self.size, self.size))
            _, group = connected_components(links, directed=False)
        a = [e[0] for e in self.edges]
        b = [e[1] for e in self.edges]
        weights = [e[2] for e in self.edges]
        if self.barrels:
            a.append(np.array([p[0] for p in self.barrels]))
            b.append(np.array([p[1] for p in self.barrels]))
            weights.append(np.array([p[2] * wall_um for p in self.barrels]))
        if not a:
            raise ValueError("missing conductive paths")
        i = group[np.concatenate(a)]
        j = group[np.concatenate(b)]
        g = np.concatenate(weights) / rho
        n = int(group.max() + 1)
        m = coo_matrix((g, (i, j)), shape=(n, n)).tocsr()
        m = m + m.T
        m.setdiag(0)
        m.eliminate_zeros()
        _, islands = connected_components(m, directed=False)
        anchor = group[self.ports[sense]]
        live = islands == islands[anchor]
        if any(not live[group[p]] for p in self.ports.values()):
            raise ValueError("disconnected ports, check fills and drill spans")
        m.setdiag(-np.asarray(m.sum(axis=1)).ravel())
        m = -m
        rhs = np.zeros(n)
        for name, current in currents_A.items():
            rhs[group[self.ports[name]]] += current
        if not np.any(np.abs(rhs) > 1e-12):
            raise ValueError("current collapsed at a single electrode")
        free = live.copy()
        free[anchor] = False
        drops = np.zeros(n)
        if free.any():
            reduced = m[free, :][:, free]
            drops[free] = spsolve(reduced, rhs[free])
        # On a fine mesh, summing diagonal conductances and multiplying
        # by a common voltage can lose small edge currents. Form KCL
        # directly from voltage differences for the residual and refinement.
        for attempt in range(4):
            flux = g * (drops[i] - drops[j])
            error = rhs - (np.bincount(i, flux, minlength=n) - np.bincount(j, flux, minlength=n))
            residual = np.max(np.abs(error))
            if residual < 1e-6 or attempt == 3 or not free.any():
                break
            drops[free] += spsolve(reduced, error[free])
        if not np.isfinite(drops).all() or not residual < 1e-6:
            raise ValueError(f"unstable DC solve, residual {residual} A")
        dv = drops[i] - drops[j]
        loss = g * dv * dv * 1000
        if not math.isclose(float(loss.sum()), float(rhs @ drops * 1000), rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError("DC power balance failed")
        layers = {}
        offset = 0
        for src, _, _, layer in self.edges:
            layers[layer] = float(loss[offset : offset + len(src)].sum())
            offset += len(src)
        peak = None
        if self.barrels:
            flow = np.abs(dv[offset:] * g[offset:])
            peak = {"current_A": float(flow.max()), "location": self.barrels[int(flow.argmax())][3]}
        self.solution = drops[group]
        return {
            "drop_mV": {
                pin: float(1000 * self.solution[idx])
                for pin, idx in self.ports.items()
                if isinstance(pin, str)
            },
            "loss_mW": float(loss.sum()),
            "layers_mW": layers,
            "barrels_mW": float(loss[offset:].sum()),
            "peak_barrel": peak,
            "nodes": int(live.sum()),
            "residual_A": float(residual),
            "refinements": attempt,
        }


def land_polygon(p):
    if p.shape == "roundrect":
        if p.corner_ratio is None or not 0 <= p.corner_ratio <= 0.5:
            raise ValueError("missing or invalid pad corner ratio")
        r = p.corner_ratio * min(p.w, p.h)
        if r:
            from shapely.affinity import rotate

            u, v = p.w / 2 - r, p.h / 2 - r
            centre = sh.box(p.x - u, p.y - v, p.x + u, p.y + v)
            return rotate(centre.buffer(r, 8), -p.rot, (p.x, p.y))
    elif p.shape not in ("rect", "oval", "circle") and not (p.shape == "custom" and p.prims):
        raise ValueError(f"unsupported land shape {p.shape}")
    return p.geom()


def extract(board, net, pitch_mm=0.15, *, root=None):
    """Build the union of saved copper on a net. Never substitute zone outlines."""
    if root is None:
        root = sx.load(board.path)
    st = board.stack
    stack = sx.child(sx.child(root, "setup") or [], "stackup")
    if (
        not stack
        or st.copper != board.copper
        or len(st.gaps) != len(st.copper) - 1
        or any(thickness <= 0 for thickness, _ in st.gaps)
        or any(
            sx.num(sx.child(layer, "thickness"), 1) <= 0
            for layer in sx.children(stack, "layer")
            if layer[1] in board.copper
        )
    ):
        raise ValueError("explicit copper and dielectric thicknesses required")
    copper = defaultdict(list)
    contacts = defaultdict(dict)
    mesh = Mesh()
    for layer, fill in filled_planes(root, net).items():
        copper[layer].append(fill)
    if any(n == net and not rule and layer not in copper for layer, n, _, rule in board.zones):
        raise ValueError(f"missing saved fills for {net}")
    for zone in sx.children(root, "zone"):
        if (
            sx.zone_net(zone) == net
            and sx.child(zone, "keepout") is None
            and not list(sx.children(zone, "filled_polygon"))
        ):
            raise ValueError(f"unfilled zone on {net}")
    for t in board.tracks:
        if t.net == net:
            copper[t.layer].append(sh.LineString([t.a, t.b]).buffer(t.w / 2, 8))

    def plated(layers, land, hole, diameter, key, label):
        if not land.covers(hole) or len(layers) < 2:
            raise ValueError(f"invalid plated hole {label}")
        prev = last = None
        for layer in layers:
            port = key if prev is None else (key, layer)
            copper[layer].append(land)
            contacts[layer][port] = hole
            if prev is not None:
                height = st.gaps[st.copper.index(prev)][0] + (st.cu_t[layer] + st.cu_t[prev]) / 2
                mesh.barrel(last, port, height, diameter, f"{label} {prev}/{layer}")
            prev, last = layer, port

    for i, v in enumerate(board.vias):
        if v.net != net:
            continue
        if set(v.layers) - set(st.copper):
            raise ValueError("unrecognized via span")
        center = sh.Point(v.x, v.y)
        plated(
            board.span(v),
            center.buffer(v.size / 2, 8),
            center.buffer(v.drill / 2, 8),
            v.drill,
            ("via", i),
            f"via {v.x:g},{v.y:g}",
        )
    pads = set()
    for p in board.pads:
        if p.net != net:
            continue
        name = f"{p.ref}.{p.num}"
        if name in pads:
            raise ValueError(f"ambiguous repeated land {name}")
        pads.add(name)
        land = land_polygon(p)
        layers = [layer for layer in st.copper if p.on(layer)]
        if p.kind == "thru_hole":
            if p.slot_length:
                half = (p.slot_length - p.drill) / 2
                hole = sh.LineString(p.slot_centerline()).buffer(p.drill / 2, 8)
                diameter = p.drill + 4 * half / math.pi
            else:
                hole = sh.Point(p.x, p.y).buffer(p.drill / 2, 8)
                diameter = p.drill
            plated(layers, land, hole, diameter, name, name)
        elif p.kind in ("smd", "connect") and len(layers) == 1 and not p.drill:
            center = sh.Point(p.x, p.y)
            if not land.contains(center):
                raise ValueError(f"unsupported contact origin on {name}")
            copper[layers[0]].append(land)
            contacts[layers[0]][name] = center.buffer(0.5 * center.distance(land.boundary), 8)
        else:
            raise ValueError(f"unsupported contact {name}")
    if len(pads) < 2:
        raise ValueError("expected multiple pins")
    for layer, shapes in copper.items():
        if layer not in st.copper:
            raise ValueError(f"unknown layer {layer}")
        mesh.sheet(layer, sh.union_all(shapes, grid_size=1e-7), st.cu_t[layer], contacts[layer], pitch_mm)
    return mesh


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Rail(_Model):
    pitch_mm: float = Field(ge=0.025, le=1.0)
    equipotential: list[list[str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct(self):
        pins = [k for group in self.equipotential for k in group]
        if any(len(g) < 2 for g in self.equipotential) or not all(pins) or len(pins) != len(set(pins)):
            raise ValueError("expected distinct groups of terminals")
        return self


class Budget(_Model):
    name: str = Field(min_length=1)
    available_mV: PositiveFloat
    fixed_mV: float = Field(ge=0)
    # One directed potential difference on each included net. On a
    # return plane the first land will typically be at the load.
    path: dict[str, tuple[str, str]] = Field(min_length=1)


class Case(_Model):
    name: str = Field(min_length=1)
    role: Literal["required", "sensitivity"]
    copper_C: float = Field(ge=-60, le=180)
    wall_um: float = Field(gt=0, le=100)
    currents_A: dict[str, dict[str, float]] = Field(min_length=1)
    budgets: list[Budget] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        if len({b.name for b in self.budgets}) != len(self.budgets):
            raise ValueError("duplicate budget name")
        if {net for b in self.budgets for net in b.path} != self.currents_A.keys():
            raise ValueError("current and path nets must match")
        for b in self.budgets:
            if any(not a or not z or a == z for a, z in b.path.values()):
                raise ValueError("expected distinct measurement pins")
        return self


class Profile(_Model):
    rails: dict[str, Rail] = Field(min_length=1)
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        if not all(self.rails) or {n for c in self.cases for n in c.currents_A} != self.rails.keys():
            raise ValueError("declared rails must match tested rails")
        if len({c.name for c in self.cases}) != len(self.cases) or not any(
            c.role == "required" for c in self.cases
        ):
            raise ValueError("expected unique cases and at least one required screen")
        return self


def check(board, profile, result):
    root = sx.load(board.path)
    reports = {c.name: {"rails": {}, "budgets": {}, "role": c.role} for c in profile.cases}
    result.metrics["dc_drop"] = reports
    for net, rail in profile.rails.items():
        try:
            mesh = extract(board, net, rail.pitch_mm, root=root)
            mesh.tie_contacts(rail.equipotential)
            for case in profile.cases:
                if net not in case.currents_A:
                    continue
                currents = case.currents_A[net]
                start = next(a for b in case.budgets for n, (a, _) in b.path.items() if n == net)
                row = mesh.solve(currents, start, case.copper_C, case.wall_um)
                row["reference"] = start
                reports[case.name]["rails"][net] = row
        except (ValueError, sh.GEOSException) as exc:
            result.error(f"[dc] {exc}", net)
    for case in profile.cases:
        report = reports[case.name]
        for budget in case.budgets:
            label = case.name + " / " + budget.name
            values = {}
            for net, (a, b) in budget.path.items():
                try:
                    v = report["rails"][net]["drop_mV"]
                    values[net] = v[b] - v[a]
                except KeyError as exc:
                    result.error(f"[dc] missing rail or measurement terminal {exc}", label)
            if len(values) != len(budget.path):
                continue
            margin = budget.available_mV - budget.fixed_mV - sum(values.values())
            report["budgets"][budget.name] = {
                "path_mV": values,
                "available_mV": budget.available_mV,
                "fixed_mV": budget.fixed_mV,
                "margin_mV": margin,
            }
            if margin <= 0:
                log = result.error if case.role == "required" else result.info
                log(f"[dc] {case.role} voltage margin {margin:.3f} mV", label)
