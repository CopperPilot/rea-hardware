"""DC limits at regulator loads with a physical two-resistor divider.

Voltage drops use the same positive-loss sign as dc_drop.Mesh. The DC solution
does not model ripple, dynamics or compensation. Evaluate all independent
endpoints, and report a flat-copper comparator separately from loaded cases.
"""

from collections import Counter, defaultdict
from itertools import product
from math import isclose, isfinite
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from .sequence import Pin
from .sourcing import parse_value

Name = Annotated[str, Field(min_length=1)]
Code = Annotated[str, Field(pattern=r"^C[0-9]+$")]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Resistor(_Model):
    lcsc: Code
    mpn: Name
    outside: Pin
    junction: Pin
    ohm: PositiveFloat
    tolerance: float = Field(ge=0, lt=1)
    tcr_ppm_K: float = Field(ge=0)

    @property
    def ref(self):
        return self.outside.rsplit(".", 1)[0]

    @model_validator(mode="after")
    def validate_ends(self):
        if self.outside == self.junction or self.ref != self.junction.rsplit(".", 1)[0]:
            raise ValueError("Two different pins on one divider resistor are required")
        return self

    def bounds(self, delta):
        thermal = 1e-6 * self.tcr_ppm_K * delta
        if thermal >= 1:
            raise ValueError("Nonphysical TCR interval")
        return tuple(self.ohm * (1 + j * self.tolerance) * (1 + j * thermal) for j in (-1, 1))


class Load(_Model):
    lcsc: Code
    contacts: tuple[Pin, Pin]
    limits_V: tuple[PositiveFloat, PositiveFloat]
    reserve_mV: float = Field(ge=0)
    source: Name

    @model_validator(mode="after")
    def valid(self):
        lo, hi = self.limits_V
        if self.contacts[0] == self.contacts[1] or 1000 * (hi - lo) <= 2 * self.reserve_mV:
            raise ValueError("Invalid load contacts or operating interval")
        return self


class Divider(_Model):
    source: Name
    assumptions: Name
    regulator_lcsc: Code
    regulator_mpn: Name
    fb: Pin
    ground: Pin
    output_net: Name
    ground_net: Name
    reference_V: tuple[PositiveFloat, PositiveFloat]
    bias_nA: tuple[float, float]
    max_delta_K: float = Field(ge=0)
    upper: Resistor
    lower: Resistor
    loads: dict[Name, Load] = Field(min_length=1)

    @property
    def ref(self):
        return self.fb.rsplit(".", 1)[0]

    @model_validator(mode="after")
    def valid(self):
        if (
            self.fb == self.ground
            or self.ref != self.ground.rsplit(".", 1)[0]
            or len({self.upper.ref, self.lower.ref, self.ref}) != 3
            or self.output_net == self.ground_net
            or any(lo > hi for lo, hi in (self.reference_V, self.bias_nA))
        ):
            raise ValueError("Incorrect controller, divider or limits")
        self.upper.bounds(self.max_delta_K)
        self.lower.bounds(self.max_delta_K)
        if len({load.contacts for load in self.loads.values()}) != len(self.loads):
            raise ValueError("Duplicate load contacts")
        return self


def interval(cfg, load, supply, ground):
    """FB is relative to IC ground. The shunt can have a different ground."""
    hot, cold = load.contacts
    # Mesh potentials are relative. Differences make the result gauge independent.
    plus = supply[hot] - supply[cfg.upper.outside]
    minus = ground[cfg.ground] - ground[cold]
    shunt = ground[cfg.lower.outside] - ground[cfg.ground]  # V(IC GND) - V(lower GND)
    corners = []
    for ref, current, top, bottom in product(
        cfg.reference_V, cfg.bias_nA, cfg.upper.bounds(cfg.max_delta_K), cfg.lower.bounds(cfg.max_delta_K)
    ):
        # I_bias is positive into the FB input. Ohm * nA / 1e6 gives mV.
        out = 1000 * ref + (1000 * ref + shunt) * top / bottom + 1e-6 * current * top - plus - minus
        if not isfinite(out):
            raise ValueError("Invalid voltage or rail potential")
        corners.append(out)
    low = min(corners)
    high = max(corners)
    return {
        "min_V": low / 1000,
        "max_V": high / 1000,
        "supply_drop_mV": plus,
        "return_drop_mV": minus,
        "controller_minus_shunt_mV": shunt,
        "low_margin_mV": low - 1000 * load.limits_V[0] - load.reserve_mV,
        "high_margin_mV": 1000 * load.limits_V[1] - high - load.reserve_mV,
    }


def _codes(fp):
    return {fp.fields.get(k, "").strip() for k in ("LCSC", "LCSC Part", "LCSC Part #")} - {""}


def _bind(cfg, parts, pins):
    for ref, code, mpn in [(cfg.ref, cfg.regulator_lcsc, cfg.regulator_mpn)] + [
        (p.ref, p.lcsc, p.mpn) for p in (cfg.upper, cfg.lower)
    ]:
        if len(parts[ref]) != 1:
            raise ValueError(f"Missing or ambiguous fitted part {ref}")
        fp = parts[ref][0]
        if _codes(fp) != {code} or fp.fields.get("MPN", "").strip() != mpn:
            raise ValueError(f"Changed device {ref}")
    for part in (cfg.upper, cfg.lower):
        if not isclose(parse_value(parts[part.ref][0].value, "R") or 0, part.ohm):
            raise ValueError(f"Changed resistance {part.ref}")
        present = Counter(p for p, nets in pins.items() if p.rsplit(".", 1)[0] == part.ref for _ in nets)
        if present != Counter((part.outside, part.junction)):
            raise ValueError(f"Incorrect resistor terminals {part.ref}")
    junction = pins.get(cfg.fb, [])
    if len(junction) != 1 or not junction[0] or junction[0] in (cfg.output_net, cfg.ground_net):
        raise ValueError("Missing or shorted feedback input")
    actual = Counter(pin for pin, netlist in pins.items() for net in netlist if net == junction[0])
    if actual != Counter((cfg.fb, cfg.upper.junction, cfg.lower.junction)):
        raise ValueError("Unexpected connection at divider junction")
    for contact, net in [
        (cfg.upper.outside, cfg.output_net),
        (cfg.lower.outside, cfg.ground_net),
        (cfg.ground, cfg.ground_net),
    ]:
        if pins.get(contact) != [net]:
            raise ValueError(f"Expected {contact} on {net}")
    for load in cfg.loads.values():
        hot, cold = load.contacts
        if (
            pins.get(hot) != [cfg.output_net]
            or pins.get(cold) != [cfg.ground_net]
            or any(len(parts[p.rsplit(".", 1)[0]]) != 1 for p in load.contacts)
            or _codes(parts[hot.rsplit(".", 1)[0]][0]) != {load.lcsc}
        ):
            raise ValueError(f"Missing or miswired load {hot}/{cold}")


def check(board, footprints, dividers, result):
    rows = result.metrics["feedback"] = {}
    parts, pins = defaultdict(list), defaultdict(list)
    for f in footprints:
        if not f.dnp:
            parts[f.ref].append(f)
    for p in board.pads:
        if p.num and any(layer.endswith(".Cu") for layer in p.layers):
            pins[f"{p.ref}.{p.num}"].append(p.net)
    cases = result.metrics.get("dc_drop", {})
    for name, cfg in dividers.items():
        row = rows[name] = {"profile": cfg.model_dump(), "cases": {}}
        try:
            _bind(cfg, parts, pins)
            if not cases or not any(c["role"] == "required" for c in cases.values()):
                raise ValueError("Feedback requires a DC solution for the board")
        except (KeyError, ValueError) as exc:
            result.error(f"[feedback] {exc}", name)
            continue
        for case, record in cases.items():
            data = row["cases"][case] = {}
            for label, load in cfg.loads.items():
                where = f"{name} / {case} / {label}"
                try:
                    high, low = [record["rails"][net]["drop_mV"] for net in (cfg.output_net, cfg.ground_net)]
                    data[label] = v = interval(cfg, load, high, low)
                    flat = interval(cfg, load, defaultdict(float), defaultdict(float))
                    v["flat_min_V"] = flat["min_V"]
                    v["flat_max_V"] = flat["max_V"]
                except (KeyError, ValueError) as exc:
                    result.error(f"[feedback] Missing or invalid DC evidence {exc}", where)
                    continue
                for side in ("low", "high"):
                    worst = min(v[side + "_margin_mV"], flat[side + "_margin_mV"])
                    v["worst_" + side + "_margin_mV"] = worst
                    if worst <= 0:
                        log = result.error if record["role"] == "required" else result.info
                        log(f"[feedback] {side} margin {worst:.3f} mV after reserve", where)
