"""Sourcing gate: every placed part has a real, in-stock distributor part number."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from .. import kicad, lcsc, lion
from . import Context, GateResult, Skip, gate

LCSC_FIELDS = ("LCSC", "LCSC Part #", "LCSC Part", "LCSC#", "JLCPCB Part #", "JLC", "LCSC_PART")
NON_BOM_PREFIXES = ("H", "MH", "FID", "TP", "LOGO", "G", "REF", "NT")


def lcsc_of(fields: dict[str, str]) -> str | None:
    low = {k.lower(): v for k, v in fields.items()}
    for name in LCSC_FIELDS:
        v = low.get(name.lower())
        if v and v.strip() not in ("", "~"):
            return v.strip()
    return None


def _needs_part(ref: str, lib_id: str) -> bool:
    lid = lib_id.lower()
    if any(k in lid for k in ("mountinghole", "fiducial", "testpoint", "logo", "netties", "net_tie")):
        return False
    head = "".join(c for c in ref if c.isalpha())
    return head not in NON_BOM_PREFIXES


# Part classes whose catalogue description is unambiguous, and the footprint names that can take them. A part on a
# footprint of another class cannot be assembled (desktop i8: a keyswitch ordered onto a 12 mm tactile footprint
# because KiCad ships no 3D model for keyswitch footprints).
PART_CLASSES = (
    ("keyswitch", ("mechanical keyboard", "keyboard switch", "keyswitch"),
     ("cherry_mx", "kailh", "choc", "gateron", "hotswap", "hot_swap", "keyswitch", "sw_mx", "matias", "keyboard")),
)


_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "": 1.0}


def parse_value(text: str, unit: str) -> float | None:
    """A component value from a symbol value or catalogue text: '2', '2R', '4R7', '200k', '200KΩ', '100nF', '4.7uH'.
    ``unit`` is 'R', 'F' or 'H'. In catalogue text only a number written with its unit counts (part numbers such as
    0603WAF200KT5E contain digits too)."""
    t = (text or "").replace("Ω", "R").replace("ohms", "R").replace("ohm", "R").replace("Ohm", "R")
    short = len(t.split()) <= 1 and len(t) <= 8  # a symbol value, not a description
    if unit == "R":
        m = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s?([kKMG]?)R(?![a-zA-Z0-9])", t)
        if m:
            return float(m.group(1)) * _SI[m.group(2)]
        if short:
            m = re.fullmatch(r"(\d+)([RkKMG])(\d+)", t)  # 4R7, 4k7
            if m:
                return float(f"{m.group(1)}.{m.group(3)}") * (_SI[m.group(2)] if m.group(2) != "R" else 1.0)
            m = re.fullmatch(r"(\d+(?:\.\d+)?)([kKMG]?)", t)
            if m:
                return float(m.group(1)) * _SI[m.group(2)]
        return None
    m = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s?([pnuµmkM]?)" + unit + r"(?![a-zA-Z])", t)
    return float(m.group(1)) * _SI[m.group(2)] if m else None


def value_mismatch(ref: str, value: str, description: str) -> str | None:
    """The drawn value against the ordered part's (watch/desktop i15: a 2 R sense resistor ordered as 200 kR)."""
    kind = "".join(c for c in ref.split(":")[-1] if c.isalpha()).upper()
    unit = {"R": "R", "C": "F", "L": "H"}.get(kind)
    if unit is None:
        return None
    a, b = parse_value(value, unit), parse_value(description, unit)
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    tol = 0.05 if unit == "R" else 0.2
    if abs(a - b) / max(a, b) > tol:
        return f"{ref}: drawn as {value} but the ordered part is {description[:60]}"
    return None


_PASSIVE = {"R", "C", "L", "FB", "F", "TP", "MH", "H", "JP", "NT"}


def _pn(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _looks_like_pn(s: str) -> bool:
    n = _pn(s)
    return (len(n) >= 5 and bool(re.search(r"[A-Z]", n)) and bool(re.search(r"\d", n))
            and not re.search(r"\d+X\d+", n) and parse_value(s, "F") is None and parse_value(s, "H") is None)


def mpn_mismatch(ref: str, drawn: str, ordered: str) -> str | None:
    """An active part drawn as one part number and ordered as another (desktop i17: CH224K drawn, CH224A ordered;
    a mouse drew a PAW3395 sensor and ordered a PMW3901 or a pin header). Suffix variants of one part pass."""
    kind = "".join(c for c in ref.split(":")[-1] if c.isalpha()).upper()
    if kind in _PASSIVE or not _looks_like_pn(drawn) or not ordered:
        return None
    a, b = _pn(drawn), _pn(ordered)
    if a in b or b in a:
        return None
    k = 0
    while k < min(len(a), len(b)) and a[k] == b[k]:
        k += 1
    if k >= max(6, int(0.8 * min(len(a), len(b)))):
        return None
    return f"{ref}: drawn as {drawn} but the ordered LCSC part is {ordered}"


def class_mismatch(description: str, footprint: str) -> str | None:
    """The class a part's catalogue description names when its footprint cannot take that class, else None."""
    d, f = description.lower(), footprint.lower().replace(" ", "")
    for name, words, fps in PART_CLASSES:
        if any(w in d for w in words) and not any(k in f for k in fps):
            return name
    return None


def mpn_of(fields: dict[str, str]) -> str | None:
    low = {k.lower(): v for k, v in fields.items()}
    for name in ("MPN", "Manufacturer_Part_Number", "MFR", "Mfr Part #", "Manufacturer Part Number"):
        v = low.get(name.lower())
        if v and v.strip() not in ("", "~"):
            return v.strip()
    return None


@gate("sourcing.bom", "sourcing", "Every placed part has a live, in-stock part at the fab's parts source")
def bom_gate(ctx: Context, res: GateResult) -> None:
    fab = ctx.fab()
    if fab.get("parts_source") == "lioncircuits":
        return _lion_bom(ctx, res, fab)
    if fab.get("parts_source") != "lcsc":
        raise Skip(f"fab {fab.get('id')} does not source from LCSC")
    symbols = _bom_symbols(ctx)
    _lcsc_bom(ctx, res, symbols)


def _bom_symbols(ctx: Context) -> list:
    symbols = []
    multi = len(ctx.boards(apply_filter=False)) > 1
    for bid, proj, _, _ in ctx.boards():
        if not proj.sch.exists():
            continue
        for s in kicad.load_schematic_symbols(proj.sch):
            if s.in_bom and not s.dnp and _needs_part(s.ref, s.lib_id):
                if multi:
                    s.ref = f"{bid}:{s.ref}"
                symbols.append(s)
    if not symbols:
        raise Skip("no schematic symbols")
    return symbols


def _lion_bom(ctx: Context, res: GateResult, fab: dict) -> None:
    """Lion Circuits orders by manufacturer part number: every BOM symbol carries an MPN that Lion's catalogue has in
    stock (exact match), within the lead-time limit. LCSC numbers may still be present (they fetch the symbol,
    footprint and 3D model) but do not count as a source."""
    symbols = _bom_symbols(ctx)
    max_lead = int(fab.get("max_lead_time_days", lion.MAX_LEAD_DAYS))
    by_mpn: dict[str, list[str]] = {}
    shown: dict[str, str] = {}
    values: dict[str, str] = {}
    fp_of: dict[str, str] = {}
    for s in symbols:
        mpn = mpn_of(s.fields)
        if not mpn:
            res.error(f"{s.ref} ({s.value}) has no MPN field", s.ref,
                      "search with `rea-hw lion-parts search \"<value> <package>\"` and set MPN and Manufacturer")
            continue
        by_mpn.setdefault(lion.norm(mpn), []).append(s.ref)
        shown.setdefault(lion.norm(mpn), mpn)
        values[s.ref] = s.value or ""
        fp_of[s.ref] = s.fields.get("Footprint", "")
    try:
        for p in ctx.spec().purchased:
            if p.mpn:
                by_mpn.setdefault(lion.norm(p.mpn), []).append(f"purchased:{p.id}")
                shown.setdefault(lion.norm(p.mpn), p.mpn)
            elif not (p.url or p.datasheet):
                res.error(f"purchased part {p.id} has neither an MPN nor a vendor URL")
    except Skip:
        pass
    if ctx.offline:
        res.info("offline: part numbers not verified")
        if by_mpn:
            res.status = "ERROR"
        return
    with ThreadPoolExecutor(max_workers=6) as pool:
        infos = dict(zip(by_mpn, pool.map(lambda k: lion.lookup(shown[k]), by_mpn), strict=True))
    in_house = 0
    for key, refs in by_mpn.items():
        info, mpn = infos[key], shown[key]
        placed = [r for r in refs if not r.startswith("purchased:")]
        bought = [r for r in refs if r.startswith("purchased:")]
        if info.error.startswith("lookup failed"):
            res.error(f"{mpn} could not be checked: {info.error}", ",".join(refs[:6]))
            res.status = "ERROR"
            continue
        if not info.found:
            hint = "pick a part Lion stocks: rea-hw lion-parts search \"<value> <package>\""
            if bought:  # bought outside Lion (screws, cables, the case): fine when the spec says where from
                res.warn(f"{mpn} ({', '.join(bought)}) is not in the Lion Circuits catalogue: sourced elsewhere")
            if placed:
                res.error(f"{mpn} is not in the Lion Circuits catalogue (used by {', '.join(placed[:6])})",
                          ",".join(placed[:6]), hint)
            continue
        if not info.stock:
            res.error(f"{mpn} is listed by Lion Circuits but out of stock (used by {', '.join(refs[:6])})",
                      ",".join(refs[:6]), "pick an in-stock equivalent with rea-hw lion-parts search")
            continue
        if info.lead_time_days is not None and info.lead_time_days > max_lead:
            res.error(f"{mpn} lead time {info.lead_time_days} days exceeds {max_lead}", ",".join(refs[:6]))
        in_house += info.in_house
        for r in placed:
            mism = value_mismatch(r, values.get(r, ""), info.description)
            if mism:
                res.error(mism, r, "order the part with the drawn value, or fix the value")
            cls = fp_of.get(r) and class_mismatch(info.description, fp_of[r])
            if cls:
                res.error(f"{mpn} is a {cls} but {r} uses footprint {fp_of[r]}, which cannot take it", r)
    res.metrics.update(placed_symbols=len(symbols), unique_parts=len(by_mpn), lion_in_house=in_house,
                       bom_cost_inr=round(sum((infos[k].price_inr or 0) * len([r for r in v if not r.startswith(
                           "purchased:")] or [1]) for k, v in by_mpn.items() if infos[k].found), 2))
    (ctx.build / "parts.json").write_text(json.dumps(
        {shown[k]: {**asdict(infos[k]), "refs": r} for k, r in by_mpn.items()}, indent=2))
    res.evidence.append("build/rea/parts.json")


def _lcsc_bom(ctx: Context, res: GateResult, symbols: list) -> None:
    by_code: dict[str, list[str]] = {}
    fp_of: dict[str, str] = {}
    values: dict[str, str] = {}
    drawn_pn: dict[str, str] = {}
    for s in symbols:
        code = lcsc_of(s.fields)
        if not code:
            res.error(f"{s.ref} ({s.value}) has no LCSC field", s.ref,
                      "search with `rea-hw parts search \"<value> <package>\"` and set the LCSC field on the symbol")
            continue
        by_code.setdefault(code.upper(), []).append(s.ref)
        fp_of[s.ref] = s.fields.get("Footprint", "")
        values[s.ref] = s.value or ""
        if "rea_refs" not in (s.lib_id or ""):  # reference-library modules (CM5) are bought, not their socket
            drawn_pn[s.ref] = (s.fields.get("MPN") or s.fields.get("Manufacturer_Part_Number")
                               or (s.value if s.ref.split(":")[-1].startswith("U") else ""))
    boards = None
    try:
        spec = ctx.spec()
        boards = spec.fab.jlc_lcsc_stock_boards
        for p in spec.purchased:
            if p.lcsc:
                by_code.setdefault(p.lcsc.upper(), []).append(f"purchased:{p.id}")
            elif not (p.url or p.datasheet):
                res.error(f"purchased part {p.id} has neither an LCSC number nor a vendor URL")
    except Skip:
        pass
    if ctx.offline:
        res.info("offline: part numbers not verified")
        if by_code:
            res.status = "ERROR"
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        if boards:
            live = dict(zip(by_code, pool.map(lcsc.live_assembly_stock, by_code), strict=True))
            infos = {code: pair[0] for code, pair in live.items()}
            res.metrics["stock_boards"] = boards
        else:
            infos = dict(zip(by_code, pool.map(lcsc.lookup, by_code), strict=True))
    inventory = {}
    extended = 0
    for code, refs in by_code.items():
        info = infos[code]
        if boards:
            required = len(set(refs)) * boards
            retail = live[code][1]
            inventory[code] = {"required": required, "lcsc_stock": retail,
                               "jlc_stock": info.stock if info.found else None}
            if retail is None or retail < required:
                count = "unverified" if retail is None else str(retail)
                res.error(f"{code} LCSC stock {count}, need {required}", ",".join(refs[:6]))
            if not info.found or info.stock < required:
                count = str(info.stock) if info.found else "unverified"
                res.error(f"{code} JLCPCB assembly stock {count}, need {required}", ",".join(refs[:6]))
                if not info.found:
                    continue
        if info.error.startswith("lookup failed"):
            res.error(f"{code} could not be checked: {info.error}", ",".join(refs[:6]))
            res.status = "ERROR"
            continue
        if not info.found:
            res.error(f"{code} does not exist in the JLCPCB/LCSC catalog (used by {', '.join(refs[:6])})",
                      ",".join(refs[:6]), "pick a real part: rea-hw parts search \"<value> <package>\"")
            continue
        for r in refs:
            if r.startswith("purchased:"):
                continue
            mism = value_mismatch(r, values.get(r, ""), info.description)
            if mism:
                res.error(mism, r, "order the part with the drawn value, or fix the value")
            mism = mpn_mismatch(r, drawn_pn.get(r, ""), info.mpn)
            if mism:
                res.error(mism, r, "order the part the schematic is designed for (its LCSC code), or redraw it")
        wrong = {}
        for r in refs:
            cls = fp_of.get(r) and class_mismatch(info.description, fp_of[r])
            if cls:
                wrong.setdefault((cls, fp_of[r]), []).append(r)
        for (cls, fp), rs in wrong.items():
            hint = (" (KiCad ships no keyswitch 3D model: generate one with rea_hardware.cad.keyswitch_model)"
                    if cls == "keyswitch" else "")
            res.error(f"{code} {info.mpn} is a {cls} but {', '.join(rs[:6])} use footprint {fp}, which cannot take "
                      f"it", ",".join(rs[:6]), f"use a {cls} footprint{hint}")
        qty_needed = len([r for r in refs if not r.startswith("purchased:")]) or 1
        if not boards and info.stock < max(qty_needed * 5, 10):
            res.error(f"{code} {info.mpn} stock {info.stock} is too low for {qty_needed} placements", ",".join(refs[:6]))
        if not info.basic:
            extended += 1
    res.metrics.update(placed_symbols=len(symbols), unique_parts=len(by_code), extended_parts=extended)
    if extended > 15:
        # v165: advice on cost, not a defect. As a WARN it kept Builder's "Every part in stock at LCSC" check open, and
        # Builder sent finished designs back for fix rounds to swap working parts (pendant, 24 Nov).
        res.info(f"{extended} extended parts (each adds a JLCPCB feeder fee); prefer basic parts where equivalent")
    (ctx.build / "parts.json").write_text(
        json.dumps({c: {**asdict(infos[c]), **inventory.get(c, {}), "refs": r} for c, r in by_code.items()}, indent=2)
    )
    res.evidence.append("build/rea/parts.json")
