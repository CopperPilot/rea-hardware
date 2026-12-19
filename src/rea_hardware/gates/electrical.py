"""Electrical gates: ERC, DRC with schematic parity, rules vs fab profile, board contract, 3D models."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

import numpy as np

from .. import kicad
from .. import sexpr as sx
from ..refs import DETECT
from . import Context, GateResult, NotApplicable, Skip, gate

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
    not_applicable: list[str] = []
    for bid, proj, bs, layers in boards:
        scoped = _Scoped(res, bid, multi)
        try:
            fn(scoped, bid, proj, bs, layers)
            ran += 1
        except NotApplicable as exc:
            not_applicable.append(str(exc))
            scoped.info(f"not applicable: {exc}")
        except Skip as exc:
            scoped.info(f"skipped: {exc}")
    if ran == 0 and boards and len(not_applicable) == len(boards):
        # v165: nothing to check on any board (no LTE module, no height zone) is a pass, not a missing check. As a
        # SKIP it left every such build INCOMPLETE ("final verdict: fail") with every check passing (pendant, 24 Nov).
        raise NotApplicable("; ".join(dict.fromkeys(not_applicable)))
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


def _net_of(description: str) -> str:
    m = re.search(r"\[([^\]]+)\]", description)
    return m.group(1) if m else "?"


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
        nets = Counter(_net_of(i.get("description", "")) for u in unconnected for i in u.get("items", [])[:1])
        hint = "route every net; FreeRouting then refill zones"
        top, n_top = nets.most_common(1)[0]
        if n_top == len(unconnected) and re.search(r"GND|VSS", top, re.I):
            # laptop i12 usb_left: 23 GND islands, three 45-minute turns
            hint = (f"all {n_top} are {top} pour islands: put a via to the other layer's {top} pour inside each "
                    "isolated island (or join it with a short track), then refill zones")
        if nets.get("GND") and ctx.spec().fab.hdi != "none":
            hint += "; try `rea-hw stitch-ground <pcb>` for isolated GND pours, then refill zones"
        res.error(f"{len(unconnected)} unconnected items ({', '.join(f'{k} x{v}' for k, v in nets.most_common(4))})",
                  "; ".join(i.get("description", "") for i in ex.get("items", [])[:2]), hint)
    for kind, n in Counter(p.get("type") for p in parity).most_common():
        ex = next(p for p in parity if p.get("type") == kind)
        where = "; ".join(i.get("description", "") for i in ex.get("items", [])[:2])
        res.error(f"schematic parity {kind} x{n}: {ex.get('description', '')}", where,
                  "update PCB from schematic (same footprints, same nets); never edit nets on the PCB only")
    warning_types = Counter(v.get("type") for v in warns)
    if n := warning_types.pop("via_dangling", 0):
        res.warn(f"DRC warning via_dangling x{n}", proj.pcb.name,
                 "run `rea-hw tidy <pcb> --dry-run` to find unused signal vias on complete nets, then tidy and refill")
    for kind, n in warning_types.most_common(5):
        res.warn(f"DRC warning {kind} x{n}")
    _stale_fills(ctx, res, bid, proj, len(errs), len(unconnected))


def _stale_fills(ctx: Context, res, bid: str, proj, errs: int, unconnected: int) -> None:
    """v184: the board as saved must check the same as the refilled one. KiCad, the plotters and anyone who opens the
    file see the fills stored in it; the DRC above refills them first. tau-zero (16 Dec) passed 0/0 refilled and
    opened with 15 unconnected and 723 clearance errors: its pours dated from before a cleanup pass."""
    out = _out(ctx, "drc-as-saved", bid)
    saved = kicad.drc(proj, out, parity=False, refill=False)
    s_err = sum(1 for v in saved.get("violations", []) if v.get("severity") == "error")
    s_unc = len(saved.get("unconnected_items", []))
    res.metrics.update(as_saved_errors=s_err, as_saved_unconnected=s_unc)
    if s_err > errs or s_unc > unconnected:
        res.error(f"the zone fills saved in the board are stale: as saved it has {s_unc} unconnected and {s_err} "
                  f"errors (refilled: {unconnected} and {errs}); KiCad, the Gerbers and renders all use the saved "
                  "fills", str(out.relative_to(ctx.workspace)),
                  "refill zones and save (`kicad-cli pcb drc --refill-zones --save-board`, or B then Ctrl+S in "
                  "KiCad), then regenerate fab/ (`rea-hw fab`)")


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
    # v185: laser microvias are checked by board.via_structure against the fab's laser limits (fab.hdi declared)
    laser = (fab.get("hdi") or {}).get("laser_drill_mm") or [0, 0]
    hdi = getattr(getattr(ctx.spec(), "fab", None), "hdi", "none") != "none"
    small = [d for _, d in board.via_sizes if d + 1e-6 < min_drill and not (hdi and laser[0] - 1e-6 <= d <= laser[1] + 1e-6)]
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
    from ..centre import TOLERANCE_MM, off_centre_mm, origin_off_mm

    away = off_centre_mm(board)
    sx_, sy_ = board.sheet_centre
    res.metrics.update(off_centre_mm=round(away or 0.0, 2))
    if away is not None and away > TOLERANCE_MM:
        res.error(f"the board's centre ({(x0 + x1) / 2:.1f}, {(y0 + y1) / 2:.1f}) is {away:.1f} mm from the centre of its "
                  f"{board.sheet_mm[0]:g} x {board.sheet_mm[1]:g} mm drawing sheet ({sx_:g}, {sy_:g}); the board must sit in "
                  "the middle of the sheet",
                  fix=f"rea-hw pcb-center {proj.pcb.parent}  (moves everything on the board by the same offset; routing, "
                      "zones and DRC are unchanged). Never move the outline alone.")
    if origin_off_mm(board) > 0.01:
        res.error(f"the board's auxiliary (drill/place) origin ({board.aux_origin[0]:.2f}, {board.aux_origin[1]:.2f}) is not "
                  f"its outline's top-left corner ({x0:.2f}, {y0:.2f}): every 3D model of the board (collisions, renders, the "
                  "video) is made from that origin and would be shifted",
                  fix=f"rea-hw pcb-center {proj.pcb.parent}  (sets the origin back; moves nothing else when the board is centred)")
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
            stock = kicad.stock_footprint_models(fp.lib_id) or kicad.lcsc_footprint_models(fp.lib_id, proj.pcb.parent)
            ref_x = next((x for x in stock or [] if Path(x[0]).stem == Path(path).stem), None)
            if ref_x and (any(abs(a - b) > 0.01 for a, b in zip(off, ref_x[1], strict=True))
                          or any(abs(a - b) > 0.5 for a, b in zip(rot, ref_x[3], strict=True))):
                tampered.append(f"{fp.ref}: {Path(path).name} moved/rotated away from the library's placement "
                                f"(offset {list(off)} vs {list(ref_x[1])}, rotate {list(rot)} vs {list(ref_x[3])})")
    misplaced = _lcsc_model_offsets(proj.pcb.parent)
    if misplaced and misplaced[0].startswith("cannot check"):
        res.status = "ERROR"
        res.error(misplaced[0], "", "install rea-hardware with the [cad] extra")
        misplaced = []
    if misplaced:
        res.error(f"{len(misplaced)} LCSC 3D models sit away from their footprint (the STEP is not on the part's "
                  f"placement): {misplaced[:6]}", "",
                  "run `rea-hw lcsc-part --repair <project dir>`: it moves each STEP onto its footprint placement")
    res.metrics["lcsc_models_misplaced"] = len(misplaced)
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


def _lcsc_model_offsets(project_dir: Path) -> list[str]:
    """LCSC STEP models whose centre is off their footprint placement (the part's own VRML) by more than 0.05 mm.
    easyeda2kicad leaves the STEP at its own origin: before v68 every LCSC part was rendered and collision-checked
    up to half its height inside the board and up to 7.9 mm sideways (laptop i11's headphone jack)."""
    import json as _json
    from hashlib import sha256

    from ..lcsc_parts import step_offset

    shapes = project_dir / "lcsc.3dshapes"
    if not shapes.exists():
        return []
    cache_f = Path.home() / ".cache" / "rea-hardware" / "model_offsets.json"
    try:
        cache = _json.loads(cache_f.read_text())
    except (OSError, ValueError):
        cache = {}
    root = Path.home() / ".cache" / "rea-hardware" / "easyeda"
    out = []
    import importlib.util

    if importlib.util.find_spec("OCP") is None:
        # v69-v82 venvs had no OCP and this check passed every LCSC model silently (and cached that).
        return ["cannot check LCSC model placement: OCP (cadquery-ocp) is not installed"]
    for step in sorted(shapes.glob("*.step")):
        key = f"{step.name}:{sha256(step.read_bytes()).hexdigest()[:16]}"
        if cache.get(key) is None:
            src = next(iter(sorted(root.glob(f"*/lib.3dshapes/{step.name}"))), None)
            wrl = src.with_suffix(".wrl") if src else None
            try:
                d = step_offset(step, wrl) if wrl and wrl.exists() else None
            except Exception:  # noqa: BLE001 - an unreadable STEP: not cached, checked again next run
                d = None
            if d is not None:
                cache[key] = [round(float(x), 3) for x in d]
        d = cache.get(key)
        if d is not None and max(abs(x) for x in d) > 0.05:
            out.append(f"{step.name} off by {d} mm")
    try:
        cache_f.parent.mkdir(parents=True, exist_ok=True)
        cache_f.write_text(_json.dumps(cache))
    except OSError:
        pass
    return out


# A module whose pinout agents guessed wrong run after run; a verified symbol exists (rea_hardware.refs).
_REF_PARTS = (("cm5", DETECT["cm5"], "rea_refs:ComputeModule5-CM5", "rea_refs:Raspberry-Pi-5-Compute-Module"),
              ("sc200e", DETECT["sc200e"], "rea_refs:Quectel-SC200E",
               "rea_refs:Quectel_SC200E_LCC-LGA-274_40.5x40.5mm"),
              ("rk3588", DETECT["rk3588"], "rea_refs:Rockchip-RK3588",
               "rea_refs:Rockchip_RK3588_FCBGA-1088_23x23mm_P0.65mm"))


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


ANTENNA_EDGE_MM = 1.0  # the printed antenna's end sits at (or over) the board edge
ANTENNA_KEEPOUT_MM = 5.0  # no other part this close to the antenna region, across and in front of it


def _fp_local_geometry(fp_node) -> tuple[np.ndarray, list[np.ndarray], np.ndarray | None, str]:
    """(pad centres, courtyard points, 'Antenna' text position, description) of a footprint, in its own frame."""
    pads = [np.array([sx.num(sx.child(pd, "at"), 1), sx.num(sx.child(pd, "at"), 2)])
            for pd in sx.children(fp_node, "pad") if sx.child(pd, "at") is not None]
    court: list[np.ndarray] = []
    for kind in ("fp_line", "fp_rect", "fp_poly"):
        for g in sx.children(fp_node, kind):
            if str(sx.value(sx.child(g, "layer"), 1, "")) not in ("F.CrtYd", "B.CrtYd"):
                continue
            for key in ("start", "end"):
                n = sx.child(g, key)
                if n is not None:
                    court.append(np.array([sx.num(n, 1), sx.num(n, 2)]))
            pts = sx.child(g, "pts")
            if pts is not None:
                court += [np.array([sx.num(x, 1), sx.num(x, 2)]) for x in sx.children(pts, "xy")]
    ant = None
    for t in list(sx.children(fp_node, "fp_text")) + list(sx.children(fp_node, "property")):
        if "antenna" in str(sx.value(t, 2, "")).lower() and sx.child(t, "at") is not None:
            ant = np.array([sx.num(sx.child(t, "at"), 1), sx.num(sx.child(t, "at"), 2)])
    descr = str(sx.value(sx.child(fp_node, "descr"), 1, ""))
    return np.array(pads) if pads else np.zeros((0, 2)), court, ant, descr


@gate("board.antenna", "electrical", "A module's printed antenna sits at the board edge with nothing around it")
def antenna_gate(ctx: Context, res: GateResult) -> None:
    """Owner feedback (watch i9): an ESP32 module sat mid-board with parts round its antenna. Espressif's layout
    guide puts the antenna over (or at) the board edge with a copper/part keep-out; integration.rf only checked for
    metal around it."""
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _antenna(r, proj))


def _antenna(res, proj) -> None:
    root = sx.load(proj.pcb)
    board = kicad.load_board(proj.pcb)
    x0, y0, x1, y1 = board.outline_bbox
    fps = {f.ref: f for f in board.footprints}
    boxes: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    modules = []
    for node in sx.children(root, "footprint"):
        ref = sx.prop(node, "Reference") or ""
        f = fps.get(ref)
        if f is None:
            continue
        pads, court, ant, descr = _fp_local_geometry(node)
        rot = np.radians(-f.rot)  # KiCad: y down, rotation counter-clockwise on screen
        R = np.array([[np.cos(rot), -np.sin(rot)], [np.sin(rot), np.cos(rot)]])
        flip = np.array([-1.0, 1.0]) if f.side == "bottom" else np.array([1.0, 1.0])
        to_board = lambda q, R=R, f=f, flip=flip: (R @ (np.asarray(q) * flip)) + np.array([f.x, f.y])  # noqa: E731
        pts = [to_board(q) for q in (court or list(pads))]
        if pts:
            boxes[ref] = (np.min(pts, axis=0), np.max(pts, axis=0))
        printed = ant is not None or "onboard antenna" in descr.lower() or "pcb antenna" in descr.lower()
        external = any(k in f.lib_id.upper() for k in ("-U", "WROOM-02U", "UE", "U.KICAD"))
        if printed and not external and len(pads) and court:
            centroid = to_board(pads.mean(axis=0))
            tip = to_board(ant) if ant is not None else to_board(np.mean(court, axis=0))
            d = tip - centroid
            if np.linalg.norm(d) > 1e-6:
                modules.append((ref, d / np.linalg.norm(d), [to_board(q) for q in court]))
    for ref, d, court in modules:
        far = max(court, key=lambda q: float(q @ d))  # the antenna end of the module
        edge = (x1 if d[0] > 0.7 else x0 if d[0] < -0.7 else None, y1 if d[1] > 0.7 else y0 if d[1] < -0.7 else None)
        lim = edge[0] if edge[0] is not None else edge[1]
        res.metrics[ref] = {"antenna_dir": [round(float(v), 2) for v in d]}
        if lim is None:
            res.error(f"{ref}: its antenna points diagonally into the board; turn the module so the antenna faces a "
                      "board edge", ref)
            continue
        axis = 0 if edge[0] is not None else 1
        gap = (lim - far[axis]) * (1 if d[axis] > 0 else -1)
        res.metrics[ref]["antenna_to_edge_mm"] = round(float(gap), 1)
        if gap > ANTENNA_EDGE_MM:
            res.error(f"{ref}: its printed antenna ends {gap:.1f} mm inside the board edge; put the antenna end at "
                      f"(or over) the edge, per the module's layout guide", ref,
                      "move/rotate the module so its antenna end sits on the board edge with nothing in front of it")
        # the antenna third of the module (toward its tip), grown by the keep-out on every side
        region_lo, region_hi = np.min(court, axis=0), np.max(court, axis=0)
        span = float(region_hi[axis] - region_lo[axis])
        if d[axis] > 0:
            region_lo[axis] = far[axis] - span * 0.3
        else:
            region_hi[axis] = far[axis] + span * 0.3
        region_lo = region_lo - ANTENNA_KEEPOUT_MM
        region_hi = region_hi + ANTENNA_KEEPOUT_MM
        crowd = [o for o, (blo, bhi) in boxes.items() if o != ref
                 and np.all(bhi > region_lo) and np.all(blo < region_hi)]
        if crowd:
            res.error(f"{ref}: parts within {ANTENNA_KEEPOUT_MM:.0f} mm of its antenna: {', '.join(sorted(crowd)[:8])}",
                      ref, "clear the antenna keep-out (no parts, no copper under or beside the antenna)")


PLACEHOLDER_FACES = 24  # a 3D model this simple is a box someone drew, not the part
_NO_PART_PREFIXES = ("TP", "H", "MH", "FID", "LOGO", "G", "NT", "REF")


def _mesh_faces(path: Path) -> int | None:
    """Triangle count of a STEP model (cached on its content hash), or None if it cannot be read."""
    import hashlib

    from ..mechfab import to_step  # noqa: F401 - the cad extra provides OCP
    try:
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.STEPControl import STEPControl_Reader
        from OCP.StlAPI import StlAPI_Writer
    except ImportError:
        return None
    import tempfile

    import trimesh

    key = hashlib.sha1(path.read_bytes()).hexdigest()[:16]
    cache = Path.home() / ".cache" / "rea-hardware" / "model-faces" / key
    if cache.exists():
        return int(cache.read_text())
    r = STEPControl_Reader()
    if r.ReadFile(str(path)) != 1:
        return None
    r.TransferRoots()
    shape = r.OneShape()
    BRepMesh_IncrementalMesh(shape, 0.2)
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "m.stl"
        StlAPI_Writer().Write(shape, str(stl))
        n = len(trimesh.load(stl, force="mesh").faces)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(str(n))
    return n


@gate("kicad.parts", "electrical",
      "Every part sits on the footprint of that exact LCSC part, with its real 3D model (no placeholders)")
def parts_gate(ctx: Context, res: GateResult) -> None:
    """Owner rule: every part has an LCSC number and its real symbol, footprint and 3D model. Watch i9's crown
    encoder (C398938, 5 pads) sat on another encoder's 3-pad footprint with a 12-face box for a model."""
    if ctx.offline:
        raise Skip("offline: LCSC footprints cannot be fetched")
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _parts(r, proj))


def _parts(res, proj) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from .. import lcsc_parts
    from ..refs import LIB as REFS_LIB
    from .sourcing import lcsc_of

    root = sx.load(proj.pcb)
    nodes = []
    for node in sx.children(root, "footprint"):
        ref = sx.prop(node, "Reference") or ""
        lib_id = str(sx.value(node, 1, ""))
        head = "".join(c for c in ref if c.isalpha()).upper()
        if not ref or head in _NO_PART_PREFIXES or lib_id.startswith(f"{REFS_LIB}:"):
            continue
        fields = {str(p[1]): str(p[2]) for p in sx.children(node, "property") if len(p) > 2}
        nodes.append((ref, lib_id, lcsc_of(fields), node))
    codes = sorted({c.upper() for _, _, c, _ in nodes if c})
    with ThreadPoolExecutor(max_workers=6) as pool:
        files = dict(zip(codes, pool.map(lcsc_parts.footprint_file, codes), strict=True))
    unreachable = [c for c, f in files.items() if f is None]
    if unreachable:
        res.warn(f"could not fetch the EasyEDA footprints of {', '.join(unreachable[:8])}: footprints not compared")
    wrong, boxes = [], []
    for ref, lib_id, code, node in nodes:
        f = files.get((code or "").upper())
        if f is not None and not lib_id.startswith(f"{lcsc_parts.LIB}:"):
            ok, dist = lcsc_parts.same_part_footprint(node, sx.load(f))
            if not ok:
                wrong.append(f"{ref} ({code}) on {lib_id}")
        for m in sx.children(node, "model"):
            path = kicad.resolve_model_path(str(m[1]), proj.pcb.parent)
            if path is None or path.suffix.lower() not in (".step", ".stp"):
                continue
            inside = proj.pcb.parent.resolve() in path.resolve().parents
            if inside and path.parent.name not in (f"{lcsc_parts.LIB}.3dshapes", f"{REFS_LIB}.3dshapes"):
                faces = _mesh_faces(path)
                if faces is not None and faces <= PLACEHOLDER_FACES:
                    boxes.append(f"{ref}: {path.name} ({faces} faces)")
    res.metrics.update(parts=len(nodes), lcsc_codes=len(codes), wrong_footprint=len(wrong), placeholders=len(boxes))
    if wrong:
        res.error(f"{len(wrong)} parts sit on a footprint that is not theirs (pads differ from the LCSC part's): "
                  f"{wrong[:6]}", "", "use the part's own footprint: `rea-hw lcsc-part <C-number>` installs its "
                  "symbol, footprint and 3D model as lib `lcsc`")
    if boxes:
        res.error(f"{len(boxes)} 3D models are placeholder boxes, not the part: {boxes[:6]}", "",
                  "use the part's real model (`rea-hw lcsc-part <C-number>`)")


def net_class(name: str) -> str:
    """gnd / power / signal, from a net name (boards name the same rail differently: GND_RET, RAIL_5P0, +5V_SYS)."""
    n = name.upper()
    if re.search(r"GND|VSS|GROUND", n):
        return "gnd"
    if re.search(r"VBUS|VBAT|VSYS|VCC|VDD|VIN|RAIL|PWR|POWER|\d+V\d*|V\d+P?\d*|3V3|1V8|5V", n):
        return "power"
    return "signal"


def _norm_net(name: str) -> str:
    n = (name or "").split("/")[-1].strip().upper()
    return "" if n.startswith(("NET-(", "UNCONNECTED")) else n


def connector_nets(pcb: Path, ref: str) -> dict[str, str]:
    """Pad number -> net name (hierarchical path dropped) of one footprint on a PCB."""
    root = sx.load(pcb)
    for node in sx.children(root, "footprint"):
        if (sx.prop(node, "Reference") or "") != ref:
            continue
        out = {}
        for pd in sx.children(node, "pad"):
            num = str(sx.value(pd, 1, "")).strip()
            net = sx.child(pd, "net")
            if num.isdigit() and net is not None:
                out[num] = _norm_net(str(sx.value(net, 2, sx.value(net, 1, ""))))
        return out
    return {}


@gate("board.cable_pinout", "electrical", "Both ends of each board-to-board cable carry the same signal on each wire")
def cable_pinout_gate(ctx: Context, res: GateResult) -> None:
    """Desktop i15: the front FFC's two connectors (J8 / J101) disagreed pin for pin, and gated a power rail. Each
    conductor of a cable must meet the same net at both ends (straight through, or reversed for a flipped FFC)."""
    spec = ctx.spec()
    projects = kicad.find_projects(ctx.workspace, spec.product.slug, [b.id for b in spec.sub_boards])
    cables = [c for c in spec.cables if c.kind in ("ffc", "fpc", "harness")
              and c.a.part.startswith("pcba") and c.b.part.startswith("pcba")]
    if not cables:
        raise NotApplicable("no board-to-board cables")
    for c in cables:
        ends = []
        for e in (c.a, c.b):
            bid = "main" if e.part == "pcba" else e.part.split(":", 1)[1]
            ends.append(connector_nets(projects[bid].pcb, e.connector) if bid in projects else {})
        a, b = ends
        if not a or not b:
            res.warn(f"cable {c.id}: connector nets not found on both boards ({c.a.connector}, {c.b.connector})")
            continue
        # Count conductors from the cable, not the footprint: FPC sockets number their solder tabs past the last
        # contact (AFC01-S45: tabs 46/47), and a grounded tab made a 45-way flex compare pin 1 with pin 47 (flip
        # phone i1, 10 Nov).
        n = c.pins or max(max(map(int, a)), max(map(int, b)))
        a = {k: v for k, v in a.items() if int(k) <= n}
        b = {k: v for k, v in b.items() if int(k) <= n}
        best = None
        for flip in (False, True):
            pairs = [(str(i), str(n + 1 - i if flip else i)) for i in range(1, n + 1)]
            named = [(p, q, a.get(p, ""), b.get(q, "")) for p, q in pairs if a.get(p) and b.get(q)]
            bad = [(p, q, x, y) for p, q, x, y in named if x != y]
            if best is None or len(bad) < len(best[1]):
                best = (flip, bad, len(named))
        flip, bad, named = best
        res.metrics[c.id] = {"reversed": flip, "pins_compared": named, "mismatched": len(bad)}
        ground = [f"pin {p}: {x} meets {y}" for p, q, x, y in bad if (net_class(x) == "gnd") != (net_class(y) == "gnd")]
        mixed = [f"pin {p}: {x} / {y}" for p, q, x, y in bad if net_class(x) != net_class(y)
                 and (net_class(x) == "gnd") == (net_class(y) == "gnd")]
        renamed = [f"pin {p}: {x} / {y}" for p, q, x, y in bad if net_class(x) == net_class(y)]
        if ground:
            res.error(f"cable {c.id} ({c.a.connector} <-> {c.b.connector}): ground meets a non-ground net: "
                      f"{ground[:5]}", c.id, "give both connectors the same pin order (or mirror it for a flipped FFC)")
        if mixed:
            res.warn(f"cable {c.id}: a power wire meets a signal: {mixed[:4]}")
        if renamed and not ground:
            res.info(f"cable {c.id}: {len(renamed)} wires are named differently at the two ends: {renamed[:3]}")


@gate("review.design", "review", "Datasheet-level design review (CopperPilot validate): no open P0 or P1 findings")
def review_gate(ctx: Context, res: GateResult) -> None:
    import json

    files = sorted(ctx.build.glob("review-*.json"))
    if ctx.board_filter:
        files = [f for f in files if f.stem == f"review-{ctx.board_filter}"]
    if not files:
        raise Skip("no design review run yet (runs after the electrical gates pass)")
    from ..review import design_digest

    try:
        projects = {bid: proj for bid, proj, _, _ in ctx.boards(apply_filter=False)}
    except Skip:
        projects = {}
    for f in files:
        d = json.loads(f.read_text())
        bid = d.get("board", f.stem.removeprefix("review-"))
        res.metrics[bid] = {k: d.get(k) for k in ("verdict", "p0", "p1", "p2", "checks")}
        if d.get("verdict") != "ERROR" and bid in projects and d.get("design_digest") != design_digest(projects[bid]):
            # Laptop i12: resumes edited two boards with reviews off, and this gate listed four P0s from the older
            # design (two already fixed). A review of another design says nothing about this one.
            n = sum(1 for x in d.get("findings", []) if x.get("severity") == "P0" and x.get("grounded", True))
            res.error(f"[{bid}] the design changed since its review ({n} P0 in the old review): not reviewed", "",
                      "re-run the review (a build without --no-review does it at the end)")
            res.status = "ERROR"
            res.metrics[bid]["stale"] = True
            continue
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
            if x["severity"] in ("P0", "P1"):
                # P1s block too (owner, 2 Nov: fix every P1). Until v105 they were warnings, so watch i13 reached a
                # final PASS with three open P1s and the build ended as if it were done.
                res.error(f"[{bid}] {x['severity']}: {x['title']}",
                          (x.get("locator") or {}).get("refs", "") and ",".join(x["locator"]["refs"]) or "",
                          (x.get("suggested_action") or "")[:300])


_DDR_PART = re.compile(r"LPDDR|DDR[2-5]|MT53|MT40|K4U|K4F|CXDB|NT6AN|\bH9HCNNN8KUMLHR-NME\b"
                       r"|MT41[JK]|\bK4B\d|\bH5TC|\bNT5CC|\bW63\d|\bIS4[36]TR|\bAS4C\d+M\d+D3", re.I)  # v255: DDR3
# A module or SoM names its built-in memory in its MPN ("SC200E-NA (3 GB LPDDR4X + 32 GB eMMC variant)", a CM5's
# "4 GB LPDDR4X"), but that bus is routed inside the module, not on this board. pocket-companion i1 got RK3588
# LPDDR rules applied to its camera and display clocks because of that MPN.
_MODULE_PART = re.compile(r"\brea_refs:|\bmodule\b|\bSoM\b|\bCM[345]\b|\bQuectel\b", re.I)


def is_dram_part(text: str) -> bool:
    """True for a DRAM chip on the board (value/MPN/footprint text), not for a module that carries its own."""
    return bool(_DDR_PART.search(text)) and not _MODULE_PART.search(text)


@gate("board.stackup", "electrical", "The board's layer count, thickness and stackup match the spec and the fab")
def stackup_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _stackup(ctx, r, bid, proj, layers))


def _stackup(ctx: Context, res, bid: str, proj, layers: int) -> None:
    from .. import hispeed

    board = ctx.cache.get(f"board:{bid}") or kicad.load_board(proj.pcb)
    spec = ctx.spec()
    allowed = ctx.fab().get("pcb", {}).get("layers_allowed") or []
    if allowed and layers not in allowed:
        res.error(f"{layers} layers is not offered by fab {ctx.fab().get('id')} ({allowed})")
    if len(board.copper_layers) != layers:
        res.error(f"the board has {len(board.copper_layers)} copper layers; the spec says {layers}", "",
                  "regenerate with `rea-hw kicad-project --overwrite` before placing parts, or fix the spec")
    want = spec.fab.thickness_mm
    if abs(board.thickness - want) > 0.05:
        res.error(f"board thickness {board.thickness} mm; the spec says {want} mm")
    if layers >= 4:
        st = hispeed.load_stack(sx.load(proj.pcb))
        needs = any((g.impedance_ohm or g.diff_impedance_ohm) and g.board == bid for g in spec.electrical.high_speed)
        if len(st.copper) != layers:
            msg = (f"the board stackup lists {len(st.copper)} copper layers, not {layers}: impedance cannot be "
                   "checked (Board Setup > Physical Stackup)")
            res.error(msg) if needs else res.warn(msg)
        else:
            total = sum(h for h, _ in st.gaps) + sum(st.cu_t.values())
            res.metrics[f"stack_mm:{bid}"] = round(total, 3)
            if abs(total - want) > 0.12 * want:
                res.error(f"the stackup adds up to {total:.2f} mm, not {want} mm")


@gate("board.high_speed", "electrical",
      "Declared high-speed groups (DDR, MIPI, USB) are routed, length-matched and on target impedance")
def high_speed_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    groups = spec.electrical.high_speed
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _high_speed(r, bid, proj, [g for g in groups if g.board == bid]))
    if not groups and not any(f.severity == "error" for f in res.findings):
        raise NotApplicable("no high-speed groups declared and no DDR memory on the boards")


def _high_speed(res, bid: str, proj, groups) -> None:
    from .. import hispeed

    if not groups:
        if proj.sch.exists() and any(is_dram_part(" ".join([s.value or "", s.lib_id or "", s.fields.get("MPN", "")]))
                                     for s in kicad.load_schematic_symbols(proj.sch)):
            res.error("the board carries DDR memory but `electrical.high_speed` declares no groups for it: declare "
                      "each byte lane and the CA group (nets, length tolerance, impedance) from the SoC's hardware "
                      "design guide", "", "add electrical.high_speed entries with board: " + bid)
        return
    segs, st = hispeed.load(proj.pcb)
    nets = sorted({s.net for s in segs if s.net} | hispeed.board_nets(sx.load(proj.pcb)))
    # v184: nets that fan out to several pads (a CK/CA tree to both LPDDR4 channels) are measured along the copper
    # from their source pad to each end; their total copper is no path's length (tau-zero: "CK skew 11.4 mm")
    path_len: dict[str, float] = {}
    branched: set[str] = set()
    try:
        from . import ddr

        bd = ddr.load(proj.pcb)
        for g in groups:
            for n in hispeed.match(nets, g.nets):
                if ddr._branched(bd, n):
                    branched.add(n)
                if n in bd.dram_nets:
                    # Include via travel on single-load nets as well as trees.
                    ps = ddr.paths(bd, n)
                    if len(ps) == sum(p.dram and p.net == n for p in bd.pads) and ps:
                        path_len[n] = max(v[0] for v in ps.values())
                    elif ddr.classify(n):
                        res.error(f"{n}: cannot trace every DRAM load to one controller", g.name)
    except Exception as exc:
        res.error(f"could not measure high-speed endpoint paths: {exc}", bid)
    for g in groups:
        probs, m = hispeed.check_group(g, segs, st, nets, path_len=path_len, branched=branched)
        res.metrics[g.name] = m
        for p in probs:
            res.error(p, g.name)


_USER_RECEPTACLE = re.compile(r"USB[-_ ]?C|TYPE-?C|USB[-_ ]?A\b|USB_A|MICRO[-_ ]?USB|USB_Micro|AUDIO-|PJ-3\d\d|Jack_3\.5|"
                              r"\bSD[-_]|TF[-_]?CARD|microSD|SD_Card|RJ45|HDMI|BARREL|DC-0\d\d|DC_Jack", re.I)


@gate("board.user_ports", "electrical", "Every receptacle a person plugs into sits behind a case opening")
def user_ports_gate(ctx: Context, res: GateResult) -> None:
    """Openings are checked from the feature side (integration.ports); this is the other direction. Laptop i11 had
    a third USB-C (J3, the CM5 rpiboot service port) on its main board with no opening at all: nobody could plug
    into it, and no gate noticed."""
    spec = ctx.spec()
    port_ids = {f.id for f in spec.fidelity.must_match if f.kind in ("port", "slot", "card", "card_slot")
                or any(w in f.name.lower() for w in ("port", "jack", "slot", "socket"))}
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _user_ports(r, bid, proj, bs, port_ids))


def _user_ports(res, bid: str, proj, bs, port_ids: set[str]) -> None:
    board = kicad.load_board(proj.pcb)
    tagged = {pl.ref: getattr(pl, "feature", None) for pl in bs.placement}
    n = 0
    for fp in board.footprints:
        if fp.dnp or not _USER_RECEPTACLE.search(f"{fp.lib_id} {fp.value}") or "FPC" in fp.lib_id.upper():
            continue
        n += 1
        feat = tagged.get(fp.ref)
        if not feat or feat not in port_ids:
            res.error(f"{fp.ref} ({fp.value or fp.lib_id}) is a receptacle a person plugs into, but no case opening "
                      "serves it (its placement has no port feature)", fp.ref,
                      "give it a port feature and an opening (a service hatch counts), or, if it is only for "
                      "factory/service use, replace it with test pads or a pogo-pin pad set")
    res.metrics[f"user_receptacles:{bid}"] = n


# Rail-referenced ESD steering arrays: (value pattern, the pad number of the rail pin). Their I/O diodes conduct into
# the rail pin; on USB-C CC the rail is VBUS, which is 0 V until the source sees Rd, so the array clamps CC and the
# source never turns VBUS on. Tablet i1 and i2 both did this (the reviewer's P0 each time).
_RAIL_ESD = ((re.compile(r"USBLC6", re.I), "5"), (re.compile(r"SRV05", re.I), "5"))
_CC_NET = re.compile(r"(?:^|[_/])CC[12]?(?:$|_)", re.I)


def pad_nets(pcb: Path) -> dict[str, dict[str, str]]:
    """{footprint ref: {pad number: net name}} from the board file."""
    root = sx.load(pcb)
    names = {str(n[1]): str(n[2]) for n in sx.children(root, "net") if len(n) > 2}
    out: dict[str, dict[str, str]] = {}
    for fp in sx.children(root, "footprint"):
        ref = ""
        for p in sx.children(fp, "property"):
            if len(p) > 2 and str(p[1]) == "Reference":
                ref = str(p[2])
        for t in sx.children(fp, "fp_text"):
            if len(t) > 2 and str(t[1]) == "reference":
                ref = ref or str(t[2])
        pads = out.setdefault(ref, {})
        for pad in sx.children(fp, "pad"):
            n = sx.child(pad, "net")
            if n is None or len(n) < 2:
                continue
            # KiCad 8: (net 12 "/VBUS"); KiCad 9+: (net "/VBUS")
            pads[str(pad[1])] = str(n[2]) if len(n) > 2 else names.get(str(n[1]), str(n[1]))
    return out


@gate("board.cc_protection", "electrical", "USB-C CC lines are not clamped to VBUS by a rail-referenced ESD array")
def cc_protection_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _cc_protection(r, proj))


def _cc_protection(res, proj) -> None:
    board = kicad.load_board(proj.pcb)
    nets = pad_nets(proj.pcb)
    for fp in board.footprints:
        for pat, rail_pin in _RAIL_ESD:
            if not pat.search(f"{fp.value} {fp.lib_id}"):
                continue
            pads = nets.get(fp.ref, {})
            cc = sorted({hispeed_bare(n) for n in pads.values() if _CC_NET.search(hispeed_bare(n))})
            rail = pads.get(rail_pin, "")
            floating = not rail or rail.lower().startswith(("unconnected", "net-("))
            if cc:
                res.error(f"{fp.ref} ({fp.value}) is on {cc}: its I/O diodes clamp CC to its rail pin {rail_pin}, and "
                          "with no cable VBUS is 0 V, so the array pulls CC down and the source never enables VBUS",
                          fp.ref, "protect CC with a CC-rated part (TPD6S300/TPD8S300, or a >= 20 V TVS such as "
                          "PESD24VL2BT); keep the USBLC6 on D+/D- only, its rail pin on VBUS")
            elif floating and any(pads.values()):
                # Tablet i2 read v72's old hint "or leave its rail pin unconnected" and did; the reviewer made it a P0.
                res.error(f"{fp.ref} ({fp.value}) has its rail pin {rail_pin} unconnected", fp.ref,
                          "connect the rail pin to the supply of the lines it protects (VBUS for USB D+/D-), as in "
                          "the datasheet's application circuit")


def hispeed_bare(net: str) -> str:
    return net.rsplit("/", 1)[-1]


# LCSC/EasyEDA symbols mark every pin passive, so ERC never flags an unconnected ground pin. Laptop i12's TPS25810
# had GND (pin 12) unconnected (the reviewer's P0). The pin name survives in KiCad's net name for an unconnected pad.
_GND_PIN = re.compile(r"^(?:[ADPS]?GND\d*|VSS[AQ]?|[AD]VSS|[AP]GND_?\w*|GND_\w+)$", re.I)
_UNCONNECTED = re.compile(r"^unconnected-\((.+)-(.+?)-Pad(\w+)\)$")


@gate("board.ground_pins", "electrical", "No ground pin is left unconnected")
def ground_pins_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _ground_pins(r, proj))


def _ground_pins(res, proj) -> None:
    open_gnd = []
    for ref, pads in pad_nets(proj.pcb).items():
        for num, net in pads.items():
            m = _UNCONNECTED.match(net)
            if m and _GND_PIN.match(m.group(2)):
                open_gnd.append(f"{ref} pin {num} ({m.group(2)})")
    if open_gnd:
        res.error(f"ground pins left unconnected: {open_gnd[:10]}", open_gnd[0].split()[0],
                  "wire every GND/VSS pin to ground in the schematic (the parts' symbols mark pins passive, so ERC "
                  "does not catch this)")


# ---------------------------------------------------------------- the LTE smart module (Quectel SC200E)

_RF_PART = re.compile(r"U\.?FL|IPEX|I-PEX|MHF|W\.FL|SMA|MMCX|coax|antenna|RF_Conn|Conn_Coax|SPRING|FEED", re.I)
_RF_REF = re.compile(r"^(ANT|AE|E)\d+$", re.I)
_SIM_PART = re.compile(r"SIM", re.I)
_SERIES_REF = re.compile(r"^(R|L|C|FB)\d+$", re.I)
_SIM_PINS = ("CLK", "DATA", "RST", "VDD")


def _is_connected(net: str) -> bool:
    return bool(net) and not _UNCONNECTED.match(net) and not net.lower().startswith("unconnected")


def _reach(start: str, members: dict[str, set], board_fps: dict, skip: str, hops: int, want) -> set[str]:
    """Footprints matching ``want`` on ``start`` or reached through up to ``hops`` two-pad series parts (a matching
    network, a series resistor); ground nets are never crossed."""
    seen_nets, frontier, found = {start}, [start], set()
    for _ in range(hops + 1):
        nxt = []
        for net in frontier:
            for ref, _pad in members.get(net, ()):
                if ref == skip:
                    continue
                fp = board_fps.get(ref)
                if fp is not None and want(fp):
                    found.add(ref)
                if fp is not None and _SERIES_REF.match(ref) and fp.pads == 2:
                    for other in members.get("__by_ref__" + ref, ()):
                        if other not in seen_nets and net_class(other) != "gnd" and _is_connected(other):
                            seen_nets.add(other)
                            nxt.append(other)
        frontier = nxt
    return found


@gate("board.cellular_module", "electrical",
      "The LTE smart module's ground, supply, antennas, SIM, USB and power key are wired as its maker requires")
def cellular_module_gate(ctx: Context, res: GateResult) -> None:
    """Flip phone (Quectel SC200E): the module's hardware design lists what it needs from the board (Table 7 notes,
    sections 3.4-3.9, 5): every GND pad on ground, RESERVED pads open, all four VBAT pads on one supply, an
    antenna (or coax connector) on the LTE main and Wi-Fi/Bluetooth ports, a SIM holder on one (U)SIM interface,
    USB data and VBUS, and PWRKEY driven by something. ERC sees none of this: the pins are all just wired."""
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _cellular(r, proj))


def _cellular(res, proj) -> None:
    from .. import quectel

    board = kicad.load_board(proj.pcb)
    mods = [f for f in board.footprints if f.lib_id.split(":")[-1] == quectel.FOOTPRINT
            or DETECT["sc200e"].search(f.value or "")]
    if not mods:
        raise NotApplicable("no LTE smart module on this board")
    nets = pad_nets(proj.pcb)
    members: dict[str, set] = {}
    for ref, pads in nets.items():
        for num, net in pads.items():
            members.setdefault(net, set()).add((ref, num))
            members.setdefault("__by_ref__" + ref, set()).add(net)
    fps = board.by_ref()
    table = quectel.pins()

    def rf(fp) -> bool:
        return bool(_RF_PART.search(f"{fp.lib_id} {fp.value}") or _RF_REF.match(fp.ref))

    def sim(fp) -> bool:
        return bool(_SIM_PART.search(f"{fp.lib_id} {fp.value}")) and not DETECT["sc200e"].search(fp.value or "")

    for m in mods:
        if m.lib_id != f"rea_refs:{quectel.FOOTPRINT}":
            res.error(f"{m.ref} ({m.value}) uses footprint {m.lib_id}; use the verified rea_refs:{quectel.FOOTPRINT}",
                      m.ref, "run `rea-hw ref sc200e <project dir>` and use its symbol and footprint")
            continue
        pn = nets.get(m.ref, {})

        def net(n: int, pn=pn) -> str:
            return pn.get(str(n), "")

        metrics: dict = {}
        gnd_open = [n for n, (nm, _) in table.items() if nm == "GND" and
                    (not _is_connected(net(n)) or net_class(net(n)) != "gnd")]
        if gnd_open:
            res.error(f"{m.ref}: {len(gnd_open)} GND pads are not on ground (pins {gnd_open[:10]})", m.ref,
                      "connect every GND pad, including the four 4.5 mm centre pads, to the ground plane")
        reserved = [f"{n} ({net(n)})" for n, (nm, _) in table.items() if nm == "RESERVED" and _is_connected(net(n))]
        if reserved:
            res.error(f"{m.ref}: RESERVED pins are wired: {reserved[:6]}", m.ref,
                      "leave RESERVED pins unconnected (Quectel Table 7 note 1)")
        vbat = [net(n) for n in quectel.pins_named("VBAT")]
        metrics["vbat_net"] = vbat[0] if len(set(vbat)) == 1 else vbat
        if not all(map(_is_connected, vbat)) or len(set(vbat)) != 1 or net_class(vbat[0]) == "gnd":
            res.error(f"{m.ref}: the four VBAT pads (1, 2, 145, 146) must share one supply net; they are on {vbat}",
                      m.ref, "tie all four VBAT pads to the battery supply (3.5-4.4 V, up to 3 A)")
        for name, required in (("ANT_MAIN", True), ("ANT_WIFI/BT", True), ("ANT_DRX", False), ("ANT_GNSS", False)):
            n = quectel.pins_named(name)[0]
            reached = _reach(net(n), members, fps, m.ref, 3, rf) if _is_connected(net(n)) else set()
            metrics[name] = sorted(reached)
            if reached:
                continue
            msg = (f"{m.ref}: {name} (pin {n}) reaches no antenna or RF connector"
                   f"{'' if _is_connected(net(n)) else ' (it is unconnected)'}")
            fix = ("run it as a 50 ohm line through a pi matching network to an antenna feed or a U.FL/IPEX "
                   "connector for the antenna's coax")
            if required:
                res.error(msg, m.ref, fix)
            elif name == "ANT_DRX":
                res.warn(msg + "; LTE receive diversity is lost", m.ref, fix)
            else:
                res.info(msg)
        sims = {}
        for k in (1, 2):
            sims[k] = {p: _reach(net(quectel.pins_named(f"USIM{k}_{p}")[0]), members, fps, m.ref, 1, sim)
                       if _is_connected(net(quectel.pins_named(f"USIM{k}_{p}")[0])) else set() for p in _SIM_PINS}
        good = [k for k, v in sims.items() if all(v.values())]
        metrics["sim"] = {f"USIM{k}": {p: sorted(r) for p, r in v.items()} for k, v in sims.items()}
        if not good:
            part = {f"USIM{k}_{p}" for k, v in sims.items() for p, r in v.items() if r}
            res.error(f"{m.ref}: no (U)SIM interface reaches a SIM holder on all of CLK, DATA, RST and VDD "
                      f"(connected: {sorted(part) or 'none'})", m.ref,
                      "wire USIM1_CLK/DATA/RST/VDD to the nano-SIM holder (22-33 ohm series on CLK/DATA/RST is fine) "
                      "and USIM1_DET to its card-detect switch")
        for name in ("USB_DP", "USB_DM", "USB_VBUS", "PWRKEY"):
            ns = quectel.pins_named(name)
            others = {r for n in ns for r, _ in members.get(net(n), ()) if r != m.ref} if _is_connected(net(ns[0])) \
                else set()
            if not others:
                res.error(f"{m.ref}: {name} (pin {ns[0]}) is not connected to anything", m.ref,
                          {"PWRKEY": "drive PWRKEY low from the power button (through an open-drain switch)",
                           "USB_VBUS": "feed USB_VBUS from the USB-C VBUS (it is the charging input)"}.get(
                              name, "route USB_DP/USB_DM to the USB-C connector through ESD protection"))
        res.metrics[m.ref] = metrics


# USB-PD controllers that need a processor driving them over I2C to negotiate (a TCPC/PHY), and sink controllers
# that negotiate on their own from strap resistors. Laptop i11 and i12 both ended on the same P0: the charging port's
# only PD controller was an FUSB302, so a flat battery could never ask the charger for more than 5 V.
# TI TUSB320 variants implement Type-C CC logic only. They cannot negotiate a USB-PD contract.
# https://www.ti.com/product/TUSB320LAI
_PD_HOST_DRIVEN = re.compile(r"FUSB30[27]|PTN5110|TCPP0[123]|TPS2574[0-9]", re.I)
_PD_AUTONOMOUS = re.compile(r"CH22[1-4]|IP2721|HUSB238|STUSB4500|AP33772|CYPD3177|IP6520|SW3516|TPS6598[0-9]", re.I)


@gate("board.pd_autonomous", "electrical", "A USB-PD charging input negotiates with no processor running")
def pd_autonomous_gate(ctx: Context, res: GateResult) -> None:
    parts: list[tuple[str, str, str]] = []
    per_board(ctx, res, lambda r, bid, proj, bs, layers: parts.extend(
        (bid, fp.ref, f"{fp.value} {fp.lib_id} {fp.fields.get('MPN', '')}") for fp in kicad.load_board(proj.pcb).footprints))
    host = [(b, ref, t) for b, ref, t in parts if _PD_HOST_DRIVEN.search(t)]
    auto = [(b, ref, t) for b, ref, t in parts if _PD_AUTONOMOUS.search(t)]
    res.metrics.update(host_driven=[f"{b}:{r}" for b, r, _ in host], autonomous=[f"{b}:{r}" for b, r, _ in auto])
    if not host and not auto:
        raise NotApplicable("no USB-PD controller on the boards")
    if host and not auto:
        b, ref, t = host[0]
        res.error(f"[{b}] {ref} ({t.split()[0]}) is the only USB-PD controller and it needs a running processor to "
                  "negotiate: with a flat battery the charger stays at 5 V and the product cannot charge", ref,
                  "put a resistor-strapped PD sink controller (CH224, IP2721, HUSB238) on the charging port, "
                  "strapped for the charging voltage; keep any I2C PD PHY for host roles only")
    nvm = [(b, ref) for b, ref, t in auto if re.search(r"STUSB4500|AP33772|CYPD3177", t, re.I)]
    if nvm:
        # Laptop i12 swapped its FUSB302 for an STUSB4500; the review then found its factory-default NVM PDOs ask
        # for 15/20 V at cold boot, tripping the board's OVP and missing the 45-65 W plan.
        res.warn(f"{[r for _, r in nvm]} negotiate from on-chip NVM/firmware, whose factory defaults are not your "
                 "PDOs: a resistor-strapped sink (CH224, IP2721, HUSB238) needs no programming step; otherwise list "
                 "the NVM programming step in the build decisions")
    if host and auto:
        res.warn(f"both a host-driven PD controller {[r for _, r, _ in host]} and a standalone sink {[r for _, r, _ in auto]}: "
                 "make sure the standalone one owns the charging port's CC lines at power-up")


# Owner feedback, laptop i12 (2026-10-30): eight JST PH connectors opened into the main board and passed, because
# the 3D cavity probe in integration.mating read the open back of the housing as its mouth. The mating side now
# comes from the connector family and its pads (connectors.py), each connector carries a keep-clear mating zone in
# its footprint (KiCad DRC: items_not_allowed), and a cable connector must open toward its cable.
_CONNECTOR_REF = re.compile(r"^(J|CN|CON|P)(\d|_)", re.I)
_CONNECTOR_TEXT = re.compile(r"CONN|HDR|HEADER|SOCKET|FPC|FFC|USB|TYPE-?C|JACK|HDMI|RJ\d\d|SIM|SD|TF|BTB|B2B|JST|MOLEX",
                             re.I)
# cos of the angle between the mouth and the cable's first run: below this the cable heads back behind the connector
# (a sideways run is fine: the plug goes in straight and its leads bend; band i7's GH socket, tablet i2's J8)
CABLE_TOWARD_MIN = -0.3


def _dir_label(v) -> str:
    x, y = float(v[0]), float(v[1])
    return ("+x" if x > 0 else "-x") if abs(x) >= abs(y) else ("+y" if y > 0 else "-y")


@gate("board.connector_mating", "electrical",
      "Every connector mates from a known side, toward its cable, with a clear mating zone in its footprint")
def connector_mating_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _connector_mating(r, ctx, spec, bid, proj, bs))


def _connector_mating(res, ctx, spec, bid: str, proj, bs) -> None:
    from .. import connectors as C
    from .. import mech

    part = "pcba" if bid == "main" else f"pcba:{bid}"
    port_ids = {f.id for f in spec.fidelity.must_match if f.kind in ("port", "slot", "card", "card_slot")}
    ports = {pl.ref for pl in bs.placement if getattr(pl, "feature", None) in port_ids}
    declared = {pl.ref: pl.mates for pl in bs.placement if getattr(pl, "mates", None)}
    root = sx.load(proj.pcb)
    text = proj.pcb.read_text()
    found: dict[str, object] = {}
    n = 0
    for fp in sx.children(root, "footprint"):
        ref, name, val, mpn = C._fp_text(fp)
        if not ref or ref in ports:
            continue  # user receptacles: integration.ports / board.port_facing check them through their opening
        m, prob = C.resolve(fp, declared)
        if prob:
            res.error(prob, ref)
            continue
        if m is None:
            if _CONNECTOR_REF.match(ref) and _CONNECTOR_TEXT.search(f"{name} {val} {mpn}"):
                res.error(f"{ref} ({name}) is a connector of a family rea-hardware does not know, so which way it mates "
                          "is unchecked", ref, "declare `mates` (+x/-x/+y/-y/up/down, board coords) and "
                          "`mates_source` (the datasheet drawing) in its placement")
            continue
        n += 1
        found[ref] = m
        if m.zone_local:
            i = text.find(f'(property "Reference" "{ref}"')
            st = text.rfind("(footprint ", 0, i)
            block = text[st:C._matching_paren(text, st) + 1] if i >= 0 else ""
            if f'(name "{C.ZONE_NAME}")' not in block:
                res.error(f"{ref} ({m.family}) has no mating zone in its footprint, so KiCad DRC cannot keep its plug's "
                          "path clear", ref, f"run `rea-hw mating-zones {proj.pcb.name}` (adds a keep-clear zone in front "
                          "of each connector's mouth to the board and its library footprint)")
    res.metrics[f"connectors:{bid}"] = n
    # cable connectors open toward their cable
    try:
        conns = mech.Connectors(ctx.workspace, spec)
    except Exception:  # noqa: BLE001
        return
    tf = np.eye(4) if bid == "main" else mech.board_transform(next(b for b in spec.sub_boards if b.id == bid))
    for c in spec.cables:
        for end, rev in ((c.a, False), (c.b, True)):
            m = found.get(end.connector) if end.part == part else None
            if m is None or m.mouth_board is None:
                continue
            try:
                pts = mech.cable_points(conns, spec, c, 0.0)
            except LookupError:
                continue
            pts = pts[::-1] if rev else pts
            far = [q for q in pts[1:] if np.linalg.norm(q - pts[0]) > 4.0]
            if not far:
                continue
            run = far[0] - pts[0]
            normal = tf[:3, :3] @ np.array([0.0, 0, 1])
            run = run - (run @ normal) * normal
            if np.linalg.norm(run) < 2.0:
                continue  # the cable leaves straight up off the board
            mouth = tf[:3, :3] @ np.array([m.mouth_board[0], -m.mouth_board[1], 0.0])
            cos = float(mouth @ run / np.linalg.norm(run))
            if cos < CABLE_TOWARD_MIN:
                res.error(f"cable {c.id}: {end.connector} ({m.family}) opens towards {_dir_label(m.mouth_board)} "
                          f"(board coords) but its cable leaves the other way ({cos:+.2f}): the plug cannot go in and "
                          "lead off to where the cable goes", end.connector,
                          f"`rea-hw turn-connector {proj.pcb.name} {end.connector}` turns it 180 deg in place and re-routes its "
                          "stubs; keep it at the edge")
