"""Flip phone (Quectel SC200E LTE smart module): the verified part and the gate that checks how it is wired."""

from __future__ import annotations

import itertools
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from rea_hardware import quectel

PDF = Path(os.environ.get("REA_SC200E_PDF", "/media/NG/rea-hardware/refs-src/sc200e/fccid-v1.0.pdf"))


# ---------------------------------------------------------------- the pin table

def test_pin_table_has_every_pin_once():
    t = quectel.pins()
    assert sorted(t) == list(range(1, 275))
    names = [nm for nm, _ in t.values()]
    assert names.count("GND") == 86 and names.count("RESERVED") == 14


@pytest.mark.parametrize("name,pins", [
    ("VBAT", [1, 2, 145, 146]), ("USB_VBUS", [141, 142]), ("PWRKEY", [114]), ("ANT_MAIN", [87]),
    ("ANT_DRX", [131]), ("ANT_WIFI/BT", [77]), ("ANT_GNSS", [121]), ("USB_DP", [14]), ("USB_DM", [13]),
    ("USIM1_CLK", [24]), ("SD_CLK", [39]), ("DSI_CLK_P", [53]), ("SENSOR_I2C_SCL", [91]), ("CBL_PWR_N", [186]),
])
def test_key_pins_match_the_hardware_design(name, pins):
    """Spot checks read by eye from Quectel's Table 7 and Figure 2."""
    assert quectel.pins_named(name) == pins


def test_pin_types_map_to_kicad_types():
    t = quectel.pins()
    assert {typ for _, typ in t.values()} <= set(quectel.ETYPE)
    assert t[1] == ("VBAT", "PIO") and t[16] == ("RESERVED", "RESERVED") and t[3] == ("GND", "GND")


LAYOUT = """\
Table 7: Pin Description

Power Supply

Pin Name        Pin No.    I/O    Description            DC Characteristics   Comment

                1, 2,             Power supply for the
VBAT                       PIO                           Vnom = 3.8 V
                145, 146          module
LDO15A_1V8      111        PO     1.8 V output
SENSOR_I2C_                        I2C clock for external
                  91        OD
SCL                                sensor
CAM1_MCLK      75    DO
                          1
USB_SS1_RX_P   252, 253 DI    USB 3.0 receive
GND

Pin Name      Pin No.

              3, 7,
GND           12–14, 20
              30

RESERVED

Pin Name      Pin No.

RESERVED      16, 167
"""


def test_parser_reads_the_three_row_shapes_and_the_ground_list():
    """A pin list wrapped round its name (VBAT), a name wrapped round its row (SENSOR_I2C_SCL), a description line
    that is just a digit (CAM1_MCLK's "1" must not become pin 1), single-space columns, and en-dash ranges."""
    got = quectel.parse_pin_table(LAYOUT)
    assert [n for n, v in got.items() if v[0] == "VBAT"] == [1, 2, 145, 146]
    assert got[91] == ("SENSOR_I2C_SCL", "OD")
    assert got[75] == ("CAM1_MCLK", "DO") and got[1][0] == "VBAT"
    assert got[252] == ("USB_SS1_RX_P", "DI") and got[253][0] == "USB_SS1_RX_P"
    assert [n for n, v in got.items() if v[0] == "GND"] == [3, 7, 12, 13, 14, 20, 30]
    assert got[16] == ("RESERVED", "RESERVED") and got[111] == ("LDO15A_1V8", "PO")


def test_parser_refuses_a_pin_named_twice():
    with pytest.raises(ValueError, match="named twice"):
        quectel.parse_pin_table(LAYOUT.replace("LDO15A_1V8      111", "LDO15A_1V8      75 "))


@pytest.mark.skipif(not PDF.exists(), reason="Quectel SC200E hardware design PDF not on this machine")
def test_committed_table_matches_the_pdf():
    """Table 7, the interface tables, Figure 2's LGA spiral and its LCC numbering all agree with the data file."""
    assert quectel.verify(PDF) == []


def test_verify_without_the_pdf_checks_the_data():
    assert quectel.verify() == []


# ---------------------------------------------------------------- the footprint

def _box(p):
    return (p.x - p.w / 2, p.y - p.h / 2, p.x + p.w / 2, p.y + p.h / 2)


def test_footprint_is_the_drawing():
    pads = quectel.footprint_pads()
    by = {p.number: p for p in pads}
    assert sorted(int(n) for n in by) == list(range(1, 275))
    lcc = [p for p in pads if int(p.number) <= 146]
    lga = [p for p in pads if 147 <= int(p.number) <= 270]
    big = [p for p in pads if int(p.number) >= 271]
    assert len(lcc) == 146 and len(lga) == 124 and len(big) == 4
    # pin 1 at the top-left of the left side (top view), 2.25 mm below the body corner, pads 1.0 mm past the edge
    assert (by["1"].x, by["1"].y) == pytest.approx((-20.125, -18.0))
    assert _box(by["1"])[0] == pytest.approx(-21.25)
    assert (by["38"].x, by["38"].y) == pytest.approx((-17.5, 20.125))  # bottom row starts at the left
    assert (by["74"].x, by["74"].y) == pytest.approx((20.125, 18.0))  # right side runs bottom -> top
    assert (by["111"].x, by["111"].y) == pytest.approx((17.5, -20.125))  # top row runs right -> left
    # one LCC pitch, along every side
    for side, lo, hi in quectel.SIDES:
        run = [by[str(n)] for n in range(lo, hi + 1)]
        steps = {round(abs(a.x - b.x) + abs(a.y - b.y), 3) for a, b in zip(run, run[1:], strict=False)}
        assert steps == {1.0}, side
    # the LGA grid: 3 mm pitch within +-16.5 mm, 1.5 mm pads; the spiral starts at the top row
    assert {round(abs(p.x) % 3, 3) for p in lga} == {1.5} and max(abs(p.x) for p in lga) == 16.5
    assert (by["186"].x, by["186"].y) == pytest.approx((-13.5, -16.5))
    assert (by["147"].x, by["147"].y) == pytest.approx((-16.5, -13.5))
    assert {(p.x, p.y) for p in big} == {(-3.0, -3.0), (3.0, -3.0), (-3.0, 3.0), (3.0, 3.0)}


def test_footprint_pads_never_touch():
    boxes = [(p.number, _box(p)) for p in quectel.footprint_pads()]
    worst = min(max(b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3]) for (_, a), (_, b) in
                itertools.combinations(boxes, 2))
    assert worst >= 0.3  # 0.35 mm between LCC pads, 0.75 mm round the ground pads


def test_footprint_text_has_every_pad_a_courtyard_and_the_model():
    text = quectel.footprint_text()
    assert text.count("(pad \"") - text.count('(pad ""') == 274
    assert '(layer "F.CrtYd")' in text and f"rea_refs.3dshapes/{quectel.MODEL}" in text
    assert text.count("(") == text.count(")")


# ---------------------------------------------------------------- the symbol

def test_symbol_carries_every_pin_with_the_table_name():
    from rea_hardware.refs import symbol_pins

    block = quectel.symbol_text()
    got = symbol_pins(block)
    assert len(got) == 274
    t = quectel.pins()
    assert all(t[int(n)][0] == nm for n, nm, _ in got)
    types = {n: typ for n, _, typ in got}
    assert types["16"] == "no_connect" and types["3"] == "power_in" and types["114"] == "input"
    assert f'"rea_refs:{quectel.FOOTPRINT}"' in block and block.count("(") == block.count(")")


def test_symbol_stacks_repeated_pins_and_shows_one():
    import re

    block = quectel.symbol_text()
    gnd = re.findall(r'\(pin power_in line \(at ([-\d.]+) ([-\d.]+) \d+\) \(length [\d.]+\)( \(hide yes\))? '
                     r'\(name "GND"', block)
    assert len(gnd) == 86 and len({(x, y) for x, y, _ in gnd}) == 1 and sum(1 for *_, h in gnd if not h) == 1


@pytest.mark.kicad
def test_kicad_reads_the_symbol_and_footprint(tmp_path):
    import shutil
    import subprocess

    if not shutil.which("kicad-cli"):
        pytest.skip("kicad-cli not on PATH")
    from rea_hardware import refs

    refs.install("sc200e", tmp_path)
    r = subprocess.run(["kicad-cli", "sym", "upgrade", "--output", str(tmp_path / "up.kicad_sym"),
                        str(tmp_path / "rea_refs.kicad_sym")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    r = subprocess.run(["kicad-cli", "fp", "upgrade", "--output", str(tmp_path / "up.pretty"),
                        str(tmp_path / "rea_refs.pretty")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    up = next((tmp_path / "up.pretty").glob("*.kicad_mod")).read_text()
    assert up.count('(pad "') - up.count('(pad ""') == 274


# ---------------------------------------------------------------- installing it

def test_install_writes_symbol_footprint_model_pinout_and_lock(tmp_path):
    from rea_hardware import refs

    out = refs.install("sc200e", tmp_path)
    assert out["symbol"] == "rea_refs:Quectel-SC200E" and out["pins"] == 274
    assert (tmp_path / "rea_refs.pretty" / f"{quectel.FOOTPRINT}.kicad_mod").exists()
    pinout = (tmp_path / "pinout-sc200e.md").read_text()
    assert "| 87 | ANT_MAIN | AIO |" in pinout and "RESERVED" in pinout and "-EM" in pinout
    assert refs.library_problems(tmp_path) == []
    refs.install("sc200e", tmp_path)  # twice: one symbol, one table entry
    assert (tmp_path / "rea_refs.kicad_sym").read_text().count('(symbol "Quectel-SC200E"') == 1
    assert (tmp_path / "sym-lib-table").read_text().count('(name "rea_refs")') == 1
    try:
        import OCP  # noqa: F401
    except ImportError:
        return
    assert (tmp_path / "rea_refs.3dshapes" / quectel.MODEL).stat().st_size > 1000


def test_spec_naming_the_module_installs_it(tmp_path, monkeypatch):
    from rea_hardware import refs

    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text(
        "product: {summary: flip phone}\nmcu: Quectel SC200E-EM LTE smart module\n")
    monkeypatch.setattr(refs, "install", lambda name, proj: {"symbol": name})
    assert [(r["board"], r["ref"]) for r in refs.auto_install(tmp_path)] == [("main", "sc200e")]


def test_detect_names_every_variant_and_nothing_else():
    from rea_hardware.refs import DETECT

    pat = DETECT["sc200e"]
    for text in ("SC200E-EM", "SC200EEMNA-E56-UGNDA", "Quectel SC200E", "sc200e_eu"):
        assert pat.search(text), text
    for text in ("SC200R", "SC20", "XSC200E", "SC206"):
        assert not pat.search(text), text


def test_refs_gate_wants_the_verified_symbol():
    from rea_hardware.gates.electrical import _REF_PARTS

    name, pat, sym, fp = _REF_PARTS[1]
    assert name == "sc200e" and pat.search("SC200EEMNA") and sym == "rea_refs:Quectel-SC200E"
    assert fp == f"rea_refs:{quectel.FOOTPRINT}"


# ---------------------------------------------------------------- board.cellular_module

def _board(tmp_path, override=None, extra=""):
    """A board with the module and the parts it needs: U.FL connectors for the antennas (main through a pi
    network), a nano-SIM holder, a USB-C connector and a power button."""
    t = quectel.pins()
    nets = {}
    for n, (nm, _) in t.items():
        if nm == "GND":
            nets[n] = "/GND"
        elif nm == "RESERVED":
            nets[n] = f"unconnected-(U1-RESERVED-Pad{n})"
        else:
            nets[n] = "/" + nm.replace("/", "_")
    nets.update(override or {})
    pads = "".join(f'(pad "{n}" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "{v}"))' for n, v in nets.items())

    def fp(ref, lib, value, pad_nets):
        ps = "".join(f'(pad "{i}" smd rect (at {i} 0) (size 1 1) (layers "F.Cu") (net "{v}"))'
                     for i, v in enumerate(pad_nets, 1))
        return (f'(footprint "{lib}" (layer "F.Cu") (at 10 10) (property "Reference" "{ref}") '
                f'(property "Value" "{value}") {ps})')

    parts = [
        f'(footprint "rea_refs:{quectel.FOOTPRINT}" (layer "F.Cu") (at 0 0) (property "Reference" "U1") '
        f'(property "Value" "SC200E-EM") {pads})',
        fp("L1", "Inductor_SMD:L_0402", "2.2nH", ["/ANT_MAIN", "/ANT_MAIN_FEED"]),
        fp("C1", "Capacitor_SMD:C_0402", "1pF", ["/ANT_MAIN_FEED", "/GND"]),
        fp("J2", "lcsc:IPEX-SMD_U.FL", "U.FL-R-SMT", ["/ANT_MAIN_FEED", "/GND"]),
        fp("J3", "lcsc:IPEX-SMD_U.FL", "U.FL-R-SMT", ["/ANT_WIFI_BT", "/GND"]),
        fp("J4", "lcsc:IPEX-SMD_U.FL", "U.FL-R-SMT", ["/ANT_DRX", "/GND"]),
        fp("R5", "Resistor_SMD:R_0402", "22R", ["/USIM1_CLK", "/SIM_CLK"]),
        fp("J5", "lcsc:NANO-SIM-SMD", "Nano SIM holder", ["/SIM_CLK", "/USIM1_DATA", "/USIM1_RST", "/USIM1_VDD",
                                                          "/GND"]),
        fp("J1", "lcsc:USB-C-SMD", "USB-C", ["/USB_DP", "/USB_DM", "/USB_VBUS", "/GND"]),
        fp("SW1", "lcsc:SW-SMD", "power", ["/PWRKEY", "/GND"]),
        extra,
    ]
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb " + " ".join(parts) + ")")
    return SimpleNamespace(pcb=pcb)


def _run(proj):
    from rea_hardware.gates import electrical

    errs, warns, infos = [], [], []
    res = SimpleNamespace(error=lambda m, *a: errs.append(m), warn=lambda m, *a: warns.append(m),
                          info=lambda m, *a: infos.append(m), metrics={})
    electrical._cellular(res, proj)
    return errs, warns, infos, res.metrics


def test_cellular_gate_passes_a_correctly_wired_module(tmp_path):
    errs, warns, infos, metrics = _run(_board(tmp_path))
    assert errs == [] and warns == []
    assert metrics["U1"]["ANT_MAIN"] == ["J2"] and metrics["U1"]["vbat_net"] == "/VBAT"
    assert metrics["U1"]["sim"]["USIM1"]["CLK"] == ["J5"]  # through the series resistor
    assert any("ANT_GNSS" in i for i in infos)  # GNSS is optional


@pytest.mark.parametrize("override,expect", [
    ({271: "unconnected-(U1-GND-Pad271)"}, "GND pads are not on ground"),
    ({16: "/GPIO_X"}, "RESERVED pins are wired"),
    ({145: "/VBAT2"}, "four VBAT pads"),
    ({87: "unconnected-(U1-ANT_MAIN-Pad87)"}, "ANT_MAIN (pin 87) reaches no antenna"),
    ({77: "/WIFI_NOWHERE"}, "ANT_WIFI/BT"),
    ({26: "unconnected-(U1-USIM1_VDD-Pad26)"}, "no (U)SIM interface"),
    ({114: "unconnected-(U1-PWRKEY-Pad114)"}, "PWRKEY"),
    ({14: "/USB_DP_NOWHERE"}, "USB_DP"),
])
def test_cellular_gate_catches_each_wiring_fault(tmp_path, override, expect):
    if 26 in override:
        assert quectel.pins_named("USIM1_VDD") == [26]
    errs, *_ = _run(_board(tmp_path, override))
    assert any(expect in e for e in errs), errs


def test_cellular_gate_warns_without_receive_diversity(tmp_path):
    errs, warns, *_ = _run(_board(tmp_path, {131: "unconnected-(U1-ANT_DRX-Pad131)"}))
    assert errs == [] and any("ANT_DRX" in w and "diversity" in w for w in warns)


def test_cellular_gate_does_not_cross_ground_to_find_an_antenna(tmp_path):
    """ANT_MAIN shorted to ground through a shunt part must not 'reach' the Wi-Fi U.FL on the other side."""
    errs, *_ = _run(_board(tmp_path, {87: "/ANT_M2"}, extra=(
        '(footprint "Capacitor_SMD:C_0402" (layer "F.Cu") (at 1 1) (property "Reference" "C9") '
        '(property "Value" "1pF") (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/ANT_M2")) '
        '(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net "/GND")))')))
    assert any("ANT_MAIN (pin 87) reaches no antenna" in e for e in errs)


def test_cellular_gate_wants_the_verified_footprint(tmp_path):
    proj = _board(tmp_path)
    text = proj.pcb.read_text().replace(f"rea_refs:{quectel.FOOTPRINT}", "MyLib:SC200E_handmade")
    proj.pcb.write_text(text)
    errs, *_ = _run(proj)
    assert errs and "verified" in errs[0]


def test_cellular_gate_does_not_apply_to_boards_without_the_module(tmp_path):
    # v165: not applicable (a pass), not a SKIP: a SKIP left every build without an LTE module INCOMPLETE
    from rea_hardware.gates import NotApplicable

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (footprint "x" (layer "F.Cu") (at 0 0) (property "Reference" "R1") '
                   '(property "Value" "10k")))')
    with pytest.raises(NotApplicable):
        _run(SimpleNamespace(pcb=pcb))


def test_side_view_feature_ray_axes_and_swap():
    """Side views: u runs down the height (-Y), v in from the front face (-Z); swap_uv reads [v, u]."""
    from types import SimpleNamespace as NS
    from rea_hardware import mech
    spec = NS(envelope=NS(front_origin_world_mm=[-2.6, 11.0, 7.7], width_mm=60.2, height_mm=122.0, depth_mm=15.4))
    f = NS(view="right", center_mm=[66.0, 8.5])
    origin, inward = mech.feature_ray(spec, f, 0.0)
    assert origin == [57.6, 11.0 - 66.0, 7.7 - 8.5] and inward == [-1, 0, 0]
    swapped, _ = mech.feature_ray(spec, NS(view="right", center_mm=[8.5, 66.0]), 0.0, swap_uv=True)
    assert swapped == origin
    left, d = mech.feature_ray(spec, NS(view="left", center_mm=[35.4, 6.0]), 0.0)
    assert left == [-2.6, 11.0 - 35.4, 7.7 - 6.0] and d == [1, 0, 0]


def test_cable_pinout_counts_conductors_not_solder_tabs(tmp_path, monkeypatch):
    """A 45-way flex on sockets whose solder tabs are pads 46/47 (grounded on one end) compares pin k with 46-k."""
    from types import SimpleNamespace as NS
    from rea_hardware.gates import GateResult, electrical
    nets = [f"S{i}" for i in range(1, 46)]
    a = {str(i): nets[i - 1] for i in range(1, 46)} | {"46": "GND", "47": "GND"}
    b = {str(46 - i): nets[i - 1] for i in range(1, 46)}
    cable = NS(id="hinge_fpc", kind="fpc", pins=45, a=NS(part="pcba", connector="J4"),
               b=NS(part="pcba:lid", connector="J201"))
    spec = NS(product=NS(slug="x"), sub_boards=[NS(id="lid")], cables=[cable])
    monkeypatch.setattr(electrical.kicad, "find_projects",
                        lambda ws, slug, ids: {"main": NS(pcb="main"), "lid": NS(pcb="lid")})
    monkeypatch.setattr(electrical, "connector_nets", lambda pcb, ref: a if pcb == "main" else b)
    res = GateResult("board.cable_pinout", "electrical", "t")
    electrical.cable_pinout_gate(NS(spec=lambda: spec, workspace=tmp_path), res)
    assert not [f for f in res.findings if f.severity == "error"]
    assert res.metrics["hinge_fpc"] == {"reversed": True, "pins_compared": 45, "mismatched": 0}
