"""Check source-backed top SMD patterns in the saved KiCad board.

Check numbered copper, registered mask expansion and either matching or
independently specified stencil apertures for the declared parts.
Fabricator mask compensation and assembly accuracy are separate.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from .. import sexpr as sx


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Land(_Model):
    at: tuple[float, float]
    size: tuple[PositiveFloat, PositiveFloat]
    shape: Literal["rect", "circle", "roundrect", "oval"] = "rect"
    corner_ratio: float = Field(default=0, ge=0, le=0.5)

    @model_validator(mode="after")
    def validate_geometry(self):
        if self.shape == "circle" and self.size[0] != self.size[1]:
            raise ValueError("Circular pads have one diameter")
        if (self.shape == "roundrect") != (self.corner_ratio > 0):
            raise ValueError("Specify a corner ratio only for rounded rectangles")
        return self


class Drawing(_Model):
    """Dimensions and local coordinates in mm, top view, as drawn at zero rotation."""

    source: str = Field(min_length=1)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    basis: Literal["requirement", "recommendation", "engineering choice"]
    parts: dict[str, str] = Field(min_length=1)
    lands: dict[str, Land] = Field(min_length=1)
    # Unspecified lands still require one-to-one mask and paste.
    mask_margin_mm: dict[str, float] = Field(default_factory=dict)
    separate_paste: dict[str, Land] = Field(default_factory=dict)
    tolerance_mm: float = Field(default=0.001, ge=0, le=0.025)

    @model_validator(mode="after")
    def valid(self):
        if any(not x for x in (*self.parts, *self.parts.values(), *self.lands)):
            raise ValueError("Require component, pin and supplier IDs")
        if len({p.at for p in self.lands.values()}) != len(self.lands):
            raise ValueError("Coincident SMD land centers")
        if (self.mask_margin_mm.keys() | self.separate_paste.keys()) - self.lands.keys():
            raise ValueError("Aperture references an undeclared pin")
        for k, margin in self.mask_margin_mm.items():
            if min(self.lands[k].size) + 2 * margin <= 0:
                raise ValueError("Mask opening must have positive dimensions")
        for k, p in self.separate_paste.items():
            if p.at != self.lands[k].at:
                raise ValueError("Only centered, one-aperture stencils are supported")
            if any(j != k and math.dist(v.at, p.at) <= 2 * self.tolerance_mm for j, v in self.lands.items()):
                raise ValueError("Ambiguous aperture centers")
        return self


def _nonzero(node, keys):
    for k in keys:
        for setting in sx.children(node, k):
            if sx.num(setting, default=math.nan) != 0:
                return True
    return False


def _geometry(p, angle):
    at, size = sx.child(p, "at"), sx.child(p, "size")
    if not at or not size or len(at) not in (3, 4) or len(size) != 3:
        raise ValueError("Invalid pad dimensions")
    x, y, w, h = map(float, (*at[1:3], *size[1:3]))
    a = (float(at[3]) if len(at) == 4 else 0.0) - angle
    if not math.isfinite(a) or abs(math.remainder(a, 90)) > 1e-6:
        raise ValueError("Unsupported oblique pad in footprint frame")
    if round(a / 90) % 2:
        w, h = h, w
    return Land(at=(x, y), size=(w, h), shape=p[3], corner_ratio=sx.num(sx.child(p, "roundrect_rratio")))


def _audit(fp, spec):
    issues = []
    required_layers = {"F.Paste", "F.Mask", "F.Cu"}
    margins = ("solder_paste_margin", "solder_paste_margin_ratio", "solder_paste_ratio", "solder_mask_margin")
    if sx.value(sx.child(fp, "layer")) != "F.Cu":
        issues.append("not on top")
    if _nonzero(fp, margins):
        issues.append("footprint aperture override")
    angle = sx.num(sx.child(fp, "at"), 3)
    actual, apertures = {}, {}
    for item in sx.children(fp):
        if sx.head(item) != "pad":
            if sx.head(item) == "zone" or (
                sx.head(item) != "layer" and sx.value(sx.child(item, "layer")) in required_layers
            ):
                issues.append("additional graphic or zone needs review")
            continue
        pad = item
        num = pad[1]
        stencil = not num and bool(spec.separate_paste)
        if (not stencil and (not num or num in actual)) or pad[2] != "smd" or sx.child(pad, "drill"):
            issues.append(f"extra, duplicated or drilled pad {num!r}")
            continue
        target = required_layers
        if stencil:
            target = {"F.Paste"}
            if sx.child(pad, "net") or sx.child(pad, "pinfunction"):
                issues.append("paste must be electrically unassigned")
        elif num in spec.separate_paste:
            target = {"F.Cu", "F.Mask"}
        layers = sx.child(pad, "layers")
        if not layers or set(layers[1:]) != target or len(layers) != len(target) + 1:
            issues.append(f"{num or 'stencil'} incorrect layer set")
        mask = list(sx.children(pad, "solder_mask_margin"))
        expected = spec.mask_margin_mm.get(num, 0)
        value = sx.num(mask[0], default=math.nan) if mask else 0.0
        if len(mask) > 1 or not math.isclose(value, expected, abs_tol=1e-9):
            issues.append(f"{num or 'stencil'} mask margin differs")
        if _nonzero(pad, margins[:-1]) or any(
            sx.child(pad, k)
            for k in (
                "chamfer",
                "chamfer_ratio",
                "rect_delta",
                "primitives",
                "padstack",
                "options",
                "tenting",
            )
        ):
            issues.append(f"{num} special pad or aperture override")
        try:
            shape = _geometry(pad, angle)
            if stencil:
                keys = [
                    k
                    for k, v in spec.separate_paste.items()
                    if math.dist(v.at, shape.at) <= spec.tolerance_mm + 1e-9
                ]
                if len(keys) != 1 or keys[0] in apertures:
                    issues.append("extra, shifted or duplicated stencil aperture")
                else:
                    apertures[keys[0]] = shape
            else:
                actual[num] = shape
        except (ValueError, IndexError, TypeError) as e:
            issues.append(f"unsupported pad {num} ({str(e).splitlines()[0]})")
    if actual.keys() != spec.lands.keys():
        issues.append("changed pin set")
    if apertures.keys() != spec.separate_paste.keys():
        issues.append("missing stencil aperture")
    deltas = {}
    pairs = [(k, v, actual[k]) for k, v in spec.lands.items() if k in actual]
    pairs.extend((f"paste {k}", v, apertures[k]) for k, v in spec.separate_paste.items() if k in apertures)
    for pin, want, have in pairs:
        center = math.dist(want.at, have.at)
        delta = [a - b for a, b in zip(have.size, want.size, strict=True)]
        if (
            max(center, *map(abs, delta)) > spec.tolerance_mm + 1e-9
            or have.shape != want.shape
            or not math.isclose(have.corner_ratio, want.corner_ratio)
        ):
            deltas[pin] = dict(
                actual=have.model_dump(mode="json"),
                center_offset_mm=round(center, 6),
                size_error_mm=[round(x, 6) for x in delta],
            )
    if deltas:
        issues.append("pad geometry differs at " + ", ".join(deltas))
    record = dict(issues=sorted(set(issues)), deltas=deltas, numbered_pads=len(actual))
    if spec.separate_paste or spec.mask_margin_mm:
        record.update(stencil_pads=len(apertures), mask_margins_mm=spec.mask_margin_mm)
    return record


def check(root, drawings: dict[str, Drawing], result):
    """Identify by reference and supplier code. Account for other occurrences."""
    by_ref = defaultdict(list)
    by_code = defaultdict(set)
    for fp in sx.children(root, "footprint"):
        ref = sx.prop(fp, "Reference")
        codes = [
            str(p[2]).strip()
            for p in sx.children(fp, "property")
            if p[1] in ("LCSC", "LCSC Part", "LCSC Part #") and len(p) > 2 and str(p[2]).strip()
        ]
        by_ref[ref].append((fp, set(codes)))
        for code in codes:
            by_code[code].add(ref)
    refs = Counter(r for d in drawings.values() for r in d.parts)
    rows = result.metrics["land_patterns"] = {}
    setup = sx.child(root, "setup") or []
    override = _nonzero(
        setup,
        (
            "pad_to_mask_clearance",
            "pad_to_paste_clearance",
            "pad_to_paste_clearance_ratio",
            "solder_paste_margin",
            "solder_paste_clearance",
            "solder_paste_margin_ratio",
            "solder_paste_ratio",
        ),
    )
    if override:
        result.error("[lands] Nonzero board mask or paste adjustment needs review", "setup")
    for name, spec in drawings.items():
        row = rows[name] = dict(source=spec.source, sha256=spec.sha256, basis=spec.basis, parts={})
        for ref, code in spec.parts.items():
            found = by_ref.get(ref, [])
            if len(found) != 1 or refs[ref] != 1 or found[0][1] != {code}:
                rec = dict(issues=["ambiguous, absent or changed part"], deltas={}, numbered_pads=0)
            else:
                fp = found[0][0]
                rec = _audit(fp, spec)
                if (
                    "dnp" in (sx.child(fp, "attr") or [])
                    or sx.value(sx.child(fp, "dnp")) == "yes"
                    or (sx.prop(fp, "DNP") or "").lower() in {"yes", "1", "true", "dnp"}
                ):
                    rec["issues"].append("unexpected DNP")
            row["parts"][ref] = rec
            if rec["issues"]:
                result.error(
                    "[lands] " + spec.basis + " review. " + ", ".join(rec["issues"]), ref, spec.source
                )
    for code in sorted({c for d in drawings.values() for c in d.parts.values()}):
        for r in sorted(by_code[code] - refs.keys(), key=str):
            result.error(f"[lands] Unreviewed placement of {code}", r)
