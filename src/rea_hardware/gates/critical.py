"""Opt-in, single-board release checks for a KiCad project with rea/critical.json.

Geometry screens are independent of vendor timing and channel evidence. Never infer
a positive eye margin from delay matching or accept evidence for different inputs.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import replace
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from . import checklist, clock, dc_drop as dc, hdi, lands, loadline, mlcc as ceramic, package_keepout, reference, sequence
from . import rf_path as radio
from . import line_sections as sections
from . import feedback as divider
from . import protection as protected
from .. import routing as rt
from ..smd_spacing import SpacingClass
from ..spec import HighSpeedGroup
from . import GateResult, NotApplicable, ddr, electrical, fabrication, gate, routing


class Port(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    controller: str
    connector: str
    protector: str
    nets: tuple[str, str]
    contacts: list[tuple[str, str]] = Field(min_length=1)
    skew_mm: PositiveFloat
    skew_ps: PositiveFloat
    branch_mm: PositiveFloat
    min_coupling: float = Field(gt=0, le=1)


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    lcsc: str = Field(pattern=r"^C[0-9]+$")
    size_mm: tuple[PositiveFloat, PositiveFloat]
    spacing_class: SpacingClass | None = None
    max_size_mm: tuple[PositiveFloat, PositiveFloat] | None = None
    minimum_gap_mm: float = Field(default=0, ge=0)
    source: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_extents(self):
        if self.max_size_mm and any(mx < n for n, mx in zip(self.size_mm, self.max_size_mm)):
            raise ValueError("Maximum package dimensions must cover both nominal axes")
        return self


class Design(BaseModel):
    supply: loadline.Supply | None = None
    startup: sequence.Profile | None = None
    clock_paths: dict[str, clock.Clock] = Field(default_factory=dict)
    land_patterns: dict[str, lands.Drawing] = Field(default_factory=dict)
    package_keepouts: dict[str, package_keepout.Drawing] = Field(default_factory=dict)
    rf_path: radio.Profile | None = None
    line_sections: sections.Profile | None = None
    mlcc: ceramic.Profile | None = None
    filled_reference: reference.Profile | None = None
    dc_drop: dc.Profile | None = None
    feedback: dict[str, divider.Divider] = Field(default_factory=dict)
    protection: protected.Profile | None = None
    checklist_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    model_config = ConfigDict(extra="forbid")
    jlc_hdi: hdi.Profile | None = None
    ddr_rules: Literal["ti-am62x", "micron-tn4113-ddr3"]  # Comparative screen only on other controllers
    bodies: dict[str, Body] = Field(default_factory=dict)
    controller_family: Literal["h616"] | None = None
    groups: list[HighSpeedGroup] = Field(min_length=1)
    usb: list[Port] = Field(min_length=1)
    evidence: list[str] = Field(min_length=1)


def _key(p):
    return tuple(round(x, 3) for x in p.xy)


def _paths(board, net, source):
    # Use the same layer and via delay model as the DDR gate, without changing the shared board.
    pads = [replace(p, dram=p is not source) for p in board.pads if p.net == net]
    return ddr.paths(replace(board, pads=pads), net)


def _leg(board, port, i):
    net = port.nets[i]
    pads = [p for p in board.pads if p.net == net]
    source, = [p for p in pads if p.ref == port.controller]
    contacts = [p for p in pads if p.ref == port.connector]
    esd = [p for p in pads if p.ref == port.protector]
    expected = [pair[i] for pair in port.contacts]
    if (not esd or len(pads) != 1 + len(contacts) + len(esd)
            or sorted(expected) != sorted(p.number for p in contacts)
            or len(set(expected)) != len(expected) or len(set(map(_key, pads))) != len(pads)):
        raise ValueError(f"{net} contact map, protection pads or branch topology changed")
    paths = _paths(board, net, source)
    out = {}
    for pin in contacts:
        mm, ps = paths[_key(pin)]
        other = _paths(board, net, pin)
        # Tree distance from the source-to-contact path to each protection pad.
        branches = {p.number: (paths[_key(p)][0] + other[_key(p)][0] - mm) / 2 for p in esd}
        out[pin.number] = dict(mm=mm, ps=ps, branches_mm=branches)
    return out


def check_port(result, board, copper, port):
    name = "/".join(port.nets)
    if len(set(port.nets)) != 2 or len({port.controller, port.connector, port.protector}) != 3:
        result.error("Require distinct legs, controller, connector and protector", name)
        return
    try:
        legs = [_leg(board, port, i) for i in (0, 1)]
    except (ValueError, KeyError) as exc:
        result.error(f"Unresolved USB endpoint or path {exc}", name)
        return
    from .. import routing_metrics as rm

    # Match board.route_quality: use the weaker leg, outside the BGA neck zone.
    spacing = rm.spacing(copper, list(port.nets), rt.neck_zone(rt.arrays(copper)))
    quality = {"coupled": min((spacing.get(net) or {}).get("share_mate_3w", 0.0)
                              for net in port.nets), "spacing": spacing}
    data = result.metrics[name] = dict(quality=quality, legs=legs, orientations=[])
    if quality["coupled"] is None or quality["coupled"] < port.min_coupling:
        result.error(f"Coupled share {quality['coupled']} below {port.min_coupling} or unknown", name)
    for p, n in port.contacts:
        a, b = legs[0][p], legs[1][n]
        mm, ps = abs(a["mm"] - b["mm"]), abs(a["ps"] - b["ps"])
        branch = max(*a["branches_mm"].values(), *b["branches_mm"].values())
        data["orientations"].append(dict(p=p, n=n, skew_mm=mm, skew_ps=ps, longest_branch_mm=branch))
        for value, limit, label in [(mm, port.skew_mm, "skew mm"), (ps, port.skew_ps, "skew ps"),
                                    (branch, port.branch_mm, "protection branch mm")]:
            if not math.isfinite(value) or value > limit:
                result.error(f"{label} {value:.4f} exceeds {limit}", f"{port.connector}.{p}/{n}")


def _strict(res, section):
    res.metrics[section.id] = section.metrics
    for finding in section.findings:
        if finding.severity in ("error", "warning"):
            res.error(f"[{section.id}] {finding.message}", finding.where, finding.fix)
        else:
            res.info(finding.message, finding.where)


def _evidence(res, root, expected, fingerprint):
    path = root / "rea" / "margins.json"
    report = json.loads(path.read_text()) if path.is_file() else {}
    if report.get("inputs_sha256") != fingerprint:
        res.error("Missing or stale channel evidence for " + ", ".join(expected), "rea/margins.json")
        return
    for case in expected:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", case):
            raise ValueError("Invalid channel case identifier")
        item = report.get("cases", {}).get(case, {})
        values = item.get("margins", [])
        if not isinstance(values, list) or not values or any(
            type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in values
        ):
            res.error("Missing or nonpositive worst-case margin", case)
            continue
        artifact = root / "rea" / "evidence" / (case + ".pdf")
        if (not artifact.is_file() or not artifact.read_bytes().startswith(b"%PDF-")
                or hashlib.sha256(artifact.read_bytes()).hexdigest() != item.get("report_sha256")
                or not item.get("model") or not item.get("units")):
            res.error("Missing model, units or matching simulation report", case)
            continue
        res.metrics[case] = {"minimum_margin": min(values), "units": item["units"], "model": item["model"]}


@gate("board.critical", "electrical", "Critical assembly, timing, USB and power checks have no unresolved findings")
def critical_gate(ctx, res):
    _measure(ctx, res, production=True)


@gate("board.prototype", "electrical", "Prototype design review with bounded risks and local evidence")
def prototype_gate(ctx, res):
    _measure(ctx, res, production=False)


def _measure(ctx, res, *, production):
    root = ctx.workspace
    profile = root / "rea" / "critical.json"
    if not profile.exists():
        raise NotApplicable("no critical design profile")
    cfg = Design.model_validate_json(profile.read_bytes())
    checklist.check(root, res, cfg.checklist_sha256, production)
    if cfg.supply is not None:
        loadline.check(cfg.supply, res)
    requested = [n for port in cfg.usb for n in port.nets]
    declared = {n for g in cfg.groups if g.kind == "diff_pairs" and g.diff_impedance_ohm for n in g.nets}
    if len(requested) != len(set(requested)) or not set(requested) <= declared:
        raise ValueError("USB ports require distinct nets in impedance-controlled pair groups")
    if len(set(cfg.evidence)) != len(cfg.evidence) or any(not x for x in cfg.evidence):
        raise ValueError("Expected unique evidence cases")
    pcb, = (root / "hardware").glob("*.kicad_pcb")
    proj = SimpleNamespace(pcb=pcb, pro=pcb.with_suffix(".kicad_pro"))
    inputs = [pcb, proj.pro, profile, *sorted(pcb.parent.glob("*.kicad_sch"))]
    fingerprint = hashlib.sha256(b"".join(hashlib.sha256(p.read_bytes()).digest() for p in inputs)).hexdigest()
    res.metrics["inputs_sha256"] = fingerprint
    board = ddr.load(pcb)
    copper = rt.load(pcb, proj.pro)
    if cfg.line_sections is not None:
        sections.check(copper, cfg.groups, cfg.line_sections, res)
    if cfg.dc_drop is not None:
        dc.check(copper, cfg.dc_drop, res)
    if cfg.filled_reference is not None:
        reference.check(copper, cfg.filled_reference, {n for g in cfg.groups for n in g.nets}, res)
    if cfg.startup is not None:
        sequence.check(copper, cfg.startup, res)
    if cfg.jlc_hdi:
        sub = GateResult("hdi", "electrical", "HDI geometry")
        hdi.screen(copper, cfg.jlc_hdi, sub)
        _strict(res, sub)
        _review(res, root, fingerprint, "manufacturing",
                ("panel-fiducials", "mask-paste-overlap", "cam-drill-stack", "bom-cpl", "factory-dfm"))
    for section in ("spacing", "decoupling", "ddr", "high_speed", "usb"):
        sub = GateResult(section, "electrical", section)
        try:
            if section == "spacing":
                fabrication._spacing(
                    sub, proj, sizes={ref: b.size_mm for ref, b in cfg.bodies.items()},
                    classes={ref: b.spacing_class for ref, b in cfg.bodies.items() if b.spacing_class},
                )
            elif section == "decoupling":
                routing.check_decoupling(sub, "main", proj)
            elif section == "ddr":
                if not ddr.check(sub, board, cfg.groups, cfg.ddr_rules):
                    sub.error("Required DRAM interface missing")
            elif section == "high_speed":
                electrical._high_speed(sub, "main", proj, cfg.groups)
            else:
                for port in cfg.usb:
                    check_port(sub, board, copper, port)
        except NotApplicable as exc:
            sub.error(str(exc))
        if (not production and cfg.controller_family == "h616" and section == "ddr"):
            # Preserve every observation. The independent prototype risk register
            # must cover these comparisons, even if the vendor screens pass.
            for finding in sub.findings:
                if "TI SPRAD06C" in finding.message and finding.severity in ("error", "warning"):
                    res.info("[heuristic] " + finding.message, finding.where)
                elif finding.severity == "info":
                    res.info(finding.message, finding.where)
                else:
                    res.error("[ddr] " + finding.message, finding.where, finding.fix)
            res.metrics[section] = sub.metrics
        else:
            _strict(res, sub)
    from .. import kicad

    footprints = kicad.load_board(pcb).footprints
    _packages(res, footprints, cfg.bodies)
    if cfg.mlcc:
        ceramic.check(copper, footprints, cfg.mlcc, res)
    if cfg.land_patterns or cfg.package_keepouts or cfg.rf_path:
        from .. import sexpr as sx
        root_pcb = sx.load(pcb)
        if cfg.rf_path:
            radio.check(copper, root_pcb, cfg.rf_path, res)
        if cfg.land_patterns:
            lands.check(root_pcb, cfg.land_patterns, res)
        if cfg.package_keepouts:
            package_keepout.check(copper, root_pcb, footprints, cfg.package_keepouts, res)
    if cfg.feedback:
        divider.check(copper, footprints, cfg.feedback, res)
    if cfg.protection:
        protected.check(copper, footprints, cfg.protection, cfg.dc_drop, res, cfg.supply)
    if cfg.clock_paths:
        clock.check(copper, footprints, cfg.clock_paths, res)
    if cfg.controller_family == "h616":
        _h616(res, copper, requested)
    if production:
        _evidence(res, root, cfg.evidence, fingerprint)
    else:
        _prototype(res, root, fingerprint)


def h616_track_gap(net, other, width):
    """Required edge gap as screened from this leg. Its mate and ground are exempt."""
    if other in (net, "GND") or not re.fullmatch(
            r"DDR_(?:DQ[0-9]+|DM[0-9]+|CA[0-9]+|CKE?[0-9]+|CS[0-9]+|ODT[0-9]+|RST_N|(?:CK|DQS[0-9]+)_[PN])", net):
        return 0.
    pair = net.endswith(("_P", "_N")) and not net.endswith("RST_N")
    if pair and other == net[:-1] + ("N" if net.endswith("P") else "P"):
        return 0.
    return (4 if pair else 2) * width


def _h616(res, board, usb):
    """Allwinner design guide v1.0 §§2.4, 2.6. Screen tracks, not pads or antipads."""
    from shapely import LineString, STRtree

    lines = [LineString((t.a, t.b)) for t in board.tracks]
    index = STRtree(lines)
    conflicts = {}
    half_max = max((t.w for t in board.tracks), default=0) / 2
    for i, t in enumerate(board.tracks):
        limit = h616_track_gap(t.net, "", t.w)
        if not limit:
            continue
        for j in index.query(lines[i], predicate="dwithin", distance=limit + t.w / 2 + half_max):
            q = board.tracks[j]
            if q.layer != t.layer or not h616_track_gap(t.net, q.net, t.w):
                continue
            gap = lines[i].distance(lines[j]) - (q.w + t.w) / 2
            if gap < limit - 1e-5:
                conflicts.setdefault(t.net, set()).add(q.net)
    via_counts = {net: sum(v.net == net for v in board.vias) for net in usb}
    res.metrics["h616"] = {"track_neighbors": {n: sorted(v) for n, v in sorted(conflicts.items())},
                           "usb_net_vias": via_counts}
    if not any(t.net.startswith("DDR_DQ") for t in board.tracks):
        res.error("[evidence] H616 screen requires DDR_DQ net naming")
    for net, adjacent in sorted(conflicts.items()):
        res.error(f"[vendor] H616 DDR 2W single / 4W pair edge spacing screen flags {len(adjacent)} neighbors", net)
    for net, count in via_counts.items():
        if count > 2:
            res.error(f"[vendor] H616 USB two-via guidance needs path review ({count} including branches)", net)


PROTOTYPE_CASES = ("kicad", "fabrication", "assembly", "sourcing", "pinout", "power-sequence",
                   "ddr-bringup", "usb-channel", "sensitivity", "risk-register")


def _prototype(res, root, fingerprint):
    # No production eye or package models required. Existing layout failures
    # still block. This gate records review evidence, never order authorization.
    _review(res, root, fingerprint, "prototype", PROTOTYPE_CASES)


def _review(res, root, fingerprint, name, cases):
    path = root / "rea" / f"{name}.json"
    report = json.loads(path.read_text()) if path.is_file() else {}
    res.metrics[name + "_cases"] = list(cases)
    if report.get("inputs_sha256") != fingerprint:
        res.error(f"[evidence] Missing or stale {name} review", f"rea/{name}.json")
        return
    for case in cases:
        record = report.get("cases", {}).get(case, {})
        file = root / "rea" / "evidence" / (case + ".md")
        if (record.get("accepted") is not True or not str(record.get("reviewer") or "").strip()
                or not file.is_file() or not file.read_bytes().strip()
                or record.get("sha256") != hashlib.sha256(file.read_bytes()).hexdigest()):
            res.error(f"[evidence] Missing reviewed {name} record", case)


def _packages(res, footprints, bodies):
    """Check centered drawing envelopes. Placement error and lead shape are independent."""
    from itertools import combinations

    from shapely import box
    from shapely.affinity import rotate, translate

    def envelope(fp, size):
        w, h = size
        shape = rotate(box(-w/2, -h/2, w/2, h/2), -fp.rot, origin=(0, 0))
        return translate(shape, fp.x, fp.y)

    seen = {}
    conflicts = []
    gaps = []
    for f in footprints:
        if f.dnp:
            continue
        codes = {f.fields.get(k, "").strip().upper() for k in ("LCSC", "LCSC Part", "LCSC Part #")} - {""}
        if len(codes) > 1:
            res.error("[defect] Conflicting supplier codes " + ", ".join(sorted(codes)), f.ref)
        if f.ref not in bodies:
            continue
        body = bodies[f.ref]
        if codes != {body.lcsc} or f.ref in seen:
            res.error("[evidence] Package assignment is ambiguous or stale", f.ref)
        nominal = envelope(f, body.size_mm)
        outer = envelope(f, body.max_size_mm) if body.max_size_mm else nominal
        seen[f.ref] = (f.side, nominal, outer)
    for ref in sorted(set(bodies) - seen.keys()):
        res.error("[evidence] Declared package missing", ref)
    for a, b in combinations(sorted(seen), 2):
        side, x, outer_x = seen[a]
        other, y, outer_y = seen[b]
        if side != other:
            continue
        limit = max(bodies[a].minimum_gap_mm, bodies[b].minimum_gap_mm)
        gap = x.distance(y)
        at_max = [ref for ref in (a, b) if bodies[ref].max_size_mm]
        screened = outer_x.distance(outer_y) if at_max else gap
        possible_overlap = outer_x.intersection(outer_y).area if at_max and not screened else 0
        if limit or possible_overlap:
            row = {"refs": [a, b], "gap_mm": round(gap, 6), "minimum_mm": limit}
            if at_max:
                row.update(max_size_refs=at_max, screened_gap_mm=round(screened, 6),
                           screened_overlap_mm2=round(possible_overlap, 6))
            gaps.append(row)
        area = x.intersection(y).area
        if area > 1e-9:
            conflicts.append({"refs": [a, b], "area_mm2": round(area, 6)})
            res.error(f"[defect] Nominal package envelopes overlap by {area:.6f} mm²", f"{a}/{b}")
        elif gap + 1e-9 < limit:
            res.error(f"[heuristic] Body gap {gap:.6f} mm below design allowance {limit:g} mm", f"{a}/{b}")
        elif possible_overlap > 1e-9 or screened + 1e-9 < limit:
            why = (f"overlap {possible_overlap:.6f} mm²" if possible_overlap > 1e-9 else
                   f"gap {screened:.6f} mm below design allowance {limit:g} mm")
            res.error(f"[heuristic] Centered bodies with {', '.join(at_max)} at maximum size give {why}",
                      f"{a}/{b}")
    res.metrics["packages"] = {"declared": sorted(seen), "overlaps": conflicts, "gaps": gaps}
