"""board.ddr on tiny synthetic 8-layer boards: one LPDDR4X channel routed on In5.Cu (L6) between GND planes."""

from __future__ import annotations

import pytest

from rea_hardware import hispeed
from rea_hardware import sexpr as sx
from rea_hardware.gates import GateResult, ddr
from rea_hardware.spec import HighSpeedGroup

CH = "DDR_CH0_{}_A"
DQ = [CH.format(f"DQ{i}") for i in range(8)]
DM = CH.format("DM0")
DQS = (CH.format("DQS0P"), CH.format("DQS0N"))
CK = (CH.format("CK"), CH.format("CKB"))
CA = [CH.format("A0"), CH.format("A1"), CH.format("CS0"), CH.format("CKE0")]
MISC = [CH.format("ODT_CA"), CH.format("RESET")]


def _stack():
    from rea_hardware.scaffold import _stackup

    return _stackup(8, 1.6)


def _geometry():
    """Widths/gap that hit 40 and 50 ohm single-ended and ~85 ohm differential on In5.Cu of this stackup."""
    root = sx.parse(f"(kicad_pcb (setup {_stack()}))")
    st = hispeed.load_stack(root)
    w40, w50 = ddr._width_for(st, "In5.Cu", 40), ddr._width_for(st, "In5.Cu", 50)
    wd = ddr._width_for(st, "In5.Cu", 48)
    lo, hi = 0.02, 2.0
    for _ in range(40):
        g = (lo + hi) / 2
        lo, hi = (g, hi) if hispeed.zdiff(st, "In5.Cu", wd, g) < 85 else (lo, g)
    return w40, w50, wd, (lo + hi) / 2


W40, W50, WD, GAP = _geometry()


def _board(tmp_path, extra=None, gap_in_planes=False, hop=None, dram=True):
    """Every DDR net: F.Cu stub -> via -> 20 mm on In5.Cu -> via -> F.Cu stub, with a GND via beside each via.
    extra: {net: mm added to its In5.Cu run}; hop: a net that dives to B.Cu and back mid-route (2 more vias)."""
    extra = extra or {}
    nets = DQ + [DM, *DQS, *CK, *CA] + MISC + ["GND"]
    idx = {n: i + 1 for i, n in enumerate(nets)}
    items = [f'(net {i} "{n}")' for n, i in idx.items()]
    y = 0.0

    def seg(net, x0, y0, x1, y1, w, layer):
        items.append(f'(segment (start {x0:.4f} {y0:.4f}) (end {x1:.4f} {y1:.4f}) (width {w:.4f}) '
                     f'(layer "{layer}") (net {idx[net]}))')

    def via(net, x, yy):
        items.append(f'(via (at {x:.4f} {yy:.4f}) (size 0.4) (drill 0.2) (layers "F.Cu" "B.Cu") (net {idx[net]}))')

    def route(net, yy, w):
        L = 20 + extra.get(net, 0.0)
        seg(net, -0.5, yy, 0, yy, w, "F.Cu")
        via(net, 0, yy)
        if net == hop:
            seg(net, 0, yy, 8, yy, w, "In5.Cu")
            via(net, 8, yy)
            seg(net, 8, yy, 12, yy, w, "B.Cu")
            via(net, 12, yy)
            seg(net, 12, yy, L, yy, w, "In5.Cu")
            via("GND", 8, yy + 0.5)
            via("GND", 12, yy + 0.5)
        else:
            seg(net, 0, yy, L, yy, w, "In5.Cu")
        via(net, L, yy)
        seg(net, L, yy, L + 0.5, yy, w, "F.Cu")
        via("GND", 0, yy + 0.5)
        via("GND", L, yy + 0.5)

    for n in DQ + [DM] + CA:
        route(n, y, W50 if "CKE" in n else W40)
        y += 1.0
    for p, n in (DQS, CK):
        route(p, y, WD)
        route(n, y + WD + GAP, WD)
        y += 1.5
    pads = "".join(f'(pad "{i}" smd circle (at {i * 0.8:.2f} 0) (size 0.3 0.3) (layers "F.Cu") (net {idx[n]} "{n}"))'
                   for i, n in enumerate(nets, 1))
    if dram:
        items.append(f'(footprint "Package_BGA:LPDDR4X_200ball" (layer "F.Cu") (at 30 40) '
                     f'(property "Reference" "U2") (property "Value" "MT53E1G32D2FW-046") {pads})')
    spans = [(-5, 12), (12, 40)] if gap_in_planes else [(-5, 40)]
    if gap_in_planes:
        spans = [(-5, 9), (11, 40)]  # a 2 mm split across every route at x = 9..11
    for layer in ("In1.Cu", "In4.Cu", "In6.Cu", "In7.Cu"):  # under F.Cu stubs, both sides of In5, under B.Cu
        for x0, x1 in spans:
            items.append(f'(zone (net {idx["GND"]}) (net_name "GND") (layer "{layer}") '
                         f"(polygon (pts (xy {x0} -5) (xy {x1} -5) (xy {x1} 40) (xy {x0} 40))))")
    f = tmp_path / "ddr.kicad_pcb"
    f.write_text("(kicad_pcb (version 20260206) (general (thickness 1.6)) "
                 f"(setup {_stack()}) " + " ".join(items) + ")")
    return f


def _groups(drop=()):
    keep = lambda ns: [n for n in ns if n not in drop]  # noqa: E731
    return [
        HighSpeedGroup(name="CH0A_BYTE0", nets=keep(DQ + [DM]), impedance_ohm=40, tolerance_mm=2.0),
        HighSpeedGroup(name="CH0A_DQS0", nets=list(DQS), kind="diff_pairs", tolerance_mm=0.15, diff_impedance_ohm=85),
        HighSpeedGroup(name="CH0A_CA", nets=CA + list(CK), tolerance_mm=2.0),
        HighSpeedGroup(name="CH0A_MISC", nets=MISC, tolerance_mm=50),
    ]


def _run(pcb, groups=None):
    res = GateResult("board.ddr", "electrical", "t")
    applied = ddr.check(res, ddr.load(pcb), _groups() if groups is None else groups)
    return res, applied


def _errors(res):
    return [f.message + " | " + f.fix for f in res.findings if f.severity == "error"]


def test_classify_rockchip_and_jedec_names():
    c = ddr.classify
    assert (c("/DDR/DDR_CH0_DQ13_A").role, c("/DDR/DDR_CH0_DQ13_A").byte) == ("dq", 1)
    d = c("DDR_CH0_DQS1N_B")
    assert (d.role, d.byte, d.pol, d.chan) == ("dqs", 1, "N", ("", "0", "B"))
    assert (c("DQS0_t_A").pol, c("DQS0_c_A").pol) == ("P", "N")
    assert (c("DDR_CH0_CK_A").role, c("DDR_CH0_CK_A").pol, c("DDR_CH0_CKB_A").pol) == ("ck", "P", "N")
    assert c("CK_c_B").pol == "N" and c("CK_c_B").chan[2] == "B"
    assert [c(n).role for n in ("DDR_CH0_A5_A", "CA3_A", "DDR_CH0_CKE1_A", "DDR_CH0_LP4/4X_CS0_A", "DMI1_A",
                                "ODT_CA_A", "DDR_CH0_RESET_A", "DDR_CH0_ZQ_A")] == \
        ["ca", "ca", "cke", "cs", "dm", "odt", "reset", "zq"]
    assert c("VCC_DDR") is None and c("HDMI0_TX") is None


def test_delay_per_mm_from_the_stackup():
    st = hispeed.load_stack(sx.parse(f"(kicad_pcb (setup {_stack()}))"))
    inner = ddr.ps_per_mm(st, "In5.Cu", 0.1)
    assert abs(inner - (4.1 ** 0.5) / 0.299792458) < 1e-6  # stripline: sqrt(er)/c, about 6.75 ps/mm
    assert ddr.ps_per_mm(st, "F.Cu", 0.1) < inner  # microstrip is faster: part of its field is in air


def test_clean_channel_passes(tmp_path):
    res, applied = _run(_board(tmp_path))
    assert applied and _errors(res) == [], _errors(res)
    assert not [f for f in res.findings if f.severity == "warning"], res.findings
    assert "Table 3-10" in res.metrics["ddr_rules"] and res.metrics["ddr_plane_misses"] == 0


def test_no_dram_is_not_applicable(tmp_path):
    pcb = tmp_path / "x.kicad_pcb"
    pcb.write_text(f'(kicad_pcb (net 1 "USB_DP") (setup {_stack()}) '
                   '(segment (start 0 0) (end 5 0) (width 0.1) (layer "F.Cu") (net 1)))')
    assert _run(pcb, [])[1] is False


def test_module_naming_its_memory_is_not_a_dram(tmp_path):
    """pocket-companion i1: an LTE module's MPN names its built-in LPDDR4X; its CSI/DSI clocks are not DDR nets."""
    from rea_hardware.gates.electrical import is_dram_part
    assert is_dram_part("MT53E1G32D2FW-046 Package_BGA:LPDDR4X_200ball")
    assert not is_dram_part("SC200E-NA rea_refs:Quectel_SC200E_LCC-LGA-274_40.5x40.5mm "
                            "SC200E-NA (3 GB LPDDR4X + 32 GB eMMC variant)")
    assert not is_dram_part("CM5 Raspberry Pi Compute Module 5, 4 GB LPDDR4X")
    pcb = tmp_path / "m.kicad_pcb"
    pcb.write_text(f'(kicad_pcb (net 1 "CSI0_CLK_P") (net 2 "DSI_CLK_N") (setup {_stack()}) '
                   '(footprint "rea_refs:Quectel_SC200E_LCC-LGA-274_40.5x40.5mm" (layer "F.Cu") (at 20 20) '
                   '(property "Reference" "U1") (property "Value" "SC200E-NA") '
                   '(property "MPN" "SC200E-NA (3 GB LPDDR4X + 32 GB eMMC variant)") '
                   '(pad "1" smd rect (at 0 0) (size 0.3 0.3) (layers "F.Cu") (net 1 "CSI0_CLK_P")) '
                   '(pad "2" smd rect (at 1 0) (size 0.3 0.3) (layers "F.Cu") (net 2 "DSI_CLK_N"))))')
    assert _run(pcb, [])[1] is False


def test_uncovered_net_is_named(tmp_path):
    res, _ = _run(_board(tmp_path), _groups(drop=(DQ[7],)))
    errs = _errors(res)
    assert any("in no `electrical.high_speed` group" in e and "DDR_CH0_DQ7_A" in e for e in errs), errs


def test_group_mixing_lanes_and_commands_is_flagged(tmp_path):
    g = [HighSpeedGroup(name="ALL", nets=["DDR_CH0_*"])]
    errs = _errors(_run(_board(tmp_path), g)[0])
    assert any("mixes data" in e for e in errs), errs


def test_dq_too_long_against_its_dqs(tmp_path):
    # +3 mm on In5.Cu = 3 x 6.75 = 20 ps against a 16 ps window (Table 3-10)
    res, _ = _run(_board(tmp_path, extra={DQ[3]: 3.0}))
    errs = _errors(res)
    hit = [e for e in errs if e.startswith("DDR_CH0_DQ3_A is") and "DQS" in e]
    assert len(hit) == 1 and "longer" in hit[0] and "allowed 16.0 ps" in hit[0], errs
    assert "shorten DDR_CH0_DQ3_A by at least 0.6" in hit[0] and "In5.Cu" in hit[0]
    assert all("DQ3" in e for e in errs), errs


def test_dqs_pn_skew(tmp_path):
    res, _ = _run(_board(tmp_path, extra={DQS[1]: 0.5}))  # 0.5 mm = 3.4 ps against 1 ps
    errs = _errors(res)
    assert any("DDR_CH0_DQS0P_A is" in e and "shorter than DDR_CH0_DQS0N_A" in e and "P/N skew" in e
               for e in errs), errs


def test_ca_and_dqs_against_ck(tmp_path):
    errs = _errors(_run(_board(tmp_path, extra={CA[0]: 4.0}))[0])
    assert any(e.startswith("DDR_CH0_A0_A is") and "command/address vs CK" in e for e in errs), errs
    errs = _errors(_run(_board(tmp_path, extra={CK[0]: 7.0, CK[1]: 7.0}))[0])  # 47 ps > 40 ps
    assert any("DQS vs CK" in e for e in errs), errs


def test_segment_over_a_plane_split(tmp_path):
    res, _ = _run(_board(tmp_path, gap_in_planes=True))
    errs = [e for e in _errors(res) if "no solid GND" in e]
    assert len(errs) == len(DQ) + 1 + 2 + 2 + len(CA)  # every routed DDR net crosses the split
    e = next(x for x in errs if x.startswith("DDR_CH0_DQ0_A"))
    assert "on In5.Cu from (8.7" in e and "In4.Cu / In6.Cu" in e and "extend or join the GND zone" in e


def test_supply_plane_only_is_a_warning(tmp_path):
    pcb = _board(tmp_path)
    pcb.write_text(pcb.read_text().replace('(net_name "GND") (layer "In4.Cu")', '(net_name "VDDQ_DDR") (layer "In4.Cu")')
                   .replace('(net_name "GND") (layer "In6.Cu")', '(net_name "VDDQ_DDR") (layer "In6.Cu")'))
    res, _ = _run(pcb)
    assert not any("no solid GND" in e for e in _errors(res))
    assert any("only to a DDR supply plane" in f.message for f in res.findings if f.severity == "warning")


def test_too_many_vias(tmp_path):
    res, _ = _run(_board(tmp_path, hop=DQ[5]))
    errs = [e for e in _errors(res) if "vias (limit" in e]
    assert len(errs) == 1 and errs[0].startswith("DDR_CH0_DQ5_A has 4 vias (limit 2") and "(8.00, 5.00)" in errs[0]
    groups = _groups()
    groups[0].max_vias = 4
    assert not [e for e in _errors(_run(_board(tmp_path, hop=DQ[5]), groups)[0]) if "vias (limit" in e]


def test_via_length_is_counted(tmp_path):
    b = ddr.load(_board(tmp_path))
    m = ddr.measure(b, DQ[0])
    assert len(m.vias) == 2 and all(v[1:3] == ("F.Cu", "In5.Cu") for v in m.vias)
    assert m.mm == pytest.approx(21.0 + 2 * m.vias[0][3]) and 0.8 < m.vias[0][3] < 1.2


def test_wrong_impedance(tmp_path):
    pcb = _board(tmp_path)
    pcb.write_text(pcb.read_text().replace(f"(width {W40:.4f})", "(width 0.0800)"))
    errs = _errors(_run(pcb)[0])
    assert any(e.startswith("DDR_CH0_DQ0_A is about") and "target 40 ohm" in e and f"{W40:.3f}" in e for e in errs), errs


def test_gate_is_registered():
    from rea_hardware.gates import REGISTRY, select

    assert "board.ddr" in select(only=["board.ddr"]) and REGISTRY["board.ddr"][0] == "electrical"


def test_gate_runs_on_a_workspace(tmp_path):
    """Through run_gate: the spec's groups reach the check; a board without DRAM fails while the spec
    declares DDR groups, and is not applicable once it does not."""
    from importlib import resources

    import yaml

    from rea_hardware.gates import Context, run_gate

    d = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    d.setdefault("electrical", {})["high_speed"] = [g.model_dump(exclude_none=True) for g in _groups(drop=(DM,))]
    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(d))
    hw = tmp_path / "hardware"
    hw.mkdir()
    (hw / f"{d['product']['slug']}.kicad_pro").write_text("{}")
    _board(tmp_path).rename(hw / f"{d['product']['slug']}.kicad_pcb")
    r = run_gate(Context(tmp_path), "board.ddr")
    assert r.status == "FAIL" and any("DDR_CH0_DM0_A" in f.message and "no `electrical" in f.message
                                      for f in r.findings), r.findings
    (hw / f"{d['product']['slug']}.kicad_pcb").write_text(f"(kicad_pcb (setup {_stack()}))")
    r = run_gate(Context(tmp_path), "board.ddr")  # the spec still declares DDR groups: an empty board fails
    assert r.status == "FAIL" and any("declares DDR groups" in f.message for f in r.findings), r.findings
    d["electrical"]["high_speed"] = []
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(d))
    r = run_gate(Context(tmp_path), "board.ddr")
    assert r.status == "PASS" and "not applicable" in r.findings[-1].message


def test_group_role_does_not_override_names_that_say_their_role():
    """RK3588 i1: byte-lane groups declared `role: dq` also held DM0 and DQS0P/N. Forcing dq on them gave byte None
    and the gate crashed sorting (None, int) lanes. The name decides; the group role is the fallback."""
    from rea_hardware.gates import ddr

    assert ddr.classify("/ddr/DDR_CH0_DM0_A").role == "dm"
    assert ddr.classify("/ddr/DDR_CH0_DQS0P_A").byte == 0
    assert ddr._lane_key((("", "0", "A"), None)) < ddr._lane_key((("", "0", "A"), 0))
    assert sorted({(("", "0", "A"), None), (("", "0", "A"), 1)}, key=ddr._lane_key)[0][1] is None
