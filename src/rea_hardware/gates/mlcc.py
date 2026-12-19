"""Check ceramic bypass selection and replay bounded, part-specific bias screens.

Check one fitted part per requirement. Other parallel parts may share the
rail. The calculation does not sum their values or certify loop stability.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from ..decap import microfarads


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Characterization(_Model):
    """Fraction of zero-bias capacitance retained at each DC voltage."""

    source: str = Field(min_length=1)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    basis: Literal["typical", "assumed"]
    mpn: str = Field(min_length=1)
    rated_V: PositiveFloat
    nominal_uF: PositiveFloat
    tolerance: float = Field(ge=0, lt=1)
    bias: list[tuple[float, float]] = Field(min_length=2)

    @model_validator(mode="after")
    def curve(self):
        if self.bias[0] != (0, 1):
            raise ValueError("Curve must start at zero volts and unity retention")
        for (v0, f0), (v1, f1) in zip(self.bias, self.bias[1:], strict=False):
            if not v0 < v1 <= self.rated_V or not 0 < f1 <= f0:
                raise ValueError("Expected rising voltage, non-increasing positive retention within rating")
        return self

    def fraction(self, voltage):
        for (x0, f0), (x1, f1) in zip(self.bias, self.bias[1:], strict=False):
            if x0 <= voltage <= x1:
                return f0 + (f1 - f0) * (voltage - x0) / (x1 - x0)
        raise ValueError("Bias outside characterized range")


class Condition(_Model):
    notes: str = Field(min_length=1)
    role: Literal["required", "sensitivity"]
    # Explicit extra fractional losses. These are assumptions unless separately qualified.
    thermal: float = Field(ge=0, lt=1)
    aging: float = Field(ge=0, lt=1)
    signal: float = Field(ge=0, lt=1)


class Requirement(_Model):
    source: str = Field(min_length=1)
    lcsc: str = Field(pattern="^C[0-9]+$")
    # Power and return electrode to expected net, plus source/load anchors.
    electrodes: tuple[str, str]
    nets: tuple[str, str]
    anchors: tuple[str, str]
    minimum_rating_V: PositiveFloat
    max_tolerance: float = Field(ge=0, lt=1)
    nominal_uF: PositiveFloat
    bias_V: PositiveFloat
    minimum_uF: PositiveFloat
    max_zero_bias_uF: PositiveFloat | None = None
    conditions: dict[str, Condition] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        for pair in (self.electrodes, self.nets, self.anchors):
            if not all(pair) or pair[0] == pair[1]:
                raise ValueError("Two distinct electrodes, nets and anchors required")
        if not all(self.conditions) or not any(c.role == "required" for c in self.conditions.values()):
            raise ValueError("Supply at least one named required condition")
        if self.max_zero_bias_uF is not None and self.max_zero_bias_uF < self.minimum_uF:
            raise ValueError("Inverted capacitance limits")
        return self


class Profile(_Model):
    parts: dict[str, Characterization] = Field(min_length=1)
    requirements: dict[str, Requirement] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        if not all(self.requirements) or self.parts.keys() != {r.lcsc for r in self.requirements.values()}:
            raise ValueError("Each fitted bypass reference must name a characterized part")
        return self


def _bind(ref, part, req, fitted, pins, terminals):
    if len(fitted[ref]) != 1:
        return "Missing or ambiguous fitted capacitor"
    fp = fitted[ref][0]
    codes = {fp.fields.get(k, "").strip() for k in ("LCSC", "LCSC Part", "LCSC Part #")} - {""}
    if (
        codes != {req.lcsc}
        or fp.fields.get("MPN", "").strip() != part.mpn
        or not math.isclose(microfarads(fp.value) or 0, part.nominal_uF)
        or fp.mount != "smd"
    ):
        return "Changed bypass part, value or mounting type"
    if sorted(terminals[ref]) != sorted(req.electrodes):
        return "Unexpected bypass electrodes"
    for electrode, net, anchor in zip(req.electrodes, req.nets, req.anchors, strict=True):
        owner, _, pin = anchor.rpartition(".")
        if not pin or not owner or ref == owner or len(fitted[owner]) != 1:
            return f"Missing or ambiguous anchor {anchor}"
        if pins[f"{ref}.{electrode}"] != [net] or pins[anchor] != [net]:
            return f"Expected {electrode} and {anchor} on {net}"
    return None


def check(board, footprints, profile, result):
    rows = result.metrics["mlcc"] = {}
    fitted, pins, terminals = defaultdict(list), defaultdict(list), defaultdict(list)
    for fp in footprints:
        if not fp.dnp:
            fitted[fp.ref].append(fp)
    for p in board.pads:
        if p.num and any(s.endswith(".Cu") for s in p.layers):
            pins[f"{p.ref}.{p.num}"].append(p.net)
            terminals[p.ref].append(p.num)
    for ref, req in profile.requirements.items():
        part = profile.parts[req.lcsc]
        if reason := _bind(ref, part, req, fitted, pins, terminals):
            result.error(f"[evidence] {reason}", ref)
            continue
        upper = part.nominal_uF * (1 + part.tolerance)
        row = rows[ref] = dict(
            lcsc=req.lcsc,
            mpn=part.mpn,
            basis=part.basis,
            source=part.source,
            sha256=part.sha256,
            requirement=req.source,
            bias_V=req.bias_V,
            max_zero_bias_uF=upper,
            minimum_uF=req.minimum_uF,
            rating_V=part.rated_V,
            tolerance=part.tolerance,
            nominal_uF=part.nominal_uF,
            limits=dict(
                min_rating_V=req.minimum_rating_V,
                max_tolerance=req.max_tolerance,
                nominal_uF=req.nominal_uF,
                max_zero_bias_uF=req.max_zero_bias_uF,
            ),
            anchors=req.anchors,
            nets=req.nets,
            conditions={},
        )
        if (
            part.rated_V < max(req.minimum_rating_V, req.bias_V)
            or part.tolerance > req.max_tolerance
            or not math.isclose(part.nominal_uF, req.nominal_uF)
            or (req.max_zero_bias_uF is not None and upper > req.max_zero_bias_uF + 1e-12)
        ):
            result.error(
                "[requirement] Bypass rating, nominal, tolerance or zero-bias maximum out of range", ref
            )
        try:
            retained = part.fraction(req.bias_V)
        except ValueError as exc:
            result.error(f"[evidence] {exc}", ref)
            continue
        row["retained"] = retained
        row["biased_nominal_uF"] = part.nominal_uF * retained
        for name, c in req.conditions.items():
            base = part.nominal_uF * (1 - part.tolerance) * (1 - c.thermal) * (1 - c.aging) * (1 - c.signal)
            effective = base * retained
            row["conditions"][name] = dict(
                role=c.role,
                notes=c.notes,
                thermal=c.thermal,
                aging=c.aging,
                signal=c.signal,
                effective_uF=effective,
                margin_uF=effective - req.minimum_uF,
                minimum_retained=req.minimum_uF / base,
            )
            if effective + 1e-12 < req.minimum_uF:
                log = result.error if c.role == "required" else result.info
                log(
                    f"[heuristic] {c.role} {part.basis} bias screen {effective:.4f} µF below {req.minimum_uF:g} µF",
                    f"{ref} / {name}",
                )
