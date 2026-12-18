"""Check cold-start ordering against the actual pad nets.

Time differences are represented by a lower bound in integer ns and an
open/closed flag. A strict inequality has no invented nominal delay. This
is an ideal lumped-net order check, independent of analog ramp simulation.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Ns = Annotated[int, Field(strict=True, ge=0)]
Pin = Annotated[str, Field(pattern=r"^[^@\s]+\.[^@.\s]+$")]
Event = Annotated[str, Field(pattern=r"^[^@\s]+\.[^@.\s]+@[a-z][a-z0-9_-]*$")]


class Relation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    id: str = Field(min_length=1)
    role: Literal["dependency", "requirement", "recommendation"]
    before: Event
    after: Event
    min_ns: Ns | None = None
    strict_min: bool = False
    max_ns: Ns | None = None
    source: str = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        if self.before == self.after:
            raise ValueError("An event cannot constrain itself")
        if self.min_ns is None and (self.max_ns is None or self.strict_min):
            raise ValueError("Missing minimum or interval")
        if (
            self.min_ns is not None
            and self.max_ns is not None
            and (self.min_ns > self.max_ns or self.strict_min and self.min_ns == self.max_ns)
        ):
            raise ValueError("Empty time interval")
        return self


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pins: dict[Pin, str] = Field(min_length=1)
    relations: list[Relation] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self):
        if len({r.id for r in self.relations}) != len(self.relations) or not any(
            r.role == "requirement" for r in self.relations
        ):
            raise ValueError("Expected unique IDs and at least one requirement")
        events = {e for r in self.relations for e in (r.before, r.after)}
        if len(events) > 128:
            raise ValueError("Split the startup analysis into at most 128 events per profile")
        if any(not net.strip() for net in self.pins.values()):
            raise ValueError("Empty net in startup map")
        if missing := {e.split("@")[0] for e in events} - self.pins.keys():
            raise ValueError(f"Missing startup pins {sorted(missing)}")
        return self


@dataclass(frozen=True)
class _Bound:
    ns: int
    strict: bool
    path: tuple[str, ...]

    @property
    def key(self):
        return self.ns, self.strict


def _edges(rule, events):
    a, b = events[rule.before], events[rule.after]
    if rule.min_ns is not None:
        yield a, b, _Bound(rule.min_ns, rule.strict_min, (rule.id,))
    if rule.max_ns is not None:
        yield b, a, _Bound(-rule.max_ns, False, (rule.id,))


def _closure(rules, events):
    """Strongest transitive bounds and, on contradiction, one witness."""
    nodes = sorted(set(events.values()))
    paths = {(v, v): _Bound(0, False, ()) for v in nodes}

    def put(a, b, bound):
        if (a, b) not in paths or paths[a, b].key < bound.key:
            paths[a, b] = bound
            if a == b:
                return bound.path
        return ()

    for rule in rules:
        for a, b, bound in _edges(rule, events):
            if conflict := put(a, b, bound):
                return {}, conflict
    for mid in nodes:
        for a in nodes:
            left = paths.get((a, mid))
            if left is None:
                continue
            for b in nodes:
                right = paths.get((mid, b))
                if right is None:
                    continue
                item = _Bound(left.ns + right.ns, left.strict or right.strict, left.path + right.path)
                if conflict := put(a, b, item):
                    return {}, conflict
    return paths, ()


def check(board, cfg, res):
    nets = defaultdict(set)
    for pad in board.pads:
        nets[f"{pad.ref}.{pad.num}"].add(pad.net)
    wrong = {pin: sorted(nets[pin]) for pin, expected in cfg.pins.items() if nets[pin] != {expected}}
    out = res.metrics["startup"] = dict(pin_mismatches=wrong, relations={}, conflicts=[])
    if wrong:
        res.error("[sequence] Pin binding changed", ", ".join(wrong), "Check supply and control nets")
        return
    events = {}
    for rule in cfg.relations:
        for event in (rule.before, rule.after):
            pin, edge = event.split("@")
            events[event] = (cfg.pins[pin], edge)
    dependencies = [r for r in cfg.relations if r.role == "dependency"]
    required = [r for r in cfg.relations if r.role == "requirement"]
    paths, contradiction = _closure(dependencies, events)
    if contradiction:
        out["conflicts"].append(list(contradiction))
        res.error("[sequence] Inconsistent startup dependencies", " / ".join(contradiction))
        return
    _, conflict = _closure(dependencies + required, events)
    if conflict:
        out["conflicts"].append(list(conflict))
        res.error(
            "[sequence] Startup requirements conflict with the specified order",
            " / ".join(conflict),
            "Change the rail dependencies or justify a different applicable requirement",
        )
    # Never use a requirement to prove itself, even when jointly feasible.
    for rule in cfg.relations:
        row = out["relations"][rule.id] = dict(**rule.model_dump(), bounds=[])
        if rule.role == "dependency":
            row["status"] = "declared"
            continue
        proven, violated = True, False
        for a, b, target in _edges(rule, events):
            known = paths.get((a, b))
            reverse = paths.get((b, a))
            proven &= bool(known and known.key >= target.key)
            violated |= bool(
                reverse and (reverse.ns + target.ns, reverse.strict or target.strict) > (0, False)
            )
            row["bounds"].append(
                dict(
                    before=a,
                    after=b,
                    lower=vars(known) if known else None,
                    reverse=vars(reverse) if reverse else None,
                )
            )
        state = "contradicted" if violated else "implied" if proven else "unproven"
        row["status"] = state
        if not proven:
            msg = f"[sequence] {state} {rule.before} to {rule.after}"
            if rule.role == "recommendation":
                res.info(msg, rule.id)
            else:
                res.error(msg, rule.id, rule.source)
