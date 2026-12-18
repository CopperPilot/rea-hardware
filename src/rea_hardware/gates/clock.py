"""Low-frequency CMOS clock with an optional two-resistor attenuator.

A bounded lumped-load screen. Connectivity, transient overshoot, phase noise
and power-up sequencing still have independent checks.
"""

from collections import Counter
from math import dist, exp, isclose, log

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from .sequence import Pin
from .sourcing import parse_value


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Attenuator(_Model):
    series: str = Field(min_length=1)
    shunt: str = Field(min_length=1)
    series_ohm: PositiveFloat
    shunt_ohm: PositiveFloat
    tolerance: float = Field(ge=0, lt=1)


class Clock(_Model):
    """Frequency, supply, loading and receiver constraints, in explicit units."""

    source: str = Field(min_length=1)
    assumptions: str = Field(min_length=1)
    output: Pin
    receiver: Pin
    # Also bind enable and supply pins, and both component identities.
    supplies: dict[Pin, str] = Field(min_length=1)
    parts: dict[str, str] = Field(min_length=2)
    ground: str = Field(min_length=1)
    divider: Attenuator | None = None
    oscillator_Hz: PositiveFloat
    divide_by: int = Field(default=1, ge=1, strict=True)
    error_ppm: dict[str, float] = Field(min_length=1)
    target_Hz: PositiveFloat
    max_error_ppm: PositiveFloat
    supply_V: tuple[PositiveFloat, PositiveFloat]
    source_supply_V: tuple[PositiveFloat, PositiveFloat]
    high_fraction: float = Field(gt=0, le=1)
    low_fraction: float = Field(ge=0, lt=1)
    source_duty: tuple[float, float]
    source_edge_ns: PositiveFloat
    source_load_pF: PositiveFloat
    receiver_min_ohm: PositiveFloat
    receiver_max_pF: PositiveFloat
    parasitic_pF_per_mm: PositiveFloat
    parasitic_pF_per_via: PositiveFloat
    other_pF: float = Field(ge=0)
    receiver_Vpp: tuple[PositiveFloat, PositiveFloat]
    receiver_duty: tuple[float, float]
    max_jitter_ppm: PositiveFloat
    bounded_jitter_ppm: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def consistent(self):
        for low, high in (self.supply_V, self.source_supply_V, self.receiver_Vpp):
            if low > high:
                raise ValueError("Inverted clock voltage interval")
        for low, high in (self.source_duty, self.receiver_duty):
            if not 0 < low <= high < 1:
                raise ValueError("Clock duties are ordered fractions in (0, 1)")
        if self.low_fraction >= self.high_fraction:
            raise ValueError("Invalid source swing")
        if any(not k or v < 0 for k, v in self.error_ppm.items()) or sum(self.error_ppm.values()) >= 1e6:
            raise ValueError("Use absolute clock error budgets below 1e6 ppm")
        refs = [k.rsplit(".", 1)[0] for k in (self.output, self.receiver)]
        if self.divider:
            refs.extend([self.divider.series, self.divider.shunt])
        if len(set(refs)) != len(refs) or set(refs) != set(self.parts):
            raise ValueError("Bind a distinct, exact part code for each clock device")
        if any(not v for v in self.parts.values()) or any(not v for v in self.supplies.values()):
            raise ValueError("Empty part or rail")
        if not set(refs[:2]) <= {s.rsplit(".", 1)[0] for s in self.supplies}:
            raise ValueError("Bind both clock endpoint supplies")
        return self


def bounds(c: Clock, mm: float, vias: int):
    """Use the full lumped capacitance on the slow side of the divider.

    Assume monotonic transitions without overshoot. Subtract worst-case
    rise and fall tails at the ends of the shortest high and low pulses.
    Bound the added 50% crossing uncertainty by a source transition plus
    one 10–90% RC transition, without assuming symmetric propagation.
    """
    freq = c.oscillator_Hz / c.divide_by
    delta = sum(c.error_ppm.values()) / 1e6
    f = freq * (1 - delta), freq * (1 + delta)
    ppm = max(abs(hz / c.target_Hz - 1) for hz in f) * 1e6
    cap = c.receiver_max_pF + c.other_pF + mm * c.parasitic_pF_per_mm + vias * c.parasitic_pF_per_via
    gain_min = gain_max = 1.0
    resistance = 0.0
    load = c.receiver_min_ohm
    if d := c.divider:
        a, b = 1 - d.tolerance, 1 + d.tolerance
        rs, rp = d.series_ohm, d.shunt_ohm
        parallel = 1 / (1 / (a * rp) + 1 / load)
        gain_min = parallel / (b * rs + parallel)
        gain_max = b * rp / (a * rs + b * rp)
        resistance = b * rs * rp / (rs + rp)
        load = a * rs + parallel
    tau_ns = resistance * cap / 1000
    t_ns = 1e9 / f[1]
    on, off = c.source_duty[0] * t_ns, (1 - c.source_duty[1]) * t_ns

    def tail(pulse):
        if pulse <= c.source_edge_ns:
            return 1
        return exp(-(pulse - c.source_edge_ns) / tau_ns) if tau_ns else 0

    settled = max(0, 1 - tail(on) - tail(off))
    lower = c.supply_V[0] * (c.high_fraction - c.low_fraction) * gain_min * settled
    upper = c.supply_V[1] * gain_max
    uncertainty = (c.source_edge_ns + tau_ns * log(9)) / t_ns
    duty = c.source_duty[0] - uncertainty, c.source_duty[1] + uncertainty
    return dict(
        frequency_Hz=f,
        error_ppm=ppm,
        length_mm=mm,
        vias=vias,
        load_pF=cap,
        tau_ns=tau_ns,
        settled_fraction=settled,
        swing_Vpp=(lower, upper),
        duty=duty,
        steady_high_uA=c.supply_V[1] * 1e6 / load,
        accuracy_margin_ppm=c.max_error_ppm - ppm,
        min_swing_margin_V=lower - c.receiver_Vpp[0],
        max_swing_margin_V=c.receiver_Vpp[1] - upper,
        load_margin_pF=c.source_load_pF - cap,
        jitter_margin_ppm=None if c.bounded_jitter_ppm is None else c.max_jitter_ppm - c.bounded_jitter_ppm,
    )


def check(board, footprints, clocks: dict[str, Clock], result):
    pins = {}
    for p in board.pads:
        if p.num:
            pins.setdefault(f"{p.ref}.{p.num}", []).append(p.net)
    active = [f for f in footprints if not f.dnp]
    counts = Counter(f.ref for f in active)
    parts = {f.ref: f for f in active}
    records = result.metrics["clock_paths"] = {}
    for name, c in clocks.items():
        row = records[name] = dict(source=c.source, assumptions=c.assumptions)

        def fail(message, name=name, source=c.source):
            result.error("[clock] " + message, name, source)

        stale = []
        for ref, code in c.parts.items():
            codes = (
                {parts[ref].fields.get(k, "").strip() for k in ("LCSC", "LCSC Part", "LCSC Part #")} - {""}
                if ref in parts
                else set()
            )
            if counts[ref] != 1 or codes != {code}:
                stale.append(ref)
        stale.extend(pin for pin, n in c.supplies.items() if pins.get(pin) != [n])
        if stale:
            fail("Missing or changed part or supply " + ", ".join(sorted(stale)))
            continue
        signals = [{c.output, c.receiver}]
        if d := c.divider:
            for ref, ohms in ((d.series, d.series_ohm), (d.shunt, d.shunt_ohm)):
                if not isclose(parse_value(parts[ref].value, "R") or 0, ohms):
                    stale.append(ref)
            if stale or pins.get(d.shunt + ".2") != [c.ground]:
                fail("Divider value or ground changed")
                continue
            signals = [{c.output, d.series + ".1"}, {d.series + ".2", d.shunt + ".1", c.receiver}]
        nets = []
        for group in signals:
            n = {net for k in group for net in pins.get(k, [])}
            if len(n) != 1 or not next(iter(n)) or next(iter(n)) in {c.ground, *c.supplies.values()}:
                break
            net = next(iter(n))
            if Counter(k for k, v in pins.items() for assigned in v if assigned == net) != Counter(group):
                break
            nets.append(net)
        if len(set(nets)) != len(signals):
            fail("Missing, shorted or unexpected clock contacts")
            continue
        lengths = {n: sum(dist(t.a, t.b) for t in board.tracks if t.net == n) for n in nets}
        if not all(lengths.values()):
            fail("Clock copper missing")
            continue
        row["nets_mm"] = lengths
        b = bounds(c, sum(lengths.values()), sum(v.net in nets for v in board.vias))
        row.update(b)
        if c.supply_V[0] < c.source_supply_V[0] or c.supply_V[1] > c.source_supply_V[1]:
            fail("Operating voltage outside source range")
        for k in ("accuracy_margin_ppm", "min_swing_margin_V", "max_swing_margin_V", "load_margin_pF"):
            if b[k] < -1e-8:
                fail(f"{k} = {b[k]:.6g}")
        if b["duty"][0] < c.receiver_duty[0] or b["duty"][1] > c.receiver_duty[1]:
            fail("Duty cycle outside receiver limits")
        if b["jitter_margin_ppm"] is None:
            result.error(
                "[evidence] Missing bounded period jitter",
                name,
                "Verify jitter at the receiver over the intended corners",
            )
        elif b["jitter_margin_ppm"] <= 0:
            fail("Period jitter must be below the receiver limit")
