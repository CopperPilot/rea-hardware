"""Cross-section screen of routed uniform segments. No model of via fields or eyes."""

from collections import defaultdict
from dataclasses import asdict

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from .. import hispeed, quasitem


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    basis: str = Field(min_length=1)
    groups: list[str] = Field(default_factory=list)
    extra_ohm: dict[str, PositiveFloat] = Field(default_factory=dict)
    tolerance: float = Field(gt=0, lt=1)
    report_length_mm: PositiveFloat
    mask_mm: float = Field(ge=0)
    mask_dk: float = Field(ge=1)
    mask_base_mm: PositiveFloat | None = None
    parallel_widths: PositiveFloat = 3
    resolution: int = Field(default=32, ge=12, le=96)

    @model_validator(mode="after")
    def _validate(self):
        if (
            not (self.groups or self.extra_ohm)
            or len(set(self.groups)) != len(self.groups)
            or not all(self.groups + list(self.extra_ohm))
        ):
            raise ValueError("Select distinct nonempty group names or line nets")
        return self


def _span(st, trace, ground):
    # The space beside an intervening signal is filled by resin. Assign the
    # thickness-weighted mean Dk of the surrounding dielectric plies to that
    # fraction. Ground registration and actual plane continuity are separate.
    i, j = sorted((st.copper.index(trace), st.copper.index(ground)))
    plies = st.gaps[i:j]
    if len(plies) != j - i or any(h <= 0 or dk < 1 for h, dk in plies):
        raise ValueError("Incomplete dielectric stack")
    h = sum(a for a, _ in plies)
    dk = sum(a * b for a, b in plies) / h
    return h + sum(st.cu_t[c] for c in st.copper[i + 1 : j]), dk


def section(st, layer, width, gap, cfg):
    refs = hispeed.reference_layers(st, layer)
    if layer in (st.copper[0], st.copper[-1]) and len(refs) == 1:
        h, d = _span(st, layer, refs[0])
        return quasitem.Section(
            width,
            st.cu_t[layer],
            h,
            d,
            gap,
            mask=cfg.mask_mm,
            mask_dk=cfg.mask_dk,
            mask_base=cfg.mask_base_mm,
        )
    if len(refs) != 2:
        raise ValueError(f"Expected two reference layers for buried {layer}")
    (h, d), (h2, d2) = sorted(_span(st, layer, ref) for ref in refs)
    return quasitem.Section(width, st.cu_t[layer], h, d, gap, lid=h2, upper_dk=d2)


def _parallel(t, others, widths):
    """Intervals on t paired to at most one projected same-layer trace.

    Do not substitute the distance across an escape for a coupled gap.
    Nearer unequal widths shadow farther candidates, and are unmodeled.
    """
    spans = []
    ex, ey = (t.b[0] - t.a[0]) / t.length, (t.b[1] - t.a[1]) / t.length
    for idx, mate in enumerate(others):
        if mate.layer != t.layer or not mate.length:
            continue
        dx, dy = mate.b[0] - mate.a[0], mate.b[1] - mate.a[1]
        if abs(dx * ey - dy * ex) > 1e-5 * mate.length:
            continue
        lo, hi = sorted((x - t.a[0]) * ex + (y - t.a[1]) * ey for x, y in (mate.a, mate.b))
        lo, hi = max(0.0, lo), min(t.length, hi)
        if hi - lo < 1e-6:
            continue
        gap = abs((mate.a[0] - t.a[0]) * ey - (mate.a[1] - t.a[1]) * ex) - (t.w + mate.w) / 2
        if gap <= 0:
            raise ValueError("Overlapping parallel copper")
        if gap <= widths * t.w + 1e-7:
            spans.append((lo, hi, gap, mate.w, idx))
    points = sorted({x for span in spans for x in span[:2]})
    for a, b in zip(points, points[1:], strict=False):
        best = min(
            ((gap, width, idx) for lo, hi, gap, width, idx in spans if lo <= (a + b) / 2 <= hi), default=None
        )
        if best is not None and abs(best[1] - t.w) < 1e-7:
            yield a, b, best[2], round(best[0], 3)


def _nets(groups, cfg):
    names = set()
    for group in groups:
        if group.name not in cfg.groups:
            continue
        if group.name in names or not group.nets or len(set(group.nets)) != len(group.nets):
            raise ValueError("Ambiguous or empty group")
        names.add(group.name)
        if group.kind == "diff_pairs":
            pairs, lone = hispeed.pairs(group.nets)
            if lone or 2 * len(pairs) != len(group.nets) or not group.diff_impedance_ohm:
                raise ValueError(f"Missing pair or nominal impedance for {group.name}")
            for p, n in pairs:
                yield (p, n), group.diff_impedance_ohm
        else:
            if not group.impedance_ohm:
                raise ValueError(f"Missing impedance for {group.name}")
            for net in group.nets:
                yield (net,), group.impedance_ohm
    if names != set(cfg.groups):
        raise ValueError("Configured cross-section group missing")
    for net, target in cfg.extra_ohm.items():
        yield (net,), target


def _paths(board, cfg, nets, target, cache):
    tracks = [[t for t in board.tracks if t.net == n and t.length > 0] for n in nets]
    if not all(tracks) or any(t.uuid.endswith(":arc") for leg in tracks for t in leg):
        raise ValueError("Missing or curved line requires separate extraction")
    lengths = [sum(t.length for t in leg) for leg in tracks]
    sections = defaultdict(float)
    if len(nets) == 1:
        for t in tracks[0]:
            sections[t.layer, t.w, None] += t.length
    else:
        # Require mutual nearest overlap. In a folded route, the second
        # leg can face more than one member of the first leg at once.
        reverse = defaultdict(list)
        for j, t in enumerate(tracks[1]):
            ex, ey = (t.b[0] - t.a[0]) / t.length, (t.b[1] - t.a[1]) / t.length
            for a, b, i, _gap in _parallel(t, tracks[0], cfg.parallel_widths):
                reverse[i, j].append([(t.a[0] + x * ex, t.a[1] + x * ey) for x in (a, b)])
        for i, t in enumerate(tracks[0]):
            ex, ey = (t.b[0] - t.a[0]) / t.length, (t.b[1] - t.a[1]) / t.length
            for a, b, j, gap in _parallel(t, tracks[1], cfg.parallel_widths):
                for points in reverse[i, j]:
                    lo, hi = sorted((x - t.a[0]) * ex + (y - t.a[1]) * ey for x, y in points)
                    length = min(hi, b) - max(lo, a)
                    if length > 1e-6:
                        sections[t.layer, t.w, gap] += length
    used = sum(sections.values())
    entries = []
    out = 0.0
    for (layer, w, gap), length in sorted(sections.items()):
        s = section(board.stack, layer, w, gap, cfg)
        if s not in cache:
            cache[s] = quasitem.solve(s, "single" if gap is None else "odd", resolution=cfg.resolution)
        val = cache[s]
        ohm = (1 if gap is None else 2) * val["modal_ohm"]
        if abs(ohm / target - 1) > cfg.tolerance:
            out += length
        entries.append(
            dict(
                layer=layer,
                length_mm=length,
                ohm=ohm,
                geometry=asdict(s),
                reference=hispeed.reference_layers(board.stack, layer),
                **val,
            )
        )
    return dict(
        target_ohm=target,
        length_mm=lengths,
        modeled_mm=used,
        unmodeled_mm=[max(0.0, x - used) for x in lengths],
        outside_mm=out,
        sections=entries,
    )


def check(board, groups, cfg, res):
    cache = {}
    paths = {}
    res.metrics["line_sections"] = dict(profile=cfg.model_dump(), paths=paths)
    try:
        selected = list(_nets(groups, cfg))
        seen = set()
        for nets, target in selected:
            name = "/".join(nets)
            if not target > 0 or set(nets) & seen or name in paths:
                raise ValueError(f"Conflicting nominal target for {name}")
            seen.update(nets)
            row = paths[name] = _paths(board, cfg, nets, target, cache)
            if not row["sections"]:
                res.error("[sections] No parallel section of matching width", name)
            if row["outside_mm"] >= cfg.report_length_mm:
                res.error(
                    f"[sections] {row['outside_mm']:.3f} mm outside the {target:g} Ω ±{100 * cfg.tolerance:g}% geometry screen",
                    name,
                    "Inspect measured gap, width and assumed plane coverage before tuning",
                )
    except (KeyError, ValueError, IndexError, ZeroDivisionError) as exc:
        res.error(f"[sections] {exc}", "cross section")
