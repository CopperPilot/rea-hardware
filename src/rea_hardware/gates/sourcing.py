"""Sourcing gate: every placed part has a real, in-stock distributor part number."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from .. import kicad, lcsc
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


def class_mismatch(description: str, footprint: str) -> str | None:
    """The class a part's catalogue description names when its footprint cannot take that class, else None."""
    d, f = description.lower(), footprint.lower().replace(" ", "")
    for name, words, fps in PART_CLASSES:
        if any(w in d for w in words) and not any(k in f for k in fps):
            return name
    return None


@gate("sourcing.bom", "sourcing", "Every placed part has a live, in-stock LCSC/JLCPCB part")
def bom_gate(ctx: Context, res: GateResult) -> None:
    fab = ctx.fab()
    if fab.get("parts_source") != "lcsc":
        raise Skip(f"fab {fab.get('id')} does not source from LCSC")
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
    by_code: dict[str, list[str]] = {}
    fp_of: dict[str, str] = {}
    for s in symbols:
        code = lcsc_of(s.fields)
        if not code:
            res.error(f"{s.ref} ({s.value}) has no LCSC field", s.ref,
                      "search with `rea-hw parts search \"<value> <package>\"` and set the LCSC field on the symbol")
            continue
        by_code.setdefault(code.upper(), []).append(s.ref)
        fp_of[s.ref] = s.fields.get("Footprint", "")
    try:
        spec = ctx.spec()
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
        infos = dict(zip(by_code, pool.map(lcsc.lookup, by_code), strict=True))
    extended = 0
    for code, refs in by_code.items():
        info = infos[code]
        if info.error.startswith("lookup failed"):
            res.error(f"{code} could not be checked: {info.error}", ",".join(refs[:6]))
            res.status = "ERROR"
            continue
        if not info.found:
            res.error(f"{code} does not exist in the JLCPCB/LCSC catalog (used by {', '.join(refs[:6])})",
                      ",".join(refs[:6]), "pick a real part: rea-hw parts search \"<value> <package>\"")
            continue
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
        if info.stock < max(qty_needed * 5, 10):
            res.error(f"{code} {info.mpn} stock {info.stock} is too low for {qty_needed} placements", ",".join(refs[:6]))
        if not info.basic:
            extended += 1
    res.metrics.update(placed_symbols=len(symbols), unique_parts=len(by_code), extended_parts=extended)
    if extended > 15:
        res.warn(f"{extended} extended parts (each adds a JLCPCB feeder fee); prefer basic parts where equivalent")
    (ctx.build / "parts.json").write_text(
        json.dumps({c: {**asdict(infos[c]), "refs": r} for c, r in by_code.items()}, indent=2)
    )
    res.evidence.append("build/rea/parts.json")
