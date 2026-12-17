"""What it costs to have this design made: five units, at JLC, line by line.

Three steps, each usable on its own:

1. `facts(workspace)` reads the finished design: each board (size, layers, finish, what is on it and how it is
   soldered), every bill-of-materials line, every enclosure part (process, material, volume, bounding box), the bought
   parts and the cables.
2. `estimate(facts)` decides which JLC service and subtype makes each item, checks it against that service's limits,
   and prices it from `data/jlc/capabilities.yaml`. Every line says where its number came from: `published` (printed on
   a JLC page), `live` (read from the parts catalogue now), `assumption` (JLC only gives this in its quote tool) or
   `agent` (found and cited by the review below).
3. A CopperPilot agent reviews the facts and the estimate against the design files and the web (`prompts/quote.md`),
   and writes `rea/quote-review.yaml`: how each part should really be made, prices it could verify with their source,
   what JLC cannot do. `apply_review` folds that in and the estimate is run again.

The quantity is five: JLCPCB's minimum board order, and what a first build is. Volume pricing is a different question.

`benchmark()` prices one case for every subtype in the capability file (`data/jlc/quote_benchmark.yaml`), so a
service JLC offers cannot be missing from the model unnoticed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any

import yaml

DATA = Path(__file__).parent / "data" / "jlc"
SCHEMA = "rea-hardware/quote/v1"
QUANTITY = 5
REVIEW = "rea/quote-review.yaml"
OUT_JSON = "fab/quote.json"
OUT_MD = "fab/QUOTE.md"
# how far a real quote may be from a line, by where the line's number came from
ERROR = {"published": 0.15, "live": 0.10, "agent": 0.20, "assumption": 0.50}
CATEGORIES = [("pcb", "Circuit boards"), ("pcba", "Board assembly"), ("parts", "Electronic parts"),
              ("printing", "3D printed parts"), ("cnc", "CNC machined parts"), ("sheet_metal", "Sheet metal parts"),
              ("purchased", "Bought parts"), ("shipping", "Shipping")]
_caps: dict | None = None


def capabilities() -> dict:
    global _caps
    if _caps is None:
        _caps = yaml.safe_load((DATA / "capabilities.yaml").read_text())
    return _caps


def _svc(name: str) -> dict:
    return capabilities()["services"][name]


def _money(x: float) -> float:
    return round(float(x) + 1e-9, 2)


def _line(label: str, amount: float, basis: str = "assumption", source: str = "", note: str = "") -> dict:
    return {"label": label, "amount": _money(amount), "basis": basis, "source": source, "note": note}


def _p(node: dict | None, key: str = "value") -> tuple[float, str, str]:
    """(number, basis, source) of one price entry of the capability file."""
    node = node or {}
    return float(node.get(key) or 0.0), str(node.get("basis") or "assumption"), str(node.get("source") or "")


# ------------------------------------------------------------------------------------------------------- boards
def board_subtype(b: dict) -> str:
    material = str(b.get("material") or "fr4").lower()
    layers = int(b.get("layers") or 2)
    if "flex" in material or "polyimide" in material or material == "fpc":
        return "flex"
    if "alumin" in material:
        return "aluminum_core"
    if "copper" in material:
        return "copper_core"
    if any(w in material for w in ("rogers", "ptfe", "ro4350", "high_frequency", "high-frequency", "rf")):
        return "high_frequency"
    if b.get("hdi"):
        return "hdi"
    return "fr4_1_2_layer" if layers <= 2 else "fr4_4_layer" if layers <= 4 else "fr4_6_layer" if layers <= 6 \
        else "fr4_8_layer" if layers <= 8 else "fr4_10_plus_layer"


def _fits(dims: list[float], limit: list[float]) -> bool:
    a, b = sorted(dims, reverse=True), sorted(limit, reverse=True)
    return all(x <= y + 1e-6 for x, y in zip(a, b, strict=False))


def price_board(b: dict, qty: int = QUANTITY) -> dict:
    svc = _svc("pcb")
    sub_id = board_subtype(b)
    sub = svc["subtypes"][sub_id]
    lim, price = sub.get("limits") or {}, sub.get("price") or {}
    w, h = float(b.get("width_mm") or 0), float(b.get("height_mm") or 0)
    layers, thick = int(b.get("layers") or 2), float(b.get("thickness_mm") or 1.6)
    finish = str(b.get("finish") or ("enig" if sub_id not in ("fr4_1_2_layer", "fr4_4_layer", "aluminum_core", "copper_core") else "hasl")).lower()
    n = max(qty, int(sub.get("limits", {}).get("min_order_quantity") or svc.get("min_order_quantity") or qty))
    area_m2 = w * h * n / 1e6
    warnings: list[str] = []
    if layers not in (sub.get("layers") or [layers]):
        warnings.append(f"{layers} layers is not offered as {sub['label']} (offered: {sub.get('layers')})")
    if lim.get("max_mm") and not _fits([w, h], lim["max_mm"]):
        warnings.append(f"{w:g} x {h:g} mm is larger than JLCPCB makes this board type ({lim['max_mm'][0]} x {lim['max_mm'][1]} mm)")
    if lim.get("min_mm") and (min(w, h) < min(lim["min_mm"])):
        warnings.append(f"{w:g} x {h:g} mm is smaller than the minimum ({lim['min_mm'][0]} x {lim['min_mm'][1]} mm): order it in a panel")
    if lim.get("thickness_mm") and not any(abs(thick - t) < 0.051 for t in lim["thickness_mm"]):
        warnings.append(f"{thick:g} mm is not a thickness offered for this board type ({lim['thickness_mm']})")
    if lim.get("finishes") and finish.replace("-", "_") not in lim["finishes"] and not any(finish.startswith(f) for f in lim["finishes"]):
        warnings.append(f"{finish.upper()} is not offered on this board type; {lim['finishes'][0].upper()} is used")
        finish = lim["finishes"][0]
    if b.get("impedance") and lim.get("impedance_control") is False:
        warnings.append("controlled impedance is not offered on this board type")
    if sub.get("engineering_review"):
        warnings.append("JLCPCB quotes this board type only after its engineers review the files: treat the price as a guess")
    # the prototype price is for the plain option: 1.6 mm on FR-4; on other board types any thickness they list
    standard = (abs(thick - 1.6) < 0.051 if sub_id.startswith("fr4") else not warnings or all("thickness" not in x for x in warnings)) \
        and not b.get("castellated")
    promo = price.get("prototype")
    lines: list[dict] = []
    if promo and n == int(promo.get("for_quantity") or 5) and _fits([w, h], promo["max_mm"]) and standard \
            and not (finish.startswith("enig") and sub_id in ("fr4_1_2_layer", "fr4_4_layer")):
        v, basis, src = _p(promo)
        lines.append(_line(f"{n} boards, prototype price", v, basis, src, promo.get("note", "")))
    else:
        v, basis, src = _p(price.get("engineering_fee"))
        lines.append(_line("Engineering fee", v, basis, src))
        rate, basis, src = _p(price.get("per_m2"))
        if sub_id == "flex":
            rate *= float((price.get("layer_factor") or {}).get(layers, 1.0))
        if sub_id == "fr4_10_plus_layer":
            rate *= 1 + max(0, (layers - 10) // 2) * float((price.get("per_extra_layer_pair") or {}).get("value") or 0)
        lines.append(_line(f"{n} boards, {area_m2 * 1e4:.0f} cm2 at ${rate:,.0f} per m2", area_m2 * rate, basis, src))
    sur = svc.get("surcharges") or {}
    if finish.startswith("enig") and sub_id in sur["enig"]["applies_to"]:
        lines.append(_line("ENIG finish", float(sur["enig"]["flat"]) + area_m2 * float(sur["enig"]["per_m2"]), "assumption", sur["enig"]["source"]))
    if not standard and abs(thick - 1.6) >= 0.051 and sub_id.startswith("fr4"):
        base = sum(x["amount"] for x in lines)
        lines.append(_line(f"{thick:g} mm thickness", base * (float(sur["thickness_not_1_6mm"]["factor"]) - 1), "assumption", sur["thickness_not_1_6mm"]["source"]))
    track = float(b.get("min_track_mm") or 0)
    if 0 < track < 0.0895 and layers >= 4 and sub_id.startswith("fr4"):
        f = sur["fine_track_3_to_3_5_mil"]
        factor = float(f["factor_10_plus_layers"] if layers >= 10 else f["factor_4_to_8_layers"])
        lines.append(_line("Tracks of 3 to 3.5 mil", sum(x["amount"] for x in lines) * (factor - 1), "published", f["source"]))
    if b.get("castellated"):
        lines.append(_line("Castellated holes", float(sur["castellated_holes"]["flat"]), "assumption", sur["castellated_holes"]["source"]))
    if min(w, h) < 15 and min(w, h) > 0:
        lines.append(_line("Small board (under 15 mm)", n * float(sur["small_board_under_15mm"]["per_board"]), "published", sur["small_board_under_15mm"]["source"]))
    if max(w, h) >= 600:
        lines.append(_line("Board 600 mm or longer", float(sur["long_board_over_600mm"]["flat"]), "published", sur["long_board_over_600mm"]["source"]))
    if sub_id == "flex" and int(b.get("stiffeners") or 0):
        v, basis, src = _p(price.get("stiffener_each"))
        lines.append(_line(f"{b['stiffeners']} stiffener(s) per board", v * int(b["stiffeners"]) * n, basis, src))
    return _item(str(b.get("id") or "main"), f"{b.get('label') or b.get('id') or 'Board'}: {sub['label']}", "JLCPCB", sub_id,
                 {"size_mm": [w, h], "layers": layers, "thickness_mm": thick, "finish": finish.upper(), "quantity": n},
                 n, lines, warnings, sub.get("source") or svc.get("source", ""))


def price_assembly(b: dict, qty: int = QUANTITY) -> dict | None:
    a = b.get("assembly") or {}
    smt, tht = int(a.get("smt_joints") or 0), int(a.get("tht_joints") or 0)
    if not smt and not tht:
        return None
    svc = _svc("pcba")
    board_sub = board_subtype(b)
    sides = 2 if int(a.get("sides") or 1) > 1 else 1
    layers, thick = int(b.get("layers") or 2), float(b.get("thickness_mm") or 1.6)
    w, h = float(b.get("width_mm") or 0), float(b.get("height_mm") or 0)
    eco = svc["subtypes"]["economic"]["limits"]
    why_not: list[str] = []
    if sides > 1:
        why_not.append("parts on both sides")
    if board_sub == "flex":
        why_not.append("a flex board")
    if layers not in eco["layers"]:
        why_not.append(f"{layers} layers")
    if not (eco["thickness_mm"][0] - 0.01 <= thick <= eco["thickness_mm"][1] + 0.01):
        why_not.append(f"{thick:g} mm thick")
    if min(w, h) < min(eco["board_mm"]["min"]):
        why_not.append("smaller than 10 x 10 mm")
    if b.get("castellated"):
        why_not.append("castellated holes")
    if float(a.get("min_pitch_mm") or 1.0) < float(eco["min_ic_pitch_mm"]):
        why_not.append("a part finer than 0.4 mm pitch")
    if not (eco["quantity"][0] <= qty <= eco["quantity"][1]):
        why_not.append(f"{qty} boards")
    kind = "economic" if not why_not else ("flex_assembly" if board_sub == "flex" else "standard")
    sub = svc["subtypes"][kind]
    src = svc["source"]
    std = svc["subtypes"]["standard"]["price"]
    lines: list[dict] = []
    warnings: list[str] = []
    types, ext = int(a.get("part_types") or 0), int(a.get("extended_types") or 0)
    if kind == "economic":
        p = sub["price"]
        lines += [_line("Setup", p["setup"]["value"], "published", src), _line("Stencil", p["stencil"]["value"], "published", src)]
        if ext:
            lines.append(_line(f"Loading {ext} extended part type(s)", ext * p["feeder_extended"]["value"], "published", src,
                               "basic and preferred parts load free"))
        joint = p["smt_joint"]["value"]
    else:
        two = sides > 1
        lines += [_line(f"Setup, {'both sides' if two else 'one side'}", std["setup_two_sides" if two else "setup_one_side"]["value"], "published", src),
                  _line(f"Stencil, {'both sides' if two else 'one side'}", std["stencil_two_sides" if two else "stencil_one_side"]["value"], "published", src)]
        if types:
            lines.append(_line(f"Loading {types} part type(s)", types * std["feeder"]["value"], "published", src))
        fx = sub["price"] if kind == "flex_assembly" else std
        lines.append(_line(f"{fx['fixtures_for_small_order']} assembly fixture(s){' for a flex board' if kind == 'flex_assembly' else ''}",
                           fx["fixtures_for_small_order"] * fx["fixture_each"]["value"], "published", src))
        lines.append(_line("Packing", std["packing"]["value"], "published", src))
        joint = std["smt_joint"]["value"]
        if min(w, h) < 70:
            warnings.append("boards under 70 x 70 mm are assembled as a panel with rails on Standard PCBA")
        warnings.append("Standard PCBA because of " + ", ".join(why_not))
    if smt:
        lines.append(_line(f"{smt} SMT joints x {qty} boards", smt * qty * joint, "published", src))
    ex = svc["extras"]
    if tht:
        lines.append(_line(f"{tht} through-hole joints x {qty} boards", tht * qty * ex["through_hole_joint"]["value"], "published", src))
        lines.append(_line("Hand-soldering labour", ex["hand_solder_labour"]["value"], "published", src))
    leadless = int(a.get("leadless_types") or 0)
    if leadless:
        lines.append(_line(f"X-ray of {leadless} BGA/QFN/LGA part type(s)", leadless * ex["xray_per_part_type"]["value"], "published", src,
                           "added automatically when the BOM has such parts"))
    if int(a.get("wires") or 0):
        v = ex["wire_soldering"]
        lines.append(_line(f"Soldering {a['wires']} wire end(s) x {qty}", a["wires"] * qty * v["value"], "assumption", v["source"]))
    if w * h / 100 > ex["large_board"]["over_cm2"]:
        lines.append(_line("Large board (over 650 cm2)", ex["large_board"]["value"], "published", src))
    return _item(str(b.get("id") or "main"), f"{b.get('label') or b.get('id') or 'Board'}: {sub['label']}", "JLCPCB", kind,
                 {"sides": sides, "smt_joints": smt, "through_hole_joints": tht, "part_types": types, "extended_types": ext,
                  "quantity": qty}, qty, lines, warnings, sub.get("source") or src)


# --------------------------------------------------------------------------------------------------- parts
TYPICAL = {"compute_module": 55.0, "cellular_module": 28.0, "display_large": 45.0, "display_medium": 14.0, "display_small": 4.5,
           "battery_large": 22.0, "battery_medium": 6.0, "battery_small": 2.5, "camera": 6.0, "speaker": 1.2, "microphone": 0.6,
           "haptic": 0.9, "motor": 1.5, "antenna": 0.8, "cable": 0.8, "strap": 2.5, "fastener": 0.03, "radio_module": 3.5,
           "soc": 12.0, "memory": 6.0, "mcu": 2.5, "sensor": 1.5, "connector": 0.3, "switch": 0.12, "led": 0.05,
           "passive": 0.01, "discrete": 0.04, "ic": 0.6, "other": 2.0}
WORDS = [("compute_module", ("compute module", "cm4", "cm5", "system on module", "jetson")), ("cellular_module", ("lte", "cellular", "modem")),
         ("display_medium", ("touchscreen", "lcd", "display", "screen", "oled", "amoled", "e-ink")),
         ("battery_medium", ("battery", "lipo", "li-ion", "li-po", "pouch")), ("camera", ("camera", "image sensor")),
         ("speaker", ("speaker", "earpiece", "buzzer")), ("microphone", ("microphone",)), ("haptic", ("haptic", "vibration", "lra", "erm")),
         ("motor", ("motor", "servo")), ("antenna", ("antenna",)), ("cable", ("cable", "ffc", "fpc", "harness")),
         ("strap", ("strap", "band", "lanyard", "chain")), ("fastener", ("screw", "nut", "magnet", "spring", "gasket", "o-ring", "standoff")),
         ("radio_module", ("esp32", "nrf52", "ble module", "wifi module", "bluetooth module")), ("soc", ("soc", "processor")),
         ("memory", ("lpddr", "emmc", "flash")), ("mcu", ("mcu", "microcontroller", "stm32", "rp2040")),
         ("sensor", ("sensor", "imu", "accelerometer", "gyro", "ppg", "gnss", "gps")), ("connector", ("connector", "usb", "socket", "header", "jack")),
         ("switch", ("button", "switch", "encoder", "crown")), ("led", ("led",))]


def classify(text: str) -> str:
    low = f" {text.lower()} "
    for name, words in WORDS:
        if any(w in low for w in words):
            if name == "battery_medium":
                m = re.search(r"(\d+)\s*mah", low)
                if m:
                    return "battery_small" if int(m.group(1)) < 500 else "battery_large" if int(m.group(1)) > 3000 else name
            if name == "display_medium":
                m = re.search(r"(\d+(?:\.\d+)?)\s*(?:inch|\")", low)
                if m:
                    return "display_small" if float(m.group(1)) <= 2 else "display_large" if float(m.group(1)) > 5.5 else name
            return name
    return "other"


def _break(tiers: list[dict] | None, n: int, fallback: float | None) -> float | None:
    best = None
    for t in sorted(tiers or [], key=lambda t: t.get("from", 1)):
        if n >= int(t.get("from") or 1) or best is None:
            best = float(t.get("price") or 0)
    return best if best else fallback


def price_parts(b: dict, qty: int = QUANTITY, lookup=None) -> dict | None:
    """One item per board: a line for every bill-of-materials row. `lookup(lcsc) -> {found, unit, tiers, library,
    stock, mpn}` reads the parts catalogue; without it (or for a part it does not know) a typical price is used."""
    bom = b.get("bom") or []
    if not bom:
        return None
    lines, warnings = [], []
    src = "https://jlcpcb.com/parts"
    for row in bom:
        per_board = int(row.get("qty") or len(row.get("refs") or []) or 1)
        n = per_board * qty
        what = f"{row.get('value') or row.get('comment') or '?'} ({', '.join((row.get('refs') or [])[:4])}{'...' if len(row.get('refs') or []) > 4 else ''})"
        unit, basis, note = row.get("unit_price"), "agent" if row.get("unit_price") else "", str(row.get("source") or "")
        info = None
        code = str(row.get("lcsc") or "").upper()
        if unit is None and code and lookup is not None:
            try:
                info = lookup(code)
            except Exception:  # noqa: BLE001 - the catalogue is a help, not a requirement
                info = None
            if info and info.get("found"):
                unit, basis = _break(info.get("tiers"), n, info.get("unit")), "live"
                note = f"{code} {info.get('mpn') or ''}".strip()
                if info.get("stock") is not None and int(info["stock"]) < n:
                    warnings.append(f"{code} ({what}): {info['stock']} in stock, {n} needed")
        if unit is None:
            cls = classify(f"{row.get('value', '')} {row.get('comment', '')} {row.get('footprint', '')}")
            if cls == "other":  # nothing in the words: go by the reference letter
                ref = (row.get("refs") or [""])[0] or ""
                cls = next((c for pre, c in (("SW", "switch"), ("FB", "passive"), ("LED", "led"), ("R", "passive"), ("C", "passive"),
                                             ("L", "passive"), ("D", "discrete"), ("Q", "discrete"), ("U", "ic"), ("J", "connector"),
                                             ("P", "connector"), ("Y", "discrete"), ("X", "discrete")) if ref.upper().startswith(pre)), "other")
            unit, basis = TYPICAL[cls], "assumption"
            why = ("no LCSC number" if not code else f"{code}: catalogue not consulted" if lookup is None
                   else f"{code}: the parts catalogue could not be reached" if (info or {}).get("unreachable") else f"{code}: not found in the catalogue")
            note = f"{why}; typical price of a {cls.replace('_', ' ')}"
            warnings.append(f"{what}: {note}")
        lines.append(_line(f"{n} x {what}", float(unit) * n, basis, src if basis == "live" else str(row.get("source") or ""), note))
    return _item(str(b.get("id") or "main"), f"{b.get('label') or b.get('id') or 'Board'}: {len(bom)} BOM lines", "LCSC", "bom",
                 {"bom_lines": len(bom), "parts_per_board": sum(int(r.get('qty') or len(r.get('refs') or []) or 1) for r in bom),
                  "quantity": qty}, qty, lines, warnings[:12], src)


# ------------------------------------------------------------------------------------------- mechanical parts
PROCESS = {  # what a design calls the process -> (service, subtype)
    "fdm": ("printing", "fdm"), "3d_print": ("printing", "fdm"), "pla": ("printing", "fdm"), "petg": ("printing", "fdm"), "tpu": ("printing", "fdm"),
    "sla": ("printing", "sla"), "resin": ("printing", "sla"), "3d_print_resin": ("printing", "sla"),
    "mjf": ("printing", "mjf"), "nylon": ("printing", "mjf"), "3d_print_nylon": ("printing", "mjf"),
    "sls": ("printing", "sls"), "wjp": ("printing", "wjp"), "full_colour": ("printing", "wjp"),
    "slm": ("printing", "slm"), "metal_print": ("printing", "slm"), "binder_jetting": ("printing", "binder_jetting"),
    "cnc": ("cnc", "milling_3_axis"), "cnc_3_axis": ("cnc", "milling_3_axis"), "milling": ("cnc", "milling_3_axis"),
    "cnc_aluminium": ("cnc", "milling_3_axis"), "cnc_aluminum": ("cnc", "milling_3_axis"), "cnc_plastic": ("cnc", "milling_3_axis"),
    "cnc_5_axis": ("cnc", "milling_5_axis"), "5_axis": ("cnc", "milling_5_axis"), "turning": ("cnc", "turning"),
    "cnc_turning": ("cnc", "turning"), "lathe": ("cnc", "turning"), "edm": ("cnc", "edm"),
    "sheet_metal": ("sheet_metal", "bent"), "sheet": ("sheet_metal", "bent"), "laser_cut": ("sheet_metal", "laser_cut"),
    "welded": ("sheet_metal", "welded"),
}
NOT_JLC = {"injection": "injection_moulding", "injection_moulding": "injection_moulding", "injection_molding": "injection_moulding",
           "silicone": "silicone_moulding", "cast": "silicone_moulding", "die_casting": "die_casting"}
CNC_MATERIAL = [("7075", "aluminium_7075"), ("6061", "aluminium_6061"), ("alumin", "aluminium_6061"), ("304", "stainless_304"),
                ("stainless", "stainless_304"), ("steel", "steel_45"), ("brass", "brass_h59"), ("copper", "copper_t2"), ("pom", "pom"),
                ("delrin", "pom"), ("polycarbonate", "pc"), ("pc", "pc"), ("abs", "abs"), ("pmma", "pmma"), ("acrylic", "pmma"),
                ("nylon", "nylon_pa6"), ("pa6", "nylon_pa6"), ("fr4", "fr4"), ("bakelite", "bakelite")]
SHEET_MATERIAL = [("5052", "aluminium_5052"), ("alumin", "aluminium_5052"), ("304", "stainless_304"), ("201", "stainless_201"),
                  ("stainless", "stainless_304"), ("galvan", "galvanized_steel"), ("cold", "cold_rolled_steel"), ("steel", "cold_rolled_steel")]
FINISH_WORDS = [("hardcoat", "hardcoat_anodizing"), ("hard anod", "hardcoat_anodizing"), ("conductive", "conductive_anodizing"),
                ("anodi", "anodizing"), ("bead", "bead_blasting"), ("sandblast", "sandblasting"), ("blast", "bead_blasting"),
                ("brush", "brushing"), ("powder", "powder_coating"), ("mirror", "mirror_polishing"), ("vapor", "vapor_polishing"),
                ("vapour", "vapor_polishing"), ("polish", "polishing"), ("paint", "spray_painting"), ("dye", "dyeing"),
                ("sand", "sanding"), ("laser", "laser_marking"), ("engrav", "laser_marking"), ("silkscreen", "silkscreen"),
                ("black oxide", "blackening"), ("blacken", "blackening"), ("passivat", "passivation"), ("uv print", "uv_printing")]


def _pick(text: str, table: list[tuple[str, str]], default: str) -> str:
    low = (text or "").lower()
    return next((v for k, v in table if k in low), default)


def _finishes(text: str) -> list[str]:
    low, out = (text or "").lower(), []
    for word, name in FINISH_WORDS:
        if word in low and name not in out and not (name == "sanding" and "sandblasting" in out) \
                and not (name == "polishing" and any(x.endswith("_polishing") for x in out)) \
                and not (name == "anodizing" and any(x.endswith("_anodizing") for x in out)):
            out.append(name)
    return out


def price_mech(part: dict, qty: int = QUANTITY) -> dict:
    """One enclosure or mechanical part: `qty` sets of `part['qty']` copies each."""
    proc = str(part.get("process") or "fdm").lower().replace("-", "_").replace(" ", "_")
    warnings: list[str] = []
    if proc in NOT_JLC:
        no = capabilities()["not_offered"][NOT_JLC[proc]]
        warnings.append(f"{no['label']} is not a JLC service ({no['who']}). Priced here as an MJF nylon print for {qty} units")
        proc = "mjf"
    service, sub_id = PROCESS.get(proc, ("printing", "fdm"))
    if proc not in PROCESS:
        warnings.append(f"unknown process \"{proc}\": priced as an FDM print")
    svc = _svc(service)
    sub = svc["subtypes"][sub_id]
    n = max(1, int(part.get("qty") or 1)) * qty
    vol = float(part.get("volume_cm3") or 0)
    bbox = [float(x) for x in (part.get("bbox_mm") or [])]
    material, finish_text = str(part.get("material") or ""), str(part.get("finish") or "")
    lim = sub.get("limits") or {}
    if bbox and lim.get("max_mm") and not _fits(bbox, lim["max_mm"]):
        warnings.append(f"{'x'.join(f'{d:.0f}' for d in bbox)} mm is larger than this process builds ({'x'.join(str(d) for d in lim['max_mm'])} mm)")
    if bbox and lim.get("min_mm") and not _fits(lim["min_mm"], bbox):
        warnings.append(f"smaller than the minimum part for this process ({'x'.join(str(d) for d in lim['min_mm'])} mm)")
    wall = float(part.get("min_wall_mm") or 0)
    min_wall = float(lim.get("min_wall_mm") or lim.get("min_wall_metal_mm") or 0)
    if wall and min_wall and wall < min_wall - 1e-6:
        warnings.append(f"thinnest wall {wall:g} mm is under this process's {min_wall:g} mm")
    lines: list[dict] = []
    src = sub.get("source") or svc.get("source", "")
    spec: dict[str, Any] = {"process": sub["label"], "copies": n, "volume_cm3": round(vol, 2), "bbox_mm": [round(x, 1) for x in bbox]}
    if service == "printing":
        p = sub["price"]
        density = float((p.get("material_density") or {}).get(material) or sub.get("density_g_cm3") or 1.1)
        factor = next((float(f) for k, f in (p.get("material_factor") or {}).items() if k.lower() in material.lower()), 1.0)
        mass = vol * density
        floor = float(p.get("min_per_part") or svc["min_per_part"]["value"])
        # the floor is JLC3DP's minimum per part: a quantity discount never takes a part below it
        unit = max(floor, mass * float(p["per_gram"]) * factor * n ** float(svc.get("quantity_discount_exponent") or 0))
        total = unit * n
        mat = material or (sub.get("materials") or ["-"])[0]
        lines.append(_line(f"{n} x {mass:.1f} g of {mat} at ${float(p['per_gram']) * factor:.3f} per gram", total, p.get("basis", "assumption"),
                           p.get("source", ""), p.get("note", "")))
        spec.update(material=mat, mass_g=round(mass, 1))
        fin = svc.get("finishes") or {}
        for f in _finishes(finish_text):
            row = fin.get(f)
            if not row:
                warnings.append(f"finish \"{f.replace('_', ' ')}\" is not one JLC3DP lists for printed parts")
                continue
            amount = total * (float(row["factor"]) - 1) if row.get("factor") else float(row.get("per_part") or 0) * n
            lines.append(_line(f.replace("_", " ").capitalize(), amount, "assumption", row.get("source", "")))
        if int(part.get("inserts") or 0):
            ins = fin["threaded_insert"]
            lines.append(_line(f"{part['inserts']} threaded insert(s) x {n}", int(part["inserts"]) * n * float(ins["each"]), "assumption",
                               ins["source"], ins.get("note", "")))
    elif service == "cnc":
        key = _pick(material, CNC_MATERIAL, "aluminium_6061")
        if any(w in material.lower() for w in svc.get("not_offered_materials", []) if w):
            warnings.append(f"JLCCNC does not list {material}; priced as {svc['materials'][key]['label']}")
        m = svc["materials"][key]
        p = sub["price"]
        stock = math.prod(d + 3.0 for d in bbox) / 1000.0 if len(bbox) == 3 else vol * 2.5
        removed = max(0.0, stock - vol)
        unit = max(float(svc["min_per_part"]), stock * float(m["per_cm3"]) + removed * float(p["machine_rate_per_cm3_removed"]) * float(m.get("machining_factor", 1.0)))
        lines.append(_line("Setup and programming", float(p["setup"]), "assumption", p.get("source", "")))
        lines.append(_line(f"{n} x machining from a {stock:.1f} cm3 block of {m['label']}", unit * n * n ** float(svc["quantity_discount_exponent"]),
                           "assumption", p.get("source", "")))
        spec.update(material=m["label"], mass_g=round(vol * float(m["density"]), 1))
        fin = svc.get("finishes") or {}
        for f in _finishes(finish_text):
            f = {"sandblasting": "bead_blasting", "polishing": "mirror_polishing"}.get(f, f)
            if f in svc.get("not_offered_finishes", []):
                warnings.append(f"JLCCNC does not offer {f.replace('_', ' ')} on machined parts")
                continue
            row = fin.get(f)
            if not row:
                continue
            if row.get("applies_to") and key not in row["applies_to"]:
                warnings.append(f"{f.replace('_', ' ')} is not offered on {m['label']}")
                continue
            lines.append(_line(f.replace("_", " ").capitalize(), float(row.get("per_order") or 0) + float(row.get("per_part") or 0) * n, "assumption",
                               "no published price"))
    else:  # sheet metal
        key = _pick(material, SHEET_MATERIAL, "aluminium_5052")
        m = svc["materials"][key]
        p = sub["price"]
        offered = svc["subtypes"]["laser_cut"]["limits"]["thickness_mm"]
        want = float(part.get("thickness_mm") or (min(bbox) if bbox else 1.0))
        t = min(offered, key=lambda x: abs(x - want))
        if part.get("thickness_mm") and abs(t - want) > 0.05:
            warnings.append(f"{want:g} mm sheet is not stocked; nearest is {t:g} mm")
        area = vol * 1000.0 / max(t, 0.1) / 100.0  # cm2 of sheet in the part
        bends = int(part.get("bends") or (4 if sub_id != "laser_cut" else 0))
        unit = max(float(svc["min_per_part"]), area * t * float(p["per_cm2_per_mm"]) * float(m["factor"]) + bends * float(p.get("per_bend") or 0)
                   + int(part.get("joints") or 0) * float(p.get("per_joint") or 0))
        lines.append(_line("Setup and programming", float(p["setup"]), "assumption", p.get("source", "")))
        lines.append(_line(f"{n} x {area:.0f} cm2 of {t:g} mm {m['label']}" + (f", {bends} bends" if bends else ""),
                           unit * n * n ** float(svc["quantity_discount_exponent"]), "assumption", p.get("source", "")))
        spec.update(material=m["label"], thickness_mm=t, bends=bends, mass_g=round(vol * float(m["density"]), 1))
        if bbox and max(bbox) > float(sub["limits"].get("max_length_mm", 800)):
            warnings.append(f"{max(bbox):.0f} mm is longer than JLCCNC's {sub['limits']['max_length_mm']} mm sheet-metal limit")
        fin = svc.get("finishes") or {}
        for f in _finishes(finish_text):
            row = fin.get(f)
            if not row:
                continue
            if f not in (m.get("finishes") or []) and f not in ("silkscreen", "laser_marking"):
                warnings.append(f"{f.replace('_', ' ')} is not offered on {m['label']}")
                continue
            lines.append(_line(f.replace("_", " ").capitalize(), float(row.get("per_order") or 0) + float(row.get("per_part") or 0) * n, "assumption",
                               "no published price"))
    item = _item(str(part.get("id")), f"{part.get('label') or part.get('id')}: {sub['label']}", svc["vendor"], sub_id, spec, n, lines, warnings, src)
    item["category"] = service
    return item


def price_purchased(part: dict, qty: int = QUANTITY, lookup=None) -> dict:
    n = max(1, int(part.get("qty") or 1)) * qty
    text = f"{part.get('description', '')} {part.get('mpn', '')} {part.get('id', '')}"
    unit, basis, src, note = part.get("unit_price"), "agent", str(part.get("source") or ""), str(part.get("where") or "")
    code = str(part.get("lcsc") or "").upper()
    if unit is None and code and lookup is not None:
        try:
            info = lookup(code)
        except Exception:  # noqa: BLE001
            info = None
        if info and info.get("found"):
            unit, basis, src, note = _break(info.get("tiers"), n, info.get("unit")), "live", "https://jlcpcb.com/parts", code
    warnings = []
    if unit is None:
        cls = classify(text)
        unit, basis, src = TYPICAL[cls], "assumption", ""
        note = f"typical price of a {cls.replace('_', ' ')}; not sold by JLC unless it has an LCSC number"
        warnings.append(f"no verified price: {note}")
    return _item(str(part.get("id")), str(part.get("description") or part.get("id")), part.get("vendor") or ("LCSC" if code else "another supplier"),
                 part.get("kind") or classify(text), {"mpn": part.get("mpn") or "", "copies": n}, n,
                 [_line(f"{n} x {part.get('mpn') or part.get('description') or part.get('id')}", float(unit) * n, basis, src, note)], warnings, src)


def price_shipping(mass_kg: float, parcels: int = 1, override: dict | None = None) -> dict:
    if override and override.get("amount") is not None:
        return _item("shipping", "Shipping", "JLC", "express", {"parcels": parcels},
                     1, [_line("Shipping", float(override["amount"]), "agent", str(override.get("source") or ""), str(override.get("note") or ""))], [], "")
    p = _svc("shipping")["subtypes"]["express"]["price"]
    per = float(p["base"]) + float(p["per_kg"]) * max(0.5, mass_kg / max(parcels, 1))
    return _item("shipping", "Express shipping", "JLC", "express", {"parcels": parcels, "mass_kg": round(mass_kg, 2)}, 1,
                 [_line(f"{parcels} express parcel(s), {mass_kg:.1f} kg in all", per * parcels, "assumption",
                        "no published rate; the checkout calculator gives the real one",
                        "each JLC site (boards, printed parts, machined parts) ships its own parcel")], [], _svc("shipping")["source"])


# --------------------------------------------------------------------------------------------------- the quote
def _item(item_id: str, label: str, vendor: str, subtype: str, spec: dict, quantity: int, lines: list[dict], warnings: list[str],
          source: str) -> dict:
    total = _money(sum(x["amount"] for x in lines))
    bases = {x["basis"] for x in lines if x["amount"]}
    conf = "low" if "assumption" in bases else "high" if bases <= {"published", "live"} else "medium"
    return {"id": item_id, "label": label, "vendor": vendor, "subtype": subtype, "spec": spec, "quantity": quantity, "lines": lines,
            "total": total, "confidence": conf, "warnings": warnings, "source": source}


def estimate(f: dict, qty: int = QUANTITY, lookup=None) -> dict:
    """The quote for `qty` units of the design described by `f` (see `facts`)."""
    cats: dict[str, list[dict]] = {k: [] for k, _ in CATEGORIES}
    for b in f.get("boards") or []:
        cats["pcb"].append(price_board(b, qty))
        a = price_assembly(b, qty)
        if a:
            cats["pcba"].append(a)
        p = price_parts(b, qty, lookup)
        if p:
            cats["parts"].append(p)
    mass_g = 0.0
    for part in f.get("mech") or []:
        item = price_mech(part, qty)
        over = (f.get("line_prices") or {}).get(f"{item['category']}/{item['id']}")
        if over:
            item["lines"] = [_line(f"{item['quantity']} parts, price found by the review", float(over["amount"]), "agent", str(over.get("source") or ""), str(over.get("note") or ""))]
            item["total"], item["confidence"] = _money(over["amount"]), "medium"
        cats[item.pop("category")].append(item)
        mass_g += float(item["spec"].get("mass_g") or 0) * item["quantity"]
    for part in f.get("purchased") or []:
        cats["purchased"].append(price_purchased(part, qty, lookup))
    for c in f.get("cables") or []:
        cats["purchased"].append(price_purchased({"id": c.get("id"), "description": c.get("description") or f"{c.get('kind', 'cable')} cable, {c.get('pins', '?')} pins, {c.get('length_mm', '?')} mm",
                                                 "kind": "cable", "unit_price": c.get("unit_price"), "source": c.get("source"), "where": c.get("where"),
                                                 "vendor": "another supplier"}, qty, lookup))
    for b in f.get("boards") or []:
        mass_g += float(b.get("width_mm") or 0) * float(b.get("height_mm") or 0) * float(b.get("thickness_mm") or 1.6) * 0.0022 * qty * 1.6
    parcels = sum(1 for k in ("pcb", "printing") if cats[k]) + (1 if cats["cnc"] or cats["sheet_metal"] else 0)
    cats["shipping"].append(price_shipping(float(f.get("mass_kg") or mass_g / 1000.0), max(parcels, 1), f.get("shipping")))
    categories = []
    for key, label in CATEGORIES:
        if cats[key]:
            categories.append({"id": key, "label": label, "total": _money(sum(i["total"] for i in cats[key])), "items": cats[key]})
    total = _money(sum(c["total"] for c in categories))
    low = high = 0.0
    by_basis: dict[str, float] = {}
    for c in categories:
        for i in c["items"]:
            for ln in i["lines"]:
                e = ERROR.get(ln["basis"], 0.5)
                low, high = low + ln["amount"] * (1 - e), high + ln["amount"] * (1 + e)
                by_basis[ln["basis"]] = _money(by_basis.get(ln["basis"], 0) + ln["amount"])
    no = capabilities()["not_offered"]
    you_do = [no["final_assembly"], no["firmware"], no["certification"]]
    if f.get("cables"):
        you_do.insert(1, no["cable_harness"])
    return {"schema": SCHEMA, "quantity": qty, "currency": capabilities()["currency"], "product": f.get("product") or "",
            "total": total, "per_unit": _money(total / qty), "likely_range": [_money(low), _money(high)],
            "by_basis": by_basis, "categories": categories,
            "not_done_by_jlc": [{"label": x["label"], "who": x["who"]} for x in you_do] + list(f.get("not_jlc") or []),
            "warnings": [f"{c['label']} / {i['label']}: {w}" for c in categories for i in c["items"] for w in i["warnings"]],
            "risks": list(f.get("risks") or []), "notes": list(f.get("notes") or []),
            "assumptions": [
                f"Priced for {qty} units, JLCPCB's minimum board order.",
                "Prices marked \"published\" are printed on a JLC page; \"live\" were read from the parts catalogue when this was made; "
                "\"assumption\" are ours, because JLC gives that price only in its quote tool; \"agent\" were found and cited by the review.",
                "Not included: import duty and tax, firmware, certification, packaging, and putting the product together.",
                "This is an estimate, not a quote. The first real JLC quote should be compared with it line by line."],
            "basis": "model+review" if f.get("reviewed") else "model", "capabilities_retrieved": capabilities()["retrieved"],
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


# ------------------------------------------------------------------------------------------- reading the design
def _read_bom(path: Path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            keys = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            refs = [x.strip() for x in re.split(r"[,\s]+", keys.get("designator", "")) if x.strip()]
            lcsc = next((v for k, v in keys.items() if "lcsc" in k or "jlcpcb part" in k), "")
            if refs:
                rows.append({"value": keys.get("comment", ""), "refs": refs, "qty": len(refs), "footprint": keys.get("footprint", ""),
                             "lcsc": lcsc.upper()})
    return rows


LEADLESS = re.compile(r"BGA|QFN|DFN|LGA|WLCSP|SON", re.I)


def facts(workspace: Path) -> dict:
    """Everything about the finished design that decides what it costs to make. Reads `rea/spec.yaml`, the KiCad boards,
    the fab package (`fab/*-bom.csv`, `fab/mech/manifest.csv`) and the enclosure meshes."""
    from . import kicad
    from .spec import load_spec

    ws = Path(workspace)
    spec = load_spec(ws)
    projects = kicad.find_projects(ws, spec.product.slug, [b.id for b in spec.sub_boards])
    out: dict[str, Any] = {"product": spec.product.name, "boards": [], "mech": [], "purchased": [], "cables": []}
    for bid, bs, layers in spec.boards():
        proj = projects.get(bid)
        b: dict[str, Any] = {"id": bid, "label": "Main board" if bid == "main" else f"Board {bid}", "width_mm": bs.width_mm,
                             "height_mm": bs.height_mm, "layers": layers, "thickness_mm": spec.fab.thickness_mm, "material": "fr4"}
        if proj is not None and proj.pcb.exists():
            board = kicad.load_board(proj.pcb)
            if board.size[0] > 0:
                b["width_mm"], b["height_mm"] = round(board.size[0], 2), round(board.size[1], 2)
            b["layers"] = len(board.copper_layers) or layers
            b["thickness_mm"] = board.thickness or b["thickness_mm"]
            if board.track_widths:
                b["min_track_mm"] = round(min(board.track_widths), 3)
            # laser-size drills, or any blind / buried / micro via (tau-zero's mechanical blind holes were quoted as
            # plain FR-4: v185)
            b["hdi"] = any(drill and drill < 0.15 for _d, drill in board.via_sizes) or board.partial_vias > 0
            placed = [fp for fp in board.footprints if not fp.dnp and fp.mount in ("smd", "tht") and not fp.ref.startswith(("H", "MH", "FID", "TP", "REF"))]
            smd, tht = [fp for fp in placed if fp.mount == "smd"], [fp for fp in placed if fp.mount == "tht"]
            b["assembly"] = {"sides": len({fp.side for fp in smd}) or 1, "smt_parts": len(smd), "smt_joints": sum(fp.pads for fp in smd),
                             "tht_parts": len(tht), "tht_joints": sum(fp.pads for fp in tht),
                             "leadless_types": len({fp.lib_id for fp in smd if LEADLESS.search(fp.lib_id)})}
        bom = next(iter(sorted((ws / "fab").glob(f"*{'' if bid == 'main' else '-' + bid}-bom.csv"))), None) if (ws / "fab").is_dir() else None
        if bom is not None:
            b["bom"] = _read_bom(bom)
            b.setdefault("assembly", {})["part_types"] = len(b["bom"])
        out["boards"].append(b)
    man = ws / "fab" / "mech" / "manifest.csv"
    by_id = {p.id: p for p in spec.enclosure.parts}
    if man.exists():
        with open(man, newline="") as fh:
            for r in csv.DictReader(fh):
                if (r.get("process") or "") == "purchased":
                    continue
                ep = by_id.get(r.get("part") or "")
                try:
                    bbox = [float(x) for x in re.split(r"[x×]", r.get("bbox_mm") or "")]
                except ValueError:
                    bbox = []
                out["mech"].append({"id": r.get("part"), "label": (ep.description if ep and ep.description else r.get("part")),
                                    "process": r.get("process") or spec.enclosure.process, "material": r.get("material") or "",
                                    "finish": r.get("finish") or "", "qty": int(float(r.get("qty") or 1)),
                                    "volume_cm3": float(r.get("volume_cm3") or 0), "bbox_mm": bbox})
    else:
        import trimesh

        for ep in spec.enclosure.parts:
            src = ws / ep.file
            if not src.exists():
                continue
            m = trimesh.load(src, force="mesh")
            out["mech"].append({"id": ep.id, "label": ep.description or ep.id, "process": ep.process or spec.enclosure.process,
                                "material": ep.material or "", "finish": ep.finish, "qty": ep.qty,
                                "volume_cm3": abs(float(m.volume)) / 1000.0, "bbox_mm": [float(x) for x in m.extents]})
    for pp in spec.purchased:
        out["purchased"].append({"id": pp.id, "description": pp.description, "mpn": pp.mpn, "lcsc": pp.lcsc or "", "qty": 1,
                                 "url": pp.url or ""})
    for c in getattr(spec, "cables", []) or []:
        if c.kind == "direct":
            continue
        out["cables"].append({"id": c.id, "kind": c.kind, "pins": c.pins, "pitch_mm": c.pitch_mm, "length_mm": c.length_mm})
    return out


def digest(f: dict) -> str:
    return hashlib.sha256(json.dumps(f, sort_keys=True, default=str).encode()).hexdigest()[:16]


def catalogue_lookup(code: str) -> dict:
    """`lookup` for `estimate`, backed by the JLCPCB parts catalogue (cached by `lcsc.lookup`)."""
    from . import lcsc

    info = lcsc.lookup(code)
    return {"found": info.found, "unreachable": (not info.found) and info.source == "network", "unit": info.price_1, "tiers": getattr(info, "tiers", None) or [], "library": info.library,
            "stock": info.stock, "mpn": info.mpn}


# ----------------------------------------------------------------------------------------------- the review
def apply_review(f: dict, review: dict | None) -> tuple[dict, list[str]]:
    """Fold the agent's review into the facts. Returns (facts, problems): anything in the review that names a part the
    design does not have, or a price without a source, is reported and left out."""
    if not review:
        return f, []
    out = json.loads(json.dumps(f, default=str))
    problems: list[str] = []

    def patch(kind: str, key: str, allowed: tuple[str, ...]) -> None:
        rows = {str(x.get("id")): x for x in out.get(kind) or []}
        for pid, change in (review.get(key) or {}).items():
            if str(pid) not in rows:
                problems.append(f"{key}: the design has no \"{pid}\"")
                continue
            if "unit_price" in (change or {}) and not str((change or {}).get("source") or "").startswith("http"):
                problems.append(f"{key}/{pid}: a price needs a source URL; left as it was")
                change = {k: v for k, v in change.items() if k != "unit_price"}
            rows[str(pid)].update({k: v for k, v in (change or {}).items() if k in allowed})

    patch("mech", "mech", ("process", "material", "finish", "inserts", "bends", "joints", "thickness_mm", "min_wall_mm", "label"))
    patch("boards", "boards", ("finish", "material", "hdi", "castellated", "stiffeners", "impedance", "thickness_mm"))
    patch("purchased", "purchased", ("unit_price", "source", "where", "lcsc", "vendor", "qty", "mpn"))
    patch("cables", "cables", ("unit_price", "source", "where", "description"))
    prices = {}
    for row in review.get("line_prices") or []:
        if not str(row.get("source") or "").startswith("http") or row.get("amount") is None:
            problems.append(f"line_prices/{row.get('item')}: needs an amount and a source URL; left out")
            continue
        prices[str(row.get("item"))] = row
    out["line_prices"] = prices
    ship = review.get("shipping") or {}
    if ship.get("amount") is not None:
        out["shipping"] = ship
    out["not_jlc"] = [{"label": str(x.get("label")), "who": str(x.get("who") or "another supplier")} for x in review.get("not_jlc") or [] if x.get("label")]
    out["risks"] = [str(x) for x in review.get("risks") or []]
    out["notes"] = [str(x) for x in review.get("notes") or []]
    out["reviewed"] = True
    return out, problems


def validate(q: dict) -> list[str]:
    """Problems that make a quote unfit to show: wrong shape, sums that do not add up, a line with no basis."""
    errs: list[str] = []
    if q.get("schema") != SCHEMA:
        errs.append(f"schema is {q.get('schema')}, expected {SCHEMA}")
    if q.get("quantity") != QUANTITY:
        errs.append(f"quantity is {q.get('quantity')}; a quote is for {QUANTITY}")
    total = 0.0
    for c in q.get("categories") or []:
        ct = 0.0
        for i in c.get("items") or []:
            if not i.get("lines"):
                errs.append(f"{c.get('id')}/{i.get('id')}: no lines")
            it = sum(float(x.get("amount") or 0) for x in i.get("lines") or [])
            if abs(it - float(i.get("total") or 0)) > 0.02:
                errs.append(f"{c.get('id')}/{i.get('id')}: lines add to {it:.2f}, total says {i.get('total')}")
            for x in i.get("lines") or []:
                if x.get("basis") not in ERROR:
                    errs.append(f"{c.get('id')}/{i.get('id')}: line \"{x.get('label')}\" has no basis")
                if float(x.get("amount") or 0) < 0:
                    errs.append(f"{c.get('id')}/{i.get('id')}: negative amount")
            ct += float(i.get("total") or 0)
        if abs(ct - float(c.get("total") or 0)) > 0.05:
            errs.append(f"{c.get('id')}: items add to {ct:.2f}, total says {c.get('total')}")
        total += float(c.get("total") or 0)
    if abs(total - float(q.get("total") or 0)) > 0.05:
        errs.append(f"categories add to {total:.2f}, total says {q.get('total')}")
    if not q.get("categories"):
        errs.append("nothing was priced")
    return errs


def markdown(q: dict) -> str:
    lo, hi = q["likely_range"]
    out = [f"# Manufacturing estimate: {q.get('product') or 'this design'}", "",
           f"**${q['total']:,.2f} for {q['quantity']} units (${q['per_unit']:,.2f} each).** A real quote is likely between "
           f"${lo:,.0f} and ${hi:,.0f}.", "",
           "| | Amount |", "|---|---:|"]
    out += [f"| {c['label']} | ${c['total']:,.2f} |" for c in q["categories"]]
    out += [f"| **Total for {q['quantity']}** | **${q['total']:,.2f}** |", ""]
    share = ", ".join(f"${v:,.2f} {k}" for k, v in sorted(q.get("by_basis", {}).items(), key=lambda kv: -kv[1]))
    out += [f"Where the numbers come from: {share}.", ""]
    for c in q["categories"]:
        out += [f"## {c['label']}: ${c['total']:,.2f}", ""]
        for i in c["items"]:
            out += [f"### {i['label']} ({i['vendor']}): ${i['total']:,.2f}", "",
                    ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in i["spec"].items() if v not in ("", None, [])), "",
                    "| Line | Amount | Basis | Note |", "|---|---:|---|---|"]
            out += [f"| {x['label']} | ${x['amount']:,.2f} | {x['basis']} | {(x.get('note') or x.get('source') or '')[:160]} |" for x in i["lines"]]
            out += [""] + [f"- Warning: {w}" for w in i["warnings"]] + ([""] if i["warnings"] else [])
    out += ["## Not done by JLC", ""] + [f"- {x['label']}: {x['who']}" for x in q["not_done_by_jlc"]] + [""]
    if q.get("risks"):
        out += ["## Risks", ""] + [f"- {x}" for x in q["risks"]] + [""]
    if q.get("notes"):
        out += ["## Notes from the review", ""] + [f"- {x}" for x in q["notes"]] + [""]
    out += ["## How to read this", ""] + [f"- {x}" for x in q["assumptions"]] + [""]
    return "\n".join(out)


def build(workspace: Path, review: dict | None = None, lookup=catalogue_lookup, write: bool = True) -> dict:
    """Read the design, fold in a review if there is one (`rea/quote-review.yaml`), price it, check it, write
    `fab/quote.json` and `fab/QUOTE.md`."""
    ws = Path(workspace)
    f = facts(ws)
    base_digest = digest(f)
    if review is None and (ws / REVIEW).exists():
        review = yaml.safe_load((ws / REVIEW).read_text()) or {}
    f2, problems = apply_review(f, review if isinstance(review, dict) else None)
    q = estimate(f2, QUANTITY, lookup)
    q["design_digest"] = base_digest
    q["review_problems"] = problems
    errs = validate(q)
    if errs:
        raise ValueError("the quote does not add up: " + "; ".join(errs[:6]))
    if write:
        (ws / "fab").mkdir(exist_ok=True)
        (ws / OUT_JSON).write_text(json.dumps(q, indent=1))
        (ws / OUT_MD).write_text(markdown(q))
    return q


# ------------------------------------------------------------------------------------------------ benchmark
def benchmark() -> dict:
    """Price every case in data/jlc/quote_benchmark.yaml. Each case names the capability subtype it exercises; the
    result says which subtypes of the capability file no case covers, and which cases fall outside their range."""
    cases = yaml.safe_load((DATA / "quote_benchmark.yaml").read_text())["cases"]
    rows, covered = [], set()
    for c in cases:
        q = estimate(c["facts"], QUANTITY, None)
        errs = validate(q)
        got = {f"{cat['id']}/{i['subtype']}" for cat in q["categories"] for i in cat["items"]}
        target = c.get("measure") or "total"
        value = q["total"] if target == "total" else next((cat["total"] for cat in q["categories"] if cat["id"] == target), 0.0)
        lo, hi = c["expect"]
        missing = [s for s in c["covers"] if s not in got]
        warned = all(any(w.lower() in x.lower() for x in q["warnings"]) for w in c.get("warns") or [])
        ok = lo <= value <= hi and not errs and not missing and warned
        covered.update(s for s in c["covers"] if s in got)
        rows.append({"id": c["id"], "covers": c["covers"], "value": value, "expect": [lo, hi], "ok": ok, "errors": errs,
                     "missing": missing, "warned": warned, "why": c.get("why", "")})
    priced = {"pcb", "pcba", "printing", "cnc", "sheet_metal", "shipping"}
    every = {f"{s}/{k}" for s, v in capabilities()["services"].items() if s in priced for k in v.get("subtypes", {})}
    return {"cases": rows, "covered": sorted(covered), "uncovered": sorted(every - covered - {"shipping/economy"}),
            "passed": sum(1 for r in rows if r["ok"]), "total": len(rows)}
