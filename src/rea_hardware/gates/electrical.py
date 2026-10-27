"""Electrical gates: ERC, DRC with schematic parity, rules vs fab profile, board contract, 3D models."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

from .. import kicad
from ..refs import DETECT
from . import Context, GateResult, Skip, gate

# DRC/ERC checks that may never be silenced (set to "ignore") without an approved exception.
PROTECTED_SEVERITIES = {
    "clearance", "copper_edge_clearance", "hole_clearance", "hole_to_hole", "annular_width",
    "drill_out_of_range", "track_width", "via_diameter", "unconnected_items", "shorting_items",
    "items_not_allowed", "courtyards_overlap", "missing_courtyard", "malformed_courtyard",
    "invalid_outline", "copper_sliver", "solder_mask_bridge", "starved_thermal", "zones_intersect",
    "silk_overlap", "text_height", "lib_footprint_issues", "footprint_type_mismatch",
}


class _Scoped:
    """GateResult view for one board: prefixes findings with [board] and nests metrics when there are several."""

    def __init__(self, res: GateResult, bid: str, multi: bool):
        self.res, self.bid, self.multi = res, bid, multi

    def _p(self, msg: str) -> str:
        return f"[{self.bid}] {msg}" if self.multi else msg

    def error(self, msg, where="", fix=""):
        self.res.error(self._p(msg), where, fix)

    def warn(self, msg, where="", fix=""):
        self.res.warn(self._p(msg), where, fix)

    def info(self, msg, where=""):
        self.res.info(self._p(msg), where)

    @property
    def metrics(self) -> dict:
        return self.res.metrics.setdefault(self.bid, {}) if self.multi else self.res.metrics

    @property
    def evidence(self) -> list:
        return self.res.evidence


def per_board(ctx: Context, res: GateResult, fn) -> None:
    boards = ctx.boards()
    multi = len(ctx.boards(apply_filter=False)) > 1
    ran = 0
    for bid, proj, bs, layers in boards:
        scoped = _Scoped(res, bid, multi)
        try:
            fn(scoped, bid, proj, bs, layers)
            ran += 1
        except Skip as exc:
            scoped.info(f"skipped: {exc}")
    if ran == 0:
        raise Skip("no board could be checked")


def _out(ctx: Context, name: str, bid: str) -> Path:  # noqa: F821
    return ctx.build / (f"{name}.json" if bid == "main" else f"{name}-{bid}.json")


def _approved_exceptions(ctx: Context) -> set[str]:
    p = ctx.workspace / "rea" / "approved_exceptions.txt"
    if not p.exists():
        return set()
    return {line.split("#")[0].strip() for line in p.read_text().splitlines() if line.split("#")[0].strip()}


@gate("kicad.erc", "electrical", "Schematic ERC: 0 errors")
def erc_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _erc(ctx, r, bid, proj))


def _erc(ctx: Context, res, bid: str, proj) -> None:
    if not proj.sch.exists():
        raise Skip("no schematic")
    out = _out(ctx, "erc", bid)
    data = kicad.erc(proj, out)
    res.evidence.append(str(out.relative_to(ctx.workspace)))
    approved = _approved_exceptions(ctx)
    errors, warnings = Counter(), Counter()
    for sheet in data.get("sheets", []):
        for v in sheet.get("violations", []):
            kind = v.get("type", "?")
            where = ", ".join(i.get("description", "") for i in v.get("items", [])[:2])
            if f"erc:{kind}" in approved:
                continue
            if v.get("severity") == "error":
                errors[kind] += 1
                if errors[kind] <= 5:
                    res.error(f"ERC {kind}: {v.get('description', '')}", where)
            elif v.get("severity") == "warning":
                warnings[kind] += 1
                if warnings[kind] <= 3:
                    res.warn(f"ERC warning {kind}: {v.get('description', '')}", where)
    res.metrics.update(errors=sum(errors.values()), warnings=sum(warnings.values()),
                       error_types=dict(errors), warning_types=dict(warnings))


@gate("kicad.drc", "electrical", "PCB DRC with schematic parity + zone refill: 0/0/0")
def drc_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _drc(ctx, r, bid, proj))


def _drc(ctx: Context, res, bid: str, proj) -> None:
    if not proj.pcb.exists():
        raise Skip("no PCB")
    out = _out(ctx, "drc", bid)
    data = kicad.drc(proj, out, parity=True, refill=True)
    res.evidence.append(str(out.relative_to(ctx.workspace)))
    approved = _approved_exceptions(ctx)
    viol = [v for v in data.get("violations", []) if f"drc:{v.get('type')}" not in approved]
    errs = [v for v in viol if v.get("severity") == "error"]
    warns = [v for v in viol if v.get("severity") == "warning"]
    unconnected = data.get("unconnected_items", [])
    parity = [p for p in data.get("schematic_parity", []) if f"parity:{p.get('type')}" not in approved]
    res.metrics.update(
        errors=len(errs), warnings=len(warns), unconnected=len(unconnected), parity=len(parity),
        error_types=dict(Counter(v.get("type") for v in errs)),
        parity_types=dict(Counter(p.get("type") for p in parity)),
    )
    for kind, n in Counter(v.get("type") for v in errs).most_common():
        ex = next(v for v in errs if v.get("type") == kind)
        where = "; ".join(i.get("description", "") for i in ex.get("items", [])[:2])
        res.error(f"DRC {kind} x{n}: {ex.get('description', '')}", where)
    if unconnected:
        ex = unconnected[0]
        res.error(f"{len(unconnected)} unconnected items", "; ".join(i.get("description", "") for i in ex.get("items", [])[:2]),
                  "route every net; FreeRouting then refill zones")
    for kind, n in Counter(p.get("type") for p in parity).most_common():
        ex = next(p for p in parity if p.get("type") == kind)
        where = "; ".join(i.get("description", "") for i in ex.get("items", [])[:2])
        res.error(f"schematic parity {kind} x{n}: {ex.get('description', '')}", where,
                  "update PCB from schematic (same footprints, same nets); never edit nets on the PCB only")
    for kind, n in Counter(v.get("type") for v in warns).most_common(5):
        res.warn(f"DRC warning {kind} x{n}")


def _layer_class(layers: int) -> str:
    return "two_layer" if layers <= 2 else "multilayer"


def _fab_min(fab: dict, key: str, layers: int) -> float | None:
    v = fab.get("pcb", {}).get(key)
    if isinstance(v, dict):
        return v.get(_layer_class(layers))
    return v


@gate("kicad.rules", "electrical", "Project rules are no looser than the fab profile; nothing silenced")
def rules_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _rules(ctx, r, bid, proj, layers))


def _rules(ctx: Context, res, bid: str, proj, layers: int) -> None:
    rules, severities = kicad.project_rules(proj.pro)
    fab = ctx.fab()
    res.metrics["fab"] = fab.get("id")
    checks = [
        ("min_clearance", "min_clearance_mm"),
        ("min_track_width", "min_track_mm"),
        ("min_via_annular_width", "min_annular_ring_mm"),
        ("min_through_hole_diameter", "min_pth_drill_mm"),
        ("min_via_diameter", "min_via_diameter_mm"),
        ("min_copper_edge_clearance", "min_copper_to_edge_mm"),
        ("min_hole_to_hole", "min_hole_to_hole_mm"),
    ]
    for rule_key, fab_key in checks:
        fab_min = _fab_min(fab, fab_key, layers)
        have = rules.get(rule_key)
        if fab_min is None:
            continue
        if have is None:
            res.warn(f"project rule {rule_key} not set (fab min {fab_min} mm)")
        elif float(have) + 1e-6 < float(fab_min):
            res.error(f"project rule {rule_key} = {have} mm is looser than {fab['id']} minimum {fab_min} mm",
                      proj.pro.name, f"set {rule_key} >= {fab_min} and fix the layout instead")
    approved = _approved_exceptions(ctx)
    for key, sev in severities.items():
        if sev == "ignore" and key in PROTECTED_SEVERITIES and f"severity:{key}" not in approved:
            res.error(f"DRC check '{key}' is set to ignore", proj.pro.name,
                      "restore severity to error; fix the design or get an approved exception")
    # Actual geometry vs fab minimums (rules can be right while copper is not).
    board = kicad.load_board(proj.pcb)
    ctx.cache[f"board:{bid}"] = board
    min_track = _fab_min(fab, "min_track_mm", layers) or 0
    thin = [w for w in board.track_widths if w + 1e-6 < min_track]
    if thin:
        res.error(f"{len(thin)} track segments narrower than {min_track} mm (min {min(thin)})")
    min_drill = fab.get("pcb", {}).get("min_via_drill_mm", 0)
    small = [d for _, d in board.via_sizes if d + 1e-6 < min_drill]
    if small:
        res.error(f"{len(small)} vias with drill below {min_drill} mm")
    ring = _fab_min(fab, "min_annular_ring_mm", layers) or 0
    bad_ring = [(s, d) for s, d in board.via_sizes if (s - d) / 2 + 1e-6 < ring]
    if bad_ring:
        res.error(f"{len(bad_ring)} vias with annular ring below {ring} mm")
    res.metrics.update(copper_layers=len(board.copper_layers), tracks=board.tracks, vias=board.vias)
    if len(board.copper_layers) != layers:
        res.error(f"board has {len(board.copper_layers)} copper layers; spec says {layers}",
                  fix="change the stackup or update the spec with a recorded decision")


@gate("board.contract", "electrical", "Board outline, holes and user-facing parts match the spec")
def board_contract(ctx: Context, res: GateResult) -> None:
    ctx.spec()
    for bid in ctx.missing_boards():
        if not ctx.board_filter or ctx.board_filter == bid:
            res.error(f"[{bid}] board is in the spec but has no KiCad project (hardware/{bid}/)",
                      fix="rea-hw kicad-project . creates the skeleton")
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _contract(ctx, r, bid, proj, bs))


def _contract(ctx: Context, res, bid: str, proj, bs) -> None:
    if bs is None:
        raise Skip("board not described in the spec")
    board = ctx.cache.get(f"board:{bid}") or kicad.load_board(proj.pcb)
    if not board.outline_bbox:
        res.error("no Edge.Cuts outline")
        return
    x0, y0, x1, y1 = board.outline_bbox
    w, h = x1 - x0, y1 - y0
    res.metrics.update(width_mm=round(w, 3), height_mm=round(h, 3))
    if abs(x0) > 0.01 or abs(y0) > 0.01:
        res.error(f"outline top-left is at ({x0:.2f}, {y0:.2f}); the contract requires (0, 0)",
                  fix="move the whole board so the outline's top-left corner is at the origin")
    if abs(w - bs.width_mm) > 0.2 or abs(h - bs.height_mm) > 0.2:
        res.error(f"outline {w:.2f}x{h:.2f} mm != spec {bs.width_mm}x{bs.height_mm} mm")
    fps = board.by_ref()
    for p in bs.placement:
        fp = fps.get(p.ref)
        if not fp:
            res.error(f"placement {p.ref} ({p.role}) missing from PCB")
            continue
        d = math.hypot(fp.x - x0 - p.x_mm, fp.y - y0 - p.y_mm)
        if d > p.tolerance_mm:
            res.error(f"{p.ref} ({p.role}) is {d:.2f} mm from its spec position ({p.x_mm}, {p.y_mm}); "
                      f"found ({fp.x - x0:.2f}, {fp.y - y0:.2f})", p.ref)
        if fp.side != p.side:
            res.error(f"{p.ref} ({p.role}) is on {fp.side}; spec says {p.side}", p.ref)
        if p.rot_deg is not None and abs(((fp.rot - p.rot_deg) + 180) % 360 - 180) > 1:
            res.warn(f"{p.ref} rotation {fp.rot} != spec {p.rot_deg}", p.ref)
    holes = [f for f in board.footprints if "mountinghole" in f.lib_id.lower().replace("_", "")]
    for hspec in bs.mounting_holes:
        near = [f for f in holes if math.hypot(f.x - x0 - hspec.x_mm, f.y - y0 - hspec.y_mm) <= 0.3]
        if not near:
            res.error(f"no mounting hole at ({hspec.x_mm}, {hspec.y_mm})")


@gate("kicad.models", "electrical", "Every placed footprint has a 3D model on disk")
def models_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _models(ctx, r, bid, proj))


def _models(ctx: Context, res, bid: str, proj) -> None:
    board = ctx.cache.get(f"board:{bid}") or kicad.load_board(proj.pcb)
    missing, unresolved = [], []
    for fp in board.footprints:
        if fp.dnp or fp.pads == 0 or "board_only" in fp.attrs or "mountinghole" in fp.lib_id.lower().replace("_", ""):
            continue
        if not fp.models:
            missing.append(fp.ref)
            continue
        if not any(kicad.resolve_model_path(m, proj.pcb.parent) for m in fp.models):
            unresolved.append(f"{fp.ref}:{fp.models[0]}")
    # The model must be the real part at its real size and place: an agent squashing a USB-C to 22 % height (desktop
    # i13) or a CM5 socket to 12 % (laptop i7) makes every collision, port and actuator check measure a fiction.
    tampered = []
    for fp in board.footprints:
        for path, off, scale, rot in getattr(fp, "model_xforms", []):
            if any(abs(v - 1.0) > 1e-3 for v in scale):
                tampered.append(f"{fp.ref}: {Path(path).name} scaled {list(scale)}")
                continue
            stock = kicad.stock_footprint_models(fp.lib_id)
            ref_x = next((x for x in stock or [] if Path(x[0]).stem == Path(path).stem), None)
            if ref_x and (any(abs(a - b) > 0.01 for a, b in zip(off, ref_x[1], strict=True))
                          or any(abs(a - b) > 0.5 for a, b in zip(rot, ref_x[3], strict=True))):
                tampered.append(f"{fp.ref}: {Path(path).name} moved/rotated away from the library's placement "
                                f"(offset {list(off)} vs {list(ref_x[1])}, rotate {list(rot)} vs {list(ref_x[3])})")
    if tampered:
        res.error(f"{len(tampered)} 3D models were resized or moved: {tampered[:6]}", "",
                  "restore each model's scale to 1 and the library's offset/rotation; if the real part does not fit, "
                  "change the part or the enclosure, never the model")
    res.metrics.update(footprints=len(board.footprints), missing=len(missing), unresolved=len(unresolved),
                       tampered=len(tampered))
    if missing:
        res.error(f"{len(missing)} footprints without a 3D model: {missing[:15]}",
                  fix="assign stock KiCad models or add a project model")
    if unresolved:
        res.error(f"{len(unresolved)} 3D model paths do not resolve: {unresolved[:10]}")


# A module whose pinout agents guessed wrong run after run; a verified symbol exists (rea_hardware.refs).
_REF_PARTS = (("cm5", DETECT["cm5"], "rea_refs:ComputeModule5-CM5", "rea_refs:Raspberry-Pi-5-Compute-Module"),)


@gate("kicad.refs", "electrical", "Modules with a verified reference symbol use it (no hand-drawn pinouts)")
def refs_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _refs(r, bid, proj))


def _refs(res, bid: str, proj) -> None:
    from ..refs import library_problems

    for msg in library_problems(proj.pro.parent):
        res.error(msg, "", "rea_refs holds only parts rea installed from their maker; draw your own symbols in "
                          "the project library")
    if not proj.sch.exists():
        return
    for s in kicad.load_schematic_symbols(proj.sch):
        if s.lib_id.lower().startswith("power:"):
            continue
        text = " ".join([s.lib_id, s.value or "", *(s.fields.get(k, "") for k in ("MPN", "Description"))])
        for name, pat, sym, fp in _REF_PARTS:
            if not pat.search(text):
                continue
            if s.lib_id != sym:
                res.error(f"{s.ref} ({s.value}) is a {name.upper()} drawn with {s.lib_id}; use the verified symbol "
                          f"{sym}", s.ref, f"run `rea-hw ref {name} <project dir>` and place {sym} (one symbol, "
                          f"both connectors; pin table in pinout-{name}.md)")
            elif s.fields.get("Footprint", "") != fp:
                res.error(f"{s.ref} uses footprint {s.fields.get('Footprint')}; the verified one is {fp}", s.ref)


@gate("review.design", "review", "Datasheet-level design review (CopperPilot validate): no P0 findings")
def review_gate(ctx: Context, res: GateResult) -> None:
    import json

    files = sorted(ctx.build.glob("review-*.json"))
    if ctx.board_filter:
        files = [f for f in files if f.stem == f"review-{ctx.board_filter}"]
    if not files:
        raise Skip("no design review run yet (runs after the electrical gates pass)")
    for f in files:
        d = json.loads(f.read_text())
        bid = d.get("board", f.stem.removeprefix("review-"))
        res.metrics[bid] = {k: d.get(k) for k in ("verdict", "p0", "p1", "p2", "checks")}
        if d.get("verdict") == "ERROR":
            # an unreviewed board is not a reviewed one: ERROR (verdict INCOMPLETE), never a PASS with a warning
            res.error(f"[{bid}] review could not run: {d.get('error', '')[:200]}", "",
                      "the pipeline retries the review; if the hosted check keeps timing out, report it")
            res.status = "ERROR"
            continue
        for x in d.get("findings", []):
            if x.get("grounded") is False:
                if x["severity"] in ("P0", "P1"):
                    res.warn(f"[{bid}] unverified {x['severity']}: {x['title'][:200]}")
                continue
            if x["severity"] == "P0":
                res.error(f"[{bid}] {x['title']}", (x.get("locator") or {}).get("refs", "") and ",".join(x["locator"]["refs"]) or "",
                          (x.get("suggested_action") or "")[:300])
            elif x["severity"] == "P1":
                res.warn(f"[{bid}] {x['title']}")
