"""Steady DC supply path. No inference of startup or thermal performance."""
from math import sqrt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(min_length=1)
    role: Literal["required", "sensitivity"]
    useful_W: PositiveFloat
    efficiency: float = Field(gt=0, le=1)
    path_ohm: float = Field(ge=0)


class Supply(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    source_V: PositiveFloat
    source_A: PositiveFloat
    limit_A: PositiveFloat
    limit_tolerance: float = Field(ge=0, lt=1)
    resistor_tolerance: float = Field(ge=0, lt=1)
    external_A: float = Field(ge=0)
    bus_floor_V: PositiveFloat
    cases: list[Case] = Field(min_length=1)


def solve(s, c):
    # Regulated local loads draw constant input power. The external load
    # draws constant current. Select the high-voltage operating point.
    limit = min(s.source_A, s.limit_A*(1-s.limit_tolerance)/(1+s.resistor_tolerance))
    watts = c.useful_W/c.efficiency
    v = s.source_V - c.path_ohm*s.external_A
    disc = v*v - 4*c.path_ohm*watts
    row = dict(**c.model_dump(), local_input_W=watts, conservative_limit_A=limit)
    if v <= 0 or disc <= 0:
        return dict(row, passed=False, reason="no stable DC solution")
    bus = (v + sqrt(disc))/2
    current = s.external_A + watts/bus
    return dict(row, bus_V=bus, input_A=current, current_margin_A=limit-current,
                voltage_margin_V=bus-s.bus_floor_V,
                passed=current < limit and bus > s.bus_floor_V)


def check(s, res):
    if len({c.name for c in s.cases}) != len(s.cases) or not any(c.role == "required" for c in s.cases):
        raise ValueError("Require distinct load cases and at least one required case")
    rows = res.metrics["load_line"] = [solve(s, c) for c in s.cases]
    for row in rows:
        if not row["passed"]:
            report = res.error if row["role"] == "required" else res.info
            report("[load] No positive DC current and voltage headroom", row["name"])
