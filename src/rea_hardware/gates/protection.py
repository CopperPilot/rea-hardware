"""Static limits and loss accounting for resistor-programmed power paths.

Use a documented current law I[A] = K * R[kohm] ** (-n). The error envelope
must explicitly say which points are characterized and which are assumptions.
No transient, trip-time, foldback, temperature rise or port compliance claim.
"""

from collections import Counter, defaultdict
from math import dist, isclose, isfinite

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from .feedback import Code, Name, Resistor
from .sequence import Pin
from .sourcing import LCSC_FIELDS, parse_value


def _ref(pin):
    return pin.rsplit(".", 1)[0]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Part(_Model):
    lcsc: Code
    mpn: Name


class Bypass(Part):
    hot: Pin
    cold: Pin
    min_nominal_uF: PositiveFloat
    max_mm: PositiveFloat


class Switch(Part):
    source: Name
    assumptions: Name
    vin: Pin
    vout: Pin
    ground: Pin
    control: dict[Pin, Name] = Field(min_length=1)
    unused: list[Pin] = Field(default_factory=list)
    ilim: Pin
    resistor: Resistor
    delta_K: float = Field(ge=0)
    gain_A: PositiveFloat
    exponent: PositiveFloat
    error_fraction: float = Field(ge=0, lt=1)
    domain_kohm: tuple[PositiveFloat, PositiveFloat]
    ron_mohm: PositiveFloat
    ceiling_A: PositiveFloat | None = None
    max_track_mm: PositiveFloat
    max_vias: int = Field(ge=0, strict=True)
    local: dict[Pin, Bypass] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        pins = [self.vin, self.vout, self.ground, self.ilim, *self.control, *self.unused]
        if (
            len(pins) != len(set(pins))
            or len({_ref(p) for p in pins}) != 1
            or _ref(self.vin) == self.resistor.ref
        ):
            raise ValueError("Expected distinct terminals on one switch and an external resistor")
        if not self.local.keys() <= {self.vin, self.vout}:
            raise ValueError("Bypass must target VIN or VOUT")
        for cap in self.local.values():
            if _ref(cap.hot) != _ref(cap.cold) or cap.hot == cap.cold:
                raise ValueError("Expected two terminals on one bypass capacitor")
        rlo, rhi = self.resistor.bounds(self.delta_K)
        if not self.domain_kohm[0] <= rlo / 1000 <= rhi / 1000 <= self.domain_kohm[1]:
            raise ValueError("Resistance corner outside current law domain")
        self.limits()
        return self

    def limits(self):
        lo, hi = self.resistor.bounds(self.delta_K)

        def amps(ohm):
            try:
                a = self.gain_A * (ohm / 1000) ** (-self.exponent)
            except OverflowError as e:
                raise ValueError("Invalid current law") from e
            if not isfinite(a) or a <= 0:
                raise ValueError("Invalid current law")
            return a

        low = amps(hi) * (1 - self.error_fraction)
        high = amps(lo) * (1 + self.error_fraction)
        if not isfinite(high) or not low > 0:
            raise ValueError("Invalid current interval")
        return dict(min_A=low, nominal_A=amps(self.resistor.ohm), max_A=high)


class Path(_Model):
    chain: list[Name] = Field(min_length=1)
    output_pin: Pin
    return_pin: Pin
    loads_A: dict[Pin, PositiveFloat] = Field(min_length=1)
    min_V: PositiveFloat
    connector: Part

    @model_validator(mode="after")
    def valid(self):
        if (
            len(set(self.chain)) != len(self.chain)
            or self.output_pin not in self.loads_A
            or self.return_pin == self.output_pin
            or _ref(self.output_pin) != _ref(self.return_pin)
        ):
            raise ValueError("Expected a simple path to the loaded connector")
        return self


class Profile(_Model):
    input_pin: Pin
    return_pin: Pin
    connector: Part
    supply_V: PositiveFloat
    ground_net: Name
    switches: dict[Name, Switch] = Field(min_length=1)
    paths: dict[Name, Path] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        if _ref(self.input_pin) != _ref(self.return_pin) or self.input_pin == self.return_pin:
            raise ValueError("Missing input connector return")
        if {k for path in self.paths.values() for k in path.chain} != self.switches.keys():
            raise ValueError("Every switch must be on a measured power path")
        if any(_ref(s.vin) != k for k, s in self.switches.items()) or len(
            {p.output_pin for p in self.paths.values()}
        ) != len(self.paths):
            raise ValueError("Ambiguous switch or output assignment")
        if any(p.min_V >= self.supply_V for p in self.paths.values()):
            raise ValueError("No voltage headroom")
        return self


class _Fit:
    def __init__(self, board, footprints):
        self.parts = defaultdict(list)
        self.pads = defaultdict(list)
        self.nodes = defaultdict(Counter)
        self.numbered = defaultdict(Counter)
        for fp in footprints:
            if not fp.dnp:
                self.parts[fp.ref].append(fp)
        for p in board.pads:
            if any(layer.endswith(".Cu") for layer in p.layers):
                pin = f"{p.ref}.{p.num}"
                if p.num:
                    self.pads[pin].append(p)
                    self.numbered[p.ref][pin] += 1
                if p.net:
                    self.nodes[p.net][pin] += 1

    def part(self, ref, spec):
        if len(self.parts[ref]) != 1:
            raise ValueError(f"Missing or ambiguous part {ref}")
        f = self.parts[ref][0]
        codes = {f.fields.get(k, "").strip() for k in LCSC_FIELDS} - {""}
        if codes != {spec.lcsc} or f.fields.get("MPN", "").strip() != spec.mpn:
            raise ValueError(f"Changed part {ref}")
        return f

    def pad(self, pin, net=None):
        if len(self.pads[pin]) != 1 or not self.pads[pin][0].net or len(self.parts[_ref(pin)]) != 1:
            raise ValueError(f"Missing, ambiguous or unassigned contact {pin}")
        p = self.pads[pin][0]
        if net is not None and p.net != net:
            raise ValueError(f"Expected {pin} on {net}")
        return p


def _bind(fit, board, sw, ground):
    f = fit.part(_ref(sw.vin), sw)
    r = sw.resistor
    rf = fit.part(r.ref, r)
    if fit.numbered[f.ref] != Counter([sw.vin, sw.vout, sw.ground, sw.ilim, *sw.control, *sw.unused]):
        raise ValueError(f"Unexpected switch terminals on {f.ref}")
    if fit.numbered[r.ref] != Counter([r.junction, r.outside]) or not isclose(
        parse_value(rf.value, "R") or 0, r.ohm
    ):
        raise ValueError(f"Changed programming resistor {r.ref}")
    fit.pad(sw.ground, ground)
    fit.pad(r.outside, ground)
    ilim = fit.pad(sw.ilim).net
    if fit.nodes[ilim] != Counter([sw.ilim, r.junction]):
        raise ValueError(f"Unexpected connection on {sw.ilim}")
    terminals = {fit.pad(sw.vin).net, fit.pad(sw.vout).net, ground, ilim}
    if len(terminals) != 4:
        raise ValueError("Shorted switch rails")
    for p, net in sw.control.items():
        fit.pad(p, net)
        if len(fit.nodes[net]) < 2:
            raise ValueError(f"Isolated control {p}")
    for p in sw.unused:
        if fit.nodes[fit.pad(p).net] != Counter([p]):
            raise ValueError(f"Unexpected connection on unused pin {p}")
    result = sw.limits() | dict(
        track_mm=sum(t.length for t in board.tracks if t.net == ilim),
        vias=sum(v.net == ilim for v in board.vias),
        local={},
    )
    for pin, cap in sw.local.items():
        c = fit.part(_ref(cap.hot), cap)
        if fit.numbered[c.ref] != Counter([cap.hot, cap.cold]) or c.side != f.side:
            raise ValueError(f"Unexpected bypass side or terminals {c.ref}")
        p = fit.pad(pin)
        hot = fit.pad(cap.hot, p.net)
        fit.pad(cap.cold, ground)
        nominal = parse_value(c.value, "F")
        if not nominal or nominal <= 0:
            raise ValueError(f"Unreadable bypass capacitance {c.ref}")
        result["local"][pin] = dict(
            ref=c.ref, nominal_uF=nominal * 1e6, gap_mm=dist((p.x, p.y), (hot.x, hot.y))
        )
    return result


def _path(profile, fit, cfg, case, budget, solved, devices):
    fit.part(_ref(cfg.output_pin), cfg.connector)
    path = {}
    current = volts = 0.0
    source = profile.input_pin
    margins = {}
    for ref in cfg.chain:
        sw = profile.switches[ref]
        net = fit.pad(source).net
        if net in path or net == profile.ground_net:
            raise ValueError("Cyclic power path")
        fit.pad(sw.vin, net)
        output = fit.pad(sw.vout).net
        path[net] = (source, sw.vin)
        amps = case.currents_A[net][sw.vin]
        if amps <= 0 or not isclose(amps, -case.currents_A[output][sw.vout], abs_tol=1e-9):
            raise ValueError(f"Unmatched input/output current on {ref}")
        if any(i < 0 and pin != source for pin, i in case.currents_A[net].items()):
            raise ValueError(f"Unaccounted parallel supply on {net}")
        if source == profile.input_pin:
            current = -case.currents_A[net][source]
        if amps > -case.currents_A[net][source] + 1e-9:
            raise ValueError(f"Current exceeds upstream contribution on {ref}")
        volts += amps * sw.ron_mohm
        margins[ref] = devices[ref]["min_A"] - amps
        source = sw.vout
    net = fit.pad(source).net
    if net in path or net == profile.ground_net:
        raise ValueError("Repeated output rail")
    path[net] = (source, cfg.output_pin)
    if any(i < 0 and pin != source for pin, i in case.currents_A[net].items()):
        raise ValueError(f"Unaccounted parallel supply on {net}")
    for pin, minimum in cfg.loads_A.items():
        fit.pad(pin, net)
        if case.currents_A[net][pin] + 1e-9 < minimum:
            raise ValueError(f"Missing allocated load at {pin}")
    fit.pad(cfg.return_pin, profile.ground_net)
    fit.pad(profile.return_pin, profile.ground_net)
    path[profile.ground_net] = (cfg.return_pin, profile.return_pin)
    if case.currents_A[profile.ground_net][cfg.return_pin] > -cfg.loads_A[
        cfg.output_pin
    ] + 1e-9 or not isclose(case.currents_A[profile.ground_net][profile.return_pin], current, abs_tol=1e-9):
        raise ValueError("Incorrect connector return current")
    if budget.path != path:
        raise ValueError("Incorrect power or return path in DC budget")
    if not isclose(budget.fixed_mV, volts, abs_tol=1e-6) or not isclose(
        budget.available_mV, (profile.supply_V - cfg.min_V) * 1000, abs_tol=1e-6
    ):
        raise ValueError("Stale switch loss or supply allocation")
    if not isclose(solved["fixed_mV"], budget.fixed_mV, abs_tol=1e-6) or not isclose(
        solved["available_mV"], budget.available_mV, abs_tol=1e-6
    ):
        raise ValueError("Different solved voltage allocation")
    remain = solved["margin_mV"]
    if not isfinite(remain) or current <= 0:
        raise ValueError("Invalid solved margin or input current")
    return dict(
        switch_loss_mV=volts,
        headroom_A=margins,
        minimum_connector_V=profile.supply_V - remain / 1000,
        extra_source_mohm=remain / current,
    )


def _supply(profile, supply):
    first = {p.chain[0] for p in profile.paths.values()}
    if len(first) != 1:
        raise ValueError("Cannot bind a shared supply limit to different first devices")
    head = profile.switches[next(iter(first))]
    minimum = supply.limit_A * (1 - supply.limit_tolerance) / (1 + supply.resistor_tolerance)
    if not isclose(supply.source_V, profile.supply_V) or minimum > head.limits()["min_A"] + 1e-9:
        raise ValueError("Supply model exceeds fitted input voltage or limit assumptions")
    if supply.external_A + 1e-9 < sum(sum(p.loads_A.values()) for p in profile.paths.values()):
        raise ValueError("Supply model omits external loads")


def check(board, footprints, profile, dc, result, supply=None):
    fit = _Fit(board, footprints)
    metrics = result.metrics["protection"] = {"devices": {}, "paths": {}}
    devices = metrics["devices"]
    try:
        fit.part(_ref(profile.input_pin), profile.connector)
        if dc is None:
            raise ValueError("Missing DC profile")
    except ValueError as e:
        result.error(f"[protection] {e}")
        return
    if supply is not None:
        try:
            _supply(profile, supply)
        except ValueError as e:
            result.error(f"[protection] {e}")
    for ref, sw in profile.switches.items():
        try:
            row = devices[ref] = _bind(fit, board, sw, profile.ground_net)
        except ValueError as e:
            result.error(f"[protection] {e}", ref)
            continue
        if sw.ceiling_A is not None and row["max_A"] > sw.ceiling_A:
            result.error("[protection] Upper limit exceeds protection ceiling", ref)
        if not 0 < row["track_mm"] <= sw.max_track_mm or row["vias"] > sw.max_vias:
            result.error("[protection] Missing or excessive ILIM routing", ref)
        for pin, local in row["local"].items():
            cap = sw.local[pin]
            if local["gap_mm"] > cap.max_mm or local["nominal_uF"] + 1e-9 < cap.min_nominal_uF:
                result.error("[protection] Local bypass below nominal size or too distant", pin)
    for case in dc.cases:
        row = metrics["paths"][case.name] = {}
        budgets = {b.name: b for b in case.budgets}
        for name, cfg in profile.paths.items():
            label = f"{case.name} / {name}"
            try:
                solved = result.metrics["dc_drop"][case.name]["budgets"][name]
                data = row[name] = _path(profile, fit, cfg, case, budgets[name], solved, devices)
            except (ValueError, KeyError) as e:
                result.error(f"[protection] Missing or inconsistent path evidence: {e}", label)
                continue
            for ref, margin in data["headroom_A"].items():
                if margin <= 0:
                    log = result.error if case.role == "required" else result.info
                    log(f"[protection] No positive current headroom on {ref}", label)
