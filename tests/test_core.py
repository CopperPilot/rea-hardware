"""Core unit tests: s-expressions, spec contract, CAD kit, collision engine (including must-fail cases)."""

from __future__ import annotations

import copy
import json
import math
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import trimesh
import yaml

from rea_hardware import cad, mech, sexpr
from rea_hardware.gates import run_gates
from rea_hardware.spec import Spec, semantic_problems

EXAMPLE = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())


def test_sexpr_roundtrip_basics():
    node = sexpr.parse('(kicad_pcb (version 1) (footprint "R:R_0603" (at 1.5 -2 90) (property "Reference" "R1")))')
    fp = sexpr.child(node, "footprint")
    assert fp[1] == "R:R_0603"
    assert sexpr.num(sexpr.child(fp, "at"), 3) == 90
    assert sexpr.prop(fp, "Reference") == "R1"
    assert sexpr.parse('(a "esc\\"aped")')[1] == 'esc"aped'


def test_example_spec_is_valid():
    spec = Spec.model_validate(EXAMPLE)
    assert semantic_problems(spec) == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda s: s["board"].update(width_mm=500), "does not fit the envelope"),
    (lambda s: s["assembly"].pop(), "never assembled"),
    (lambda s: s["board"]["placement"][0].update(feature="F99"), "unknown feature"),
    (lambda s: s["product"].update(name="Acmetime clone"), "brand mark"),
])
def test_spec_semantic_problems(mutate, needle):
    data = copy.deepcopy(EXAMPLE)
    mutate(data)
    problems = semantic_problems(Spec.model_validate(data))
    assert any(needle in p for p in problems), problems


def test_cad_booleans_are_watertight_and_cut():
    shell = cad.rounded_box(40, 30, 8, r=3) - cad.rounded_box(36, 26, 8, r=2, at=(2, 2, -1.5))
    shell = shell - cad.slot(20, 15, 10, 6, r=1)
    tm = cad.to_trimesh(shell)
    assert tm.is_watertight
    locs, _, _ = tm.ray.intersects_location(np.array([[20, 15, 50]]), np.array([[0, 0, -1]]))
    assert len(locs) == 0, "slot did not cut through"


def test_collision_self_test_detects_planted_overlap():
    box = cad.to_trimesh(cad.box(10, 10, 10))
    assert mech.self_test(box) is None


# ----------------------------------------------------------------------------- mechanical fixture


def _mech_workspace(tmp: Path, button_z: float = 3.5, order_ok: bool = True) -> Path:
    """Board 40x30 at Z 0..1.6; a front shell with one bore; one button in the bore."""
    (tmp / "rea").mkdir(parents=True)
    (tmp / "case" / "out").mkdir(parents=True)
    (tmp / "inputs").mkdir()
    (tmp / "inputs" / "front.png").write_bytes(b"\x89PNG\r\n")
    shell = cad.rounded_box(45, 35, 9, r=3, at=(-2.5, -32.5, -2)) - cad.rounded_box(43, 33, 9, r=1.5, at=(-1.5, -31.5, -3.3))
    shell = shell - cad.hole(20, -15, 8.0)
    cad.export(shell, tmp / "case/out/front_shell.stl")
    cad.export(cad.button_cap("round", (7.0,), 4.0, flange=0.6, flange_t=0.8, at=(20, -15, button_z)),
               tmp / "case/out/buttons.stl")
    spec = {
        "product": {"slug": "fixture", "name": "Fixture", "summary": "test"},
        "envelope": {"width_mm": 44, "height_mm": 34, "depth_mm": 9, "front_origin_world_mm": [-2, 2, 7]},
        "fidelity": {"brand_marks_excluded": ["acme"], "must_match": [
            {"id": "F1", "name": "button", "kind": "button", "view": "front", "center_mm": [22, 17],
             "size_mm": [8, 8], "implement": "case"},
            {"id": "F2", "name": "solid", "kind": "texture", "view": "front"},
            {"id": "F3", "name": "solid2", "kind": "texture", "view": "front"}]},
        "electrical": {"mcu": "x", "power": "x", "blocks": [{"id": "a", "purpose": "b"}]},
        "board": {"width_mm": 40, "height_mm": 30},
        "enclosure": {"clearance_floor_mm": 0.2, "parts": [
            {"id": "front_shell", "file": "case/out/front_shell.stl", "role": "shell"},
            {"id": "buttons", "file": "case/out/buttons.stl", "role": "button"}]},
        "assembly": ([{"part": "pcba", "travel_mm": 0},
                      {"part": "buttons", "direction": [0, 0, -1], "travel_mm": 20, "may_touch": ["pcba"]},
                      {"part": "front_shell", "direction": [0, 0, -1], "travel_mm": 20, "may_touch": ["buttons"]}]
                     if order_ok else
                     [{"part": "pcba", "travel_mm": 0},
                      {"part": "front_shell", "direction": [0, 0, -1], "travel_mm": 20},
                      {"part": "buttons", "direction": [0, 0, -1], "travel_mm": 20, "may_touch": ["pcba"]}]),
    }
    (tmp / "rea" / "spec.yaml").write_text(yaml.safe_dump(spec))
    return tmp


def _gate(ws: Path, gid: str) -> dict:
    return next(r for r in run_gates(ws, only=[gid], offline=True)["results"])


def test_mech_fixture_good_passes(tmp_path):
    ws = _mech_workspace(tmp_path)
    r = _gate(ws, "mech.assembly")
    assert r["status"] in ("PASS", "WARN"), r["findings"]
    assert _gate(ws, "mech.openings")["status"] == "PASS"


def test_mech_fixture_wrong_order_fails(tmp_path):
    """Shell installed before the button: the button's flange must hit the shell on the way in."""
    ws = _mech_workspace(tmp_path, order_ok=False)
    r = _gate(ws, "mech.assembly")
    assert r["status"] == "FAIL"
    assert any("path:" in f["message"] for f in r["findings"])


def test_mech_fixture_seated_interference_fails(tmp_path):
    """Button pushed down into the board: seated collision with the PCBA proxy."""
    ws = _mech_workspace(tmp_path, button_z=1.0)
    r = _gate(ws, "mech.assembly")
    assert r["status"] == "FAIL"
    assert any("intersects" in f["message"] for f in r["findings"])


def test_mech_opening_blocked_fails(tmp_path):
    ws = _mech_workspace(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    spec["fidelity"]["must_match"][0]["center_mm"] = [8, 8]  # no hole there
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    assert _gate(ws, "mech.openings")["status"] == "FAIL"


def test_measure_finds_features_in_mm(tmp_path):
    from PIL import Image, ImageDraw

    from rea_hardware.measure import measure

    img = Image.new("RGB", (800, 1000), (235, 235, 235))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([100, 100, 700, 900], radius=30, fill=(120, 120, 125))  # 600 px wide body = 60 mm
    d.rectangle([150, 150, 650, 500], fill=(10, 10, 10))  # screen
    d.ellipse([500, 650, 580, 730], fill=(20, 20, 20))  # button centre (540, 690) px -> (44, 59) mm
    path = tmp_path / "front.png"
    img.save(path)
    r = measure(path, {"width_mm": 60}, tmp_path)
    assert abs(r["product_size"][0] - 60) < 0.5 and abs(r["product_size"][1] - 80) < 1.0
    btn = [g for g in r["regions"] if g["shape"] == "round"]
    assert btn and abs(btn[0]["center"][0] - 44) < 0.6 and abs(btn[0]["center"][1] - 59) < 0.6
    assert any(g["shape"] == "rect" and g["size"][0] > 45 for g in r["regions"])


def test_mech_pinhole_is_not_an_opening(tmp_path):
    """A 0.6 mm pinhole at the feature centre must not satisfy an 8 mm button opening (multi-ray test)."""
    ws = _mech_workspace(tmp_path)
    shell = cad.rounded_box(45, 35, 9, r=3, at=(-2.5, -32.5, -2)) - cad.rounded_box(43, 33, 9, r=1.5, at=(-1.5, -31.5, -3.3))
    shell = shell - cad.hole(20, -15, 0.6)
    cad.export(shell, ws / "case/out/front_shell.stl")
    assert _gate(ws, "mech.openings")["status"] == "FAIL"


def test_system_spec_validation():
    from importlib import resources

    from rea_hardware.system import SystemSpec, system_problems

    data = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "system_example.yaml").read_text())
    assert system_problems(SystemSpec.model_validate(data)) == []
    bad = copy.deepcopy(data)
    bad["power"]["rails"] = [r for r in bad["power"]["rails"] if r["name"] != "LED_DRIVE"]
    assert any("not fed by any power rail" in p for p in system_problems(SystemSpec.model_validate(bad)))
    bad = copy.deepcopy(data)
    bad["power"]["source"] = "230 V mains flyback on our PCB"
    assert any("mains" in p for p in system_problems(SystemSpec.model_validate(bad)))


def test_cad_text_and_keycap_are_watertight():
    assert cad.to_trimesh(cad.text("8@B", 3.0)).is_watertight
    row = cad.union(*[cad.keycap(1, c, at=(i * 18, 0, 0)) for i, c in enumerate("QWERTY")])
    assert cad.to_trimesh(row).is_watertight


def _clamshell(axis):
    """Base slab plus a lid lying on it, hinged along the rear (+Y) top edge."""
    base = trimesh.creation.box(extents=[100, 60, 8])
    base.apply_translation([50, 30, 4])
    lid = trimesh.creation.box(extents=[100, 60, 4])
    lid.apply_translation([50, 30, 10.2])  # 0.2 mm above the base
    parts = {"base": mech.ScenePart("base", "enclosure", base, "shell"),
             "lid": mech.ScenePart("lid", "enclosure", lid, "shell")}
    spec = SimpleNamespace(articulations=[SimpleNamespace(id="lid", parts=["lid"], pivot_mm=[0, 60, 8.2],
                                                          axis=axis, open_deg=110)])
    return parts, spec


def test_hinge_swing_checked_both_ways():
    parts, spec = _clamshell([-1, 0, 0])  # lid lifts up away from the base
    assert mech.sweep_articulations(parts, spec) == []
    lo, hi = mech.posed(parts, spec)["lid"].mesh.bounds
    assert hi[2] > 60  # opened: the lid now stands well above the base
    parts, spec = _clamshell([1, 0, 0])  # wrong sign: the lid swings down into the base
    hits = mech.sweep_articulations(parts, spec)
    assert hits and hits[0].obstacle == "base" and hits[0].angle_deg < 20


def test_spec_view_and_articulation_validation():
    data = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    data["view"] = {"up": [0, 0, 1], "front": [0, 0, 1]}
    data["articulations"] = [{"id": "lid", "parts": ["nope"], "pivot_mm": [0, 0, 0], "axis": [1, 0, 0],
                              "open_deg": 110}]
    probs = " ".join(semantic_problems(Spec.model_validate(data)))
    assert "perpendicular" in probs and "articulation lid: part 'nope'" in probs


def _cable_workspace(tmp: Path, length: float = 20.0, waypoint=None, spare: bool = False,
                     declared: bool = True) -> Path:
    """Two bought parts inside the fixture shell, joined by one 8-pin FFC."""
    ws = _mech_workspace(tmp)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    conn_a = [{"id": "tail", "at_mm": [12, -23, 0], "pins": 8, "pitch_mm": 0.5}
              | ({"mouth": [1, 0, 0], "long_axis": [0, 1, 0]} if declared else {})]
    if spare:
        conn_a.append({"id": "spare", "at_mm": [12, -25, 0], "pins": 4, "pitch_mm": 0.5})
    spec["purchased"] = [
        {"id": "mod_a", "description": "a", "url": "https://example.com/a", "dims_mm": [10, 10, 2],
         "position_mm": [2, -28, -1], "connectors": conn_a},
        {"id": "mod_b", "description": "b", "url": "https://example.com/b", "dims_mm": [10, 10, 2],
         "position_mm": [28, -28, -1], "connectors": [{"id": "fpc", "at_mm": [28, -23, 0], "pins": 8, "pitch_mm": 0.5}
                                                     | ({"mouth": [-1, 0, 0], "long_axis": [0, 1, 0]} if declared
                                                        else {})]}]
    # A back cover: the fixture shell is open underneath, and a cable there is in plain sight (v88 sight-line rule).
    cad.export(cad.rounded_box(45, 35, 0.6, r=3, at=(-2.5, -32.5, -2.6)), ws / "case/out/back_cover.stl")
    spec["enclosure"]["parts"].append({"id": "back_cover", "file": "case/out/back_cover.stl", "role": "shell"})
    spec["cables"] = [{"id": "link", "kind": "ffc", "pins": 8, "pitch_mm": 0.5, "length_mm": length,
                       "a": {"part": "mod_a", "connector": "tail"}, "b": {"part": "mod_b", "connector": "fpc"},
                       "route": [{"at_mm": waypoint}] if waypoint else []}]
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    return ws


def test_cables_good_route_passes(tmp_path):
    r = _gate(_cable_workspace(tmp_path), "integration.cables")
    assert r["status"] == "PASS", r["findings"]


@pytest.mark.parametrize("kw,needle", [
    ({"length": 10.0}, "shorter than its route"),
    ({"waypoint": [20, -23, 6.4]}, "passes through front_shell"),
    ({"waypoint": [20, -23, 14.0], "length": 40.0}, "outside the case"),
    ({"spare": True}, "mod_a.spare"),
    ({"declared": False}, "does not say which way its socket opens"),
])
def test_cables_must_fail(tmp_path, kw, needle):
    r = _gate(_cable_workspace(tmp_path, **kw), "integration.cables")
    assert r["status"] == "FAIL" and any(needle in f["message"] for f in r["findings"]), r["findings"]


def test_cable_across_hinge_needs_length_open():
    """A connector on the lid moves with it: the route is longer open than closed."""
    spec = SimpleNamespace(
        articulations=[SimpleNamespace(id="lid", parts=["panel"], pivot_mm=[0, 0, 0], axis=[-1, 0, 0], open_deg=110)],
        purchased=[SimpleNamespace(id="panel", position_mm=[-5, -25, 1], dims_mm=[10, 10, 2],
                                   connectors=[SimpleNamespace(id="edp", at_mm=[0, -20, 2], pins=40, pitch_mm=0.5,
                                                               kind="")]),
                   SimpleNamespace(id="board", position_mm=[-5, -25, -3], dims_mm=[10, 10, 2],
                                   connectors=[SimpleNamespace(id="j", at_mm=[0, -20, -2], pins=40, pitch_mm=0.5,
                                                               kind="")])])
    cable = SimpleNamespace(a=SimpleNamespace(part="board", connector="j"),
                            b=SimpleNamespace(part="panel", connector="edp"), route=[])
    conns = mech.Connectors(Path("."), spec)
    closed = mech.polyline_length(mech.cable_points(conns, spec, cable, 0.0))
    opened = mech.polyline_length(mech.cable_points(conns, spec, cable, 1.0))
    assert abs(closed - 4.0) < 1e-6 and opened > 25


def test_purchased_model_must_fill_its_datasheet_box(tmp_path):
    ws = _cable_workspace(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    (ws / "case/purchased").mkdir()
    cad.export(cad.box(10, 10, 2, at=(2, -28, -1)), ws / "case/purchased/mod_a.stl")
    cad.export(cad.box(6, 10, 2, at=(28, -28, -1)), ws / "case/purchased/mod_b.stl")  # 40% narrower than its box
    spec["purchased"][0]["model"] = "case/purchased/mod_a.stl"
    spec["purchased"][1]["model"] = "case/purchased/mod_b.stl"
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    msgs = [f["message"] for f in _gate(ws, "mech.meshes")["findings"] if f["severity"] == "error"]
    assert any("mod_b: model is smaller" in m for m in msgs) and not any("mod_a" in m for m in msgs), msgs


def test_review_findings_regrounded_against_kicad10_net_names(tmp_path):
    """copper-pilot flags findings citing RAIL_3V3 as ungrounded when KiCad 10 names the net /RAIL_3V3; rea must
    re-check them against the board instead of dropping real P0s."""
    from rea_hardware.review import _design_names, reground

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 0 "") (net 1 "/RAIL_3V3") (net "/sheet1/USB_DP") '
                   '(footprint "x" (property "Reference" "U1")))')
    proj = SimpleNamespace(pcb=pcb, sch=tmp_path / "missing.kicad_sch")
    refs, nets = _design_names(proj)
    assert reground({"locator": {"refs": ["U1"], "nets": ["RAIL_3V3", "USB_DP"]}}, refs, nets)
    assert not reground({"locator": {"refs": ["U9"], "nets": ["RAIL_3V3"]}}, refs, nets)
    assert not reground({"locator": {"refs": ["U1"], "nets": ["NOPE"]}}, refs, nets)


def test_system_gates_do_not_apply_to_a_single_device(tmp_path):
    """A single product (or one module of a system) must not end INCOMPLETE because system gates have nothing to
    check; system.modules requires each module's verdict to be PASS."""
    ws = _mech_workspace(tmp_path)
    rep = run_gates(ws, only=["system.valid", "system.modules", "system.assembly"], offline=True)
    assert rep["verdict"] == "PASS", rep["results"]
    assert all("not applicable" in r["findings"][0]["message"] for r in rep["results"])


def test_a_system_has_no_spec_of_its_own_and_an_incomplete_module_names_what_did_not_run(tmp_path, monkeypatch):
    """v166, Builder z426gw4uz6wf (issue spd2wfncqstb): the bedside monitor's modules were INCOMPLETE only through the
    three not-applicable SKIPs fixed in v165, and a scope report written before the scope agent chose a system kept
    "spec.valid: rea/spec.yaml not found" failing for the whole build. spec.valid does not apply to a system, the
    system run refreshes the top-level scope report, and system.modules names the checks a module did not run."""
    import json as _json

    from rea_hardware import gates as G
    from rea_hardware import system as S
    from rea_hardware.gates import system as GS

    ws = tmp_path / "sys"
    (ws / "rea").mkdir(parents=True)
    (ws / "rea" / "system.yaml").write_text("modules: []\n")
    rep = run_gates(ws, only=["spec.valid"], offline=True)
    assert rep["verdict"] == "PASS" and "not applicable" in rep["results"][0]["findings"][0]["message"]
    (ws / "rea" / "system.yaml").unlink()  # a single device without a spec still fails
    assert run_gates(ws, only=["spec.valid"], offline=True)["verdict"] == "FAIL"
    (ws / "rea" / "system.yaml").write_text("modules: []\n")

    mod = ws / "modules" / "pod" / "build" / "rea"
    mod.mkdir(parents=True)
    mod.joinpath("gates.json").write_text(_json.dumps({"verdict": "INCOMPLETE", "counts": {"PASS": 5, "SKIP": 1},
        "results": [{"id": "kicad.drc", "status": "PASS"}, {"id": "film.motion", "status": "SKIP"}]}))
    sys_ = SimpleNamespace(modules=[SimpleNamespace(id="pod", kind="build")])
    out = S.module_results(ws, sys_)
    assert out["pod"]["skipped"] == ["film.motion"]
    monkeypatch.setattr(GS, "_sys", lambda ctx: (sys_, []))
    ctx = SimpleNamespace(workspace=ws, cache={})
    r = G.run_gate(ctx, "system.modules")
    assert r.status == "FAIL" and "not run: film.motion" in r.findings[0].message

    import inspect

    from rea_hardware.pipeline import Pipeline
    src = inspect.getsource(Pipeline.run_system)
    assert src.index('await self.gates(["scope"])') < src.index('rep = await self.gates(["system"])')


def test_cad_form_primitives_are_watertight():
    for m, ext in ((cad.loft([(0, 40, 48, 10), (9, 44, 50, 11), (13, 40, 46, 9)]), (44, 50, 13)),
                   (cad.wedge(300, 140, 22, 40, r=8, bevel=4), (300, 140, 40))):
        t = cad.to_trimesh(m)
        assert t.is_watertight and np.allclose(t.extents, ext, atol=0.05)
    w = cad.to_trimesh(cad.wedge(100, 50, 10, 30))
    top = {y: w.section(plane_origin=[50, y, 0], plane_normal=[0, 1, 0]).bounds[1][2] for y in (1, 49)}
    assert abs(top[1] - 10.4) < 0.6 and abs(top[49] - 29.6) < 0.6  # the top rises from the front to the back


def test_system_cable_routes_around_a_module():
    from rea_hardware.system import _seg_hits_box, cable_route

    box = (np.array([-50.0, -50.0]), np.array([50.0, 50.0]))
    straight = cable_route([0, -120, 10], [0, -1, 0], [0, 120, 10], [0, 1, 0])
    assert _seg_hits_box(straight[2][:2], straight[3][:2], *box)  # straight across the desk: through the module
    r = cable_route([0, -120, 10], [0, -1, 0], [0, 120, 10], [0, 1, 0], obstacles=[box])
    assert len(r) > len(straight)
    shrunk = (box[0] - 14, box[1] + 14)  # the detour clears the module by its margin
    assert not any(_seg_hits_box(p[:2], q[:2], *shrunk) for p, q in zip(r[2:-2], r[3:-1], strict=True))


def test_system_example_desk_frame_needs_every_wired_link_cabled():
    from rea_hardware import system as S

    d = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "system_example.yaml").read_text())
    assert S.SystemSpec.model_validate(d).frame == "desk"
    assert S.system_problems(S.SystemSpec.model_validate(d)) == []
    d["cables"] = [c for c in d["cables"] if c["id"] != "power"]
    probs = " ".join(S.system_problems(S.SystemSpec.model_validate(d)))
    assert "PD power in" in probs and "VBUS_PD" in probs
    d["cables"].append({"id": "x", "a": {"module": "base", "feature": "NOPE"},
                        "b": {"module": "arm_head", "feature": "P_BASE"}, "length_mm": 100})
    assert "port 'NOPE'" in " ".join(S.system_problems(S.SystemSpec.model_validate(d)))


def test_invented_visible_features_and_sideways_ports_are_rejected(tmp_path):
    ws = _mech_workspace(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    usb = {"id": "F9", "name": "usb-c", "kind": "port", "view": "left", "center_mm": [4, 4], "size_mm": [3.5, 9],
           "implement": "pcb+case", "source": "default"}
    spec["fidelity"]["must_match"].append(usb)
    spec["board"]["placement"] = [{"ref": "J1", "role": "usb", "x_mm": 1, "y_mm": 15, "feature": "F9"}]
    probs = " ".join(semantic_problems(Spec.model_validate(spec)))
    assert "F9" in probs and "source: default" in probs
    assert "runs through the PCB's plane" in mech.port_against_board(Spec.model_validate(spec), Spec.model_validate(spec).fidelity.must_match[-1])
    usb.update(view="rear", size_mm=[9, 3.5])
    s2 = Spec.model_validate(spec)
    assert "F9" in " ".join(semantic_problems(s2))  # an invented port is invented on the rear too (smart band i6)
    usb.update(source="research")
    s2 = Spec.model_validate(spec)
    assert "source: default" not in " ".join(semantic_problems(s2))
    assert mech.port_against_board(s2, s2.fidelity.must_match[-1]) is None


def test_strap_must_slide_into_its_lugs(tmp_path):
    ws = _mech_workspace(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    spec["enclosure"]["parts"][1]["role"] = "strap"  # reuse the button part as a 'strap' pushed in from the front
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    r = _gate(ws, "mech.assembly")
    assert any("slides sideways" in f["message"] for f in r["findings"]), r["findings"]


def _actuator_ws(tmp_path, axis=(0, 0, -1), travel=0.5, switch_top=3.1):
    """Fixture button (bottom at z=3.5) over a bought 'switch' block; actuated along -Z (into the board)."""
    ws = _mech_workspace(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    spec["purchased"] = [{"id": "sw", "description": "tact switch", "url": "https://example.com", "dims_mm": [6, 6, switch_top - 1.6],
                          "position_mm": [17, -18, 1.6]}]
    spec["fidelity"]["must_match"][0]["implement"] = "pcb+case"
    spec["actuators"] = [{"id": "A1", "feature": "F1", "case_part": "buttons", "target": {"part": "sw"}, "kind": "push",
                          "element_axis": list(axis), "travel_mm": travel}]
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    return ws


def test_actuator_button_reaches_its_switch(tmp_path):
    r = _gate(_actuator_ws(tmp_path), "integration.actuators")
    assert r["status"] == "PASS", r["findings"]
    assert r["metrics"]["A1"]["contact_when_pressed"] is True


@pytest.mark.parametrize("kw,needle", [
    ({"axis": (1, 0, 0)}, "is actuated along"),          # side-actuated switch under a top button
    ({"switch_top": 2.0}, "never reaches it"),            # 1.5 mm gap, 0.5 mm travel
])
def test_actuator_must_fail(tmp_path, kw, needle):
    r = _gate(_actuator_ws(tmp_path, **kw), "integration.actuators")
    assert r["status"] == "FAIL" and any(needle in f["message"] for f in r["findings"]), r["findings"]


def test_known_switch_actuation_overrides_the_declared_axis():
    from rea_hardware.actuation import axis_problem, classify

    assert classify("B3U-3000P") == "top" and classify("B3U-3100P") == "side" and classify("SH-7010TA") == "code_switch"
    assert "top-actuated" in axis_problem("top", "push", 0.0, "B3U-3000P")  # declared sideways
    assert axis_problem("side", "push", 0.0, "B3U-3100P") is None
    assert axis_problem("top", "push", -1.0, "PTS526") is None
    assert "code switch" in axis_problem("code_switch", "rotate", 1.0, "SH-7010")
    d = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    d["actuators"][0]["element_axis"] = [1, 0, 0]
    d["bom"].append({"refs": ["SW1", "SW2"], "role": "buttons", "mpn": "B3U-3000P"})
    assert any("A1: B3U-3000P is top-actuated" in p for p in semantic_problems(Spec.model_validate(d)))


def test_rf_metal_classification():
    from types import SimpleNamespace as N

    from rea_hardware.gates.mechanical import _EXTERNAL_ANT, _is_metal

    assert _is_metal(N(material="6061-T6 aluminium", process="cnc"), "fdm")
    assert not _is_metal(N(material="sapphire crystal", process="cnc"), "fdm")
    assert _is_metal(N(material=None, process=None), "cnc")  # default CNC material is aluminium
    assert not _is_metal(N(material=None, process=None), "fdm")
    assert any(k in "ESP32-C3-WROOM-02U-N4" for k in _EXTERNAL_ANT)


def test_lcsc_cache_writes_do_not_race(tmp_path, monkeypatch):
    import threading

    from rea_hardware import lcsc

    monkeypatch.setattr(lcsc, "_cache_path", lambda: tmp_path / "lcsc.json")
    errors = []

    def writer(i):
        try:
            for k in range(30):
                lcsc._save_cache({f"{i}-{k}": k})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and isinstance(lcsc._load_cache(), dict)


def test_rear_port_placement_must_line_up_with_its_feature():
    """Rear-view u runs towards -X (seen from behind): a connector placed with front-view x is mirrored."""
    from rea_hardware.spec import _placement_alignment

    d = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    env = d["envelope"]
    ox = env["front_origin_world_mm"][0]
    f = {"id": "R1", "name": "rear usb", "kind": "port", "view": "rear", "center_mm": [10, 20], "size_mm": [9, 3.5]}
    d["fidelity"]["must_match"].append(f)
    mirrored_x = ox + 10  # the front-view mapping: wrong for a rear feature
    right_x = ox + env["width_mm"] - 10
    d["board"]["placement"].append({"ref": "J9", "role": "usb", "x_mm": mirrored_x, "y_mm": 20, "feature": "R1"})
    assert any("J9" in p and "rear-view u runs towards -X" in p for p in _placement_alignment(Spec.model_validate(d)))
    d["board"]["placement"][-1]["x_mm"] = right_x
    oy = env["front_origin_world_mm"][1]
    d["board"]["placement"][-1]["y_mm"] = -(oy - 20)
    assert not any("J9" in p for p in _placement_alignment(Spec.model_validate(d)))


def test_system_cable_routes_around_its_own_end_module():
    """A cable from the keyboard (in front) to a port on the computer's rear must go around the computer, even
    though its plug's desk point is right behind it."""
    from rea_hardware.system import _seg_hits_box, cable_route

    computer = (np.array([-100.0, -100.0]), np.array([100.0, 100.0]))
    r = cable_route([0, -150, 10], [0, -1, 0], [0, 101, 30], [0, 1, 0], obstacles=[(computer[0], computer[1], 0.0)])
    assert not any(_seg_hits_box(p[:2], q[:2], computer[0] + 1, computer[1] - 1) for p, q in zip(r[2:-2], r[3:-1], strict=True))


def test_rotating_control_must_be_free_to_turn():
    """A knob that is coaxial and seated but boxed in by a square slot passes alignment and fails the spin test."""
    from types import SimpleNamespace as N

    knob = trimesh.creation.box(extents=[4, 8, 8])  # square 'thumbwheel', axis +X
    knob.apply_translation([2, 0, 0])
    slot = (trimesh.creation.box(extents=[4, 20, 20]).difference(trimesh.creation.box(extents=[6, 8.2, 8.2])))
    slot.apply_translation([2, 0, 0])
    shaft = trimesh.creation.cylinder(radius=1.5, height=6, sections=24)
    shaft.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))
    shaft.apply_translation([-3.05, 0, 0])
    parts = {"knob": mech.ScenePart("knob", "enclosure", knob, "button"),
             "bezel": mech.ScenePart("bezel", "enclosure", slot, "shell")}
    spec = N(fidelity=N(must_match=[N(id="F1", name="wheel", view="any", center_mm=None)]))
    act = N(id="A1", feature="F1", case_part="knob", target=N(part="enc", ref=""), kind="rotate",
            element_axis=[1, 0, 0], travel_mm=0.3, range_mm=0)
    r = mech.check_actuator(Path("."), spec, parts, act, Path("."), target_mesh=shaft)
    assert any("cannot turn" in p for p in r.problems), r.problems


def test_bought_connector_point_accepts_world_or_part_local():
    from types import SimpleNamespace as N

    pp = N(position_mm=[100, -50, 0], dims_mm=[20, 10, 3])
    assert mech.connector_world(pp, N(at_mm=[110, -45, 3]))[1] == "world"
    pt, frame = mech.connector_world(pp, N(at_mm=[10, 5, 3]))
    assert frame == "local" and np.allclose(pt, [110, -45, 3])
    assert mech.connector_world(pp, N(at_mm=[500, 500, 0]))[0] is None


def test_band_must_be_held_by_a_lug_channel(tmp_path):
    """A band that slides in along X but sits in open air (no channel walls above/below) is not held."""
    ws = _mech_workspace(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    cad.export(cad.box(10, 4, 2, at=(50, -20, 0)), ws / "case/out/band.stl")  # floating beside the case
    spec["enclosure"]["parts"].append({"id": "band", "file": "case/out/band.stl", "role": "strap", "in_envelope": False})
    spec["assembly"].append({"part": "band", "direction": [1, 0, 0], "travel_mm": 10})
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    r = _gate(ws, "mech.assembly")
    assert any("is not held" in f["message"] for f in r["findings"]), r["findings"]


def test_actuator_must_not_be_a_long_rod(tmp_path):
    """A button that reaches its switch through a 100 mm rod 'works' geometrically and in no real product."""
    ws = _actuator_ws(tmp_path)
    spec = yaml.safe_load((ws / "rea/spec.yaml").read_text())
    rod = cad.box(4, 4, 100, at=(18, -17, 3.15))  # a 100 mm plunger down onto the switch (top at z=3.1)
    cad.export(rod, ws / "case/out/buttons.stl")
    (ws / "rea/spec.yaml").write_text(yaml.safe_dump(spec))
    r = _gate(ws, "integration.actuators")
    assert any("long part along its motion" in f["message"] for f in r["findings"]), r["findings"]


def test_keyswitch_must_sit_on_a_keyswitch_footprint():
    from rea_hardware.gates.sourcing import class_mismatch

    desc = "-40C~+70C 12V 2.2mm 50gf Blue Switch Plugin Mechanical Keyboard Shaft ROHS"
    assert class_mismatch(desc, "Button_Switch_THT:SW_PUSH-12mm_Wuerth-430476085716") == "keyswitch"
    assert class_mismatch(desc, "Button_Switch_Keyboard:SW_Cherry_MX_1.00u_PCB") is None
    assert class_mismatch("Tactile Switch SPST 6x6mm", "Button_Switch_THT:SW_PUSH_6mm") is None


def test_keyswitch_model_sits_on_the_mx_footprint_centre(tmp_path):
    m = cad.to_trimesh(cad.keyswitch_solid("mx"))
    top = m.vertices[m.vertices[:, 2] > 14]
    assert np.allclose(top[:, :2].mean(0), cad.KEYSWITCH_CENTER["mx"], atol=0.05)
    assert m.bounds[1][2] == pytest.approx(15.2, abs=0.01) and m.is_watertight
    pytest.importorskip("OCP")
    step = cad.keyswitch_model(tmp_path / "mx.step")
    assert step.stat().st_size > 1000


def test_cm5_must_use_the_verified_reference_symbol():
    from rea_hardware.gates.electrical import _REF_PARTS

    _, pat, sym, _fp = _REF_PARTS[0]
    for text in ("Custom:CM5_J4_100P", "Custom:Conn_CM5_J1", "Raspberry Pi Compute Module 5", "CM5104032"):
        assert pat.search(text), text
    for text in ("power:+3V3", "Device:R CM50", "AM5728", "SCM5B"):
        assert not pat.search(text), text
    assert sym == "rea_refs:ComputeModule5-CM5"


def test_reference_install_tables_and_pins(tmp_path):
    from rea_hardware import refs

    sym = ('(symbol "X" (symbol "X_1_1" (pin power_in line (at 0 0 0) (length 2.54) (name "GND" (effects)) '
           '(number "2" (effects))) (pin input line (at 0 0 0) (length 2.54) (name "nRPIBOOT" (effects)) '
           '(number "93" (effects)))))')
    assert refs.symbol_pins(sym) == [("2", "GND", "power_in"), ("93", "nRPIBOOT", "input")]
    refs._ensure_table(tmp_path / "sym-lib-table", "sym", "${KIPRJMOD}/rea_refs.kicad_sym")
    refs._ensure_table(tmp_path / "sym-lib-table", "sym", "${KIPRJMOD}/rea_refs.kicad_sym")
    text = (tmp_path / "sym-lib-table").read_text()
    assert text.count('(name "rea_refs")') == 1 and text.startswith("(sym_lib_table")
    (tmp_path / "fp-lib-table").write_text('(fp_lib_table\n  (version 7)\n  (lib (name "Custom")(type "KiCad")'
                                           '(uri "x")(options "")(descr ""))\n)\n')
    refs._ensure_table(tmp_path / "fp-lib-table", "fp", "${KIPRJMOD}/rea_refs.pretty")
    t = (tmp_path / "fp-lib-table").read_text()
    assert '(name "Custom")' in t and '(name "rea_refs")' in t and t.count("(") == t.count(")")


def test_reference_parts_are_installed_and_logged_after_scope(tmp_path, monkeypatch):
    from rea_hardware import pipeline, refs

    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text("product: {summary: CM5 laptop}\nsub_boards: [{id: audio}]\n")
    monkeypatch.setattr(refs, "install", lambda name, proj: {"symbol": "rea_refs:X", "pinout": str(proj)})
    rec = pipeline.Recorder.__new__(pipeline.Recorder)
    rec.t0, rec.run_dir = 0.0, tmp_path
    out = pipeline._install_refs(rec, tmp_path)
    assert [(r["board"], r["ref"]) for r in out] == [("main", "cm5")]
    assert '"kind": "reference_part"' in (tmp_path / "events.jsonl").read_text()


def test_review_record_is_tied_to_the_design(tmp_path):
    from rea_hardware import review

    (tmp_path / "hw").mkdir()
    pro = tmp_path / "hw" / "b.kicad_pro"
    pro.write_text("{}")
    (tmp_path / "hw" / "b.kicad_sch").write_text("(kicad_sch)")
    pcb = tmp_path / "hw" / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    proj = SimpleNamespace(pro=pro, pcb=pcb)
    assert review.review_state(tmp_path, proj, "main") == "missing"
    (tmp_path / "build" / "rea").mkdir(parents=True)
    rec = tmp_path / "build" / "rea" / "review-main.json"
    rec.write_text(json.dumps({"design_digest": review.design_digest(proj)}))
    assert review.review_state(tmp_path, proj, "main") == "current"
    rec.write_text(json.dumps({"design_digest": review.design_digest(proj), "verdict": "ERROR"}))
    assert review.review_state(tmp_path, proj, "main") == "error"
    pcb.write_text("(kicad_pcb (edited))")
    rec.write_text(json.dumps({"design_digest": "old"}))
    assert review.review_state(tmp_path, proj, "main") == "stale"
    rec.write_text(json.dumps({"design_digest": review.design_digest(proj)}))
    pro.write_text('{"net_settings": {"classes": [{"name": "Diff90"}]}}')  # a net-class edit is a design change
    assert review.review_state(tmp_path, proj, "main") == "stale"


def test_errored_review_and_open_p1_keep_review_rounds(tmp_path, monkeypatch):
    """Camera i1: an ERROR review (usage limit) skipped the electrical stage on resume; open P1s let the judge stop."""
    from rea_hardware import kicad, pipeline, review

    pro, pcb = tmp_path / "b.kicad_pro", tmp_path / "b.kicad_pcb"
    pro.write_text("{}")
    pcb.write_text("(kicad_pcb)")
    (tmp_path / "b.kicad_sch").write_text("(kicad_sch)")
    proj = SimpleNamespace(pro=pro, pcb=pcb)
    spec = SimpleNamespace(product=SimpleNamespace(slug="b"), sub_boards=[])
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: spec)
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: {"main": proj})
    pl = object.__new__(pipeline.Pipeline)
    pl.ws = tmp_path
    (tmp_path / "build" / "rea").mkdir(parents=True)
    rec = tmp_path / "build" / "rea" / "review-main.json"
    rec.write_text(json.dumps({"design_digest": review.design_digest(proj), "verdict": "ERROR", "findings": []}))
    assert pl._needs_review("main")
    rec.write_text(json.dumps({"design_digest": review.design_digest(proj), "verdict": "PASS", "findings": []}))
    assert not pl._needs_review("main") and not pl._open_review_findings()
    rec.write_text(json.dumps({"design_digest": review.design_digest(proj), "verdict": "FAIL",
                               "findings": [{"severity": "P1", "title": "x"}]}))
    assert pl._needs_review("main") and pl._open_review_findings()


def test_review_context_carries_owner_decisions(tmp_path, monkeypatch):
    """Camera i1: the reviewer saw only the prompt and flagged the owner's later changes as divergence."""
    import asyncio

    from rea_hardware import review

    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text("{}")
    (tmp_path / "rea" / "owner_feedback.applied.md").write_text("- J5 becomes SFW15R-1STE1LF\n")
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "prompt.md").write_text("22-pin socket\n")
    seen = {}

    async def fake_exec(*cmd, **kw):
        seen["cmd"] = cmd
        raise FileNotFoundError("copper-pilot")

    monkeypatch.setattr(review, "_copy_board", lambda proj, td: td)
    monkeypatch.setattr(review, "design_digest", lambda proj: "d")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    out = asyncio.run(review._run_review_once(tmp_path, SimpleNamespace(), "main"))
    assert out["verdict"] == "ERROR"
    ctx = list(seen["cmd"][seen["cmd"].index("--context") + 1:])
    assert ctx[-1].endswith("owner-decisions.md") and "they win" in Path(ctx[-1]).read_text()
    assert "SFW15R" in Path(ctx[-1]).read_text()


def test_review_sees_the_other_boards(tmp_path, monkeypatch):
    """Tablet i2: each review saw one board and reported the USB-C daughterboard as missing (a P0, three rounds)."""
    from rea_hardware import kicad, review
    from rea_hardware import spec as spec_mod

    hw = tmp_path / "hardware"
    (hw / "usbc").mkdir(parents=True)
    (hw / "t.kicad_sch").write_text("x" * (review.SIBLING_SCH_MAX + 1))
    (hw / "usbc" / "t-usbc.kicad_sch").write_text("(kicad_sch)")
    projs = {"main": SimpleNamespace(sch=hw / "t.kicad_sch"), "usbc": SimpleNamespace(sch=hw / "usbc" / "t-usbc.kicad_sch")}
    fake = SimpleNamespace(product=SimpleNamespace(slug="t"), sub_boards=[SimpleNamespace(id="usbc", name="USB-C board")],
                           cables=[SimpleNamespace(id="fpc", a=SimpleNamespace(part="pcba"), b=SimpleNamespace(part="pcba:usbc"))])
    monkeypatch.setattr(spec_mod, "load_spec", lambda ws: fake)
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: projs)
    out = review.other_boards_context(tmp_path, "main", tmp_path)
    assert out[1].endswith("t-usbc.kicad_sch") and "pcba <-> pcba:usbc" in Path(out[0]).read_text()
    out = review.other_boards_context(tmp_path, "usbc", tmp_path)
    assert len(out) == 1 and "covers `usbc` only" in Path(out[0]).read_text()  # the large main schematic stays out
    fake.sub_boards = []
    assert review.other_boards_context(tmp_path, "main", tmp_path) == []


def _box(lo, hi, kind="enclosure", role="other"):
    return SimpleNamespace(kind=kind, role=role, mesh=trimesh.creation.box(bounds=[lo, hi]))


def _film_spec(steps, view=((0, 1, 0), (0, 0, 1)), arts=()):
    return SimpleNamespace(articulations=list(arts), view=SimpleNamespace(up=list(view[0]), front=list(view[1])),
                           assembly=[SimpleNamespace(part=p, direction=d) for p, d in steps])


def _layer_motion_is_clear(P, parts, steps=21):
    """No two layers' boxes overlap at any explode fraction unless they overlap when seated."""
    from rea_hardware import film

    ids = list(parts)

    def boxes(e):
        offs = film.offsets(P, e)
        return {p: (parts[p].mesh.bounds[0] + offs[p], parts[p].mesh.bounds[1] + offs[p]) for p in ids}

    def hit(a, b):
        return bool(np.all(a[0] < b[1] - 1e-6) and np.all(b[0] < a[1] - 1e-6))

    seated = boxes(0.0)
    for k in range(steps):
        bx = boxes(k / (steps - 1))
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                if hit(bx[a], bx[b]) and not hit(seated[a], seated[b]):
                    return f"{a} / {b} at {k / (steps - 1):.2f}"
    return None


def test_film_explode_backs_each_part_out_along_its_own_direction():
    """Owner review of the published films (8 Nov): retro and tablet list their rear shell first; v120 stacked
    layers by list position, so the rear shell flew up through the battery, the board and the front."""
    from rea_hardware import film

    parts = {"rear_shell": _box([0, 0, 0], [60, 40, 10]), "battery": _box([5, 5, 2], [55, 35, 5], "purchased"),
             "pcba": _box([2, 2, 5.5], [58, 38, 7], "pcba"), "front_shell": _box([0, 0, 7], [60, 40, 12])}
    spec = _film_spec([("rear_shell", [0, 0, 1]), ("battery", [0, 0, -1]), ("pcba", [0, 0, -1]),
                       ("front_shell", [0, 0, -1])])
    up, facing, why = film.frame(spec, parts)
    assert np.allclose(up, [0, 0, 1]) and "face up" in why  # a slab lies on its back, face up
    P = film.plan(spec, parts, up)
    by = {ly.pids[0]: ly for ly in P.layers}
    assert by["rear_shell"].anchor and by["rear_shell"].dist == 0
    assert by["battery"].dist < by["pcba"].dist < by["front_shell"].dist  # the stack opens upward, in order
    assert np.allclose(P.lift, 0)
    assert _layer_motion_is_clear(P, parts) is None
    # the laptop order (deck first, parts fitted from below) opens downward and the stack is lifted onto the table
    parts = {"deck": _box([0, 0, 8], [60, 40, 10]), "kb": _box([5, 5, 9], [55, 35, 10]),
             "pcba": _box([2, 2, 5], [58, 38, 6], "pcba"), "bottom": _box([0, 0, 0], [60, 40, 2])}
    spec = _film_spec([("deck", [0, 0, 1]), ("kb", [0, 0, -1]), ("pcba", [0, 0, 1]), ("bottom", [0, 0, 1])])
    P = film.plan(spec, parts, [0, 0, 1])
    by = {ly.pids[0]: ly for ly in P.layers}
    assert np.allclose(by["kb"].out, [0, 0, 1]) and np.allclose(by["bottom"].out, [0, 0, -1])
    assert by["pcba"].dist < by["bottom"].dist and P.lift[2] > 0
    assert _layer_motion_is_clear(P, parts) is None
    assert [P.layers[i].pids[0] for i in P.covers] == ["deck", "kb"]  # lifted away for the cable beat


def test_film_cable_beat_holds_whatever_is_fitted_over_a_held_part():
    """Desktop i18's mouse: the button (held for the cable beat) is captured under the top shell, fitted after it;
    the shell settled and the button came back down through it."""
    from rea_hardware import film

    parts = {"bottom": _box([0, 0, 0], [60, 100, 3]), "pcba": _box([5, 5, 4], [55, 95, 5.5], "pcba"),
             "button": _box([10, 10, 20], [50, 40, 24]), "top": _box([0, 0, 6], [60, 100, 30])}
    spec = _film_spec([("bottom", [0, 0, 1]), ("pcba", [0, 0, -1]), ("button", [0, 0, -1]), ("top", [0, 0, -1])])
    P = film.plan(spec, parts, [0, 0, 1])
    assert sorted(P.layers[i].pids[0] for i in P.covers) == ["button", "top"]


def test_film_part_fitted_from_inside_comes_off_its_hole():
    """Tablet i2's side buttons and desktop i18's rear board are fitted from inside into the wall: backing out they
    must not cross the whole case."""
    from rea_hardware import film

    parts = {"shell": _box([0, 0, 0], [100, 200, 10]), "button": _box([40, 196, 3], [50, 200, 6])}
    spec = _film_spec([("shell", [0, 0, 1]), ("button", [0, 1, 0])])
    P = film.plan(spec, parts, [0, 0, 1])
    assert 0 < P.layers[1].dist < 20


def test_film_frame_stands_upright_products_and_lays_slabs_flat():
    """Desktop i18: v120 used spec.view.front as the table normal, so the desktop lay screen-up and the keyboard and
    mouse stood on their edges."""
    from rea_hardware import film

    desk = _film_spec([], view=((0, 0, 1), (0, -1, 0)))
    up, facing, _ = film.frame(desk, {"case": _box([0, 0, 0], [247, 300, 346])})
    assert np.allclose(up, [0, 0, 1]) and np.allclose(facing, [0, -1, 0])  # standing, screen to the viewer
    up, facing, _ = film.frame(desk, {"case": _box([0, 0, 0], [338, 148, 40])})  # a keyboard
    assert np.allclose(up, [0, 0, 1]) and np.allclose(facing, [0, -1, 0])  # flat, keys up
    up, _, why = film.frame(desk, {"case": _box([0, 0, 0], [338, 148, 40])}, {"table_up": [0, -1, 0]})
    assert np.allclose(up, [0, -1, 0]) and why == "rea/film.yaml"  # the film critic's choice wins


def test_film_check_finds_parts_passing_through_and_the_camera_inside(tmp_path, monkeypatch):
    from rea_hardware import film, mech
    from rea_hardware import spec as S

    parts = {"a": _box([0, 0, 0], [10, 10, 2]), "b": _box([0, 0, 4], [10, 10, 6])}
    spec = SimpleNamespace(articulations=[], assembly=[SimpleNamespace(part="a", may_touch=[]),
                                                       SimpleNamespace(part="b", may_touch=[])],
                           fidelity=SimpleNamespace(must_match=[]))
    monkeypatch.setattr(mech, "load_scene", lambda *a, **k: (parts, []))
    monkeypatch.setattr(S, "load_spec", lambda ws: spec)
    cam = {"pos": [5, -60, 30], "focal": [5, 5, 3], "up": [0, 0, 1], "angle": 30}
    frames = [{"phase": "explode", "visible": ["a", "b"], "off": {"a": [0, 0, 3]}, "cam": cam},
              {"phase": "glide", "visible": ["a", "b"], "off": {}, "cam": dict(cam, pos=[5, 5, 5])}]
    log = tmp_path / film.FILM_LOG
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"size": [1280, 720], "fps": 30, "frames": frames, "zfight": [{"view": "hero", "px": 900}]}))
    rep = film.check(tmp_path)
    assert any("a and b pass through each other" in e for e in rep["errors"])
    assert any("camera is inside b" in e for e in rep["errors"])
    assert any("z-fighting" in e for e in rep["errors"])


def test_flat_products_get_face_stills():
    """Tablet i2: a slab lying screen-up showed its edges as front and rear, and its back in no still."""
    from rea_hardware import render

    up = [0.0, 0.0, 1.0]
    assert render.flat_on_table(SimpleNamespace(articulations=[]), [0, 0, 0], [134, 198, 10.4], up)
    assert not render.flat_on_table(SimpleNamespace(articulations=[]), [0, 0, 0], [60, 60, 40], up)  # a box
    assert not render.flat_on_table(SimpleNamespace(articulations=["hinge"]), [0, 0, 0], [300, 210, 14], up)  # laptop


def test_review_snapshot_carries_project_local_libraries(tmp_path):
    from rea_hardware.review import _copy_board

    src = tmp_path / "hw"
    (src / "rea_refs.pretty").mkdir(parents=True)
    for name in ("b.kicad_pro", "b.kicad_sch", "b.kicad_pcb", "sym-lib-table", "rea_refs.kicad_sym", "mouse.kicad_sym"):
        (src / name).write_text("x")
    dest = tmp_path / "snap"
    dest.mkdir()
    _copy_board(SimpleNamespace(pro=src / "b.kicad_pro", sch=src / "b.kicad_sch", pcb=src / "b.kicad_pcb"), dest)
    assert {"rea_refs.kicad_sym", "mouse.kicad_sym", "sym-lib-table", "rea_refs.pretty"} <= {p.name for p in dest.iterdir()}


def test_missing_sibling_board_is_not_a_finding_about_this_board():
    from rea_hardware.review import _claims_sibling_missing

    sib = {"ui_board": {"J_SD1", "SW_ENC1", "J_UI_SUB"}}
    f = {"title": "Front UI sub-board (ui_board with J_SD1, SW_ENC1) is missing from the KiCad project",
         "locator": {"refs": ["J_SD1", "SW_ENC1"]}}
    assert _claims_sibling_missing(f, sib, {"U1", "J_DSI1"}) == "ui_board"
    real = {"title": "Bypass capacitor missing on U3 VIN", "locator": {"refs": ["U3"]}}
    assert _claims_sibling_missing(real, sib, {"U3"}) is None


def test_reference_library_holds_only_installed_symbols(tmp_path):
    from rea_hardware import refs

    sym = '(symbol "X" (pin input line (name "A" (effects)) (number "1" (effects))))'
    (tmp_path / "rea_refs.kicad_sym").write_text(f"(kicad_symbol_lib\\n  {sym}\\n)\\n")
    refs._lock_symbol(tmp_path, "X", sym)
    assert refs.library_problems(tmp_path) == []
    extra = '(symbol "CH224K" (pin input line (name "VBUS" (effects)) (number "9" (effects))))'
    (tmp_path / "rea_refs.kicad_sym").write_text(f"(kicad_symbol_lib\\n  {sym}\\n  {extra}\\n)\\n")
    assert any("CH224K" in m for m in refs.library_problems(tmp_path))
    (tmp_path / "rea_refs.kicad_sym").write_text(f"(kicad_symbol_lib\\n  {sym.replace('A', 'B')}\\n)\\n")
    assert any("edited" in m for m in refs.library_problems(tmp_path))


def test_a_wheel_must_be_round_about_the_axis_it_turns_on():
    disc = trimesh.creation.cylinder(radius=8, height=3)  # round about Z
    assert abs(float(mech.symmetry_axis(disc) @ [0, 0, 1])) > 0.99
    edge_on = disc.copy()
    edge_on.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [1, 0, 0]))
    assert abs(float(mech.symmetry_axis(edge_on) @ [0, 0, 1])) < 0.1  # now round about Y
    assert mech.symmetry_axis(trimesh.creation.box([10, 6, 2])) is None


def _receptacle(mouth_axis):
    """A 9 x 7 x 3.2 mm shell with a 7 x 6 x 2.4 mm cavity open towards ``mouth_axis`` (+-x/+-y)."""
    shell = trimesh.creation.box([9, 7, 3.2])
    ax = np.asarray(mouth_axis, float)
    cavity = trimesh.creation.box([7 if ax[0] == 0 else 8, 6 if ax[1] == 0 else 8, 2.4])
    cavity.apply_translation(ax * 1.5)
    return shell.difference(cavity)


def test_connector_mouth_direction_from_its_model():
    pytest.importorskip("manifold3d")
    for ax in ([1, 0, 0], [0, -1, 0]):
        mouth, _ = mech.mouth_direction(_receptacle(ax))
        assert mouth is not None and float(mouth @ np.asarray(ax, float)) > 0.9, (ax, mouth)
    solid, _ = mech.mouth_direction(trimesh.creation.box([9, 7, 3.2]))
    assert solid is None  # a simplified model with no mouth cannot be checked


def test_squashed_3d_model_is_caught(tmp_path):
    from rea_hardware import kicad

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20240108) (generator "t")\n'
                   ' (footprint "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal" (layer "F.Cu")'
                   ' (at 10 10) (property "Reference" "J1" (at 0 0 0) (layer "F.SilkS"))'
                   ' (model "${KICAD9_3DMODEL_DIR}/Connector_USB.3dshapes/X.step"'
                   ' (offset (xyz 0 0 0)) (scale (xyz 1 1 0.22)) (rotate (xyz 0 0 0)))))\n')
    fp = kicad.load_board(pcb).by_ref()["J1"]
    _, off, scale, rot = fp.model_xforms[0]
    assert scale == (1.0, 1.0, 0.22) and off == (0.0, 0.0, 0.0)


def test_bottom_side_parts_land_from_below_along_the_board_normal():
    from rea_hardware import render

    up = np.eye(4)
    assert np.allclose(render.placement_offset(up, "top", 18.0), [0, 0, 18.0])
    assert np.allclose(render.placement_offset(up, "bottom", 18.0), [0, 0, -18.0])
    vertical = trimesh.transformations.rotation_matrix(math.pi / 2, [1, 0, 0])  # board standing up, normal -Y
    off = render.placement_offset(vertical, "top", 18.0)
    assert abs(off[2]) < 1e-6 and abs(abs(off[1]) - 18.0) < 1e-6  # along the board normal, not world Z


def test_cables_are_drawn_at_physical_size():
    from rea_hardware import render
    from rea_hardware.spec import Cable, CableEnd

    pts = np.array([[0, 0, 0], [20, 0, 0], [20, 0, 0], [40, 10, 0], [60, 10, 15]], float)  # a repeated point
    smooth = render.smooth_path(pts)
    assert np.all(np.linalg.norm(np.diff(smooth, axis=0), axis=1) > 1e-6)
    end = CableEnd(part="pcba", connector="J1")
    ffc = render.cable_meshes(pts, Cable(id="disp_ffc", kind="ffc", a=end, b=end, pins=30, pitch_mm=0.5))
    corners = ffc[0][0].vertices.reshape(-1, 4, 3)  # four corners per cross-section
    thickness = np.linalg.norm(corners[:, 0] - corners[:, 3], axis=1)
    width = np.linalg.norm(corners[:, 0] - corners[:, 1], axis=1)
    assert np.allclose(thickness, render.FFC_THICKNESS_MM, atol=1e-6) and np.allclose(width, 30 * 0.5 + 1.0)
    assert len(ffc) == 3  # the strip + two stiffeners
    harness = render.cable_meshes(pts, Cable(id="spk_harness", kind="harness", a=end, b=end, pins=4, pitch_mm=0))
    wires = [m for m, c, _ in harness if c != render.HOUSING_COLOR]
    assert len(wires) == 4  # one conductor per pin
    for m in wires:
        ring = m.vertices[:10]  # the first ring of the swept tube
        assert 0.4 < float(np.linalg.norm(ring - ring.mean(0), axis=1).mean()) < 0.7  # ~1 mm wire, not a 3 mm tube


def _band_scene(kind: str, wrist_mm: float = 165.0):
    """A band round a wrist along X: a closed ring (pass), an open C (fail), or a flat strap (fail)."""
    from rea_hardware.mech import ScenePart
    from rea_hardware.spec import Band

    r = wrist_mm / (2 * math.pi)
    ring = trimesh.creation.annulus(r_min=r + 0.3, r_max=r + 2.3, height=24)
    ring.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [0, 1, 0]))  # axis along X
    if kind == "open":
        cut = trimesh.creation.box([30, 2 * r + 10, r + 10])
        cut.apply_translation([0, 0, -(r + 5) / 2 - r / 2])
        ring = ring.difference(cut)
    if kind == "flat":
        ring = trimesh.creation.box([24, 40, 2])
    spec = SimpleNamespace(band=Band(band_part="band", wrist_mm=wrist_mm), fidelity=SimpleNamespace(must_match=[]))
    return spec, {"band": ScenePart("band", "enclosure", ring, role="strap")}


def test_a_band_must_close_round_the_wrist():
    spec, parts = _band_scene("ring")
    assert mech.check_band(spec, parts) == []
    spec, parts = _band_scene("flat")
    assert any("not one closed loop" in p for p, _ in mech.check_band(spec, parts))
    spec, parts = _band_scene("open")
    probs = " ".join(p for p, _ in mech.check_band(spec, parts))
    assert "not one closed loop" in probs and "wrap all the way round" in probs


def test_band_contract_puck_first_frame_slides_charger_last():
    from rea_hardware.spec import _band_problems

    def spec_with(order, direction=(1, 0, 0), slide=(1, 0, 0)):
        steps = [SimpleNamespace(part=p, direction=list(direction) if p == "frame" else None) for p in order]
        b = SimpleNamespace(band_part="band", holder="frame", charger="charger", module_parts=["shell", "pcba"],
                            sensor_feature="", wrist_mm=165.0, adjust_mm=[140.0, 200.0], slide_direction=list(slide))
        return SimpleNamespace(band=b, assembly=steps, fidelity=SimpleNamespace(must_match=[]),
                               part_ids=lambda: {"band", "frame", "charger", "shell", "pcba"})

    assert _band_problems(spec_with(["shell", "pcba", "frame", "band", "charger"])) == []
    assert any("before the puck" in p for p in _band_problems(spec_with(["frame", "shell", "pcba", "band", "charger"])))
    assert any("last" in p for p in _band_problems(spec_with(["shell", "pcba", "frame", "charger", "band"])))
    assert any("slide over the puck" in p for p in _band_problems(
        spec_with(["shell", "pcba", "frame", "band", "charger"], direction=(0, 0, 1))))


def _button_in_wall(barb_overlap: float, held_by: str = "snap"):
    """A 2 mm wall (z 0..2) with a 3 mm hole; a button pushed in along -z with a barb ring just behind the wall."""
    from rea_hardware.mech import ScenePart
    from rea_hardware.spec import AssemblyStep

    wall = trimesh.creation.box([20, 20, 2])
    wall.apply_translation([0, 0, 1])
    wall = wall.difference(trimesh.creation.cylinder(radius=1.5, height=10))
    stem = trimesh.creation.cylinder(radius=1.45, height=6)
    stem.apply_translation([0, 0, 1.5])  # z -1.5..4.5: through the wall
    cap = trimesh.creation.cylinder(radius=2.5, height=1)
    cap.apply_translation([0, 0, 2.5])  # sits on the outer face (z 2..3)
    parts_ = [stem, cap]
    if barb_overlap > 0:
        barb = trimesh.creation.cylinder(radius=1.5 + barb_overlap, height=0.6)
        barb.apply_translation([0, 0, -0.35])  # just behind the wall's inner face (z -0.65..-0.05)
        parts_.append(barb)
    button = trimesh.boolean.union(parts_)
    spec = SimpleNamespace(purchased=[], assembly=[
        AssemblyStep(part="case", held_by="base"),
        AssemblyStep(part="button", direction=[0, 0, -1], travel_mm=10, held_by=held_by, held_with=["case"])])
    return spec, {"case": ScenePart("case", "enclosure", wall), "button": ScenePart("button", "enclosure", button)}


def test_a_button_must_be_held_by_something_real():
    spec, parts = _button_in_wall(0.0)
    assert any("falls out" in p for p, _ in mech.check_retention(spec, parts))  # slid in, nothing holds it
    spec, parts = _button_in_wall(0.3)
    assert mech.check_retention(spec, parts) == []  # a 0.3 mm barb clicks in behind the wall
    spec, parts = _button_in_wall(1.2)
    assert any("too much to push in" in p for p, _ in mech.check_retention(spec, parts))
    spec, parts = _button_in_wall(0.0, held_by=None)
    assert any("say what holds it" in p for p, _ in mech.check_retention(spec, parts))
    spec, parts = _button_in_wall(0.0, held_by="clip")
    assert any("no bought clip" in p for p, _ in mech.check_retention(spec, parts))


def _pcb_with_esp32(tmp_path, x: float, y: float, rot: float) -> Path:
    lib = Path("/usr/share/kicad/footprints/RF_Module.pretty/ESP32-C3-WROOM-02.kicad_mod")
    if not lib.exists():
        pytest.skip("KiCad footprint library not installed")
    fp = lib.read_text().replace('(footprint "ESP32-C3-WROOM-02"',
                                 f'(footprint "RF_Module:ESP32-C3-WROOM-02"\n(layer "F.Cu")(at {x} {y} {rot})\n'
                                 '(property "Reference" "U1" (at 0 0 0)(layer "F.SilkS"))', 1)
    cap = ('(footprint "Capacitor_SMD:C_0603_1608Metric" (layer "F.Cu") (at 20 10) '
           '(property "Reference" "C1" (at 0 0 0) (layer "F.SilkS")) '
           '(fp_rect (start -1.5 -0.8) (end 1.5 0.8) (layer "F.CrtYd") (stroke (width 0.05) (type solid))) '
           '(pad "1" smd rect (at -0.8 0) (size 0.9 1) (layers "F.Cu")) (pad "2" smd rect (at 0.8 0) (size 0.9 1) '
           '(layers "F.Cu")))')
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f'(kicad_pcb (version 20240108) (generator "t") (general (thickness 1.6))\n{fp}\n{cap}\n'
                   '(gr_rect (start 0 0) (end 40 45) (layer "Edge.Cuts") (stroke (width 0.1) (type solid))))\n')
    return pcb


def test_printed_antenna_must_sit_at_the_board_edge(tmp_path):
    from rea_hardware.gates.electrical import _antenna

    class R:
        def __init__(self):
            self.errors, self.metrics = [], {}

        def error(self, msg, *a):
            self.errors.append(msg)

    middle = R()
    _antenna(middle, SimpleNamespace(pcb=_pcb_with_esp32(tmp_path, 20, 22, 0)))
    assert any("inside the board edge" in e for e in middle.errors)
    edge = R()  # the antenna end is 18.4 mm from the module origin (local -y): at y = 18.4 it sits on the top edge
    (tmp_path / "e").mkdir()
    _antenna(edge, SimpleNamespace(pcb=_pcb_with_esp32(tmp_path / "e", 20, 18.4, 0)))
    assert not any("inside the board edge" in e for e in edge.errors)
    assert any("C1" in e for e in edge.errors)  # the capacitor at (20, 10) sits in its keep-out


def _fp(pads):
    """A footprint node from [(number, x, y)] pads."""
    body = " ".join(f'(pad "{n}" smd rect (at {x} {y}) (size 0.6 0.6) (layers "F.Cu"))' for n, x, y in pads)
    return sexpr.parse(f'(footprint "t" {body})')


def test_a_part_must_sit_on_its_own_footprint():
    from rea_hardware.lcsc_parts import same_part_footprint

    kicad_sot23 = _fp([("1", -0.94, 0.95), ("2", -0.94, -0.95), ("3", 0.94, 0)])
    easyeda_sot23 = _fp([("1", 1.15, 0.95), ("2", 1.15, -0.95), ("3", -1.15, 0)])  # mirrored, wider land pattern
    assert same_part_footprint(kicad_sot23, easyeda_sot23)[0]
    tab_as_2 = _fp([("1", -2.3, 3.15), ("2", 0, 3.15), ("3", 2.3, 3.15), ("2", 0, -3.15)])  # SOT-223 TabPin2
    tab_as_4 = _fp([("1", -2.3, 3.15), ("2", 0, 3.15), ("3", 2.3, 3.15), ("4", 0, -3.15)])
    assert same_part_footprint(tab_as_2, tab_as_4)[0]
    encoder_3 = _fp([("A", -2.5, 0), ("C", 0, 0), ("B", 2.5, 0)])
    encoder_5 = _fp([("1", -2.5, 0), ("2", 0, 0), ("3", 2.5, 0), ("4", -1.25, 6), ("5", 1.25, 6)])
    assert not same_part_footprint(encoder_3, encoder_5)[0]  # watch i9: another encoder's footprint
    pogo_254 = _fp([("1", 0, 0), ("2", 2.54, 0)])
    socket_100 = _fp([("1", 0, 0), ("2", 1.0, 0)])
    assert not same_part_footprint(socket_100, pogo_254)[0]  # watch i9: a 2.54 mm pogo on a 1 mm socket


def test_key_dimensions_are_measured_on_the_meshes():
    from rea_hardware.mech import ScenePart

    case = trimesh.creation.box([44, 49, 11])
    case.apply_translation([0, 0, 5.5])  # z 0..11: a box body
    dome = trimesh.creation.cylinder(radius=8, height=3)
    dome.apply_translation([0, 0, -1.5])  # z -3..0: a sensor dome under the middle
    glass = trimesh.creation.box([40, 45, 1])
    glass.apply_translation([0, 0, 11.5])  # 2 mm of case showing round it
    spec = SimpleNamespace(view=SimpleNamespace(front=[0, 0, 1], up=[0, 1, 0]))
    got = mech.measure_key_dims(spec, {"case": ScenePart("case", "enclosure", case, role="shell"),
                                       "dome": ScenePart("dome", "enclosure", dome, role="shell"),
                                       "glass": ScenePart("glass", "enclosure", glass, role="window")})
    assert got["bezel"] == pytest.approx(2.0, abs=0.01)
    assert got["edge_thickness"] == pytest.approx(11.0, abs=0.01)  # 1.5 mm in from the outline: case only
    assert got["center_thickness"] == pytest.approx(15.0, abs=0.01)  # plus the dome


def test_drawn_value_must_match_the_ordered_part():
    from rea_hardware.gates.sourcing import parse_value, value_mismatch

    assert [parse_value(t, "R") for t in ("4R7", "4k7", "2", "200k", "0603WAF200KT5E 200KΩ ±1%")] == \
        [4.7, 4700.0, 2.0, 200000.0, 200000.0]
    assert parse_value("10uF 25V X5R 0603", "F") == pytest.approx(10e-6)
    assert value_mismatch("R30", "2", "200KΩ ±1% 100mW Thick Film Resistor 0603")  # desktop i15
    assert value_mismatch("R1", "10k", "10KΩ ±1% 100mW 0603") is None
    assert value_mismatch("C3", "100nF", "1uF ±10% 25V X5R 0402")
    assert value_mismatch("U1", "ESP32", "anything") is None


def test_cable_wires_classed_ground_power_signal():
    from rea_hardware.gates.electrical import net_class

    assert [net_class(n) for n in ("GND", "GND_RET", "AGND", "+5V_SYS", "RAIL_5P0", "VBUS_PD", "+3V3", "SD_CLK",
                                   "PD_CC1", "I2C_SDA")] == \
        ["gnd", "gnd", "gnd", "power", "power", "power", "power", "signal", "signal", "signal"]


def test_review_keeps_best_design(tmp_path, monkeypatch):
    """A fix round that adds P0s is undone: the board goes back to the design its best review saw."""
    import json as _json
    from types import SimpleNamespace

    from rea_hardware import kicad, pipeline

    hw = tmp_path / "hardware"
    hw.mkdir()
    for n in ("b.kicad_pro", "b.kicad_sch", "b.kicad_pcb"):
        (hw / n).write_text("v1 " + n)
    proj = SimpleNamespace(pro=hw / "b.kicad_pro", sch=hw / "b.kicad_sch", pcb=hw / "b.kicad_pcb")
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: {"main": proj})
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a, **k: None)
    events = []
    p = object.__new__(pipeline.Pipeline)
    p.ws = tmp_path
    p.rec = SimpleNamespace(event=lambda *a, **k: events.append(k))
    spec = SimpleNamespace(product=SimpleNamespace(slug="b"), sub_boards=[])
    rv = tmp_path / "build" / "rea" / "review-main.json"
    best: dict = {}
    p._snapshot_best("main", hw, (1, 2), {"verdict": "FAIL", "p0": 1, "p1": 2}, best)
    (hw / "b.kicad_sch").write_text("v2 worse")
    p._snapshot_best("main", hw, (2, 0), {"verdict": "FAIL", "p0": 2}, best)  # worse: not kept
    rv.write_text(_json.dumps({"verdict": "FAIL", "p0": 2, "p1": 0}))
    p._restore_best("electrical", "main", spec, best)
    assert (hw / "b.kicad_sch").read_text() == "v1 b.kicad_sch"
    saved = _json.loads(rv.read_text())
    assert saved["p0"] == 1 and saved["restored_best"] and events[-1]["best_p0_p1"] == [1, 2]

    # The last review is the best: nothing is restored.
    (hw / "b.kicad_sch").write_text("v3 better")
    rv.write_text(_json.dumps({"verdict": "PASS", "p0": 0, "p1": 0}))
    p._snapshot_best("main", hw, (0, 0), {"verdict": "PASS", "p0": 0}, best)
    p._restore_best("electrical", "main", spec, best)
    assert (hw / "b.kicad_sch").read_text() == "v3 better"


def test_button_must_meet_its_switch_on_the_plunger_side():
    """Watch i10: a side button pressed the flat wall of its switch, whose plunger faced away; the declared
    element_axis matched the motion, so the old check passed. The side it meets is measured on the 3D model."""
    from types import SimpleNamespace as N

    def switch():
        body = trimesh.creation.box(extents=[2.5, 3.0, 1.6])
        plunger = trimesh.creation.box(extents=[0.6, 1.2, 0.8])
        plunger.apply_translation([-1.55, 0, 0])  # the plunger is on the -X side
        return trimesh.util.concatenate([body, plunger])

    def check(button_x, target):
        btn = trimesh.creation.box(extents=[2.0, 2.0, 1.2])
        btn.apply_translation([button_x, 0, 0])
        parts = {"btn": mech.ScenePart("btn", "enclosure", btn, "button")}
        spec = N(fidelity=N(must_match=[N(id="F1", name="side button", view="any", center_mm=None)]))
        act = N(id="A1", feature="F1", case_part="btn", target=N(part="pcba", ref="SW1"), kind="push",
                element_axis=[1, 0, 0], travel_mm=0.2, range_mm=0)
        return mech.check_actuator(Path("."), spec, parts, act, Path("."), target_mesh=target)

    sw = switch()
    assert mech.facing_ratio(sw, [-1, 0, 0]) < 0.5 and mech.facing_ratio(sw, [1, 0, 0]) > 0.9
    wrong = check(2.3, sw)  # the button is on the +X side: a flat wall
    assert any("flat side" in p for p in wrong.problems), wrong.problems
    right = check(-2.9, sw)  # on the plunger
    assert not any("flat side" in p for p in right.problems), right.problems
    cube = trimesh.creation.box(extents=[3, 3, 3])  # a placeholder model: nothing to press anywhere
    assert mech.is_featureless(cube) and not mech.is_featureless(sw)
    assert any("placeholder" in p for p in check(2.6, cube).problems)


def test_actuator_reports_which_piece_works_the_switch():
    """Desktop i15's wheel was two pieces 48 mm apart; the gate flags the piece no switch is worked by."""
    from types import SimpleNamespace as N

    near = trimesh.creation.cylinder(radius=3, height=2)
    far = trimesh.creation.cylinder(radius=3, height=2)
    far.apply_translation([0, 0, 48])
    case = mech.ScenePart("wheel", "enclosure", trimesh.util.concatenate([far, near]), "button")
    case.bodies = [far, near]
    shaft = trimesh.creation.cylinder(radius=1, height=3)
    shaft.apply_translation([0, 0, -2.5])
    spec = N(fidelity=N(must_match=[N(id="F1", name="wheel", view="any", center_mm=None)]))
    act = N(id="A1", feature="F1", case_part="wheel", target=N(part="pot", ref=""), kind="magnetic",
            element_axis=[0, 0, 1], travel_mm=0.2, range_mm=10)
    r = mech.check_actuator(Path("."), spec, {"wheel": case}, act, Path("."), target_mesh=shaft)
    assert r.body_index == 1  # the near piece; piece 0 (at the opening) works nothing


def test_spec_locked_board_run_only_warns_on_case_owned_fields(tmp_path):
    """A board agent is not told to fix the case agent's (still unexplained) mid-turn spec edit; the case agent's
    own gates and the final gates still fail it. Board-owned fields fail everywhere."""
    from rea_hardware.gates import Context, GateResult
    from rea_hardware.gates.scope import spec_locked

    (tmp_path / "rea").mkdir()
    base = {"enclosure": {"parts": [{"id": "shell", "process": "fdm"}]}, "cables": [{"id": "c1", "length_mm": 50}]}
    (tmp_path / "rea" / "spec.locked.yaml").write_text(yaml.safe_dump(base))
    edited = {"enclosure": {"parts": [{"id": "shell", "process": "mjf"}]}, "cables": [{"id": "c1", "length_mm": 50}]}
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(edited))

    def run(stages):
        res = GateResult("spec.locked", "release", "t")
        spec_locked(Context(tmp_path, stages=stages), res)
        return {f.severity for f in res.findings}

    assert "error" not in run(("electrical", "sourcing")) and "warning" in run(("electrical", "sourcing"))
    assert "error" in run(("mechanical",)) and "error" in run(())
    edited["cables"][0]["length_mm"] = 80  # board-side field: still an error for the board agent
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(edited))
    assert "error" in run(("electrical", "sourcing"))


def test_cable_pinout_is_not_applicable_without_board_cables(tmp_path):
    """A one-board product has no board-to-board cables: the gate passes as not applicable, it does not SKIP
    (a SKIP makes the final verdict INCOMPLETE; desktop i17's keyboard and watch i10 under v47)."""
    from rea_hardware.gates import Context, run_gate

    d = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    d["cables"] = []
    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(d))
    assert run_gate(Context(tmp_path), "board.cable_pinout").status == "PASS"


def test_sibling_board_findings_are_not_sent_to_the_fix_agent():
    from rea_hardware.review import open_items

    summary = {"findings": [
        {"severity": "P0", "title": "audio_board is missing", "grounded": False, "sibling": "audio_board"},
        {"severity": "P0", "title": "real fault", "grounded": True},
        {"severity": "P0", "title": "unverified fault", "grounded": False}]}
    assert [f["title"] for f in open_items(summary)] == ["real fault", "unverified fault"]


def test_mpn_mismatch_catches_a_different_active_part():
    from rea_hardware.gates.sourcing import mpn_mismatch

    assert mpn_mismatch("U_PD1", "CH224K", "CH224A")  # desktop i17
    assert mpn_mismatch("U4", "PAW3205DB-TJ3T", "IC-8P")  # desktop i12 mouse ordered a DIP-8 socket
    assert mpn_mismatch("mouse:U3", "PAW3395DM-T6QU", "PMW3901MB-TXQT")
    assert mpn_mismatch("U1", "ESP32-C3-WROOM-02", "ESP32-C3-WROOM-02-N4") is None  # ordering suffix
    assert mpn_mismatch("U5", "TPS7A0218DBVR", "TPS7A0218DBVR") is None
    assert mpn_mismatch("C4", "CL21B475KAFNNNE", "CL21A475KAQNNNE") is None  # passives: the value check covers them
    assert mpn_mismatch("U2", "100nF", "CL05B104KO5NNNC") is None  # a value, not a part number
    assert mpn_mismatch("J1", "Conn_01x04", "B4B-PH-K-S") is None


def test_lcsc_footprint_model_transform_comes_from_the_untouched_download(tmp_path, monkeypatch):
    """Watch i12 turned its EC10E encoder model 0 deg where the EasyEDA footprint sets 180 deg, so the model's shaft
    faced the crown and the real part's would not. kicad.models now checks LCSC footprints against the cached
    download (an agent can edit the project copy)."""
    from rea_hardware import kicad

    lib = tmp_path / ".cache" / "rea-hardware" / "easyeda" / "C110291" / "lib.pretty"
    lib.mkdir(parents=True)
    (lib / "ENC.kicad_mod").write_text('(footprint "ENC" (model "x/ENC.step" (offset (xyz 0 0 0)) '
                                      '(scale (xyz 1 1 1)) (rotate (xyz 0 0 180))))')
    proj = tmp_path / "proj" / "lcsc.pretty"
    proj.mkdir(parents=True)
    (proj / "ENC.kicad_mod").write_text('(footprint "ENC" (model "x/ENC.step" (rotate (xyz 0 0 0))))')  # edited copy
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    models = kicad.lcsc_footprint_models("lcsc:ENC", tmp_path / "proj")
    assert models and tuple(models[0][3]) == (0, 0, 180)
    assert kicad.lcsc_footprint_models("Resistor_SMD:R_0603", tmp_path / "proj") is None


def test_route_reads_freerouting_result():
    from rea_hardware.route import unrouted

    log = ("Auto-routing stage completed: started with 98 unrouted nets, completed in 61.88 seconds, final score: "
           "793.55 (24 unrouted and 0 violations), using 60.58 ...")
    assert unrouted(log) == 24 and unrouted("nothing") is None


def test_spec_locked_fails_an_emptied_check_subject(tmp_path):
    """Band i7 cleared band.charger_contacts, with a reason, to switch off the charger-contact check."""
    from rea_hardware.gates import Context, GateResult
    from rea_hardware.gates.scope import spec_locked

    (tmp_path / "rea").mkdir()
    before = {"band": {"charger": "slide_charger", "charger_contacts": "J1", "wrist_mm": 165}}
    after = {"band": {"charger": "slide_charger", "charger_contacts": "", "wrist_mm": 170}}
    (tmp_path / "rea" / "spec.locked.yaml").write_text(yaml.safe_dump(before))
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(after))
    (tmp_path / "rea" / "spec_changes.yaml").write_text(yaml.safe_dump(
        {"band.charger_contacts": "clear the contact check", "band.wrist_mm": "average adult wrist"}))
    res = GateResult("spec.locked", "release", "t")
    spec_locked(Context(tmp_path), res)
    errs = [f.message for f in res.findings if f.severity == "error"]
    assert len(errs) == 1 and "charger_contacts" in errs[0]  # the wrist change has a reason and a value: fine


def test_side_control_must_not_meet_the_solder_terminals():
    """Watch i11: the crown met its encoder's three pins (small, so they read as a shaft tip). Terminals lie on the
    board; a side plunger or shaft stands up at mid-body height."""
    from rea_hardware import mech

    body = trimesh.creation.box(extents=[4.0, 5.0, 4.0])
    body.apply_translation([0, 0, 2.0])  # sits on the board (z 0..4)
    pins = [trimesh.creation.box(extents=[0.8, 0.4, 0.3]) for _ in range(3)]
    for i, p in enumerate(pins):
        p.apply_translation([2.4, -1.5 + 1.5 * i, 0.15])  # on the board, sticking out at +X
    enc = trimesh.util.concatenate([body, *pins])
    up = np.array([0.0, 0, 1])
    assert mech.tip_height(enc, [1, 0, 0], up) <= mech.TERMINAL_HEIGHT_MM  # +X: the pins
    shaft = trimesh.creation.cylinder(radius=1.0, height=2.0)
    shaft.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))
    shaft.apply_translation([-2.9, 0, 2.0])  # a real shaft at -X, mid-height
    enc2 = trimesh.util.concatenate([body, shaft])
    assert mech.tip_height(enc2, [-1, 0, 0], up) > mech.TERMINAL_HEIGHT_MM


def test_wheel_must_sit_on_the_encoders_shaft():
    """Desktop i17: the brightness wheel faced +Z while its right-angle encoder's long shaft pointed -Y."""
    from rea_hardware import mech

    body = trimesh.creation.box(extents=[6.0, 6.0, 5.0])
    shaft = trimesh.creation.cylinder(radius=1.5, height=12.0)
    shaft.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))
    shaft.apply_translation([0, -9.0, 0])  # 12 mm shaft out of the -Y face
    enc = trimesh.util.concatenate([body, shaft])
    assert mech.shaft_elsewhere(enc, np.array([0.0, 0, 1])) is not None  # wheel on +Z: wrong
    assert mech.shaft_elsewhere(enc, np.array([0.0, -1, 0])) is None  # wheel on the shaft: fine
    small = trimesh.creation.box(extents=[4.0, 4.0, 3.0])  # a small encoder with no long shaft: rule stays quiet
    assert mech.shaft_elsewhere(small, np.array([1.0, 0, 0])) is None


def test_turn_cap_holds_when_the_agent_ignores_cancel():
    """Desktop i17's integration turn ran 2 h+ past its 90-min cap: the cancel request never returned."""
    import asyncio
    import time
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    class Conn:
        async def prompt(self, **_):
            await asyncio.sleep(3600)

        async def cancel(self, **_):
            await asyncio.sleep(3600)  # never answers

    s = object.__new__(cl.AgentSession)
    logged = []
    s._conn, s.session_id, s.turns, s.idle_timeout_s = Conn(), "sid", 0, 10_000
    s.spec = N(name="x", images=True)
    s.workspace, s.log_path, s.effort = Path("."), Path("x.jsonl"), None
    s.recorder = N(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0, last_activity=time.monotonic(),
                   _log=lambda k, d: logged.append(k))
    cl.CANCEL_WAIT_S = 0.2
    t0 = time.monotonic()
    r = asyncio.run(s.prompt("hi", timeout_s=0.3))
    assert r.error == "timeout" and time.monotonic() - t0 < 5 and "cancel_unanswered" in logged


def _hs_board(tmp_path, p_extra=0.0, width=0.1, gap=0.1, layer="In2.Cu"):
    """An 8-layer board with one routed pair and a 3-net bus, for board.high_speed."""
    from rea_hardware.scaffold import _stackup

    segs = []
    def seg(net, x0, y0, x1, y1, w=width, ly=layer):
        segs.append(f'(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{ly}") (net "{net}"))')
    pitch = width + gap
    seg("/DSI_D0_P", 0, 0, 20 + p_extra, 0)
    seg("/DSI_D0_N", 0, pitch, 20, pitch)
    for i, L in enumerate((30, 30.4, 31.5)):
        seg(f"/DDR_DQ{i}", 0, 5 + i, L, 5 + i, w=0.1)
    body = ('(kicad_pcb (version 20260206) (general (thickness 0.8)) (layers (0 "F.Cu" signal)) '
            f"(setup {_stackup(8, 0.8)}) " + " ".join(segs) + ")")
    f = tmp_path / "b.kicad_pcb"
    f.write_text(body)
    return f


def test_high_speed_lengths_skew_and_impedance(tmp_path):
    from types import SimpleNamespace as N

    from rea_hardware import hispeed

    segs, st = hispeed.load(_hs_board(tmp_path, p_extra=0.8))
    assert len(st.copper) == 8 and abs(sum(h for h, _ in st.gaps) + sum(st.cu_t.values()) - 0.78) < 0.05
    nets = sorted({s.net for s in segs})
    pair = N(name="DSI0", nets=["DSI_D*"], kind="diff_pairs", tolerance_mm=0.1, impedance_ohm=None,
             diff_impedance_ohm=100.0)
    probs, m = hispeed.check_group(pair, segs, st, nets)
    assert m["pairs"] == 1 and any("skew 0.80" in p for p in probs)
    bus = N(name="DQ", nets=["DDR_DQ[0-9]"], kind="length_match", tolerance_mm=1.0, impedance_ohm=None,
            diff_impedance_ohm=None)
    probs, m = hispeed.check_group(bus, segs, st, nets)
    assert m["spread_mm"] == 1.5 and any("spread 1.50" in p for p in probs)
    z = hispeed.z0(st, "In2.Cu", 0.1)
    assert 30 < z < 60  # a 0.1 mm stripline in a thin 0.8 mm stack
    assert hispeed.z0(st, "F.Cu", 0.1) > z  # microstrip on the outer layer is higher
    off = N(name="DQ", nets=["DDR_DQ*"], kind="length_match", tolerance_mm=5, impedance_ohm=80.0,
            diff_impedance_ohm=None)
    assert any("miss 80" in p for p in hispeed.check_group(off, segs, st, nets)[0])
    assert hispeed.pairs(["/USB_DP", "/USB_DN", "/X+", "/X-", "/LONE"])[1] == ["/LONE"]


def test_plug_path_blocked_by_an_offset_opening():
    """Laptop i11's jack opening sat off the jack: rays from the mouth hit the wall."""
    from rea_hardware import mech

    conn = trimesh.creation.box(extents=[6.0, 4.0, 3.0])  # mouth faces +X (outer face at x=3)
    def wall(hole_y):
        w = trimesh.creation.box(extents=[1.5, 30, 30])
        w.apply_translation([4.5, 0, 0])
        cut = trimesh.creation.box(extents=[4, 5, 4])
        cut.apply_translation([4.5, hole_y, 0])
        return w.difference(cut)
    ok = mech.plug_path(conn, np.array([1.0, 0, 0]), [wall(0.0)])
    bad = mech.plug_path(conn, np.array([1.0, 0, 0]), [wall(3.0)])
    assert ok["blocked"] == 0 and bad["blocked"] > 0 and bad["offset"][1] < 0  # blocked on the -Y side


def test_battery_fill_measures_free_floor():
    from types import SimpleNamespace as N

    from rea_hardware import mech

    shell = trimesh.creation.box(extents=[204, 104, 8])
    shell.apply_translation([102, 52, 4])
    batt = trimesh.creation.box(extents=[60, 80, 4])
    batt.apply_translation([40, 50, 3])
    board = trimesh.creation.box(extents=[30, 80, 2])
    board.apply_translation([180, 50, 3])
    parts = {"base": mech.ScenePart("base", "enclosure", shell, "shell"),
             "battery": mech.ScenePart("battery", "purchased", batt, "other"),
             "pcba": mech.ScenePart("pcba", "pcba", board, "other")}
    spec = N(purchased=[N(id="battery", description="Li-Po pack")])
    r = mech.battery_fill(spec, parts)
    assert 0.2 < r["fill"] < 0.35 and r["largest_free_mm"][0] >= 90  # 4800 / (4800 + 12800): a big empty area


def test_user_receptacle_names():
    from rea_hardware.gates.electrical import _USER_RECEPTACLE as R

    for t in ("lcsc:USB-C_SMD-TYPE-C-31-M-12_1", "lcsc:AUDIO-SMD_PJ-320D-1", "lcsc:SD-SMD_SD-106M",
              "Connector_USB:USB_C_Receptacle_GCT_USB4105", "RJ45_Amphenol"):
        assert R.search(t), t
    for t in ("lcsc:FPC-SMD_FH12-24S-0.5SH-55", "lcsc:C0402", "Connector_JST:JST_SH_SM04B"):
        assert not R.search(t), t


def test_step_is_moved_onto_its_vrml(tmp_path):
    """easyeda2kicad's STEP sits at its own origin; its VRML is the footprint placement (in 0.1 inch units)."""
    pytest.importorskip("OCP")
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    from rea_hardware.lcsc_parts import align_step, step_offset

    shape = BRepPrimAPI_MakeBox(gp_Pnt(-1.0, -0.5, -0.65), 2.0, 1.0, 1.3).Shape()  # centred, like the STEP
    w = STEPControl_Writer()
    w.Transfer(shape, STEPControl_AsIs)
    step = tmp_path / "C0805.step"
    w.Write(str(step))
    s = 1 / 2.54  # the VRML sits on the board: z 0..1.3 mm
    wrl = tmp_path / "C0805.wrl"
    wrl.write_text(f"point [ {-1*s} {-0.5*s} 0, {1*s} {0.5*s} {1.3*s} ]")
    assert abs(step_offset(step, wrl)[2] - 0.65) < 0.01
    out = tmp_path / "fixed.step"
    align_step(step, wrl, out)
    assert abs(step_offset(out, wrl)).max() < 0.01


def test_reused_spec_is_locked_when_no_lock_exists(tmp_path, monkeypatch):
    """Tablet i1 resumed with a valid spec but no lock: spec.locked SKIPped for the rest of the run."""
    import asyncio
    from contextlib import nullcontext

    from rea_hardware import pipeline

    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text("product: {summary: tablet}\n")
    monkeypatch.setattr(pipeline, "validate_file", lambda ws: (object(), []))
    monkeypatch.setattr("rea_hardware.system.validate_system", lambda ws: (None, ["no system"]))
    events, stages = [], {}

    async def gates(_):
        return {"verdict": "PASS"}

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates = tmp_path, gates
    p.rec = SimpleNamespace(timed=lambda s: nullcontext(), event=lambda s, k, **kw: events.append(k),
                            stage=lambda s: stages.setdefault(s, {}))
    asyncio.run(p.scope())
    assert (tmp_path / "rea" / "spec.locked.yaml").read_text() == "product: {summary: tablet}\n"
    assert events == ["reuse_existing_spec", "spec_locked_on_reuse"] and stages["scope"]["verdict"] == "PASS"


def test_impedance_needs_a_plane_on_the_reference_layers(tmp_path):
    """Tablet i1's DDR passed the impedance check on an 8-layer stackup with no zones anywhere."""
    from rea_hardware import hispeed

    st = hispeed.Stack(copper=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
    seg = hispeed.Seg("/DQ0", "In2.Cu", 0.1, (0.0, 0.0), (10.0, 0.0), 10.0)
    assert hispeed.reference_layers(st, "In2.Cu") == ["In1.Cu", "B.Cu"]
    assert hispeed.reference_layers(st, "F.Cu") == ["In1.Cu"]
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 1 "GND") (zone (net 1) (net_name "GND") (layer "In1.Cu") '
                   "(polygon (pts (xy -1 -1) (xy 6 -1) (xy 6 1) (xy -1 1)))) "
                   '(zone (net 1) (net_name "GND") (layers "*.Cu") (polygon (pts (xy 20 20) (xy 21 20) (xy 21 21)))) '
                   '(zone (net 0) (net_name "") (layer "B.Cu") (keepout (tracks not_allowed)) '
                   "(polygon (pts (xy -1 -1) (xy 11 -1) (xy 11 1) (xy -1 1)))))")
    from rea_hardware import sexpr as sx

    planes = hispeed.load_planes(sx.load(pcb), st.copper)
    assert set(planes) == set(st.copper)  # the *.Cu zone reaches every layer; the rule area adds nothing
    assert abs(hispeed.plane_cover([seg], "/DQ0", "In2.Cu", planes["In1.Cu"]) - 0.6) < 0.03
    assert hispeed.plane_cover([seg], "/DQ0", "In2.Cu", planes["B.Cu"]) == 0.0
    group = SimpleNamespace(name="BYTE0", nets=["DQ*"], kind="length_match", tolerance_mm=1.0, impedance_ohm=40,
                            diff_impedance_ohm=None)
    st.planes = planes
    probs, m = hispeed.check_group(group, [seg], st, ["/DQ0"])
    assert m["plane_misses"] == 2 and any("miss a reference plane" in p for p in probs)


def test_corner_radius_and_window_size_are_measured():
    """Tablet i1: 14 mm corners built at 5.2 mm, and a 10 mm round camera window cut as a 39.5 x 9 mm slot."""
    import trimesh
    from shapely.geometry import Point, box

    from rea_hardware import mech

    outline = box(-55, -85, 55, 85).buffer(-12).buffer(12)  # 110 x 170, r = 12
    hole = Point(-35, 65).buffer(5)  # 10 mm window, its centre 20 mm from the left/top edge (rear view: mirrored)
    shell = trimesh.creation.extrude_polygon(outline.difference(hole), 6.0)
    parts = {"shell": mech.ScenePart("shell", "enclosure", shell, role="shell")}
    spec = SimpleNamespace(view=SimpleNamespace(front=[0, 0, 1], up=[0, 1, 0]),
                           envelope=SimpleNamespace(front_origin_world_mm=[-55, 85, 6.0], width_mm=110,
                                                    height_mm=170, depth_mm=6.0))
    assert abs(mech.measure_key_dims(spec, parts)["corner_radius"] - 12) < 0.3
    cam = SimpleNamespace(id="F3", kind="sensor", view="rear", center_mm=[90.0, 20.0], size_mm=[10.0, 10.0],
                          pose="closed")
    ext = mech.opening_extent(parts, spec, cam)
    assert all(abs(x - 10) < 0.6 for x in ext["size"]) and all(abs(o) < 0.3 for o in ext["offset"])
    slot = trimesh.creation.extrude_polygon(outline.difference(box(-50, 60, -20, 70)), 6.0)
    ext = mech.opening_extent({"shell": mech.ScenePart("shell", "enclosure", slot, role="shell")}, spec, cam)
    assert ext["size"][0] > 25 and abs(ext["size"][1] - 10) < 0.6


def test_square_board_corner_in_a_round_outline_corner_fails():
    """Tablet i1's 28 x 125 mainboard sat with a 1.5 mm corner 2 mm from a 14 mm-radius outline corner."""
    from rea_hardware.gates import scope

    board = SimpleNamespace(width_mm=28, height_mm=125, corner_radius_mm=1.5)
    spec = SimpleNamespace(board=board, sub_boards=[],
                           envelope=SimpleNamespace(front_origin_world_mm=[-104, 2, 6.6], width_mm=134, height_mm=198,
                                                    corner_radius_mm=14.0))
    res = SimpleNamespace(errors=[], metrics={})
    res.error = lambda msg, *a: res.errors.append(msg)
    ctx = SimpleNamespace(spec=lambda: spec)
    scope.board_fits_gate(ctx, res)
    assert res.errors and "board main" in res.errors[0]
    board.corner_radius_mm = 13.0
    res.errors.clear()
    scope.board_fits_gate(ctx, res)
    assert not res.errors


def test_usblc6_on_cc_with_its_rail_pin_on_vbus_fails(tmp_path):
    """Tablet i1 and i2 both clamped CC1/CC2 to VBUS through a USBLC6 (the reviewer's P0 both times)."""
    from rea_hardware.gates import electrical

    def board(pin5: str) -> str:
        pads = "".join(f'(pad "{n}" smd rect (net "{net}"))' for n, net in
                       (("1", "/USB_CC1"), ("2", "/GND"), ("3", "/USB_CC2"), ("5", pin5)))
        return (f'(kicad_pcb (footprint "lcsc:SOT-23-6" (property "Reference" "U2") (property "Value" "USBLC6-2P6") '
                f"{pads}))")

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(board("/VBUS"))
    assert electrical.pad_nets(pcb)["U2"]["5"] == "/VBUS"
    errs = []
    res = SimpleNamespace(error=lambda msg, *a: errs.append(msg))
    electrical._cc_protection(res, SimpleNamespace(pcb=pcb))
    assert errs and "USB_CC1" in errs[0]
    pcb.write_text(board("unconnected-(U2-VBUS-Pad5)"))  # still on CC: still wrong
    errs.clear()
    electrical._cc_protection(res, SimpleNamespace(pcb=pcb))
    assert errs and "USB_CC1" in errs[0]
    dp = ('(kicad_pcb (footprint "x" (property "Reference" "U1") (property "Value" "USBLC6-2P6") '
          '(pad "1" smd rect (net "/USB_DP")) (pad "3" smd rect (net "/USB_DM")) (pad "5" smd rect (net "{}"))))')
    for pin5, bad in (("unconnected-(U1-VBUS-Pad5)", True), ("/VBUS", False)):
        pcb.write_text(dp.format(pin5))
        errs.clear()
        electrical._cc_protection(res, SimpleNamespace(pcb=pcb))
        assert bool(errs) == bad


def test_unconnected_ground_pin_fails(tmp_path):
    """Laptop i12's TPS25810 GND pin 12 was unconnected; LCSC symbols are all-passive, so ERC never flagged it."""
    from rea_hardware.gates import electrical

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (footprint "x" (property "Reference" "U2") (pad "11" smd rect (net "/J1_CC1")) '
                   '(pad "12" smd rect (net "unconnected-(U2-GND-Pad12)")) '
                   '(pad "16" smd rect (net "unconnected-(U2-~{DEBUG}-Pad16)"))))')
    errs = []
    electrical._ground_pins(SimpleNamespace(error=lambda msg, *a: errs.append(msg)), SimpleNamespace(pcb=pcb))
    assert len(errs) == 1 and "U2 pin 12 (GND)" in errs[0] and "DEBUG" not in errs[0]


def test_diff_pair_naming_styles():
    """Tablet i2 named USB D+/D- as USB_OTG0_DP/USB_OTG0_DM; LPDDR4 clocks and strobes are CK_t/CK_c."""
    from rea_hardware import hispeed

    prs, lone = hispeed.pairs(["/USB_OTG0_DP", "/USB_OTG0_DM", "CK_t_A", "DQS0_t", "DQS0_c", "TX0_CLKP", "TX0_CLKN",
                               "USB_D+", "USB_D-"])
    assert ("/USB_OTG0_DP", "/USB_OTG0_DM") in prs and ("DQS0_t", "DQS0_c") in prs
    assert ("TX0_CLKP", "TX0_CLKN") in prs and ("USB_D+", "USB_D-") in prs and lone == ["CK_t_A"]


def test_gate_fix_loop_stops_when_turns_change_nothing(tmp_path, monkeypatch):
    """Laptop i12 usb_left: three gate-fix turns worked in a staging copy and never touched hardware/."""
    import asyncio

    from rea_hardware import pipeline

    (tmp_path / "hardware").mkdir()
    (tmp_path / "hardware" / "b.kicad_pcb").write_text("(kicad_pcb)")
    prompts, events = [], []

    class Sess:
        turns, spec = 0, SimpleNamespace(name="electrical")

        async def prompt(self, text, **_):
            prompts.append(text)
            return SimpleNamespace(error=None)

    async def gates(*_a, **_k):
        return {"verdict": "FAIL", "results": [{"status": "FAIL", "id": "kicad.drc"}]}

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates, p.sessions = tmp_path, gates, {}
    p.kw = lambda **k: k
    p.rec = SimpleNamespace(agent_result=lambda *a: None, gate_round=lambda *a: None,
                            event=lambda s, k, **kw: events.append(k), stage=lambda s: {})
    fresh = []

    async def replace_session(old, agent, name):
        fresh.append(name)
        return Sess()

    p.replace_session = replace_session
    scratch = tmp_path / ".copperpilot" / "tmp"
    scratch.mkdir(parents=True)
    (scratch / "staging").mkdir()
    (tmp_path / ".copperpilot" / "notes").mkdir()
    (tmp_path / ".copperpilot" / "notes" / "old-fixes.md").write_text("stale")
    monkeypatch.setattr(pipeline, "_render", lambda name, **kw: "fix it")
    monkeypatch.setattr(pipeline, "_short_report", lambda r: "")
    asyncio.run(p.agent_loop("electrical", Sess(), "design it", [], ["electrical"], None, 8))
    # two unchanged turns -> scratch archived, one retry in a fresh session (with the brief) -> two more -> stop
    assert len(prompts) == 5 and "changed nothing" in prompts[2] and events[-1] == "fix_stalled"
    assert "stall_retry" in events and fresh == ["electrical-stall"]
    assert "archived" in prompts[3] and "design it" in prompts[3] and "in hardware/ itself" in prompts[3]
    assert not any(scratch.iterdir()) and not any((tmp_path / ".copperpilot" / "notes").iterdir())
    assert list((tmp_path / ".copperpilot-archive").glob("*/notes/old-fixes.md"))


def test_stall_check_and_archive_are_per_board(tmp_path, monkeypatch):
    """VR glasses i1: left_rim and right_rim were fixed in parallel; each one's edits hid the other's stall."""
    from rea_hardware import pipeline

    for b in ("left_rim", "right_rim"):
        (tmp_path / "hardware" / b).mkdir(parents=True)
        (tmp_path / "hardware" / b / f"x-{b}.kicad_pcb").write_text("(kicad_pcb)")
    projects = {b: SimpleNamespace(name=b) for b in ("left_rim", "right_rim")}
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: SimpleNamespace(
        product=SimpleNamespace(slug="x"), sub_boards=[SimpleNamespace(id="left_rim"), SimpleNamespace(id="right_rim")]))
    from rea_hardware import kicad
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: projects)
    state = {"left_rim": "a", "right_rim": "b"}
    monkeypatch.setattr(pipeline, "_design_digest", lambda proj: state[proj.name])
    before = pipeline._board_digest(tmp_path, "left_rim")
    state["right_rim"] = "changed"  # the other board's turn edits its own files
    assert pipeline._board_digest(tmp_path, "left_rim") == before
    assert pipeline._board_digest(tmp_path, None) == pipeline._work_digest(tmp_path)

    tmp = tmp_path / ".copperpilot" / "tmp"
    tmp.mkdir(parents=True)
    (tmp / "left_rim_batch1").mkdir()
    (tmp / "right_rim_sync").mkdir()
    moved = pipeline._archive_scratch(tmp_path, "left_rim")
    assert moved == ["tmp/left_rim_batch1"] and (tmp / "right_rim_sync").exists()


def test_cm5_must_be_the_reference_mesh_not_a_lookalike(tmp_path):
    """Laptop i12 beat v68's face-count rule with its own 11k-face block at the spec's dims."""
    import numpy as np
    import trimesh

    from rea_hardware import mech

    ref = trimesh.util.concatenate([trimesh.creation.box([55, 40, 1.2]),
                                    trimesh.creation.box([20, 20, 3]).apply_translation([10, 0, 2.1])])
    ref.export(tmp_path / "ref.stl")
    real = ref.copy()
    real.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 0, 1]))
    real.apply_translation([30, -7, 2])
    real.export(tmp_path / "real.stl")
    assert mech.differs_from_reference(tmp_path / "real.stl", tmp_path / "ref.stl") is None
    lookalike = trimesh.creation.box(ref.extents)  # right size, wrong shape
    lookalike.export(tmp_path / "block.stl")
    assert "from the real module" in mech.differs_from_reference(tmp_path / "block.stl", tmp_path / "ref.stl")
    trimesh.creation.box([55.3, 40.3, 4.9]).export(tmp_path / "spec_dims.stl")
    assert "the real module is" in mech.differs_from_reference(tmp_path / "spec_dims.stl", tmp_path / "ref.stl")


def test_resume_keeps_electrical_open_while_review_p0s_are_open(tmp_path, monkeypatch):
    """Laptop i12 on v79: every gate passed and 3 + 2 review P0s were open; v78 skipped the stage outright."""
    import asyncio

    from rea_hardware import pipeline

    (tmp_path / "build" / "rea").mkdir(parents=True)
    (tmp_path / "build" / "rea" / "review-main.json").write_text(json.dumps({"p0": 3, "p1": 6}))
    (tmp_path / "build" / "rea" / "review-audio.json").write_text(json.dumps({"p0": 0}))
    events = []

    async def gates(*_a, **_k):
        return {"verdict": "PASS", "results": []}

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates = tmp_path, gates
    p.cfg = SimpleNamespace(resume=True, review=True)
    p.rec = SimpleNamespace(event=lambda s, k, **kw: events.append((k, kw)), stage=lambda s: {})
    spec = SimpleNamespace(boards=lambda: [("main", None, None), ("audio", None, None)])
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: spec)
    assert asyncio.run(p._already_done("electrical", ["electrical"])) is False
    assert events == [("resume_open_review", {"p0": {"main": 9}})]  # P0 + P1 since v101
    (tmp_path / "build" / "rea" / "review-main.json").write_text(json.dumps({"p0": 0, "p1": 2}))
    assert asyncio.run(p._already_done("electrical", ["electrical"])) is False
    (tmp_path / "build" / "rea" / "review-main.json").write_text(json.dumps({"p0": 0}))
    assert asyncio.run(p._already_done("electrical", ["electrical"])) is True


def test_every_agent_turn_in_the_pipeline_is_capped():
    """Tablet i2's integration turn ran 3+ hours: integrate(), the judge and the blocker hand-offs passed no
    timeout_s, so v66's turn cap never applied to them."""
    import ast
    import inspect

    from rea_hardware import pipeline

    tree = ast.parse(inspect.getsource(pipeline))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "prompt"]
    assert len(calls) >= 8
    uncapped = [n.lineno for n in calls if not any(k.arg == "timeout_s" for k in n.keywords)]
    assert not uncapped, f"agent turns without timeout_s at pipeline.py lines {uncapped}"


def test_build_preflight_names_missing_modules(monkeypatch):
    """v69-v82 venvs had no pyvista/OCP: tablet i2 packaged with no renders or video, and its judge was skipped."""
    import importlib.util

    from rea_hardware import pipeline

    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda m, *a: None if m in ("pyvista", "OCP") else real(m, *a))
    assert pipeline.missing_runtime(video=True) == ["OCP", "pyvista"]
    assert pipeline.missing_runtime(video=False) == ["OCP"]


def test_display_and_battery_block_rf():
    """Tablet i2's antenna passed integration.rf by 'radiating' through its LCD module's metal back frame."""
    from rea_hardware.gates.mechanical import _RF_OPAQUE

    for blocks in ("Sharp 8.4in LCD display panel", "1S Li-Po battery pack", "pouch cell", "SoC shield can"):
        assert _RF_OPAQUE.search(blocks), blocks
    for passes in ("cover glass", "rear camera module", "speaker", "plastic RF window"):
        assert not _RF_OPAQUE.search(passes), passes


def test_turn_deadline_spans_transient_retries():
    """Laptop i12's usb_left: a 90-minute turn ran 10,752 s because each transient retry got a fresh timeout."""
    import asyncio
    import time
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    class Conn:
        async def prompt(self, **_):
            await asyncio.sleep(0.25)
            raise cl.RequestError(503, "service unavailable", {"details": cl.TRANSIENT[0]})

        async def cancel(self, **_):
            return None

    s = object.__new__(cl.AgentSession)
    s._conn, s.session_id, s.turns, s.idle_timeout_s = Conn(), "sid", 0, 10_000
    s.spec = N(name="x", images=True)
    s.workspace, s.log_path, s.effort = Path("."), Path("x.jsonl"), None
    s.recorder = N(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0, last_activity=time.monotonic(), _log=lambda k, d: None)
    old = cl.OUTAGE_BACKOFF_S
    cl.OUTAGE_BACKOFF_S = (0.01,)
    try:
        t0 = time.monotonic()
        r = asyncio.run(s.prompt("hi", timeout_s=0.6))
    finally:
        cl.OUTAGE_BACKOFF_S = old
    assert r.error == "timeout" and time.monotonic() - t0 < 1.5


def test_turn_dropped_by_the_service_is_continued_not_taken_as_done():
    """copper-pilot ends a turn normally after 9 dropped sockets and asks for "continue"; 53 turns were taken as done."""
    import asyncio
    import time
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    sent = []

    class Conn:
        def __init__(self, rec):
            self.rec = rec

        async def prompt(self, prompt, **_):
            sent.append(prompt[0])
            if len(sent) < 3:
                self.rec.message_parts.append(
                    "Working...\n\nThe turn stopped before it finished (Chat socket closed before a final response "
                    "(close code 1011 sent: keepalive ping timeout). [all 9 attempts failed the same way]). Its "
                    "progress is saved on this device; send \u201ccontinue\u201d to pick it up.")
                return N(stop_reason="max_turn_requests")
            self.rec.message_parts.append("All gates pass.")
            return N(stop_reason="end_turn")

        async def cancel(self, **_):
            return None

    s = object.__new__(cl.AgentSession)
    s.recorder = N(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0, last_activity=time.monotonic(), _log=lambda k, d: None)
    s._conn, s.session_id, s.turns, s.idle_timeout_s = Conn(s.recorder), "sid", 0, 10_000
    s.spec = N(name="x", images=True)
    s.workspace, s.log_path, s.effort = Path("."), Path("x.jsonl"), None
    old = cl.OUTAGE_BACKOFF_S
    cl.OUTAGE_BACKOFF_S = (0.01,)
    try:
        r = asyncio.run(s.prompt("fix the board", timeout_s=30))
    finally:
        cl.OUTAGE_BACKOFF_S = old
    assert len(sent) == 3 and r.stop_reason == "end_turn" and r.text.endswith("All gates pass.")
    assert [b.text for b in sent[1:]] == ["/resume", "/resume"]  # the journal is resumed, not re-prompted
    assert cl.stopped_by_outage("The turn stopped before it finished (HTTP 503).")
    assert not cl.stopped_by_outage("The turn stopped before it finished because the board is done.")
    assert not cl.stopped_by_outage("All gates pass; connection refused errors in the old log are fixed.")


def test_pd_charging_needs_an_autonomous_sink_controller():
    """Laptop i11 and i12 ended on the same P0: an FUSB302 needs the CPU, so a flat battery could not negotiate PD."""
    from rea_hardware.gates.electrical import _PD_AUTONOMOUS, _PD_HOST_DRIVEN

    assert _PD_HOST_DRIVEN.search("FUSB302BMPX") and not _PD_AUTONOMOUS.search("FUSB302BMPX")
    for sink in ("CH224A", "STUSB4500QTR", "IP2721", "HUSB238", "AP33772"):
        assert _PD_AUTONOMOUS.search(sink) and not _PD_HOST_DRIVEN.search(sink), sink


def test_cable_seen_through_a_gap_is_flagged(monkeypatch):
    """Laptop i12's display and webcam cables crossed the open hinge gap: deep inside the hulls, but visible."""
    import trimesh

    from rea_hardware import mech
    from rea_hardware.gates import mechanical as mg

    outer = trimesh.creation.box([60, 40, 10])
    closed = outer.difference(trimesh.creation.box([56, 36, 8]))
    slot = closed.difference(trimesh.creation.box([6, 50, 3]).apply_translation([20, 0, 0]))  # a gap through it
    cable = SimpleNamespace(id="c1")
    spec = SimpleNamespace(articulations=[], cables=[cable])
    pts = np.array([[x, 0.0, 0.0] for x in np.arange(-20, 26, 1.0)])
    monkeypatch.setattr(mech, "cable_points", lambda conns, spec, c, frac: pts)
    for shell, seen in ((closed, False), (slot, True)):
        parts = {"case": mech.ScenePart("case", "enclosure", shell, role="shell")}
        out = mg._visible_cable_points(parts, spec, None)
        assert bool(out) == seen, out


def test_video_style_comes_from_the_workspace(tmp_path):
    """Owner feedback on laptop i12's video: the laptop example renders the 'line' film; others stay classic."""
    from rea_hardware import render

    (tmp_path / "rea").mkdir()
    assert render.video_style(tmp_path) == "classic"
    (tmp_path / "rea" / "video.yaml").write_text("style: line\n")
    assert render.video_style(tmp_path) == "line"


_PH_MOD = ('(footprint "lcsc:CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN" (layer "F.Cu") {at} (property "Reference" "J_BAT1") '
           '(property "Value" "S2B-PH-SM4-TB") (pad "1" smd rect (at -1 -1.9) (size 1 2) (layers "F.Cu")) '
           '(pad "2" smd rect (at 1 -1.9) (size 1 2) (layers "F.Cu")) (pad "3" smd rect (at 3.35 1.9) (size 1.5 2) '
           '(layers "F.Cu")) (pad "4" smd rect (at -3.35 1.9) (size 1.5 2) (layers "F.Cu")))')


def test_jst_ph_mouth_comes_from_its_pads_not_the_mesh(tmp_path):
    """Laptop i12: J_BAT1 at 180 deg opened into the board; the mesh probe read the open back as the mouth."""
    from rea_hardware import connectors as C
    from rea_hardware import sexpr as sx

    f = tmp_path / "b.kicad_pcb"
    for rot, want in ((0, [0, 1]), (180, [0, -1]), (90, [1, 0])):
        f.write_text(f"(kicad_pcb {_PH_MOD.format(at=f'(at 20 40 {rot})')})")
        m, prob = C.resolve(next(sx.children(sx.load(f), "footprint")))
        assert prob is None and m.family == "JST PH side-entry" and m.entry == "side"
        assert np.allclose(m.mouth_board, want, atol=1e-6), (rot, m.mouth_board)
        # the mating zone sits in front of the mouth (footprint frame: +y, beyond the retention tabs)
        ys = [p[1] for p in m.zone_local]
        assert min(ys) >= 2.5 and max(ys) == pytest.approx(min(ys) + 6.0)


def test_mating_zone_written_once_per_footprint_and_in_the_library(tmp_path):
    from rea_hardware import connectors as C
    from rea_hardware import sexpr as sx

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f"(kicad_pcb\n\t{_PH_MOD.format(at='(at 20 40 180)')}\n)\n")
    lib = tmp_path / "lcsc.pretty"
    lib.mkdir()
    (lib / "CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN.kicad_mod").write_text(_PH_MOD.format(at="") + "\n")
    for _ in range(2):  # idempotent: re-running replaces, never stacks zones
        ms = [m for m, _ in (C.resolve(fp) for fp in sx.children(sx.load(pcb), "footprint")) if m]
        assert C.write_zones(pcb, ms, [lib]) == 1
    assert pcb.read_text().count('(name "MATING")') == 1
    assert (lib / "CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN.kicad_mod").read_text().count('(name "MATING")') == 1
    sx.load(pcb)  # still parses


def test_unknown_connector_family_must_be_declared(tmp_path):
    from rea_hardware import connectors as C
    from rea_hardware import sexpr as sx

    f = tmp_path / "b.kicad_pcb"
    f.write_text('(kicad_pcb (footprint "x:ACME-WEIRD-CONN" (layer "F.Cu") (at 0 0 0) (property "Reference" "J9") '
                 '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))))')
    fp = next(sx.children(sx.load(f), "footprint"))
    assert C.resolve(fp) == (None, None)  # unknown: the gate fails it as an undeclared connector
    m, _ = C.resolve(fp, {"J9": "-x"})
    assert m.source == "declared" and np.allclose(m.mouth_board, [-1, 0])


def test_generic_hosted_failure_is_retried_as_an_outage():
    """Laptop i12 v93: five turns lost to "CopperPilot ran into an error ... sent no further detail" (a hosted outage,
    model=None and 0 tokens); each one spent a fix round instead of waiting it out."""
    import asyncio
    import time
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    calls = []

    class Conn:
        async def prompt(self, **_):
            calls.append(1)
            if len(calls) < 3:
                raise cl.RequestError(-32603, "Internal error", {"details": "CopperPilot ran into an error. (the hosted "
                                      "turn failed after 26 s; the service sent no further detail.)"})
            return N(stop_reason="end_turn")

        async def cancel(self, **_):
            return None

    s = object.__new__(cl.AgentSession)
    s._conn, s.session_id, s.turns, s.idle_timeout_s = Conn(), "sid", 0, 10_000
    s.spec = N(name="x", images=True)
    s.workspace, s.log_path, s.effort = Path("."), Path("x.jsonl"), None
    s.recorder = N(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0, last_activity=time.monotonic(), _log=lambda k, d: None)
    old = cl.OUTAGE_BACKOFF_S
    cl.OUTAGE_BACKOFF_S = (0.01,)
    try:
        r = asyncio.run(s.prompt("hi", timeout_s=5))
    finally:
        cl.OUTAGE_BACKOFF_S = old
    assert r.error is None and r.stop_reason == "end_turn" and len(calls) == 3


def test_visible_cable_at_a_hinge_gets_a_cover_hint():
    """Laptop i12: three lid cables crossed the open hinge gap; a generic hint left the agent changing nothing."""
    from rea_hardware.gates import mechanical as mg

    spec = SimpleNamespace(articulations=[SimpleNamespace(id="lid", pivot_mm=[80, 8.5, 8.6], axis=[-1, 0, 0])])
    pts = np.array([[x, 8.5, 6.6] for x in (24.0, 42.0, 136.0)] * 2)
    hint = mg._hinge_cover_hint(spec, [("c", "closed", 6, 10, [24, 8.5, 6.6], pts)])
    assert hint and "hinge cover" in hint and "inner radius about 3.0 mm" in hint and "first pull" not in hint
    far = pts + np.array([0, -7.0, 0])
    hint = mg._hinge_cover_hint(spec, [("c", "closed", 6, 10, [24, 1.5, 6.6], far)])
    assert hint and "first pull the hinge waypoints" in hint


def test_resume_reviews_a_board_that_changed_since_its_review(tmp_path, monkeypatch):
    """Laptop i12: resumes edited the boards with reviews off, so the last reviews described an older design."""
    import asyncio

    from rea_hardware import kicad, pipeline

    (tmp_path / "hw").mkdir()
    pro, pcb = tmp_path / "hw" / "b.kicad_pro", tmp_path / "hw" / "b.kicad_pcb"
    pro.write_text("{}")
    pcb.write_text("(kicad_pcb (edited))")
    (tmp_path / "build" / "rea").mkdir(parents=True)
    (tmp_path / "build" / "rea" / "review-main.json").write_text(json.dumps({"p0": 0, "design_digest": "old"}))
    events = []

    async def gates(*_a, **_k):
        return {"verdict": "PASS", "results": []}

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates = tmp_path, gates
    p.cfg = SimpleNamespace(resume=True, review=True)
    p.rec = SimpleNamespace(event=lambda s, k, **kw: events.append((k, kw)), stage=lambda s: {})
    spec = SimpleNamespace(boards=lambda: [("main", None, None)], product=SimpleNamespace(slug="b"), sub_boards=[])
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: spec)
    monkeypatch.setattr(kicad, "find_projects", lambda *a: {"main": SimpleNamespace(pro=pro, pcb=pcb)})
    assert asyncio.run(p._already_done("electrical", ["electrical"])) is False
    assert events == [("resume_open_review", {"p0": {"main": 0}})]


def test_review_gate_does_not_report_an_old_designs_findings(tmp_path, monkeypatch):
    from rea_hardware.gates import Context, GateResult
    from rea_hardware.gates.electrical import review_gate
    from rea_hardware.review import design_digest

    pro, pcb = tmp_path / "b.kicad_pro", tmp_path / "b.kicad_pcb"
    pro.write_text("{}")
    pcb.write_text("(kicad_pcb)")
    proj = SimpleNamespace(pro=pro, pcb=pcb)
    (tmp_path / "build" / "rea").mkdir(parents=True)
    rec = tmp_path / "build" / "rea" / "review-main.json"
    p0 = {"severity": "P0", "title": "bypass FETs short VBAT to VSYS"}
    rec.write_text(json.dumps({"design_digest": "old", "findings": [p0]}))
    monkeypatch.setattr(Context, "boards", lambda self, apply_filter=True: [("main", proj, None, 4)])

    def run():
        res = GateResult("review.design", "review", "t")
        review_gate(Context(tmp_path), res)
        return res

    res = run()
    assert res.status == "ERROR" and "changed since its review (1 P0" in res.findings[0].message
    rec.write_text(json.dumps({"design_digest": design_digest(proj), "findings": [p0]}))
    res = run()
    assert res.status != "ERROR" and "bypass FETs" in res.findings[0].message
    p1 = {"severity": "P1", "title": "OVP trips above the next part's 6 V maximum"}
    rec.write_text(json.dumps({"design_digest": design_digest(proj), "findings": [p1]}))
    res = run()
    assert res.status == "FAIL" and "P1" in res.findings[0].message  # P1s block too (owner, 2 Nov)
    rec.write_text(json.dumps({"design_digest": design_digest(proj), "findings": [{**p1, "grounded": False}]}))
    assert run().status == "WARN"  # an unverified P1 stays a warning


def test_owner_feedback_is_applied_once(tmp_path, monkeypatch):
    """A resumed build with --owner-feedback amends the spec, then every board and the enclosure; resuming again
    with the same feedback does not redo it."""
    import asyncio
    import contextlib

    from rea_hardware import pipeline

    (tmp_path / "rea").mkdir()
    calls = []

    async def revise(data, k, **kw):
        calls.append((sorted(x["owner"] for x in data["requirements"]), kw["all_boards"], kw["review_p0"],
                      "2S2P" in kw["head"]))

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p._revise_from_judge = tmp_path, revise
    p.cfg = SimpleNamespace(owner_feedback="- battery: 2S2P\n")
    p.rec = SimpleNamespace(event=lambda *a, **k: None, timed=lambda s: contextlib.nullcontext())
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a: None)
    asyncio.run(p._apply_owner_feedback())
    asyncio.run(p._apply_owner_feedback())
    assert calls == [(["electrical", "mechanical", "scope"], True, False, True)]


def test_opensource_scrubs_local_paths_and_writes_reviews(tmp_path):
    from rea_hardware import opensource as O

    ws = tmp_path / "ws"
    text = f'(model "{ws}/hardware/lcsc.3dshapes/x.step") venv /home/someone/.venv/lib'
    out = O._scrub(text, ws)
    assert str(ws) not in out and "/home/" not in out and "hardware/lcsc.3dshapes/x.step" in out
    moved = O._scrub("pinout /media/NG/rea-hardware/runs/flip-phone-i1/hardware/pinout-sc200e.md; venv "
                     "/media/NG/rea-hardware/runs/.venv-v129/bin/python", ws)
    assert "/media/" not in moved and "hardware/pinout-sc200e.md" in moved and "~/rea-hardware/runs/.venv" in moved
    md = O._review_md("main", "Main board", {"p0": 0, "p1": 1, "p2": 0, "findings": [
        {"severity": "P1", "title": "Fuse is small", "detail": "5 A fuse vs 6 A peak.",
         "suggested_action": "Use 7 A.", "locator": {"refs": ["F1"], "nets": ["/VBAT"]}}]})
    assert "### P1.1 Fuse is small" in md and "**Parts:** F1" in md and "Use 7 A." in md
    assert O._badge("Review", "0 P0 · 9 P1 open", "yellow").startswith("![Review: 0 P0")


def test_dns_failure_is_a_transient_outage():
    from rea_hardware.acp.client import TRANSIENT

    msg = '[Errno -2] Name or service not known {"details": "[Errno -2] Name or service not known"}'.lower()
    assert any(k in msg for k in TRANSIENT)


def test_old_pth_ring_rule_on_vias_is_relaxed(tmp_path):
    import json

    from rea_hardware.pipeline import relax_stale_via_ring

    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text("fab: {profile: jlcpcb}\n")
    pro = tmp_path / "hardware" / "x.kicad_pro"
    pro.parent.mkdir()
    pro.write_text(json.dumps({"board": {"design_settings": {"rules": {"min_via_annular_width": 0.18}}}}))
    (tmp_path / "fab").mkdir()
    (tmp_path / "fab" / "jlcpcb.yaml").write_text("id: jlcpcb\npcb:\n  min_annular_ring_mm: {two_layer: 0.18, "
                                                  "multilayer: 0.05}   # old\n")
    assert relax_stale_via_ring(tmp_path) == ["fab/jlcpcb.yaml", "hardware/x.kicad_pro"]
    assert "two_layer: 0.05" in (tmp_path / "fab" / "jlcpcb.yaml").read_text()
    assert json.loads(pro.read_text())["board"]["design_settings"]["rules"]["min_via_annular_width"] == 0.05
    assert relax_stale_via_ring(tmp_path) == []


def test_replaced_agent_session_is_closed_once(tmp_path):
    """v101 kept every replaced session's agent process alive until the build ended (retro i7: 8 processes)."""
    import asyncio
    import contextlib

    from rea_hardware import pipeline

    closed = []

    class Old:
        async def __aexit__(self, *a):
            closed.append(1)

    async def go():
        p = pipeline.Pipeline.__new__(pipeline.Pipeline)
        p.stack = contextlib.AsyncExitStack()

        async def session(agent, name):
            return (agent, name)

        p.session = session
        new = await p.replace_session(Old(), "copper-pilot", "electrical-r2")
        assert new == ("copper-pilot", "electrical-r2") and closed == [1]
        assert await p.replace_session(None, "copper-pilot", "x") == ("copper-pilot", "x")

    asyncio.run(go())


def test_lion_lookup_matches_exact_mpn_and_searches_prefixes(monkeypatch):
    from rea_hardware import lion

    assert lion.norm("DF40C-100DS-0.4V(51)") == lion.norm("df40c100ds0.4v51")
    q = lion._queries("DF40HC(3.0)-100DS-0.4V(51)")
    assert q[0] == "DF40HC" and "DF40HC3.0" in q  # the site's firewall rejects brackets
    assert "TPD12S016" in lion._queries("TPD12S016PWR")  # reel suffix dropped
    assert "USB4105" in lion._queries("USB4105-GF-A")
    rows = [lion.LionPart("USB4105-GF-A-120", True, stock=True), lion.LionPart("usb4105-gf-a", True, stock=False),
            lion.LionPart("USB4105GFA", True, stock=True, price_inr=101.0)]
    got = lion.pick("USB4105-GF-A", rows)
    assert got.mpn == "USB4105GFA" and got.stock  # exact match only, in stock preferred
    assert lion.pick("USB4105-GF-B", rows) is None
    calls = []

    def fake_search(q, limit=20):
        calls.append(q)
        return [lion.LionPart("TPD12S016PWR", True, stock=True)] if q == "TPD12S016" else []

    monkeypatch.setattr(lion, "search", fake_search)
    monkeypatch.setattr(lion, "_load_cache", lambda: {})
    monkeypatch.setattr(lion, "_save_cache", lambda c: None)
    assert lion.lookup("TPD12S016PWR").found and calls[-1] == "TPD12S016"
    assert not lion.lookup("NOPE-1").found


def test_lion_profile_drives_the_sourcing_gate_and_board_rules():
    from rea_hardware.gates import load_fab_profile
    from rea_hardware.scaffold import kicad_rules

    fab = load_fab_profile("lioncircuits", Path("/nonexistent"))
    assert fab["parts_source"] == "lioncircuits"
    rules, _ = kicad_rules(fab, 4)
    assert rules["min_via_diameter"] >= 0.35 + 2 * 0.152 - 1e-6  # drill + ring both meet the MII tier
    assert fab["assembly"]["min_board_mm"] == [50, 100]
    assert "MPN" in fab["assembly"]["bom_columns"]


def test_small_boards_are_panelised_to_the_assembly_minimum():
    from rea_hardware.fab import panel_grid

    assert panel_grid(120, 60, (50, 100)) is None
    rows, cols, pw, ph = panel_grid(55, 40, (50, 100))  # the CM5-sized camera board
    assert rows * cols == 2 and max(pw, ph) >= 100 and min(pw, ph) >= 50
    rows, cols, pw, ph = panel_grid(30, 20, (50, 100))
    assert max(pw, ph) >= 100 and min(pw, ph) >= 50


def _height_pcb(tmp_path, extra=""):
    pcb = tmp_path / "h.kicad_pcb"
    pcb.write_text('''(kicad_pcb (version 20260206)
  (footprint "Capacitor_SMD:C_0402" (layer "F.Cu") (at 10 10 90) (property "Reference" "C1")
    (fp_rect (start -0.9 -0.5) (end 0.9 0.5) (layer "F.CrtYd"))
    (model "${KICAD9_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0402_1005Metric.step"))
  (footprint "Package_TO_SOT_SMD:SOT-23" (layer "F.Cu") (at 20 10 0) (property "Reference" "U1")
    (pad "1" smd rect (at -1 0) (size 0.6 0.7)) (pad "2" smd rect (at 1 0) (size 0.6 0.7)))
  (footprint "MountingHole:MountingHole_2.2mm_M2" (layer "F.Cu") (at 30 10 0) (property "Reference" "H1")
    (fp_circle (center 0 0) (end 2.45 0) (layer "F.CrtYd")))
''' + extra + ")\n")
    return pcb


def test_height_zone_footprints_courtyards_and_keepouts(tmp_path):
    from rea_hardware.gates import heights

    pcb = _height_pcb(tmp_path, '''  (zone (net 0) (net_name "") (layers "F.Cu") (name "CAM_SOCKET")
    (keepout (tracks allowed) (vias allowed) (pads not_allowed) (copperpour allowed) (footprints not_allowed))
    (polygon (pts (xy 40 0) (xy 50 0) (xy 50 6) (xy 40 6))))
''')
    fps = heights.footprint_extents(pcb)
    c1 = fps["C1"]["bbox"]  # rotated 90: the 1.8 x 1.0 courtyard stands 1.0 wide, 1.8 tall
    assert c1 == pytest.approx((9.5, 9.1, 10.5, 10.9), abs=1e-6) and fps["C1"]["models"]
    assert not fps["U1"]["models"] and not fps["U1"]["courtyard"]  # pad extent, no model: height unknown
    assert fps["H1"]["flat"]  # a mounting hole has nothing above the copper
    ko = heights.keepouts(pcb)
    assert ko and heights.covers(ko[0]["bbox"], (41, 1, 49, 5)) and heights.layer_side(ko[0]["layers"], "top")
    assert not heights.covers(ko[0]["bbox"], (39, 1, 49, 5))
    assert heights.overlaps(c1, (10.4, 10.0, 12, 12)) and not heights.overlaps(c1, (10.6, 10.0, 12, 12))


def test_height_zone_measures_the_tallest_body_and_names_it():
    from rea_hardware.gates import heights

    board = trimesh.creation.box(extents=[40, 20, 1.6])
    board.apply_translation([20, -10, 0.8])
    low = trimesh.creation.box(extents=[1, 0.5, 0.4])
    low.apply_translation([5, -5, 1.6 + 0.2])
    tall = trimesh.creation.box(extents=[3, 1.5, 1.2])
    tall.apply_translation([15, -5, 1.6 + 0.6])
    spacer = trimesh.creation.cylinder(radius=2.2, height=3.0)
    spacer.apply_translation([25, -5, 1.6 + 1.5])
    mesh = trimesh.util.concatenate([board, low, tall, spacer])
    found = heights.bodies_in(mesh, (0, -20, 20, 0), 1.6, "top")
    assert found[0][0] == pytest.approx(1.2, abs=1e-3) and found[0][1][0] == pytest.approx(15, abs=0.1)
    assert heights.tallest_in(mesh, (0, -20, 10, 0), 1.6, "top") == pytest.approx(0.4, abs=1e-3)
    assert heights.tallest_in(mesh, (0, -20, 40, 0), 1.6, "top") == pytest.approx(3.0, abs=1e-3)
    assert heights.tallest_in(mesh, (31, -20, 40, 0), 1.6, "top") == 0.0  # bare board only
    assert heights.tallest_in(mesh, (0, -20, 40, 0), 1.6, "bottom", 0.0) == 0.0


def test_ribbon_bends_need_a_real_radius_and_never_turn_sideways():
    from rea_hardware.gates.mechanical import bend_radii, sideways_turns

    hairpin = [(0, 0, 0), (10, 0, 0), (10, 0, 0.6), (0, 0, 0.6)]  # folded flat: a crease
    assert min(r for _, _, r in bend_radii(hairpin)) < 0.5
    t = np.linspace(0, np.pi, 40)
    loop = np.c_[10 + 3 * np.sin(t), 0 * t, 3 - 3 * np.cos(t)]  # a 3 mm loop folding back over itself
    assert min(r for _, _, r in bend_radii(loop)) == pytest.approx(3.0, rel=0.02)
    assert not sideways_turns(np.r_[[(0, 0, 0)], loop], width_axis=(0, 1, 0))
    flat_l = [(0, 0, 0), (10, 0, 0), (10, 10, 0)]  # turning in the ribbon's own plane
    assert sideways_turns(flat_l, width_axis=(0, 1, 0)) == [1]


def test_fold_under_camera_ribbon_lies_like_a_real_one():
    """Camera i1 (3 Nov): the model fed a 16 mm ribbon into the camera's 15-pin socket along the socket's length.
    The fold-under the owner chose: out of the camera's +x edge, one 3 mm U-turn, back under it into J5."""
    from rea_hardware.gates.mechanical import ribbon_problems

    t = np.linspace(0, np.pi, 25)
    u_turn = np.c_[38.4 + 3 * np.sin(t), 0 * t, 5.8 + 3 * np.cos(t)]  # from z 8.8 down to z 2.8
    pts = np.r_[[(32.4, 0, 8.8)], u_turn, [(32.4, 0, 2.8)]]
    cam = (np.array([0.0, 1, 0]), np.array([1.0, 0, 0]))  # socket runs along y, opens towards +x
    board = (np.array([0.0, 1, 0]), None)
    assert ribbon_problems(pts, [cam, board], [], stiff_end_mm=6.0) == []
    # the same route into a socket turned 90 deg (the old model): the width directions disagree
    turned = (np.array([1.0, 0, 0]), np.array([1.0, 0, 0]))
    assert any("width runs along" in m for m, _ in ribbon_problems(pts, [turned, board], []))
    # a straight 20 mm run whose sockets are turned 90 deg about it: only a twist joins them
    run = np.array([(0, 0, 0), (10, 0, 0), (20, 0, 0)], float)
    ends = [(np.array([0.0, 1, 0]), None), (np.array([0.0, 0, 1]), None)]
    assert any("width runs along" in m for m, _ in ribbon_problems(run, ends, []))
    assert ribbon_problems(run, ends, [], max_twist_deg_per_mm=10.0) == []
    assert any("twists" in m for m, _ in ribbon_problems(run, ends, [], max_twist_deg_per_mm=1.0))
    # leaving the socket sideways, and bending inside the stiffener
    back = (np.array([0.0, 1, 0]), np.array([-1.0, 0, 0]))
    assert any("off the socket's mouth" in m for m, _ in ribbon_problems(pts, [back, board], []))
    assert any("stiffened end" in m for m, _ in ribbon_problems(pts, [cam, board], [], stiff_end_mm=8.0))


def test_fold_under_needs_same_side_contacts_and_pin1_on_pin1():
    """Through a U-turn the ribbon's upper face becomes its lower face: a camera socket whose contacts face up joins a
    bottom-contact board socket with a same-side cable; pin 1 stays on the same edge of the ribbon."""
    from rea_hardware.gates.mechanical import ribbon_axes, ribbon_polarity

    t = np.linspace(0, np.pi, 25)
    pts = np.r_[[(32.4, 0, 8.8)], np.c_[38.4 + 3 * np.sin(t), 0 * t, 5.8 + 3 * np.cos(t)], [(32.4, 0, 2.8)]]
    axes = ribbon_axes(pts, [(0, np.array([0.0, 1, 0])), (len(pts) - 1, np.array([0.0, 1, 0]))])
    up, down = np.array([0.0, 0, 1]), np.array([0.0, 0, -1])
    cam = (up, np.array([32.4, 7.0, 8.8]), pts[0])
    j5 = (down, np.array([30.0, 7.0, 2.8]), np.array([30.0, 0, 2.8]))
    assert ribbon_polarity(pts, axes, [cam, j5], "same") == []
    assert any("opposite" in m for m, _ in ribbon_polarity(pts, axes, [cam, j5], "opposite"))
    assert any("same" in m for m, _ in ribbon_polarity(pts, axes, [cam, (up, j5[1], j5[2])], "same"))
    mirrored = (down, np.array([30.0, -7.0, 2.8]), j5[2])
    assert any("pin 1" in m for m, _ in ribbon_polarity(pts, axes, [cam, mirrored], "same"))


def test_ribbon_samples_cover_the_whole_width():
    from rea_hardware.gates.mechanical import ribbon_samples

    q, arc = ribbon_samples(np.array([(0, 0, 0), (10, 0, 0)], float), np.array([[0, 1, 0]], float), 16.0)
    assert q[:, 1].min() == pytest.approx(-7.8) and q[:, 1].max() == pytest.approx(7.8)
    assert arc.max() == pytest.approx(10.0) and np.ptp(q[:, 2]) == 0


def test_camera_view_rays_span_the_datasheet_fov():
    from rea_hardware.gates.mechanical import view_rays
    from rea_hardware.spec import Lens

    lens = Lens(at_mm=[0, 0, 10], axis=[0, 0, 1], h_axis=[0, 1, 0], hfov_deg=66.3, vfov_deg=52.3, diameter_mm=5.75)
    o, d = view_rays(lens)
    half_h = np.degrees(np.arctan2(np.abs(d[:, 1]), d[:, 2])).max()
    half_v = np.degrees(np.arctan2(np.abs(d[:, 0]), d[:, 2])).max()
    assert half_h == pytest.approx(66.3 / 2 + 3, abs=0.01) and half_v == pytest.approx(52.3 / 2 + 3, abs=0.01)
    assert np.linalg.norm(o[:, :2], axis=1).max() == pytest.approx(5.75 / 2 * 0.95, abs=1e-6)
    # a 4 mm window 3 mm above the lens crops it; a 20 mm one does not
    import trimesh
    plate = trimesh.creation.box((40, 40, 1)).difference(trimesh.creation.cylinder(radius=2, height=3))
    plate.apply_translation((0, 0, 13.5))
    from rea_hardware.gates.mechanical import rays_any
    assert rays_any(plate, o, d).any()
    wide = trimesh.creation.box((60, 60, 1)).difference(trimesh.creation.cylinder(radius=10, height=3))
    wide.apply_translation((0, 0, 13.5))
    assert not rays_any(wide, o, d).any()


def test_batched_ray_casts_match_one_shot():
    from rea_hardware.gates.mechanical import contains_any, rays_any

    box = trimesh.creation.box(extents=[10, 10, 10])
    rng = np.random.default_rng(1)
    o = rng.uniform(-8, 8, (700, 3))
    d = rng.normal(size=(700, 3))
    assert (rays_any(box, o, d, chunk=64) == box.ray.intersects_any(o, d)).all()
    assert (contains_any(box, o, chunk=50) == box.contains(o)).all()
    assert rays_any(box, np.zeros((0, 3)), np.zeros((0, 3))).shape == (0,)


def test_orchestrator_gates_run_in_a_child_process(tmp_path, monkeypatch):
    from rea_hardware import pipeline

    seen = {}

    class FakePool:
        def __init__(self, max_workers, mp_context):
            seen["ctx"] = mp_context.get_start_method()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def submit(self, fn, *args):
            seen["fn"] = fn
            return SimpleNamespace(result=lambda: {"verdict": "PASS"})

    import concurrent.futures

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", FakePool)
    assert pipeline.run_gates_isolated(tmp_path, ["scope"])["verdict"] == "PASS"
    assert seen["ctx"] == "spawn" and seen["fn"] is pipeline._gates_child


def test_a_dead_agent_process_is_restarted_and_the_turn_resent(tmp_path, monkeypatch):
    """Retro i7 (3 Nov 01:30): the agent process closed its connection on the first prompt of the judge revision and
    the ConnectionError ended the whole build."""
    import asyncio

    from rea_hardware.acp import client

    monkeypatch.setattr(client, "TRANSIENT_BACKOFF_S", (0, 0))
    s = client.AgentSession.__new__(client.AgentSession)
    s.recorder = SimpleNamespace(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0, _log=lambda *a, **k: None)
    s.spec = SimpleNamespace(name="fake", images=False)
    s.workspace, s.log_path, s.session_id, s.effort, s.turns = tmp_path, tmp_path / "x.jsonl", "s1", None, 0
    starts, sent = [], []

    class Conn:
        def __init__(self, die):
            self.die = die

        async def prompt(self, session_id, prompt):
            sent.append(prompt[0].text if hasattr(prompt[0], "text") else str(prompt[0]))
            if self.die:
                raise ConnectionError("Connection closed")
            return SimpleNamespace(stop_reason="end_turn")

    s._conn = Conn(True)

    async def aenter():
        starts.append(1)
        s._conn, s.session_id = Conn(False), "s2"
        return s

    async def aexit(*a):
        return None

    s.__aenter__, s.__aexit__ = aenter, aexit

    async def watch(task, left):
        return await task

    s._watch = watch
    r = asyncio.run(client.AgentSession.prompt(s, "fix the case"))
    assert r.stop_reason == "end_turn" and starts == [1] and r.session_id == "s2"
    assert "restarted" in sent[-1] and "fix the case" in sent[-1]


def test_an_agent_without_intelligence_falls_back_to_balanced_and_the_workspace_remembers(tmp_path, monkeypatch):
    """v162: Intelligence needs a paid plan. A session refused it for the plan moves to Balanced and records it for
    the workspace; later sessions and design reviews start at Balanced instead of being refused first (Builder team
    accounts paid one refused call per session, ~20 a build). A usage limit is not a plan refusal: before v162 the
    loose match ("plan", "402", "usage_limit") moved a paid account to Balanced when its usage window ran out."""
    import asyncio

    from acp import RequestError

    from rea_hardware import effort, review
    from rea_hardware.acp import client

    logs = []

    def session(effort_now="intelligence"):
        s = client.AgentSession.__new__(client.AgentSession)
        s.recorder = SimpleNamespace(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0,
                                     _log=lambda kind, data=None: logs.append((kind, data)))
        s.spec = SimpleNamespace(name="copper-pilot", images=False, effort_option="effort",
                                 effort_values=["intelligence", "balanced"], mode_option=None, mode_value=None)
        s.workspace, s.log_path, s.session_id, s.effort, s.turns = tmp_path, tmp_path / "x.jsonl", "s1", effort_now, 0
        s.effort_pref = "auto"
        return s

    class Conn:
        def __init__(self, errors):
            self.errors, self.efforts, self.sent = list(errors), [], 0

        async def set_config_option(self, config_id, session_id, value):
            self.efforts.append(value)

        async def prompt(self, session_id, prompt):
            self.sent += 1
            if self.errors:
                raise self.errors.pop(0)
            return SimpleNamespace(stop_reason="end_turn")

    async def watch(task, left):
        return await task

    usage = RequestError(-32001, "CopperPilot usage limit reached: the current usage window is used up.",
                         {"details": "usage window used up", "class": "usage_limit", "blockReason": "window"})
    plan = RequestError(-32603, "Upgrade to a paid plan to use Intelligence.",
                        {"details": "Upgrade to a paid plan to use Intelligence."})

    # a paid account at its usage limit keeps Intelligence: the turn ends with the limit, nothing is remembered
    s = session()
    s._conn, s._watch = Conn([usage]), watch
    r = asyncio.run(client.AgentSession.prompt(s, "route the board"))
    assert r.stop_reason == "error" and "usage limit" in r.error and s.effort == "intelligence" and s._conn.efforts == []
    assert not effort.intelligence_unavailable(tmp_path)

    # a free plan: refused for the plan -> Balanced, the same turn is sent again, the workspace remembers
    s = session()
    s._conn, s._watch = Conn([plan]), watch
    r = asyncio.run(client.AgentSession.prompt(s, "route the board"))
    assert r.stop_reason == "end_turn" and r.effort == "balanced" and s._conn.efforts == ["balanced"] and s._conn.sent == 2
    assert effort.intelligence_unavailable(tmp_path) == "Upgrade to a paid plan to use Intelligence."

    # the next session starts at Balanced: no refused call
    s = session(None)
    s._conn = Conn([])
    asyncio.run(client.AgentSession._configure(s, {"effort": {"options": [{"value": "intelligence"}, {"value": "balanced"}]}}))
    assert s.effort == "balanced" and s._conn.efforts == ["balanced"] and ("effort_skipped", {"effort": "intelligence",
           "reason": "Upgrade to a paid plan to use Intelligence."}) in logs
    # ... and so does the design review (an agent's refusal is enough)
    monkeypatch.setattr(review, "_effort", None)
    seen = []

    async def once(ws, proj, bid, checks, timeout_s, effort=None):
        seen.append(effort)
        return {"verdict": "PASS", "findings": []}

    monkeypatch.setattr(review, "_run_review_once", once)
    asyncio.run(review.run_review(tmp_path, SimpleNamespace(), "main"))
    assert seen == ["balanced"]

    # a refusal on a later attempt of a turn (after an outage resend) falls back too (before v162: first attempt only)
    (tmp_path / "build" / "rea" / effort.FILE).unlink()
    monkeypatch.setattr(client, "outage_wait", lambda n: 0)
    s = session()
    s._conn, s._watch = Conn([RequestError(-32603, "Service Unavailable 503", {"details": "503"}), plan]), watch
    r = asyncio.run(client.AgentSession.prompt(s, "route the board"))
    assert r.stop_reason == "end_turn" and r.effort == "balanced" and s._conn.sent == 3

    # an explicit --effort intelligence is still tried first, and still falls back when refused
    s = session(None)
    s.effort_pref = "intelligence"
    s._conn = Conn([])
    asyncio.run(client.AgentSession._configure(s, {"effort": {"options": [{"value": "intelligence"}, {"value": "balanced"}]}}))
    assert s.effort == "intelligence"


def test_inside_still_hides_the_side_that_faces_the_camera():
    from rea_hardware import render

    def part(z0, z1, kind="enclosure"):
        return SimpleNamespace(kind=kind, mesh=trimesh.creation.box(bounds=[[0, 0, z0], [10, 10, z1]]))

    # Laptop order: the deck (top) first, the bottom cover last.
    st = SimpleNamespace(parts={"deck": part(8, 10), "pcba": part(4, 5, "pcba"), "bottom": part(0, 2)})
    assert render._inside_hides(st, [["deck"], ["pcba"], ["bottom"]], (0, 0, 1)) == (["deck"], ["bottom"])
    # Retro order: the rear tray (bottom) first; the screen side is on top.
    st = SimpleNamespace(parts={"tray": part(0, 3), "battery": part(1, 2, "purchased"), "pcba": part(4, 5, "pcba"),
                                "front": part(8, 10), "window": part(9, 10)})
    above, below = render._inside_hides(st, [["tray"], ["battery"], ["pcba"], ["front"], ["window"]], (0, 0, 1))
    assert above == ["front", "window"] and below == ["tray"]  # the battery stays in view from below


def test_export_drops_the_reference_brand_list_from_the_spec():
    from rea_hardware.opensource import drop_brand_list

    nested = "fidelity:\n  brand_marks_excluded:\n    - maker\n    - console name\n  must_match:\n  - x\n"
    flat = "fidelity:\n  brand_marks_excluded:\n  - maker\n  dims: 1\n"
    inline = "fidelity:\n  brand_marks_excluded: [maker, name]\n  next: 1\n"
    assert drop_brand_list(nested) == "fidelity:\n  must_match:\n  - x\n"
    assert drop_brand_list(flat) == "fidelity:\n  dims: 1\n"
    assert drop_brand_list(inline) == "fidelity:\n  next: 1\n"


def test_export_shortens_long_bought_part_descriptions():
    from rea_hardware.opensource import short_description

    long = "2.4-inch IPS TFT module (18-pin 0.5 mm ZIF; " + "pin notes " * 60 + ")"
    assert short_description(long) == "2.4-inch IPS TFT module"
    assert short_description("1S 1200 mAh LiPo pack.") == "1S 1200 mAh LiPo pack"


def test_ai_camera_model_matches_the_product_brief():
    from rea_hardware import cad, parts

    p = parts.ai_camera(center=(20.0, -15.0), z_underside=10.0, rot_deg=90)
    m = cad.to_trimesh(p.solid)
    assert m.is_watertight
    assert np.allclose(m.bounds[1] - m.bounds[0], [23.862, 25.0, 11.9], atol=1e-3)
    assert m.bounds[0][2] == pytest.approx(10.0 - 2.75) and p.lens["at_mm"][2] == pytest.approx(10.0 + 9.15)
    # pin 1 (lens down, connector right: the pin nearest you) is at the +y end once turned 90 deg
    assert p.connector["pin1_mm"][1] == pytest.approx(-15.0 + 7.0)
    holes = np.array(p.holes)
    assert np.ptp(holes[:, 1]) == pytest.approx(21.0) and np.ptp(holes[:, 0]) == pytest.approx(12.5)
    # turned 90 deg the cable leaves towards +x, the socket runs along y, the lens sits on the second hole row
    assert p.connector["mouth"] == [1.0, 0.0, 0.0] and p.connector["long_axis"] == [0.0, 1.0, 0.0]
    assert p.lens["at_mm"][0] == pytest.approx(holes[:, 0].max()) and p.lens["at_mm"][1] == pytest.approx(-15.0)
    assert p.socket_rect[2] == pytest.approx(m.bounds[1][0]) and p.socket_rect[2] - p.socket_rect[0] == pytest.approx(5.71)


def test_kicad_strings_with_raw_line_breaks_are_named(tmp_path):
    """Desktop i18's mouse: a design note written with literal line breaks made KiCad 10 refuse the schematic, and a
    stale erc.json kept kicad.erc passing."""
    from rea_hardware import kicad

    sch = tmp_path / "x.kicad_sch"
    sch.write_text('(kicad_sch\n  (text "one\\ntwo")\n  (text "three\nfour")\n)\n')
    assert kicad.raw_newline_strings(sch) == [3, 4]
    assert "line(s) 3, 4" in kicad.load_hint(sch)


def test_system_export_drops_the_brand_list_from_system_yaml():
    from rea_hardware.opensource import drop_brand_list

    text = "fidelity:\n  brand_marks_excluded:\n    - acme\n    - acme plus\n  must_match: []\n"
    assert drop_brand_list(text) == "fidelity:\n  must_match: []\n"


def test_unpromoted_staging_names_staged_work_newer_than_hardware(tmp_path):
    """A staged schematic with symbols, newer than the empty one in hardware/, is named in the fix prompt."""
    import os

    from rea_hardware.pipeline import _unpromoted_staging
    live = tmp_path / "hardware" / "x.kicad_sch"
    live.parent.mkdir(parents=True)
    live.write_text("(kicad_sch)")
    os.utime(live, (1000, 1000))
    staged = tmp_path / ".copperpilot" / "tmp" / "staging" / "s1" / "candidate" / "hardware" / "x.kicad_sch"
    staged.parent.mkdir(parents=True)
    staged.write_text("(kicad_sch (symbol (lib_id \"a:b\")) (symbol (lib_id \"a:c\")))")
    out = _unpromoted_staging(tmp_path)
    assert len(out) == 1 and "(2 symbols)" in out[0] and "hardware/x.kicad_sch (0 symbols)" in out[0]
    os.utime(live, None)  # hardware/ caught up: nothing to report
    os.utime(staged, (2000, 2000))
    assert _unpromoted_staging(tmp_path) == []


def _staged_ws(tmp_path, live_text, staged_text, name="x"):
    import os

    live = tmp_path / "hardware" / f"{name}.kicad_sch"
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text(live_text)
    os.utime(live, (1000, 1000))
    staged = tmp_path / ".copperpilot" / "tmp" / "staging" / "s1" / "candidate" / "hardware" / f"{name}.kicad_sch"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_text(staged_text)
    return live, staged


def _sch(n):
    return "(kicad_sch " + " ".join(f'(symbol (lib_id "a:r{i}"))' for i in range(n)) + ")"


def test_a_staged_schematic_is_copied_into_empty_hardware(tmp_path, monkeypatch):
    """quantum-linux-kit-oss: 294 KB staged next to a 273-byte sheet in hardware/ for seven hours."""
    from rea_hardware import pipeline

    monkeypatch.setattr(pipeline, "load_spec", lambda ws: (_ for _ in ()).throw(RuntimeError("no spec")))
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a, **k: None)
    live, staged = _staged_ws(tmp_path, "(kicad_sch)", _sch(30))
    out = pipeline._promote_staged(tmp_path)
    assert [o["file"] for o in out] == ["hardware/x.kicad_sch"] and out[0]["items"] == 30 and out[0]["was"] == 0
    assert live.read_text() == staged.read_text()
    assert next((tmp_path / ".copperpilot-archive").glob("promoted-*/x.kicad_sch")).read_text() == "(kicad_sch)"
    assert pipeline._unpromoted_staging(tmp_path) == []  # nothing left to nag about
    assert pipeline._promote_staged(tmp_path) == []  # and it does not repeat


def test_staged_work_never_replaces_a_live_design_or_a_broken_file(tmp_path, monkeypatch):
    from rea_hardware import pipeline

    monkeypatch.setattr(pipeline, "load_spec", lambda ws: (_ for _ in ()).throw(RuntimeError("no spec")))
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a, **k: None)
    live, staged = _staged_ws(tmp_path, _sch(25), _sch(30))  # live is already most of it
    assert pipeline._promote_staged(tmp_path) == [] and live.read_text() == _sch(25)
    staged.write_text(_sch(60)[:-1])  # cut off mid-write
    live.write_text("(kicad_sch)")
    assert pipeline._promote_staged(tmp_path) == [] and live.read_text() == "(kicad_sch)"
    staged.write_text(_sch(3))  # a few symbols is a sketch, not a design
    assert pipeline._promote_staged(tmp_path) == []


def _hier_root(*sheets):
    return "(kicad_sch " + " ".join(f'(sheet (property "Sheetname" "{x}") (property "Sheetfile" "{x}.kicad_sch"))'
                                    for x in sheets) + ")"


def test_staged_flat_schematic_never_replaces_a_hierarchical_root(tmp_path, monkeypatch):
    """v161, Builder 9thx3trpa8gc (22 Nov): the live rear_lighting root held two sheet blocks and no symbol (121 symbols
    in its sheets). The promote counted the root alone (was: 0) and copied a 69-symbol flat candidate over it after
    every turn, three 45-minute turns running, breaking schematic.plan and DRC parity each time."""
    import os

    from rea_hardware import pipeline

    monkeypatch.setattr(pipeline, "load_spec", lambda ws: (_ for _ in ()).throw(RuntimeError("no spec")))
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a, **k: None)
    root = _hier_root("drivers", "power")
    live, staged = _staged_ws(tmp_path, root, _sch(69))
    (live.parent / "drivers.kicad_sch").write_text(_sch(54))
    (live.parent / "power.kicad_sch").write_text(_sch(67))
    os.utime(staged, (2000, 2000))  # newer than the live root: only the hierarchy count stops it
    assert pipeline._promote_staged(tmp_path) == [] and live.read_text() == root
    assert pipeline._unpromoted_staging(tmp_path) == [
        ".copperpilot/tmp/staging/s1/candidate/hardware/x.kicad_sch (69 symbols) is newer than hardware/x.kicad_sch "
        "(121 symbols)"]
    # a root whose sheets are still empty is an empty board: the flat design is copied in
    (live.parent / "drivers.kicad_sch").write_text("(kicad_sch)")
    (live.parent / "power.kicad_sch").write_text("(kicad_sch)")
    out = pipeline._promote_staged(tmp_path)
    assert out and out[0]["items"] == 69 and out[0]["was"] == 0


def test_archived_or_older_staged_copies_are_never_promoted(tmp_path, monkeypatch):
    """v161: copies parked in an archive folder inside .copperpilot/tmp (the agent's own
    lcsc_new_parts/.copperpilot-archive/stale-38x66/) and copies older than the live file are not work to promote."""
    import os

    from rea_hardware import pipeline

    monkeypatch.setattr(pipeline, "load_spec", lambda ws: (_ for _ in ()).throw(RuntimeError("no spec")))
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a, **k: None)
    live = tmp_path / "hardware" / "x.kicad_sch"
    live.parent.mkdir(parents=True)
    live.write_text("(kicad_sch)")
    os.utime(live, (1000, 1000))
    tmp = tmp_path / ".copperpilot" / "tmp"
    for d in ("lcsc_new_parts/.copperpilot-archive/stale-38x66/op-pcb-finish", "stale-1/op", "op-backup", "old_run"):
        f = tmp / d / "candidate" / "hardware" / "x.kicad_sch"
        f.parent.mkdir(parents=True)
        f.write_text(_sch(40))
    assert pipeline._promote_staged(tmp_path) == [] and pipeline._unpromoted_staging(tmp_path) == []
    f = tmp / "staging" / "op-r10" / "candidate" / "hardware" / "x.kicad_sch"
    f.parent.mkdir(parents=True)
    f.write_text(_sch(40))
    os.utime(f, (500, 500))  # older than the live file
    assert pipeline._promote_staged(tmp_path) == [] and live.read_text() == "(kicad_sch)"
    os.utime(f, (2000, 2000))  # the same copy, newer: promoted
    assert [o["staged"] for o in pipeline._promote_staged(tmp_path)] == [str(f.relative_to(tmp_path))]


def test_a_staged_hierarchical_root_is_not_copied_without_its_sheets(tmp_path, monkeypatch):
    from rea_hardware import pipeline

    monkeypatch.setattr(pipeline, "load_spec", lambda ws: (_ for _ in ()).throw(RuntimeError("no spec")))
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a, **k: None)
    live, staged = _staged_ws(tmp_path, "(kicad_sch)", _hier_root("a") + _sch(10))
    assert pipeline._promote_staged(tmp_path) == [] and live.read_text() == "(kicad_sch)"


def test_boards_with_an_empty_schematic_stop_the_build_before_integration(tmp_path, monkeypatch):
    from types import SimpleNamespace as N

    from rea_hardware import kicad, pipeline

    pr = N(sch=tmp_path / "a.kicad_sch", pcb=tmp_path / "a.kicad_pcb")
    pr.sch.write_text("(kicad_sch)")
    full = N(sch=tmp_path / "b.kicad_sch", pcb=tmp_path / "b.kicad_pcb")
    full.sch.write_text(_sch(6))
    spec = N(product=N(slug="p"), sub_boards=[N(id="quark_n")])
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: spec)
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: {"main": full, "quark_n": pr})
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws = tmp_path
    assert p._empty_boards() == ["quark_n"]
    pr.sch.write_text(_sch(2))
    assert p._empty_boards() == []


def test_mouth_never_faces_into_its_own_board(monkeypatch):
    """RK3588 i1: LCSC HDMI/RJ45/USB-A models have no bottom face; rays from below entered them and every port read
    'mouth faces into the PCB'. The side towards the board is excluded when the board direction is known."""
    import numpy as np

    from rea_hardware import mech

    fake = {(0, 0, 1): 1.0, (0, 1, 0): 0.72, (0, -1, 0): 0.07, (0, 0, -1): 0.07, (1, 0, 0): 0.1, (-1, 0, 0): 0.1}
    monkeypatch.setattr(mech, "cavity_fraction", lambda mesh, ax: fake[tuple(int(x) for x in ax)])
    mouth, _ = mech.mouth_direction(None)
    assert mouth.tolist() == [0, 0, -1]  # without the board direction: the open bottom wins
    mouth, _ = mech.mouth_direction(None, into_board=np.array([0.0, 0, -1]))
    assert mouth.tolist() == [0, -1, 0]  # rays travelling +Y entered: the mouth faces -Y, out of the board edge


def test_agent_command_runs_in_memory_capped_scope(monkeypatch):
    from rea_hardware.acp import client
    monkeypatch.setattr(client.shutil, "which", lambda name: "/usr/bin/systemd-run")
    monkeypatch.setattr(client.sys, "platform", "linux")
    monkeypatch.setattr(client, "user_scope_works", lambda run, limit: True)
    cmd = client.memory_capped(["copper-pilot", "acp"], "16G")
    assert cmd[:5] == ["/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect"]
    assert "MemoryMax=16G" in cmd and cmd[-3:] == ["--", "copper-pilot", "acp"]
    assert client.memory_capped(["copper-pilot", "acp"], "") == ["copper-pilot", "acp"]
    monkeypatch.setattr(client.shutil, "which", lambda name: None)
    assert client.memory_capped(["a"], "16G") == ["a"]


def test_autoroute_runs_without_a_systemd_user_session(monkeypatch, tmp_path):
    """v163 (issue g34sxjfrenvp): a Builder workspace pod has systemd-run but no user bus. autoroute_board asks for a
    16G scope, so every FreeRouting run died in 5 s ("Failed to connect to user scope bus") and the electrical agent
    routed a band by hand for 6 h. Without a working user scope the command runs bare; a container's memory limit
    caps FreeRouting's heap instead."""
    import subprocess

    from rea_hardware import route
    from rea_hardware.acp import client

    fail = tmp_path / "systemd-run"
    fail.write_text("#!/bin/sh\necho 'Failed to connect to user scope bus via local transport' >&2\nexit 1\n")
    fail.chmod(0o755)
    monkeypatch.setattr(client.shutil, "which", lambda name: str(fail))
    monkeypatch.setattr(client.sys, "platform", "linux")
    client.user_scope_works.cache_clear()
    assert client.memory_capped(["java", "-jar", "fr.jar"], "16G") == ["java", "-jar", "fr.jar"]
    ok = tmp_path / "ok" / "systemd-run"
    ok.parent.mkdir()
    ok.write_text("#!/bin/sh\nexit 0\n")
    ok.chmod(0o755)
    monkeypatch.setattr(client.shutil, "which", lambda name: str(ok))
    assert client.memory_capped(["java"], "16G")[:3] == [str(ok), "--user", "--scope"]
    client.user_scope_works.cache_clear()
    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)))
    assert client.user_scope_works("/x/systemd-run", "16G") is False
    client.user_scope_works.cache_clear()

    # the heap: a 12 GiB pod gets half of it, a smaller ask is kept
    gib = 1024 ** 3
    assert route.fit_heap("10g", 12 * gib) == "6144m"
    assert route.fit_heap("3g", 12 * gib) == "3g"
    # cgroup v2 inside a container (cgroupns: "0::/"), and nested on a host with the limit on a parent slice
    cg = tmp_path / "cg"
    cg.mkdir()
    (cg / "memory.max").write_text(f"{12 * gib}\n")
    proc = tmp_path / "cgroup"
    proc.write_text("0::/\n")
    assert route.cgroup_memory_limit(proc, cg) == 12 * gib
    (cg / "memory.max").write_text("max\n")
    assert route.cgroup_memory_limit(proc, cg) is None
    leaf = cg / "user.slice" / "app.scope"
    leaf.mkdir(parents=True)
    (leaf / "memory.max").write_text("max\n")
    (cg / "user.slice" / "memory.max").write_text(f"{8 * gib}\n")
    proc.write_text("0::/user.slice/app.scope\n")
    assert route.cgroup_memory_limit(proc, cg) == 8 * gib
    # cgroup v1: "no limit" is ~2^63
    v1 = tmp_path / "v1"
    (v1 / "memory" / "kubepods").mkdir(parents=True)
    (v1 / "memory" / "kubepods" / "memory.limit_in_bytes").write_text(str(2 ** 63 - 4096))
    proc.write_text("5:cpu,cpuacct:/kubepods\n4:memory:/kubepods\n")
    assert route.cgroup_memory_limit(proc, v1) is None
    (v1 / "memory" / "kubepods" / "memory.limit_in_bytes").write_text(str(4 * gib))
    assert route.cgroup_memory_limit(proc, v1) == 4 * gib
    assert route.cgroup_memory_limit(tmp_path / "missing", cg) is None


def test_session_close_never_hangs_and_kills_the_agent(monkeypatch, tmp_path):
    """VR glasses i1 (11 Nov): acp's close never returned, two boards hung and replaced agents stayed alive."""
    import asyncio
    import time as _time

    from rea_hardware.acp import client

    monkeypatch.setattr(client, "CLOSE_WAIT_S", 0.2)

    class StubbornClose:
        async def __aexit__(self, *exc):
            try:  # swallows its first cancel, like a task-group join; wait_for would sit out the whole sleep
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                await asyncio.sleep(3)

    class Proc:
        returncode = None
        killed = False

        def kill(self):
            self.killed = True

    class Rec:
        logged: list = []

        def _log(self, kind, data):
            self.logged.append(kind)

    sess = client.AgentSession.__new__(client.AgentSession)
    sess._cm, sess._proc, sess._stderr, sess.recorder = StubbornClose(), Proc(), None, Rec()

    async def go():
        t0 = _time.monotonic()
        await sess.__aexit__(None, None, None)
        return _time.monotonic() - t0

    took = asyncio.run(asyncio.wait_for(go(), 5))
    assert took < 1.5 and sess._proc.killed and "close_unanswered" in Rec.logged
    asyncio.run(sess.__aexit__(None, None, None))  # idempotent


def test_bounded_raises_on_a_coroutine_that_ignores_cancel():
    import asyncio

    from rea_hardware.acp import client

    async def stubborn():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await asyncio.sleep(3)

    async def go():
        try:
            await client._bounded(stubborn(), 0.1, "handshake")
        except asyncio.TimeoutError as exc:
            return str(exc)

    assert "handshake" in asyncio.run(asyncio.wait_for(go(), 5))


def test_brand_clean_ignores_part_sourcing_fields_and_agent_scratch(tmp_path):
    """flip-phone 11 Nov: 'samsung' (the reference phone's maker) failed scope four times on a Samsung capacitor's
    LCSC datasheet link and Manufacturer field, and on board copies in .copperpilot/tmp."""
    from rea_hardware.gates import GateResult
    from rea_hardware.gates.scope import brand_clean

    (tmp_path / "hardware").mkdir()
    (tmp_path / ".copperpilot/tmp").mkdir(parents=True)
    sch = ('(symbol (lib_id "lcsc:CL05") (property "Value" "220n" (at 0 0 0))\n'
           '  (property "Datasheet" "https://lcsc.com/product-detail/MLCC_SAMSUNG_CL05B224KO5NNNC_C16772.html")\n'
           '  (property "Manufacturer" "SAMSUNG(x)") (property "MPN" "Samsung CL05B224KO5NNNC"))\n')
    (tmp_path / "hardware/phone.kicad_sch").write_text(sch)
    (tmp_path / ".copperpilot/tmp/copy.kicad_sch").write_text('(gr_text "Samsung")')
    ctx = SimpleNamespace(workspace=tmp_path,
                          spec=lambda: SimpleNamespace(fidelity=SimpleNamespace(brand_marks_excluded=["samsung"])))
    res = GateResult("brand.clean", "scope", "t")
    brand_clean(ctx, res)
    assert res.metrics["hits"] == 0

    # A real mark on the product still fails: silkscreen text and the value field.
    (tmp_path / "hardware/phone.kicad_pcb").write_text('(gr_text "SAMSUNG" (layer "F.SilkS"))')
    res = GateResult("brand.clean", "scope", "t")
    brand_clean(ctx, res)
    assert res.metrics["hits"] == 1


def test_workspace_commit_skips_kicad_history_repos(tmp_path):
    """KiCad 10's hardware/.history is a git repo with no commit: `git add -A` aborted and no commit landed."""
    import subprocess

    from rea_hardware.pipeline import _git_commit

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "hardware" / ".history").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(tmp_path / "hardware" / ".history")], check=True)
    (tmp_path / "hardware" / ".history" / "x").write_text("x")
    (tmp_path / "hardware" / "board.kicad_pcb").write_text("(kicad_pcb)")
    _git_commit(tmp_path, "test")
    files = subprocess.run(["git", "ls-files"], cwd=tmp_path, capture_output=True, text=True).stdout.split()
    assert files == ["hardware/board.kicad_pcb"]



def _outage_session(cl, conn):
    import time
    from types import SimpleNamespace as N

    s = object.__new__(cl.AgentSession)
    s.recorder = cl._Recorder(Path("."), Path("/dev/null"))
    s._conn, s.session_id, s.turns, s.idle_timeout_s = conn, "sid", 0, 10_000
    s.spec = N(name="x", images=True)
    s.workspace, s.log_path, s.effort = Path("."), Path("x.jsonl"), None
    s.recorder.last_activity = time.monotonic()
    return s


def test_unfinished_marker_is_resumed_until_the_service_recovers(monkeypatch):
    """Owner (11 Nov): keep resuming while the service is down; v140 gave up after nine tries."""
    import asyncio
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    sent = []
    meta = {"copperpilot": {"unfinishedTurn": True, "resumable": True, "resumeWith": "/resume"}}

    class Conn:
        async def prompt(self, prompt, **_):
            sent.append(prompt[0].text)
            if len(sent) <= 14:  # longer than any fixed retry table
                return N(stop_reason="max_turn_requests", field_meta=meta)
            return N(stop_reason="end_turn", field_meta=None)

        async def cancel(self, **_):
            return None

    monkeypatch.setattr(cl, "OUTAGE_BACKOFF_S", (0.0,))
    r = asyncio.run(_outage_session(cl, Conn()).prompt("route the board", timeout_s=30))
    assert r.stop_reason == "end_turn" and len(sent) == 15 and set(sent[1:]) == {"/resume"}
    assert cl.outage_wait(1) == 0.0


def test_billed_copperpilot_tokens_are_summed_over_every_prompt_and_kept_per_stage(monkeypatch, tmp_path):
    """v156: what CopperPilot billed (copper-pilot-cli's _meta.copperpilot.usage, CopperPilot tokens) is recorded,
    the prompts that resume an outage included; the summed context sizes stay in `tokens`."""
    import asyncio
    from types import SimpleNamespace as N

    from rea_hardware import pipeline
    from rea_hardware.acp import client as cl

    def billed(i, o, n=1):
        return {"usage": {"unit": "copperpilot_tokens", "inputTokens": i, "outputTokens": o, "reports": n}}

    replies = [N(stop_reason="max_turn_requests", field_meta={"copperpilot": {"unfinishedTurn": True, "resumeWith": "/resume",
                                                                            **billed(100, 10)}}),
               N(stop_reason="end_turn", field_meta={"copperpilot": billed(250, 40, 2)})]

    class Conn:
        async def prompt(self, **_):
            return replies.pop(0)

        async def cancel(self, **_):
            return None

    monkeypatch.setattr(cl, "OUTAGE_BACKOFF_S", (0.0,))
    r = asyncio.run(_outage_session(cl, Conn()).prompt("route the board", timeout_s=30))
    assert (r.billed_input_tokens, r.billed_output_tokens, r.billed_reports) == (350, 50, 3)
    # an older CLI, another agent or a malformed report: nothing billed is recorded
    assert cl.billed_usage(N(field_meta=None)) is None
    assert cl.billed_usage(N(field_meta={"copperpilot": {"usage": {"unit": "tokens", "inputTokens": 1, "outputTokens": 1}}})) is None
    assert cl.billed_usage(N(field_meta={"copperpilot": {"usage": {"unit": "copperpilot_tokens", "inputTokens": -1,
                                                                   "outputTokens": 1}}})) is None

    run = pipeline.Recorder.__new__(pipeline.Recorder)
    run.metrics, run.t0, run.run_dir, run.dead_turns = {"stages": {}}, 0.0, tmp_path, 0
    run.flush = lambda: None
    run.agent_result("electrical", r)
    run.agent_result("electrical", cl.TaskResult(agent="copper-pilot", billed_input_tokens=5, billed_output_tokens=1, billed_reports=1))
    st = run.metrics["stages"]["electrical"]
    assert (st["billed_input_tokens"], st["billed_output_tokens"], st["billed_reports"]) == (355, 51, 4)


def test_outage_time_does_not_count_against_the_turn_cap(monkeypatch):
    import asyncio
    import time
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    class Conn:
        async def prompt(self, **_):
            rec = s.recorder
            await rec.session_update("sid", N(session_update="agent_thought_chunk", model_dump=lambda **k: {},
                                              content=N(text="Retrying (1/8) in 5s: socket closed")))
            await asyncio.sleep(0.6)  # the agent rides out an outage by itself
            await rec.session_update("sid", N(session_update="agent_message_chunk", model_dump=lambda **k: {},
                                              content=N(text="done")))
            return N(stop_reason="end_turn", field_meta=None)

        async def cancel(self, **_):
            return None

    s = _outage_session(cl, Conn())
    t0 = time.monotonic()
    r = asyncio.run(s.prompt("hi", timeout_s=0.4))  # shorter than the outage, longer than the work
    assert r.stop_reason == "end_turn" and r.error is None and time.monotonic() - t0 >= 0.6
    assert s.recorder.outage_seconds() >= 0.5


def test_recorder_times_outages_from_the_agents_retry_lines():
    from types import SimpleNamespace as N

    from rea_hardware.acp import client as cl

    assert cl.OUTAGE_THOUGHT.match("Waiting for CopperPilot to come back online…")
    assert cl.OUTAGE_THOUGHT.match("Attempt 3/9 failed: socket closed")
    assert not cl.OUTAGE_THOUGHT.match("Retrying the DRC after moving C12")
    assert cl.unfinished_marker(N(field_meta={"copperpilot": {"unfinishedTurn": True}}))
    assert cl.unfinished_marker(N(field_meta=None)) is None


def test_a_dead_agent_reloads_its_session_and_resumes_the_turn(tmp_path, monkeypatch):
    import asyncio

    from rea_hardware.acp import client

    monkeypatch.setattr(client, "TRANSIENT_BACKOFF_S", (0, 0))
    s = client.AgentSession.__new__(client.AgentSession)
    s.recorder = SimpleNamespace(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0,
                                 _log=lambda *a, **k: None)
    s.spec = SimpleNamespace(name="fake", images=False)
    s.workspace, s.log_path, s.session_id, s.effort, s.turns = tmp_path, tmp_path / "x.jsonl", "s1", None, 0
    sent, reloads = [], []

    class Conn:
        def __init__(self, die):
            self.die = die

        async def prompt(self, session_id, prompt):
            sent.append(prompt[0].text)
            if self.die:
                raise ConnectionError("Connection closed")
            return SimpleNamespace(stop_reason="end_turn", field_meta=None)

    s._conn = Conn(True)

    async def aenter():
        reloads.append(s._reload_id)
        s._conn = Conn(False)  # the session id stays: load_session succeeded
        return s

    async def aexit(*a):
        return None

    s.__aenter__, s.__aexit__ = aenter, aexit

    async def watch(task, left):
        return await task

    s._watch = watch
    r = asyncio.run(client.AgentSession.prompt(s, "fix the case"))
    assert r.stop_reason == "end_turn" and reloads == ["s1"] and sent == ["fix the case", "/resume"]


def test_brand_clean_never_writes_the_mark_into_its_own_report(tmp_path):
    """Flip phone (13 Nov): the README's gate table quoted "brand mark 'samsung' appears in ..." and the next run
    failed brand.clean on that README alone."""
    from types import SimpleNamespace

    from rea_hardware.gates import GateResult
    from rea_hardware.gates import scope as sc

    (tmp_path / "README.md").write_text("intro\nmade like a Samsung phone\n")
    ctx = SimpleNamespace(workspace=tmp_path, spec=lambda: SimpleNamespace(
        fidelity=SimpleNamespace(brand_marks_excluded=["samsung"])))
    res = GateResult("brand.clean", "scope", "t")
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    sc.brand_clean(ctx, res)
    msgs = [f["message"] if isinstance(f, dict) else f.message for f in res.findings]
    assert msgs and all("samsung" not in m.lower() for m in msgs) and "s*****g" in msgs[0] and "line 2" in msgs[0]


def test_nudge_ran_counts_a_timed_out_turn_that_worked():
    from types import SimpleNamespace as NS
    from rea_hardware.pipeline import _nudge_ran
    assert _nudge_ran(NS(error=None, tool_calls=0))
    assert _nudge_ran(NS(error="timeout", tool_calls=82))  # mushak-bms i1: ran 47 min, then the cap
    assert not _nudge_ran(NS(error="A turn is already running", tool_calls=0))  # refused at once


def test_unconnected_stuck_lets_the_router_try_a_few_lasting_items():
    from rea_hardware.pipeline import _unconnected_stuck
    assert not _unconnected_stuck([4])
    assert _unconnected_stuck([5, 4, 4])  # flip lid_board: 4 unconnected through every fix turn
    assert not _unconnected_stuck([6, 4])
    assert not _unconnected_stuck([0, 0])


def test_internal_mount_file_round_trip(tmp_path):
    from rea_hardware.pipeline import read_mount, write_mount
    (tmp_path / "rea").mkdir()
    write_mount(tmp_path, "internal", [160, 67.6])
    assert read_mount(tmp_path) == {"mount": "internal", "envelope_mm": [160.0, 67.6]}
    write_mount(tmp_path, "product", [])  # an ordinary product clears it
    assert read_mount(tmp_path) == {}


def test_cable_outside_the_product_fails_the_film():
    from rea_hardware.gates.package import _cable_escapes
    assert _cable_escapes({"severity": "P1", "shot": "wire", "issue": "small segments of the lid internal cable show "
                                                                      "through the display"})
    assert not _cable_escapes({"severity": "P1", "shot": "wire", "issue": "the cable draws on too fast"})
    assert not _cable_escapes({"severity": "P2", "shot": "finale", "issue": "flex visible for one frame"})


def _rounded_case(port: bool = False):
    """A 60 x 80 x 10 mm tray with 8 mm corner radii and 1.5 mm walls, optionally a 9 mm port cut in the +X wall."""
    from shapely.geometry import box as sbox

    outer = sbox(-22, -32, 22, 32).buffer(8, quad_segs=32)
    wall = trimesh.creation.extrude_polygon(outer.difference(outer.buffer(-1.5)), 10)
    floor = trimesh.creation.extrude_polygon(outer, 1.5)
    case = trimesh.util.concatenate([wall, floor])
    if port:
        cut = trimesh.creation.box(extents=[6, 9, 4])
        cut.apply_translation([29, 0, 5])
        case = case.difference(cut)
    return mech.ScenePart("rear_shell", "enclosure", case, "shell")


def _containment_spec(**kw):
    N = SimpleNamespace
    return N(enclosure=N(parts=[N(id="rear_shell", role="shell"), N(id="key", role="button")]), actuators=[],
             fidelity=N(must_match=[]), purchased=[N(id="psa_kit", model=None, **kw)])


def test_containment_finds_a_box_corner_through_a_rounded_case():
    """Pocket-companion i1: a PSA sheet with no model (its dims box) stuck 2.7 mm out of the case's rounded corners;
    integration.assembly let it through because it may touch the shells."""
    from shapely.geometry import box as sbox

    sharp = trimesh.creation.box(extents=[58, 78, 0.1])
    sharp.apply_translation([0, 0, 6])
    parts = {"rear_shell": _rounded_case(), "psa_kit": mech.ScenePart("psa_kit", "purchased", sharp, "purchased")}
    found = mech.containment(_containment_spec(), parts)
    assert [f["part"] for f in found] == ["psa_kit"]
    assert 1.6 < found[0]["depth_mm"] < 2.2  # corner (29, 39) is 9.9 mm from the 8 mm arc's centre (22, 32)
    assert abs(abs(found[0]["at_mm"][0]) - 28) < 2 and abs(found[0]["at_mm"][2] - 6) < 0.1
    # The same sheet cut to follow the corners (6 mm radius, inside the 8 mm skin) passes.
    rounded = trimesh.creation.extrude_polygon(sbox(-23, -33, 23, 33).buffer(6, quad_segs=32), 0.1)
    rounded.apply_translation([0, 0, 6])
    parts["psa_kit"] = mech.ScenePart("psa_kit", "purchased", rounded, "purchased")
    assert mech.containment(_containment_spec(), parts) == []
    # So does the sharp sheet when it is declared to show.
    parts["psa_kit"] = mech.ScenePart("psa_kit", "purchased", sharp, "purchased")
    assert mech.containment(_containment_spec(exposed=True), parts) == []


def test_containment_exempts_a_key_through_its_opening_and_sees_past_ports():
    case = _rounded_case(port=True)
    key = trimesh.creation.box(extents=[6, 8, 3])
    key.apply_translation([29, 0, 5])  # x 26..32: 2 mm proud of the 30 mm wall, through the port-sized opening
    inner = trimesh.creation.box(extents=[50, 70, 3])
    inner.apply_translation([0, 0, 5])  # right behind the opening, inside the skin
    parts = {"rear_shell": case, "key": mech.ScenePart("key", "enclosure", key, "button"),
             "pcba": mech.ScenePart("pcba", "pcba", inner, "pcba")}
    assert mech.containment(_containment_spec(), parts) == []  # the opening does not make the inside "outside"
    # The same protrusion on a bought part that is not a key fails.
    parts["key"] = mech.ScenePart("key", "purchased", key, "purchased")
    spec = _containment_spec()
    spec.enclosure.parts = spec.enclosure.parts[:1]
    found = mech.containment(spec, parts)
    # 2 mm proud of the wall, plus the ~1 mm notch the bridged 9 mm opening leaves in the outline
    assert [f["part"] for f in found] == ["key"] and 1.8 < found[0]["depth_mm"] < 3.3


def test_containment_gate_reports_the_part_and_a_fix(monkeypatch, tmp_path):
    from rea_hardware.gates import Context, mechanical, run_gate  # noqa: F401 - registers the gates

    sharp = trimesh.creation.box(extents=[58, 78, 0.1])
    sharp.apply_translation([0, 0, 6])
    parts = {"rear_shell": _rounded_case(), "psa_kit": mech.ScenePart("psa_kit", "purchased", sharp, "purchased")}
    monkeypatch.setattr(mech, "load_scene", lambda *a, **k: (parts, []))
    spec = _containment_spec()
    spec.board, spec.sub_boards = SimpleNamespace(placement=[]), []
    ctx = Context(tmp_path)
    ctx._spec, ctx._spec_problems = spec, []
    res = run_gate(ctx, "integration.containment")
    assert res.status == "FAIL", res.findings
    err = next(f for f in res.findings if f.severity == "error")
    assert "psa_kit sticks" in err.message and "no `model`" in err.message and "corner radius" in err.fix


def _turn(error=None, tools=0, seconds=0.2):
    from rea_hardware.acp.client import TaskResult

    return TaskResult(agent="copper-pilot", stop_reason="error" if error else "end_turn", error=error, tool_calls=tools,
                      seconds=seconds)


def test_turns_the_agent_never_started_stop_the_build_instead_of_using_fix_rounds(tmp_path):
    """Pendant on Builder (18 Nov): the login was revoked mid-build; every turn came back in 0.2 s with "Your session
    has expired", each counted as a fix round, and the build went on to package a board 15.6 mm inside the shell."""
    from rea_hardware import pipeline

    expired = "Your session has expired or is invalid. Please log in again."
    rec = pipeline.Recorder(tmp_path / "run", pipeline.BuildConfig(workspace=tmp_path))
    rec.agent_result("electrical", _turn(expired))
    rec.agent_result("mechanical", _turn(expired))
    rec.agent_result("electrical", _turn())  # a turn that ran: the count starts again
    rec.agent_result("electrical", _turn(expired))
    rec.agent_result("electrical", _turn("timeout", tools=83, seconds=2716))  # worked, then cut: not "never ran"
    rec.agent_result("electrical", _turn("usage limit reached"))  # has its own handling
    for _ in range(pipeline.AGENT_DEAD_TURNS - 1):
        rec.agent_result("integration", _turn(expired))
    with pytest.raises(pipeline.AgentUnavailable, match="session has expired"):
        rec.agent_result("integration", _turn(expired))
    with pytest.raises(pipeline.AgentUnavailable):  # and it stays stopped: a retry of the stage must not carry on
        rec.agent_result("judge", _turn(expired))


def test_unreachable_agent_ends_the_run_before_package_and_video(tmp_path, monkeypatch):
    """The fix loops must not run dry on refused turns and hand a failing design to package, video and judge."""
    import asyncio

    from rea_hardware import pipeline

    expired = "Your session has expired or is invalid. Please log in again."
    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text("product: {name: x}\n")
    done: list[str] = []

    class Sess:
        turns = 0
        spec = SimpleNamespace(name="copper-pilot")

        async def prompt(self, text, images=None, timeout_s=None):
            done.append("turn")
            return _turn(expired)

    async def gates(*_a, **_k):
        return {"verdict": "FAIL", "results": [{"status": "FAIL", "id": "integration.assembly", "findings": []}], "counts": {}}

    p = pipeline.Pipeline(pipeline.BuildConfig(workspace=tmp_path, resume=True, parallel=True, label="t"))
    p.gates = gates
    p.kw = lambda **k: k

    async def session(agent, name):
        return Sess()

    async def scope():
        return None

    async def stage(name):
        await p.agent_loop(name, Sess(), "design it", [], [name], None, 5)

    async def never(*_a, **_k):
        done.append("later-stage")

    p.session = p._mech_session = session
    p.replace_session = lambda old, agent, name: session(agent, name)
    p.scope = scope
    p.electrical = lambda: stage("electrical")
    p.mechanical = lambda: stage("mechanical")
    p.integrate = p.package = p.judge = p.film = p.final = never
    monkeypatch.setattr(pipeline, "missing_runtime", lambda video=True: [])
    monkeypatch.setattr(pipeline, "relax_stale_via_ring", lambda ws: [])
    monkeypatch.setattr(pipeline, "install_skills", lambda ws, rhw: [])
    monkeypatch.setattr(pipeline, "write_mount", lambda *a: None)
    monkeypatch.setattr(pipeline, "_render", lambda name, **kw: "fix it")
    monkeypatch.setattr(pipeline, "_short_report", lambda r: "")
    monkeypatch.setattr(pipeline, "_board_digest", lambda ws, board: "same")
    metrics = asyncio.run(p.run())
    assert metrics["status"] == "agent_unavailable" and "later-stage" not in done
    assert done.count("turn") <= pipeline.AGENT_DEAD_TURNS + 1  # not 2 stages x 6 turns
    events = [json.loads(x) for x in (p.run_dir / "events.jsonl").read_text().splitlines()]
    assert events[-1]["kind"] == "agent_unavailable"


def test_no_build_video_of_a_design_whose_parts_collide(tmp_path, monkeypatch):
    """Pendant (18 Nov): integration.assembly said "pcba intersects front_shell by 15.60 mm" and integration.containment
    "pcba sticks 20.5 mm out through the outer skin"; the build video was rendered anyway and shown as the product."""
    import asyncio

    from rea_hardware import pipeline, render

    video = tmp_path / "docs" / "build-video.mp4"
    video.parent.mkdir()
    video.write_bytes(b"an older design")
    events, asked, verdict = [], [], {"status": "FAIL"}

    async def gates(stages=None, only=None, board=None):
        asked.append(only)
        return {"verdict": verdict["status"], "results": [{"id": "integration.assembly", "status": verdict["status"]},
                                                           {"id": "integration.containment", "status": "PASS"}]}

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates, p.cfg = tmp_path, gates, SimpleNamespace(video=True)
    p.rec = SimpleNamespace(event=lambda s, k, **kw: events.append((k, kw)))
    monkeypatch.setattr(pipeline, "run_isolated", lambda fn, *a: fn(*a))
    monkeypatch.setattr(render, "build_video", lambda ws: video.write_bytes(b"new film"))
    asyncio.run(p._build_video("package"))
    assert asked == [pipeline.FIT_GATES] and not video.exists()
    assert events == [("video_skipped", {"failing": ["integration.assembly"], "removed_stale": True})]
    verdict["status"] = "PASS"
    asyncio.run(p._build_video("judge"))
    assert video.read_bytes() == b"new film" and events[-1][0] == "video"
    p.cfg = SimpleNamespace(video=False)
    asyncio.run(p._build_video("package"))
    assert len(asked) == 2


# ----------------------------------------------------------------------------- v153: the schematic as a drawing
_SCH_LIB = '''(lib_symbols
  (symbol "Device:R" (property "Reference" "R" (at 0 0 0)) (symbol "R_1_1"
    (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
    (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2"))))
  (symbol "lcsc:REG" (property "Reference" "U" (at 0 0 0)) (symbol "REG_1_1"
    (pin power_in line (at -7.62 2.54 0) (length 2.54) (name "VIN") (number "1"))
    (pin power_out line (at 7.62 2.54 180) (length 2.54) (name "VOUT") (number "2"))
    (pin input line (at 7.62 -2.54 180) (length 2.54) (name "FB") (number "3"))
    (pin power_in line (at 0 -7.62 90) (length 2.54) (name "GND") (number "4"))))
  (symbol "power:GND" (property "Reference" "#PWR" (at 0 0 0)) (symbol "GND_1_1"
    (pin power_in line (at 0 0 270) (length 0) (name "GND") (number "1")))))'''


def _sch_part(lib: str, ref: str, x: float, y: float, rot: int = 0) -> str:
    return (f'(symbol (lib_id "{lib}") (at {x} {y} {rot}) (unit 1) (property "Reference" "{ref}" (at {x} {y} 0)) '
            f'(property "Value" "v" (at {x} {y} 0)))')


def _sch_file(body: str) -> str:
    return f'(kicad_sch (version 20250114) (generator "test") (paper "A4") {_SCH_LIB} {body})'


def _listed_schematic() -> str:
    """A regulator and its two feedback resistors, every pin ending in a label: what the band and the pendant looked like."""
    parts = [_sch_part("lcsc:REG", "U1", 100, 100), _sch_part("Device:R", "R1", 150, 60), _sch_part("Device:R", "R2", 190, 140)]
    labels = [("VIN", 92.38, 97.46), ("VOUT", 107.62, 97.46), ("FB", 107.62, 102.54), ("GND", 100, 107.62),
              ("VOUT", 150, 56.19), ("FB", 150, 63.81), ("FB", 190, 136.19), ("GND", 190, 143.81)]
    return _sch_file(" ".join(parts) + " " + " ".join(f'(label "{n}" (at {x} {y} 0))' for n, x, y in labels))


def _drawn_schematic(title: bool = True) -> str:
    """The same circuit drawn: the divider stands at the regulator's output, wired to VOUT, FB and ground."""
    parts = [_sch_part("lcsc:REG", "U1", 100, 100), _sch_part("Device:R", "R1", 120, 100), _sch_part("Device:R", "R2", 120, 110),
             _sch_part("power:GND", "#PWR01", 100, 120)]
    wires = [((107.62, 97.46), (120, 97.46)), ((120, 97.46), (120, 96.19)),  # VOUT to the top of R1
             ((120, 103.81), (120, 106.19)),  # R1 to R2
             ((107.62, 102.54), (115, 102.54)), ((115, 102.54), (115, 105)), ((115, 105), (120, 105)),  # FB to the tap
             ((120, 113.81), (120, 120)), ((120, 120), (100, 120)), ((100, 107.62), (100, 120))]  # R2 and GND pin to ground
    body = " ".join(parts) + " " + " ".join(f"(wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})))" for a, b in wires)
    body += ' (label "VIN" (at 92.38 97.46 0)) (global_label "+3V3" (at 120 97.46 0))'
    if title:
        body += ' (text "3V3 REGULATOR" (at 95 85 0))'
    return _sch_file(body)


def _sch_workspace(tmp_path: Path, text: str, plan: dict | None = None) -> Path:
    hw = tmp_path / "hardware"
    hw.mkdir(parents=True, exist_ok=True)
    (hw / "x.kicad_pro").write_text("{}")
    (hw / "x.kicad_sch").write_text(text)
    (tmp_path / "rea").mkdir(exist_ok=True)
    if plan is not None:
        (tmp_path / "rea" / "schematic-plan.yaml").write_text(yaml.safe_dump(plan))
    return tmp_path


_PLAN = {"signal_flow": "input left, 3V3 right",
         "blocks": [{"id": "reg", "title": "3V3 REGULATOR", "purpose": "battery to 3.3 V", "sheet": "x.kicad_sch",
                     "area": "centre", "refs": ["U1", "R1", "R2"]}]}


def test_a_schematic_of_labels_is_measured_as_parts_drawn_alone(tmp_path):
    """Band on Builder (18 Nov): 71 parts, 0 % of pins wired to another part, 61 parts with no wire to anything; ERC passed."""
    from rea_hardware import schematic as S

    (tmp_path / "listed.kicad_sch").write_text(_listed_schematic())
    (tmp_path / "drawn.kicad_sch").write_text(_drawn_schematic())
    listed, drawn = S.analyze(tmp_path / "listed.kicad_sch"), S.analyze(tmp_path / "drawn.kicad_sch")
    assert listed["parts"] == 3 and listed["wired_share"] == 0 and sorted(listed["islands"]) == ["R1", "R2", "U1"]
    assert listed["pins"]["label"] == 8 and listed["located"] == 1.0
    assert drawn["islands"] == [] and drawn["pins"]["wired"] == 7 and drawn["pins"]["label"] == 1 and drawn["located"] == 1.0
    assert S.digest(tmp_path / "listed.kicad_sch") != S.digest(tmp_path / "drawn.kicad_sch")


def test_schematic_gates_fail_a_listed_schematic_and_pass_a_planned_drawn_one(tmp_path):
    def run(ws):
        rep = run_gates(ws, only=["schematic.plan", "schematic.drawing", "schematic.review"])
        return {r["id"]: r for r in rep["results"]}

    bad = run(_sch_workspace(tmp_path / "bad", _listed_schematic()))
    assert bad["schematic.plan"]["status"] == "FAIL" and "no block plan" in bad["schematic.plan"]["findings"][0]["message"]
    msgs = " | ".join(f["message"] for f in bad["schematic.drawing"]["findings"])
    assert bad["schematic.drawing"]["status"] == "FAIL" and "drawn alone" in msgs and "0%" in msgs
    assert bad["schematic.review"]["status"] == "SKIP"

    good = run(_sch_workspace(tmp_path / "good", _drawn_schematic(), _PLAN))
    assert good["schematic.plan"]["status"] == "PASS", good["schematic.plan"]["findings"]
    assert good["schematic.drawing"]["status"] == "PASS", good["schematic.drawing"]["findings"]

    # the plan is held to the drawing: a part in no block, a block with no title on the sheet
    loose = {"blocks": [{**_PLAN["blocks"][0], "refs": ["U1", "R1"]}]}
    r = run(_sch_workspace(tmp_path / "loose", _drawn_schematic(title=False), loose))["schematic.plan"]
    text = " | ".join(f["message"] for f in r["findings"])
    assert r["status"] == "FAIL" and "in no block" in text and "R2" in text and "is not written on" in text


def test_schematic_review_gate_blocks_on_p0_p1_and_on_a_drawing_changed_since(tmp_path):
    from rea_hardware import schematic as S

    ws = _sch_workspace(tmp_path, _drawn_schematic(), _PLAN)
    sch = ws / "hardware" / "x.kicad_sch"
    out = ws / "build" / "rea" / "schematic-review-main.json"
    out.parent.mkdir(parents=True)

    def gate_status(data):
        out.write_text(json.dumps(data))
        return next(r for r in run_gates(ws, only=["schematic.review"])["results"])

    base = {"board": "main", "verdict": "PASS", "design_digest": S.digest(sch), "findings": []}
    assert gate_status(base)["status"] == "PASS"
    p2 = gate_status({**base, "findings": [{"priority": "P2", "problem": "a note would help"}]})
    assert p2["status"] == "WARN"
    p1 = gate_status({**base, "findings": [{"priority": "P1", "refs": ["R1"], "problem": "R1 is hard to place", "fix": "move it"}]})
    assert p1["status"] == "FAIL" and "P1: R1 is hard to place" in p1["findings"][0]["message"]
    assert gate_status({**base, "design_digest": "older"})["status"] == "ERROR"
    assert gate_status({**base, "verdict": "ERROR", "error": "no pictures"})["status"] == "ERROR"


def test_schematic_phase_plans_draws_and_sends_review_findings_back(tmp_path, monkeypatch):
    """The board's agent is asked for the schematic alone, held to the drawing gates, then a reviewer that did not draw
    it looks at the pictures; its P0/P1 go back to the agent, and a drawing reviewed as it stands is left alone."""
    import asyncio

    from rea_hardware import kicad, pipeline
    from rea_hardware import schematic as S

    ws = _sch_workspace(tmp_path, _listed_schematic())
    sch = ws / "hardware" / "x.kicad_sch"
    proj = SimpleNamespace(sch=sch, pro=ws / "hardware" / "x.kicad_pro", pcb=ws / "hardware" / "x.kicad_pcb")
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: {"main": proj})
    monkeypatch.setattr(S, "render", lambda project, out, plan=None, **k: [{"file": str(ws / "s.png"), "sheet": "x.kicad_sch", "what": "the whole sheet x.kicad_sch"}])
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a: None)
    monkeypatch.setattr(pipeline, "SCH_GATES", ["schematic.plan", "schematic.drawing"])  # no kicad-cli on a hand-written file
    prompts, events, reviews = [], [], []

    class Author:
        turns = 0
        spec = SimpleNamespace(name="copper-pilot")

        async def prompt(self, text, images=None, timeout_s=None):
            prompts.append(text)
            if len(prompts) == 1:  # the schematic turn: the agent plans and draws
                sch.write_text(_drawn_schematic())
                (ws / "rea" / "schematic-plan.yaml").write_text(yaml.safe_dump(_PLAN))
            else:  # the fix turn after the review
                sch.write_text(_drawn_schematic().replace('(text "3V3 REGULATOR"', '(text "why 3V3: sensor rail" (at 95 80 0)) (text "3V3 REGULATOR"'))
            return _turn(tools=5, seconds=600)

    class Critic:
        def __init__(self, agent, cwd, log, effort=None, label=None, echo=False):
            assert label == "schematic-critic"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def prompt(self, text, images=None, timeout_s=None):
            reviews.append((text, images))
            first = len(reviews) == 1
            (ws / "rea" / "schematic-review-main.json").write_text(json.dumps({
                "verdict": "PASS", "summary": "",  # the pipeline works the verdict out from the findings itself
                "findings": [{"priority": "p1", "sheet": "x.kicad_sch", "block": "reg", "refs": ["U1"],
                              "problem": "no note says why 3.3 V", "fix": "add a note"}] if first else
                            [{"priority": "P2", "problem": "could be tidier"}]}))
            return _turn(tools=2, seconds=120)

    monkeypatch.setattr(pipeline, "AgentSession", Critic)
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.run_dir, p.sessions, p.rhw = ws, ws / "run", {}, "rea-hw"
    p.cfg = pipeline.BuildConfig(workspace=ws)
    p.kw = lambda **k: {"rhw": "rea-hw", "project": "hardware/x", "board_note": "", "board_flag": "", **k}
    p._board_kw = lambda spec, bid: {}
    p.rec = SimpleNamespace(agent_result=lambda *a: None, gate_round=lambda *a: None, stage=lambda s: {},
                            event=lambda s, k, **kw: events.append((k, kw)))

    async def gates(stages=None, only=None, board=None):
        return run_gates(ws, stages=stages, only=only, board=board)

    p.gates = gates
    spec = SimpleNamespace(product=SimpleNamespace(slug="x"), sub_boards=[])
    author = Author()
    asyncio.run(p._schematic_phase("electrical", author, "main", spec, None))

    assert "Phase: SCHEMATIC (new design)" not in prompts[0] and "redraw the existing schematic" in prompts[0]
    assert "schematic-drawing/SKILL.md" in prompts[0] and "rea/schematic-plan.yaml" in prompts[0] and "drawn alone" in prompts[0]
    assert len(prompts) == 2 and "P1 [x.kicad_sch / reg] U1: no note says why 3.3 V" in prompts[1]
    assert len(reviews) == 2 and reviews[0][1] == [ws / "s.png"] and "parts drawn alone" in reviews[0][0]
    assert "Round 1 found these" in reviews[1][0] and "Round 1 found these" not in reviews[0][0]
    done = json.loads((ws / "build" / "rea" / "schematic-review-main.json").read_text())
    assert done["verdict"] == "PASS" and done["round"] == 2 and done["design_digest"] == S.digest(sch)
    assert not (ws / "rea" / "schematic-review-main.json").exists()  # the next reviewer never reads this verdict
    kinds = [k for k, _ in events]
    assert kinds.count("schematic_review") == 2 and "schematic_phase" in kinds
    assert [kw["verdict"] for k, kw in events if k == "schematic_review"] == ["FAIL", "PASS"]
    rep = run_gates(ws, only=["schematic.plan", "schematic.drawing", "schematic.review"])
    assert rep["verdict"] == "PASS", [(r["id"], r["status"]) for r in rep["results"]]

    # run again on the same drawing: nothing is asked of anyone
    asyncio.run(p._schematic_phase("electrical", author, "main", spec, None))
    assert len(prompts) == 2 and len(reviews) == 2 and events[-1][0] == "schematic_kept"


def test_the_schematic_drawing_skill_is_installed_with_the_build_command(tmp_path):
    from rea_hardware import pipeline

    assert "schematic-drawing" in pipeline.install_skills(tmp_path, "/opt/venv/bin/rea-hw")
    text = (tmp_path / ".copperpilot" / "skills" / "schematic-drawing" / "SKILL.md").read_text()
    assert "/opt/venv/bin/rea-hw schematic-shots ." in text and "{rhw}" not in text
    assert "schematic-conventions" in text and "rea/schematic-plan.yaml" in text


def test_a_hierarchical_schematic_is_not_an_empty_board(tmp_path):
    """Builder pv7z9anybsvc (21 Nov): the root sheet held only three sheet blocks, 125 symbols sat in the sub-sheets,
    and `_empty_boards` called the board empty, ending four builds in a row before package, judge and film."""
    from rea_hardware import pipeline

    root = tmp_path / "band.kicad_sch"
    root.write_text('(kicad_sch (sheet (property "Sheetname" "Power") (property "Sheetfile" "power.kicad_sch"))'
                    ' (sheet (property "Sheetname" "MCU") (property "Sheet file" "mcu.kicad_sch")))')
    (tmp_path / "power.kicad_sch").write_text('(kicad_sch (symbol (lib_id "Device:R")) (symbol (lib_id "Device:C"))'
                                              ' (sheet (property "Sheetfile" "band.kicad_sch")))')  # a loop is read once
    (tmp_path / "mcu.kicad_sch").write_text('(kicad_sch (symbol (lib_id "MCU:U1")))')
    assert pipeline._kicad_items(root) == 0
    assert pipeline._schematic_items(root) == 3
    (tmp_path / "mcu.kicad_sch").unlink()  # a missing sheet file is not an error
    assert pipeline._schematic_items(root) == 2
    assert pipeline._schematic_items(tmp_path / "none.kicad_sch") == 0


def test_a_plan_without_intelligence_reviews_at_balanced(tmp_path, monkeypatch):
    """A free CopperPilot plan refuses Intelligence; copper-pilot runs arch.review at Intelligence by default, so every
    review ERRORed in 14 s and review.design could never pass. The review runs again at Balanced, not as an attempt."""
    import asyncio

    from rea_hardware import review

    calls = []

    async def fake_once(ws, proj, bid, checks, timeout_s, effort=None):
        calls.append(effort)
        if effort is None:
            return {"verdict": "ERROR", "error": "review check(s) ['arch.review'] errored",
                    "log_tail": "ERROR    arch.review  P0=0 P1=0 P2=0 P3=0  Upgrade to a paid plan to use Intelligence.\n"}
        return {"verdict": "PASS", "findings": []}

    monkeypatch.setattr(review, "_effort", None)
    monkeypatch.setattr(review, "_run_review_once", fake_once)
    out = asyncio.run(review.run_review(tmp_path, SimpleNamespace(), "main"))
    assert out["verdict"] == "PASS" and out["effort"] == "balanced" and calls == [None, "balanced"]
    asyncio.run(review.run_review(tmp_path, SimpleNamespace(), "main"))
    assert calls[-1] == "balanced" and len(calls) == 3  # later reviews in the build start at Balanced

    # any other hosted error is retried once, at the same effort, as before
    calls.clear()
    monkeypatch.setattr(review, "_effort", None)

    async def other_error(ws, proj, bid, checks, timeout_s, effort=None):
        calls.append(effort)
        return {"verdict": "ERROR", "log_tail": "ERROR arch.review CopperPilot ran into an error"}

    monkeypatch.setattr(review, "_run_review_once", other_error)
    other = tmp_path / "other"  # a workspace that never fell back (tmp_path now remembers Balanced, v159)
    out = asyncio.run(review.run_review(other, SimpleNamespace(), "main"))
    assert out["verdict"] == "ERROR" and out["attempts"] == 2 and calls == [None, None]


def test_a_review_refused_intelligence_is_not_shown_as_an_error_while_balanced_runs(tmp_path, monkeypatch):
    """Issue p4svv7dj986m (pendant 6vqme4eeyeg4, band pv7z9anybsvc, 22 Nov, v158): the refused Intelligence attempt was
    written to review-main.json as ERROR "Upgrade to a paid plan to use Intelligence." and stayed there for the 8-20
    min of the Balanced review that then passed; Builder's orchestrator filed it as a blocker seven times. Each new
    build process also paid the refusal again. Since v159 only the outcome is written, and the fallback is remembered
    in the workspace (for a while: a plan upgraded since gets Intelligence again)."""
    import asyncio
    import os
    import stat
    import sys
    import time

    from rea_hardware import review

    ws = tmp_path / "ws"
    (ws / "build" / "rea").mkdir(parents=True)
    rv = ws / "build" / "rea" / "review-main.json"
    rv.write_text(json.dumps({"board": "main", "verdict": "FAIL", "p0": 0, "p1": 2, "design_digest": "old"}))
    seen = tmp_path / "seen.txt"
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "bin" / "copper-pilot"
    fake.parent.mkdir()
    fake.write_text(f"""#!{sys.executable}
import json, sys, pathlib
a = sys.argv[1:]
out = pathlib.Path(a[a.index("--out") + 1])
effort = a[a.index("--effort") + 1] if "--effort" in a else "intelligence"
open({str(calls)!r}, "a").write(effort + "\\n")
n = len(list((out / "runs").glob("*"))) if (out / "runs").exists() else 0
run = out / "runs" / f"2026112{{n}}T000000Z-x"
run.mkdir(parents=True)
if effort == "intelligence":
    msg = "Upgrade to a paid plan to use Intelligence."
    (run / "report.json").write_text(json.dumps({{"verdict": "FAIL", "results": [{{"check_id": "arch.review", "status": "ERROR", "error": msg}}]}}))
    print("ERROR    arch.review  P0=0 P1=0 P2=0 P3=0  " + msg)
    sys.exit(4)
# the Balanced review is running: what does the workspace say about this board meanwhile?
open({str(seen)!r}, "w").write(pathlib.Path({str(rv)!r}).read_text())
(run / "report.json").write_text(json.dumps({{"verdict": "PASS", "results": [{{"check_id": "arch.review", "status": "PASS", "findings": []}}]}}))
print("PASS     arch.review")
""")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(review, "_copy_board", lambda proj, td: td)
    monkeypatch.setattr(review, "design_digest", lambda proj: "new")
    monkeypatch.setattr(review, "_design_names", lambda proj: (set(), set()))
    monkeypatch.setattr(review, "_sibling_boards", lambda ws, proj: {})
    monkeypatch.setattr(review, "other_boards_context", lambda ws, bid, build: [])
    monkeypatch.setattr(review, "_effort", None)

    out = asyncio.run(review.run_review(ws, SimpleNamespace(), "main"))
    assert calls.read_text().split() == ["intelligence", "balanced"]
    assert "paid plan" not in seen.read_text() and json.loads(seen.read_text())["verdict"] == "FAIL"  # the last review
    assert out["verdict"] == "PASS" and out["effort"] == "balanced"
    assert out["effort_fallback"] == "Upgrade to a paid plan to use Intelligence."
    assert json.loads(rv.read_text())["verdict"] == "PASS" and json.loads(rv.read_text())["effort"] == "balanced"

    # a new build process (Builder restarts builds often) starts at Balanced: no refused call first
    monkeypatch.setattr(review, "_effort", None)
    out = asyncio.run(review.run_review(ws, SimpleNamespace(), "main"))
    assert calls.read_text().split() == ["intelligence", "balanced", "balanced"] and "effort_fallback" not in out
    # ... for a while: half a day later Intelligence is tried again (the plan may have been upgraded)
    from rea_hardware import effort

    f = ws / "build" / "rea" / effort.FILE
    f.write_text(json.dumps({**json.loads(f.read_text()), "at": time.time() - effort.MEMORY_S - 1}))
    monkeypatch.setattr(review, "_effort", None)
    asyncio.run(review.run_review(ws, SimpleNamespace(), "main"))
    assert calls.read_text().split()[3:] == ["intelligence", "balanced"]
    assert not f.name.startswith("review-")  # review.design reads build/rea/review-*.json as boards

    # the pipeline says so in the build log
    from rea_hardware import pipeline

    events = []
    monkeypatch.setattr(review, "_effort", None)
    f.unlink()
    pl = SimpleNamespace(ws=ws, rec=SimpleNamespace(event=lambda stage, kind, **d: events.append((stage, kind, d))))
    asyncio.run(pipeline.Pipeline._run_review(pl, "electrical", SimpleNamespace(), "main"))
    assert [e[1] for e in events] == ["review_effort"] and events[0][2]["effort"] == "balanced"


def test_the_review_passes_its_effort_to_copper_pilot(tmp_path, monkeypatch):
    import asyncio

    from rea_hardware import review

    seen = {}

    async def fake_exec(*cmd, **kw):
        seen["cmd"] = cmd
        raise FileNotFoundError("copper-pilot")

    monkeypatch.setattr(review, "_copy_board", lambda proj, td: td)
    monkeypatch.setattr(review, "design_digest", lambda proj: "d")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    asyncio.run(review._run_review_once(tmp_path, SimpleNamespace(), "main", effort="balanced"))
    cmd = list(seen["cmd"])
    assert cmd[cmd.index("--effort") + 1] == "balanced"
    asyncio.run(review._run_review_once(tmp_path, SimpleNamespace(), "main"))
    assert "--effort" not in seen["cmd"]


def test_a_review_refused_for_the_usage_limit_is_a_usage_limit_not_a_retry(tmp_path, monkeypatch):
    """Bedside monitor (21 Nov): arch.review hit the usage window; the review was an ERROR, the build never saw a usage
    limit, so Builder neither paused nor reset the team account's usage and review.design stayed open. Since v158 the
    pipeline records the same `usage_limit` event an agent turn gives, and the review is not retried into the limit."""
    import asyncio

    from rea_hardware import pipeline, review

    line = "ERROR    arch.review  P0=0 P1=0 P2=0 P3=0  You have reached the current usage window. Usage limit resets at 2026-11-21T14:01:07.120000+00:00."
    calls = []

    async def once(ws, proj, bid, checks, timeout_s, effort=None):
        calls.append(effort)
        return {"verdict": "ERROR", "log_tail": line + "\n", "error": "review check(s) ['arch.review'] errored"}

    monkeypatch.setattr(review, "_effort", None)
    monkeypatch.setattr(review, "_run_review_once", once)
    out = asyncio.run(review.run_review(tmp_path, SimpleNamespace(), "main"))
    assert len(calls) == 1 and out["verdict"] == "ERROR"
    assert review.usage_refused(out).startswith("You have reached the current usage window. Usage limit resets at 2026-11-21T14:01")
    assert review.usage_refused({"verdict": "ERROR", "log_tail": "ERROR arch.review Upgrade to a paid plan to use Intelligence."}) == ""
    assert review.usage_refused({"verdict": "PASS", "log_tail": line}) == ""

    events = []
    pl = SimpleNamespace(ws=tmp_path, rec=SimpleNamespace(event=lambda stage, kind, **d: events.append((stage, kind, d))))
    asyncio.run(pipeline.Pipeline._run_review(pl, "electrical", SimpleNamespace(), "main"))
    assert events[0][:2] == ("electrical", "usage_limit")
    assert "usage limit reached" in events[0][2]["error"].lower() and "2026-11-21T14:01:07" in events[0][2]["error"]


def test_a_usage_limit_whose_reset_time_contains_503_is_not_an_outage(tmp_path):
    """v164, Builder pv7z9anybsvc (24 Nov): the electrical turn's usage-limit refusal said
    `"resetAt": "2026-11-24T06:49:51.503000+00:00"`; the bare "503" in TRANSIENT took it for an HTTP 503, so the turn
    waited out the window 10 minutes at a time (25 retries, 6 h), never returned, and Builder never paused the build.
    A usage limit now ends the turn with its error (the pipeline records `usage_limit`), and status codes match only
    as whole numbers."""
    import asyncio

    from acp import RequestError

    from rea_hardware.acp import client

    reset = "2026-11-24T06:49:51.503000+00:00"
    data = {"details": "CopperPilot usage limit reached: the current usage window is used up. It resets at 6:49 AM "
                       "(in 5h 47m).", "class": "usage_limit", "blockReason": "window", "resetAt": reset,
            "canPurchaseOverage": False, "retryable": False}
    msg = json.dumps(data)
    assert "503" in msg  # the old substring match
    assert not client.is_transient(msg)
    assert client.usage_limited(RequestError(client.USAGE_LIMIT_CODE, data["details"], data), msg)
    assert client.usage_limited(RequestError(-32603, "x", {"class": "usage_limit"}))
    assert not client.usage_limited(RequestError(-32603, "service unavailable", {"details": "HTTP 503"}))
    # real outages still match
    for text in ('{"details": "HTTP 503 Service Unavailable"}', "status=502", "(504)", "503",
                 "received 1011 (internal error) keepalive ping timeout", "[Errno -2] Name or service not known"):
        assert client.is_transient(text), text
    for text in ("resets at 12:15:30.503+00:00", "took 1503 ms", "part 5030-AB", "Upgrade to a paid plan"):
        assert not client.is_transient(text), text
    assert not client.stopped_by_outage("The turn stopped before it finished. Usage limit resets at 06:49:51.503")
    assert client.stopped_by_outage("The turn stopped before it finished: HTTP 503 from the service.")

    logs = []
    s = client.AgentSession.__new__(client.AgentSession)
    s.recorder = SimpleNamespace(message_parts=[], outage_seconds=lambda now=None: 0.0, tool_calls=0, tokens=0,
                                 _log=lambda kind, d=None: logs.append((kind, d)))
    s.spec = SimpleNamespace(name="copper-pilot", images=False, effort_option=None, effort_values=[],
                             mode_option=None, mode_value=None)
    s.workspace, s.log_path, s.session_id, s.effort, s.turns = tmp_path, tmp_path / "x.jsonl", "s1", "balanced", 0

    class Conn:
        sent = 0

        async def prompt(self, session_id, prompt):
            Conn.sent += 1
            raise RequestError(client.USAGE_LIMIT_CODE, data["details"], data)

    async def watch(task, left):
        return await task

    s._conn, s._watch = Conn(), watch
    r = asyncio.run(asyncio.wait_for(client.AgentSession.prompt(s, "route the board", timeout_s=60), 5))
    assert Conn.sent == 1 and r.stop_reason == "error" and "usage limit reached" in r.error.lower()
    assert reset in r.error  # Builder reads the reset time from the error
    assert not [k for k, _ in logs if k == "transient_retry"] and ("usage_limit" in [k for k, _ in logs])
    from rea_hardware.pipeline import PIPELINE_VERSION
    assert int(PIPELINE_VERSION.lstrip("v")) >= 164


def test_gates_that_do_not_apply_pass_instead_of_leaving_the_build_incomplete(tmp_path):
    """v165, Builder 6vqme4eeyeg4 (wearable pendant, 24 Nov): every check passed, but `board.cellular_module` (no LTE
    module on the board) and `film.motion` / `film.review` (not a cinema film) were SKIPs, so the electrical stage and
    the final gates said INCOMPLETE and the run ended "fail". A gate that does not apply to the product passes with a
    note; a check that could not run yet (no PCB, no film log) stays a SKIP."""
    from rea_hardware import gates as G
    from rea_hardware.gates import electrical

    G._load_all()
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (footprint "Resistor_SMD:R_0402" (layer "F.Cu") (at 0 0) '
                   '(property "Reference" "R1") (property "Value" "10k") '
                   '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/A"))))')
    proj = SimpleNamespace(pcb=pcb)
    ctx = SimpleNamespace(workspace=tmp_path, build=tmp_path / "build" / "rea",
                          boards=lambda apply_filter=True: [("main", proj, None, 4)])
    r = G.run_gate(ctx, "board.cellular_module")
    assert r.status == "PASS" and any("no LTE smart module" in f.message for f in r.findings)
    for gid in ("film.motion", "film.review"):
        r = G.run_gate(ctx, gid)
        assert r.status == "PASS" and any("not a cinema film" in f.message for f in r.findings), gid

    # a board that could not be checked is still a SKIP (INCOMPLETE), even next to a not-applicable one
    res = G.GateResult("x", "electrical", "x")

    def fn(r, bid, proj, bs, layers):
        raise G.Skip("no PCB")
    with pytest.raises(G.Skip):
        electrical.per_board(ctx, res, fn)
    two = SimpleNamespace(boards=lambda apply_filter=True: [("main", proj, None, 4), ("aux", proj, None, 2)])

    def mixed(r, bid, proj, bs, layers):
        raise G.NotApplicable("nothing here") if bid == "main" else G.Skip("no PCB")
    with pytest.raises(G.Skip):
        electrical.per_board(two, G.GateResult("x", "electrical", "x"), mixed)

    # the extended-parts count is advice, not a warning that keeps the parts check open
    import inspect

    from rea_hardware.gates import sourcing
    src = inspect.getsource(sourcing._lcsc_bom)
    assert 'res.info(f"{extended} extended parts' in src and 'res.warn(f"{extended} extended parts' not in src


def test_single_board_stall_check_ignores_run_log_and_mechanical(tmp_path, monkeypatch):
    """v160, Builder 21-22 Nov (USB4 dock, band, watch, pendant): single-board electrical fix turns worked only in
    .copperpilot/tmp/staging, yet no `work_unchanged` ever fired: the stall check hashed rea/, and the build's own
    events.jsonl / metrics.json / transcripts under rea/runs/ change every turn. 4-9 turns of 45 min, same errors."""
    import asyncio
    import json

    from rea_hardware import kicad, pipeline

    (tmp_path / "hardware").mkdir()
    pcb = tmp_path / "hardware" / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    (tmp_path / "case").mkdir()
    proj = SimpleNamespace(pro=tmp_path / "hardware" / "b.kicad_pro", pcb=pcb)
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: SimpleNamespace(product=SimpleNamespace(slug="b"), sub_boards=[]))
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: {"main": proj})
    monkeypatch.setattr(pipeline, "_design_digest", lambda p: p.pcb.read_text())

    # the build's own record is not work
    run_dir = tmp_path / "rea" / "runs" / "20261122-000000-x"
    run_dir.mkdir(parents=True)
    before = pipeline._work_digest(tmp_path)
    (run_dir / "events.jsonl").write_text('{"kind": "start"}\n')
    assert pipeline._work_digest(tmp_path) == before
    (tmp_path / "rea" / "blockers.md").write_text("x")
    assert pipeline._work_digest(tmp_path) != before

    prompts = []

    class Sess:
        turns, spec = 0, SimpleNamespace(name="electrical")

        async def prompt(self, text, **_):
            prompts.append(text)
            stg = tmp_path / ".copperpilot" / "tmp" / "staging" / "op" / "candidate" / "hardware"
            stg.mkdir(parents=True, exist_ok=True)
            (stg / "b.kicad_pcb").write_text(f"(kicad_pcb {len(prompts)})")  # only a staging copy
            (tmp_path / "case" / "shell.py").write_text(str(len(prompts)))  # the mechanical agent, in parallel
            return pipeline.TaskResult(agent="electrical", error="timeout", tool_calls=50, seconds=2700)

    async def gates(*_a, **_k):
        return {"verdict": "FAIL", "results": [{"status": "FAIL", "id": "kicad.drc", "findings": []}]}

    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates, p.sessions = tmp_path, gates, {}
    p.cfg = SimpleNamespace(autoroute=False)
    p.kw = lambda **k: k
    p.rec = pipeline.Recorder(run_dir, pipeline.BuildConfig(workspace=str(tmp_path), prompt="x", images=[]))

    async def replace_session(old, agent, name):
        return Sess()

    p.replace_session = replace_session
    monkeypatch.setattr(pipeline, "_render", lambda name, **kw: "fix it")
    monkeypatch.setattr(pipeline, "_short_report", lambda r: "")
    asyncio.run(p.agent_loop("electrical", Sess(), "design it", [], ["electrical"], None, 8))
    kinds = [json.loads(x)["kind"] for x in (run_dir / "events.jsonl").read_text().splitlines()]
    assert kinds.count("work_unchanged") == 4 and "stall_retry" in kinds and kinds[-1] == "fix_stalled"
    assert len(prompts) == 5  # was 9: every round, the same failures


def _rc_car_workspace(tmp_path, monkeypatch):
    """The RC car's (Builder 9thx3trpa8gc) layout: a hierarchical main board in hardware/, a rear_lighting board in
    hardware/rear_lighting/, and the agent's staging copies under .copperpilot/tmp/staging/<op>/{baseline,candidate}/."""
    import os

    from rea_hardware import kicad, pipeline

    hw = tmp_path / "hardware"
    (hw / "rear_lighting").mkdir(parents=True)
    for name in ("ground-effect-rc-car.kicad_sch", "power_charger_bec.kicad_sch", "ground-effect-rc-car.kicad_pcb",
                 "rear_lighting/ground-effect-rc-car-rear_lighting.kicad_pcb"):
        (hw / name).write_text(f"(live {name})")
        os.utime(hw / name, (1000, 1000))
    projects = {"main": SimpleNamespace(pro=hw / "ground-effect-rc-car.kicad_pro", sch=hw / "ground-effect-rc-car.kicad_sch",
                                        pcb=hw / "ground-effect-rc-car.kicad_pcb"),
                "rear_lighting": SimpleNamespace(
                    pro=hw / "rear_lighting" / "ground-effect-rc-car-rear_lighting.kicad_pro",
                    sch=hw / "rear_lighting" / "ground-effect-rc-car-rear_lighting.kicad_sch",
                    pcb=hw / "rear_lighting" / "ground-effect-rc-car-rear_lighting.kicad_pcb")}
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: SimpleNamespace(
        product=SimpleNamespace(slug="ground-effect-rc-car"), sub_boards=[SimpleNamespace(id="rear_lighting")]))
    monkeypatch.setattr(kicad, "find_projects", lambda *a, **k: projects)
    return hw


def _stage(ws, op, files, t, text="(edited)"):
    """One staging operation as the agent leaves it: baseline/ is hardware/ as it was, candidate/ holds its edits."""
    import os

    for rel in files:
        for side, body in (("baseline", f"(live {rel})"), ("candidate", text)):
            f = ws / ".copperpilot" / "tmp" / "staging" / op / side / "hardware" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body)
            os.utime(f, (t, t))


def test_cut_unit_is_the_newest_unfinished_staging_copy_of_the_board(tmp_path, monkeypatch):
    """v167, Builder 9thx3trpa8gc (RC car, 24 Nov): three review-fix turns on the main board each began their own staging
    copy (op_review_fixes_sch, op-main-review-fixes, op-arch-fix-r7); the next turn must be sent back to the newest one.
    Copies of another board, archived copies, and copies equal to or older than hardware/ are not unfinished work."""
    from rea_hardware import pipeline

    _rc_car_workspace(tmp_path, monkeypatch)
    assert pipeline._cut_unit(tmp_path, "main") is None
    _stage(tmp_path, "op_review_fixes_sch", ["power_charger_bec.kicad_sch"], 2000)
    _stage(tmp_path, "op-main-review-fixes", ["ground-effect-rc-car.kicad_pcb", "power_charger_bec.kicad_sch"], 3000)
    _stage(tmp_path, "op-arch-fix-r7", ["ground-effect-rc-car.kicad_pcb", "ground-effect-rc-car.kicad_sch",
                                        "power_charger_bec.kicad_sch"], 4000)
    _stage(tmp_path, "op-rear-4layer", ["rear_lighting/ground-effect-rc-car-rear_lighting.kicad_pcb"], 5000)
    _stage(tmp_path, "old-main-backup", ["ground-effect-rc-car.kicad_pcb"], 6000)  # parked, not work
    _stage(tmp_path, "op-noop", ["ground-effect-rc-car.kicad_sch"], 7000, text="(live ground-effect-rc-car.kicad_sch)")

    unit = pipeline._cut_unit(tmp_path, "main")
    assert unit["op"] == ".copperpilot/tmp/staging/op-arch-fix-r7"
    assert unit["files"] == ["hardware/ground-effect-rc-car.kicad_pcb", "hardware/ground-effect-rc-car.kicad_sch",
                             "hardware/power_charger_bec.kicad_sch"]
    assert pipeline._cut_unit(tmp_path, "rear_lighting")["op"] == ".copperpilot/tmp/staging/op-rear-4layer"
    note = pipeline._cut_unit_note(unit)
    assert "`.copperpilot/tmp/staging/op-arch-fix-r7/candidate/`" in note and "do not start a new one" in note
    assert pipeline._cut_unit_note(None) == ""

    # once hardware/ has the work (the agent copied it back, or edited hardware/ since), nothing is left to continue
    for rel in unit["files"]:
        (tmp_path / rel).write_text("(promoted)")
    assert pipeline._cut_unit(tmp_path, "main") is None


def test_a_cut_review_fix_turn_is_continued_in_its_staging_copy(tmp_path, monkeypatch):
    """v167, Builder issues gyqncrxwsrjp and jd2nxq72e2vv (RC car 9thx3trpa8gc, run 20261124-055819): a design-review fix
    turn timed out at 45 min, its continuation timed out, and the nudge died on the 64 MiB stream budget, and each one
    began a fresh staging copy of hardware/ because no prompt named the unfinished one; `fix_stalled` after 2 h 15 min.
    The continuation and the nudge now name the staging copy the turn before left, and a session that continues it lands
    the fix."""
    import asyncio
    import json

    from rea_hardware import pipeline, review

    hw = _rc_car_workspace(tmp_path, monkeypatch)
    prompts = []

    class Sess:
        turns, spec, exhausted = 0, SimpleNamespace(name="electrical"), False

        async def prompt(self, text, **_):
            prompts.append(text)
            n = len(prompts)
            if n < 3:  # what the agent did: a new staging copy each turn, cut before it was finished
                _stage(tmp_path, f"op-{n}", ["ground-effect-rc-car.kicad_pcb", "power_charger_bec.kicad_sch"],
                       2000 + n, text=f"(half-done {n})")
                return pipeline.TaskResult(agent="electrical", error="timeout", tool_calls=200, seconds=2700)
            if "op-2/candidate/" in text:  # told where its work is: finish it and copy it back
                (hw / "power_charger_bec.kicad_sch").write_text("(fixed)")
                return pipeline.TaskResult(agent="electrical", tool_calls=40, seconds=900)
            _stage(tmp_path, f"op-{n}", ["ground-effect-rc-car.kicad_pcb"], 2000 + n)
            return pipeline.TaskResult(agent="electrical", tool_calls=313, seconds=2549, error=(
                "Chat exceeded the client stream byte budget (65 MiB of hosted output in 538 frames, limit 64 MiB)."))

    run_dir = tmp_path / "rea" / "runs" / "20261124-055819-builder-20261124-055818"
    run_dir.mkdir(parents=True)
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.sessions, p.rhw = tmp_path, {}, "rea-hw"
    p.cfg = SimpleNamespace(review_rounds=1, fix_rounds=2)
    p.rec = pipeline.Recorder(run_dir, pipeline.BuildConfig(workspace=str(tmp_path), prompt="x", images=[]))
    reviews = iter([{"verdict": "FAIL", "p0": 1, "p1": 2}, {"verdict": "PASS", "p0": 0, "p1": 0}])

    async def run_review(stage, proj, bid):
        return next(reviews)

    async def replace_session(old, agent, name):
        return Sess()

    async def agent_loop(*a, **k):
        prompts.append("re-check")
        return {"verdict": "PASS"}

    p._run_review, p.replace_session, p.agent_loop = run_review, replace_session, agent_loop
    p._snapshot_best, p.kw = (lambda *a, **k: None), (lambda **k: k)
    monkeypatch.setattr(pipeline, "_render", lambda name, **kw: "fix it")
    monkeypatch.setattr(pipeline, "_design_digest", lambda pr: "".join(
        f.read_text() for f in sorted(pr.pro.parent.glob("*.kicad_sch")) + [pr.pcb]))
    monkeypatch.setattr(review, "open_items", lambda s: ["P0 Q3 gate drive", "P1 C7 rating", "P1 TP4 label"])
    monkeypatch.setattr(review, "fix_prompt", lambda *a, **k: "Fix these review findings.")
    spec = pipeline.load_spec(tmp_path)
    asyncio.run(p._review_rounds("electrical:main", Sess(), "main", spec, True, {}))

    kinds = [json.loads(x)["kind"] for x in (run_dir / "events.jsonl").read_text().splitlines()]
    assert "`.copperpilot/tmp/staging/op-1/candidate/`" in prompts[1]  # the continuation after the 45-min cut
    assert "`.copperpilot/tmp/staging/op-2/candidate/`" in prompts[2]  # the nudge after design_unchanged
    assert "fix_stalled" not in kinds and prompts[-1] == "re-check"
    assert (hw / "power_charger_bec.kicad_sch").read_text() == "(fixed)"


def test_a_cut_gate_fix_turn_is_continued_in_its_staging_copy(tmp_path, monkeypatch):
    """v167, Builder pvkgz3rt437x (USB4 dock, run 20261123-150412, v163): three 45-minute gate-fix turns began staging
    copies clean_route, fix_routing and fix_route; the fix prompt listed every staged file of every copy. It now names
    the newest unfinished copy of this board and says to continue in it."""
    import asyncio

    from rea_hardware import pipeline

    _rc_car_workspace(tmp_path, monkeypatch)
    prompts = []

    class Sess:
        turns, spec = 0, SimpleNamespace(name="electrical")

        async def prompt(self, text, **_):
            prompts.append(text)
            name = ["clean_route", "fix_routing", "fix_route"][min(len(prompts), 3) - 1]
            _stage(tmp_path, name, ["ground-effect-rc-car.kicad_pcb"], 2000 + len(prompts), text=f"({name})")
            return pipeline.TaskResult(agent="electrical", error="timeout", tool_calls=80, seconds=2700)

    async def gates(*_a, **_k):
        return {"verdict": "FAIL", "results": [{"status": "FAIL", "id": "kicad.drc", "findings": []}]}

    run_dir = tmp_path / "rea" / "runs" / "20261123-150412-builder-20261123-150411"
    run_dir.mkdir(parents=True)
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.gates, p.sessions = tmp_path, gates, {}
    p.cfg = SimpleNamespace(autoroute=False)
    p.kw = lambda **k: k
    p.rec = pipeline.Recorder(run_dir, pipeline.BuildConfig(workspace=str(tmp_path), prompt="x", images=[]))

    async def replace_session(old, agent, name):
        return Sess()

    p.replace_session = replace_session
    monkeypatch.setattr(pipeline, "_render", lambda name, **kw: "fix it")
    monkeypatch.setattr(pipeline, "_short_report", lambda r: "")
    asyncio.run(p.agent_loop("electrical", Sess(), "design it", [], ["electrical"], None, 2))
    assert "`.copperpilot/tmp/staging/clean_route/candidate/`" in prompts[1]
    assert "`.copperpilot/tmp/staging/fix_routing/candidate/`" in prompts[2]
    assert "clean_route" not in prompts[2]


def test_a_pcb_only_change_is_reviewed_again_not_answered_from_the_cache(tmp_path, monkeypatch):
    """Issue sfpznbg6hmjy (Slim Pixel World-Time Watch pernwv9q2kj5, v167): arch.review raised two PCB-placement P1s
    (U2's EL boost loop spans the board; C2 12.7 mm from U3.OUT) at 17:10 UTC on 24 Nov. The electrical agent re-placed
    and re-routed the .kicad_pcb (design_digest 3065d963 -> 8f10d6d4), and at 23:28 the review came back `(cached)`
    with the same two P1s under the same cache key 2ec188c5: copper-pilot keys arch.review on `inputs: [sch, intent]`
    plus the --context files, and the PCB is neither. Issue nqpt8qhg48np's P1 (a 46.81 mm /EL_SW trace) came back the
    same way in 5-8 s after every PCB fix round. Since v168 the review's context carries the design digest."""
    import asyncio
    import os
    import stat
    import sys

    from rea_hardware import review

    ws = tmp_path / "ws"
    hw = ws / "hardware"
    hw.mkdir(parents=True)
    pro, sch, pcb = hw / "w.kicad_pro", hw / "w.kicad_sch", hw / "w.kicad_pcb"
    pro.write_text("{}")
    sch.write_text("(kicad_sch (symbol U3) (symbol C2))")
    pcb.write_text('(kicad_pcb (footprint "C2" (at 12.7 0)))')
    proj = SimpleNamespace(pro=pro, sch=sch, pcb=pcb)
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "bin" / "copper-pilot"
    fake.parent.mkdir()
    # copper-pilot validate's cache, as in copper_pilot_cli/validate/runner.py: the key covers the check's inputs
    # (arch.review: sch, intent) and the --context files by name and content, not the PCB.
    fake.write_text(f"""#!{sys.executable}
import hashlib, json, pathlib, sys
a = sys.argv[1:]
snap, out = pathlib.Path(a[1]), pathlib.Path(a[a.index("--out") + 1])
ctx = a[a.index("--context") + 1:] if "--context" in a else []
h = hashlib.sha256()
for f in sorted(snap.glob("*.kicad_sch")):
    h.update(f.name.encode() + f.read_bytes())
for c in ctx:
    h.update(pathlib.Path(c).name.encode() + hashlib.sha256(pathlib.Path(c).read_bytes()).hexdigest().encode())
key = h.hexdigest()
cache = out / "cache" / f"{{key}}.json"
if cache.exists():
    result = dict(json.loads(cache.read_text()), cached=True)
else:
    far = "12.7" in next(snap.glob("*.kicad_pcb")).read_text()
    findings = [{{"severity": "P1", "title": "MAX17223ELT+T (U3) synchronous boost regulator has no local output "
                  "capacitor (C2 sits 12.7 mm from U3.OUT)", "detail": "", "locator": {{"refs": ["U3", "C2"]}}}}] if far else []
    result = {{"check_id": "arch.review", "status": "FAIL" if far else "PASS", "findings": findings, "cache_key": key}}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(result))
open({str(calls)!r}, "a").write(("cached" if result.get("cached") else "reviewed") + "\\n")
n = len(list((out / "runs").glob("*"))) if (out / "runs").exists() else 0
run = out / "runs" / f"2026112{{n}}T000000Z-x"
run.mkdir(parents=True)
(run / "report.json").write_text(json.dumps({{"verdict": result["status"], "results": [result]}}))
print(f"{{result['status']:<8}} arch.review  P0=0 P1={{len(result['findings'])}}{{'  (cached)' if result.get('cached') else ''}}")
sys.exit(1 if result["status"] == "FAIL" else 0)
""")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(review, "_effort", "balanced")
    monkeypatch.setattr(review, "other_boards_context", lambda ws, bid, build: [])

    first = asyncio.run(review.run_review(ws, proj, "main"))
    assert first["verdict"] == "FAIL" and first["p1"] == 1
    # the agent moves C2 next to U3 on the PCB; the schematic and the spec stay as they were
    pcb.write_text('(kicad_pcb (footprint "C2" (at 1.2 0)))')
    second = asyncio.run(review.run_review(ws, proj, "main"))
    assert calls.read_text().split() == ["reviewed", "reviewed"]
    assert second["verdict"] == "PASS" and second["p1"] == 0
    assert second["design_digest"] != first["design_digest"]
    # the same design again is still answered from the cache (a resumed build does not pay for it twice)
    third = asyncio.run(review.run_review(ws, proj, "main"))
    assert calls.read_text().split()[-1] == "cached" and third["verdict"] == "PASS"
    note = ws / "build" / "rea" / "design-main.md"
    assert review.design_digest(proj) in note.read_text()  # it names the design the review is for


def _budget_pipeline(tmp_path, monkeypatch, turns: list, errors=None, **cfg):
    """A pipeline whose mechanical loop always fails its gates and whose agent answers from `turns` (then works)."""
    import itertools

    from rea_hardware import pipeline

    p = pipeline.Pipeline(pipeline.BuildConfig(workspace=tmp_path, label="t", fix_rounds=5, **cfg))
    p.rec = pipeline.Recorder(p.run_dir, p.cfg)
    p.sessions = {}
    asked: list[str] = []

    class Sess:
        turns = 0
        spec = SimpleNamespace(name="copper-pilot")

        async def prompt(self, text, images=None, timeout_s=None):
            asked.append(text)
            return turns.pop(0) if turns else _turn(tools=12, seconds=600)

    async def session(agent, name):
        return Sess()

    async def gates(*_a, **_k):
        n = errors.pop(0) if errors else 1
        return {"verdict": "FAIL", "counts": {}, "results": [
            {"status": "FAIL", "id": "mech.assembly", "findings": [{"severity": "error", "message": "collides"}] * n}]}

    p.session = session
    p.replace_session = lambda old, agent, name: session(agent, name)
    p.gates, p.kw, p.inputs = gates, (lambda **k: k), (lambda: [])
    digest = itertools.count()  # every turn changes the work: no stall, just no gain
    monkeypatch.setattr(pipeline, "_render", lambda name, **kw: f"{name} prompt")
    monkeypatch.setattr(pipeline, "_short_report", lambda r: "")
    monkeypatch.setattr(pipeline, "_board_digest", lambda ws, board: next(digest))
    return p, asked


def test_a_resumed_run_takes_only_the_turns_a_loop_has_left_and_carries_a_failed_loop_on(tmp_path, monkeypatch):
    """v169. 4G phone y8s9479gqh42 (Builder, 3-4 Dec): 18 runs, each cut by the usage limit and resumed; a resume skipped
    a stage only when its gates passed, so mechanical redid its 5-6 rounds on all 18 runs and electrical never ran
    out of rounds inside one usage window, and the build never got to integration and the final checks."""
    import asyncio

    from rea_hardware import pipeline

    (tmp_path / "rea").mkdir()
    # run 1: the first turn and one fix turn, then the usage limit cuts it
    p, asked = _budget_pipeline(tmp_path, monkeypatch, [_turn(tools=40, seconds=900), _turn(tools=9, seconds=500),
                                                         _turn("CopperPilot usage limit reached: the window is used up")],
                                errors=list(range(40, 0, -1)))
    p._start_budget()
    asyncio.run(p.mechanical())
    assert len(asked) == 3
    e = pipeline.FixBudget(tmp_path).entry("mechanical")
    assert (e["turns"], e["ended"]) == (2, None)  # the cut turn is not counted

    # run 2 (resumed): the 4 turns that are left, not a new design turn plus 5 fix rounds, then the loop has ended
    p, asked = _budget_pipeline(tmp_path, monkeypatch, [], errors=list(range(40, 0, -1)), resume=True)
    p._start_budget()
    asyncio.run(p.mechanical())
    assert len(asked) == 4 and asked[0] == "mechanical prompt"
    e = pipeline.FixBudget(tmp_path).entry("mechanical")
    assert (e["turns"], e["ended"]) == (6, "FAIL")

    # run 3 (resumed again): the loop is not run at all; its failures are carried on to the rest of the build
    p, asked = _budget_pipeline(tmp_path, monkeypatch, [], resume=True)
    p._start_budget()
    asyncio.run(p.mechanical())
    assert asked == [] and p.rec.metrics["stages"]["mechanical"]["verdict"] == "FAIL (carried)"
    events = [json.loads(x) for x in (p.run_dir / "events.jsonl").read_text().splitlines()]
    assert any(e["kind"] == "resume_budget_spent" and e["turns"] == 6 for e in events)

    # owner changes, or --fresh-budget: every loop starts again with all its turns
    for extra in ({"owner_feedback": "- move the USB-C port to the bottom edge"}, {"fresh_budget": True}):
        p, asked = _budget_pipeline(tmp_path, monkeypatch, [], errors=list(range(40, 0, -1)), resume=True, **extra)
        p._start_budget()
        asyncio.run(p.mechanical())
        assert len(asked) == 6


def test_a_loop_that_ended_passing_and_fails_again_gets_a_new_budget(tmp_path):
    from rea_hardware import pipeline

    b = pipeline.FixBudget(tmp_path)
    for _ in range(6):
        b.use("electrical")
    b.end("electrical", "PASS")
    assert b.spent("electrical", 6) is False and b.left("electrical", 6) == 6  # e.g. integration changed the board
    b.use("electrical")
    b.end("electrical", "FAIL")
    assert b.spent("electrical", 6) is True and b.left("electrical", 6) == 0
    b.reset()
    assert b.load() == {}


def test_a_loop_whose_gate_results_stop_improving_ends_even_when_every_turn_changes_files(tmp_path, monkeypatch):
    """v169. 4G phone y8s9479gqh42: every turn and autoroute touched the board, so `work_unchanged` never fired, while
    the same gates failed with 11-13 errors run after run. NO_GAIN_TURNS fix turns with no better result end the loop."""
    import asyncio

    from rea_hardware import pipeline

    (tmp_path / "rea").mkdir()
    p, asked = _budget_pipeline(tmp_path, monkeypatch, [], errors=[12, 12, 13, 12, 13, 12, 12])
    p._start_budget()
    asyncio.run(p.mechanical())
    assert len(asked) == 1 + pipeline.NO_GAIN_TURNS  # not the 1 + 5 the loop could take
    events = [json.loads(x) for x in (p.run_dir / "events.jsonl").read_text().splitlines()]
    assert any(e["kind"] == "fix_no_gain" for e in events)
    assert pipeline.FixBudget(tmp_path).entry("mechanical")["ended"] == "FAIL"

    # a loop that gets better every turn keeps all its turns
    p, asked = _budget_pipeline(tmp_path, monkeypatch, [], errors=[20, 18, 15, 11, 9, 6, 4], fresh_budget=True, resume=True)
    p._start_budget()
    asyncio.run(p.mechanical())
    assert len(asked) == 6


def test_a_kicad10_zone_has_its_net_and_counts_as_a_plane():
    """v169. KiCad 10 writes a zone's net as (net "GND"), with no net_name; rea read only net_name, so the 4G phone's
    In1.Cu GND plane had no net and `board.high_speed` reported USB_DP/DM "0% over a plane" on 18 runs."""
    from rea_hardware import hispeed

    pts = '(polygon (pts (xy 0 0) (xy 50 0) (xy 50 90) (xy 0 90)))'
    k10 = sexpr.parse(f'(kicad_pcb (zone (net "GND") (layer "In1.Cu") {pts}))')
    k9 = sexpr.parse(f'(kicad_pcb (zone (net 3) (net_name "GND") (layer "In1.Cu") {pts}))')
    nonet = sexpr.parse(f'(kicad_pcb (zone (net 0) (layer "F.Cu") {pts}))')
    for root in (k10, k9):
        assert sexpr.zone_net(sexpr.child(root, "zone")) == "GND"
        zones = hispeed.load_zones(root, ["F.Cu", "In1.Cu", "B.Cu"])
        assert [(z[0], z[1]) for z in zones] == [("In1.Cu", "GND")]
        assert round(hispeed.load_planes(root, ["F.Cu", "In1.Cu", "B.Cu"])["In1.Cu"].area) == 4500
    assert sexpr.zone_net(sexpr.child(nonet, "zone")) == ""


# ---------------------------------------------------------------------------------------------------- v170 routing
def _rt_board(pads=(), tracks=(), vias=(), rules=None, copper=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")):
    from shapely.geometry import box

    from rea_hardware import hispeed
    from rea_hardware import routing as rt

    R = {"min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.4, "min_through_hole_diameter": 0.2,
         "min_hole_clearance": 0.2, "min_hole_to_hole": 0.25, "min_copper_edge_clearance": 0.3,
         "min_via_annular_width": 0.1, "classes": {}, "patterns": []}
    R.update(rules or {})
    st = hispeed.Stack(copper=list(copper))
    return rt.Board(Path("x.kicad_pcb"), list(copper), list(pads), list(tracks), list(vias), [], box(0, 0, 60, 40), R,
                    st)


def _bga(ref="U1", n=10, pitch=0.65, ball=0.3, x0=10.0, y0=10.0, net=lambda i, j: f"S{i}_{j}"):
    from rea_hardware import routing as rt

    return [rt.Pad(ref, f"{i}-{j}", net(i, j), x0 + i * pitch, y0 + j * pitch, ball, ball, 0, "circle", "smd",
                   ["F.Cu"]) for i in range(n) for j in range(n)]


def test_v170_escape_channel_counts_hole_clearance():
    from rea_hardware import routing as rt

    # tau-zero: 0.65 mm pitch, 0.25/0.15 vias, 0.09 clearance, 0.20 hole-to-copper -> 0.10 mm between vias
    assert rt._channel(0.65, 0.25, 0.15, 0.09, 0.2) == 0.1
    assert rt.per_channel(0.1, 0.09, 0.09) == 1
    assert rt.per_channel(0.1, 0.14, 0.09) == 0
    assert rt.per_channel(0.5, 0.1, 0.1) == 3
    bd = _rt_board(_bga(), rules={"min_clearance": 0.09, "min_track_width": 0.09, "min_via_diameter": 0.25,
                                  "min_through_hole_diameter": 0.15, "min_via_annular_width": 0.05})
    e = rt.escape(bd)
    a = e["arrays"][0]
    assert a["pitch"] == 0.65 and a["rings"] == 5
    assert a["channels"]["between_vias_inner"] == 0.1 and a["tracks_per_channel"]["inner_necked"] == 1
    # a hole clearance that leaves no channel at all is a problem, with the rule that would open one
    bd.rules["min_hole_clearance"] = 0.25
    e = rt.escape(bd)
    assert e["problems"] and "hole-to-copper clearance <=" in e["problems"][0]


def test_v170_escape_capacity_skips_power_balls():
    from rea_hardware import routing as rt

    # a 10x10 array whose inner rings are all ground escapes on the top layer alone
    def net(i, j):
        return "GND" if min(i, j, 9 - i, 9 - j) >= 2 else f"S{i}_{j}"

    bd = _rt_board(_bga(net=net))
    a = rt.arrays(bd)[0]
    used, left = rt.escape_layers(a, {0: 36, 1: 28}, 2, 1, 1, 2)
    assert left == 0 and used == 0
    used, left = rt.escape_layers(a, {0: 36, 1: 28, 2: 20, 3: 12}, 2, 1, 1, 2)
    assert left == 0 and used >= 1


def test_v170_staircase_is_not_a_serpentine():
    from rea_hardware import routing as rt

    stair = [(0, 0), (0.4, 0), (0.7, 0.3), (1.1, 0.3), (1.4, 0.6), (1.8, 0.6), (2.1, 0.9)]
    assert rt._staircases(stair, short=1.0) >= 1
    assert rt._meander_length(stair, 0.1) == 0
    # a trombone: up, over, down, over, up ... (L,R,R,L,L,R,R) is tuning, not a staircase
    serp = [(0, 0), (1, 0), (1, 1), (1.5, 1), (1.5, 0), (2, 0), (2, 1), (2.5, 1), (2.5, 0), (4, 0)]
    assert rt._staircases(serp, short=1.0) == 0
    assert rt._meander_length(serp, 0.1) > 2
    assert rt._off45((0, 0), (1, 0.3)) and not rt._off45((0, 0), (1, 1))


def test_v170_quality_flags_split_pair_and_odd_angles():
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    pads = [rt.Pad("J1", "1", "USB_P", 1, 1, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("J1", "2", "USB_N", 1, 1.5, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("J2", "1", "USB_P", 20, 1, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("J2", "2", "USB_N", 20, 1.5, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
    tracks = [rt.Track("USB_P", "F.Cu", 0.15, (1, 1), (20, 1)),
              rt.Track("USB_N", "B.Cu", 0.15, (1, 1.5), (7, 3.1)), rt.Track("USB_N", "B.Cu", 0.15, (7, 3.1), (20, 1.5))]
    bd = _rt_board(pads, tracks)
    g = SimpleNamespace(name="USB", nets=["USB_*"], kind="diff_pairs", max_vias=2)
    f = rt.quality_findings(rt.quality(bd, [g]), [g])
    msgs = " | ".join(m for _, m, _, _ in f)
    assert "different layers" in msgs and "angles other than 0/45/90" in msgs


def test_v170_plan_steps_in_order_and_layers_followed():
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    g = SimpleNamespace(name="BYTE0", nets=["DQ*"], kind="length_match", max_vias=2)
    pads = [rt.Pad("U1", "1", "DQ0", 1, 1, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("U2", "1", "DQ0", 20, 1, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
    bd = _rt_board(pads, [rt.Track("DQ0", "B.Cu", 0.1, (1, 1), (20, 1))])
    assert any("no routing plan" in m for _, m, _, _ in rt.check_plan(None, bd, [g]))
    plan = {"order": [{"group": "BYTE0", "layers": ["In2.Cu"]}],
            "steps": {"plan": {"done": True}, "planes": {"done": False}, "fanout": {"done": True}}}
    msgs = [m for _, m, _, _ in rt.check_plan(plan, bd, [g])]
    assert any("marked done before 'planes'" in m for m in msgs)
    assert any("layers the plan does not give" in m for m in msgs)
    assert rt.plan_progress(plan) == "planes"
    assert rt.plan_progress(None) == "plan"


def test_v170_reference_layers_skip_a_signal_neighbour():
    from shapely.geometry import box

    from rea_hardware import hispeed

    st = hispeed.Stack(copper=["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"])
    assert hispeed.reference_layers(st, "In2.Cu") == ["In1.Cu", "In3.Cu"]  # no zones known: the old rule
    st.planes = {"In1.Cu": box(0, 0, 1, 1), "In4.Cu": box(0, 0, 1, 1)}
    assert hispeed.reference_layers(st, "In2.Cu") == ["In1.Cu", "In4.Cu"]
    assert hispeed.reference_layers(st, "In3.Cu") == ["In1.Cu", "In4.Cu"]
    assert hispeed.reference_layers(st, "F.Cu") == ["In1.Cu"]


def test_v170_freerouting_ignores_hs_classes(tmp_path, monkeypatch):
    from rea_hardware import route

    pro = tmp_path / "b.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {"classes": [{"name": "Default"}, {"name": "HS_DDR_BYTE0"},
                                                            {"name": "HS_USB"}]}}))
    assert route.hs_classes(pro) == ["HS_DDR_BYTE0", "HS_USB"]
    src = Path(route.__file__).read_text()
    assert "cmd += ignore_args(ignore_classes)" in src and "ignore_classes=ignore" in src  # v258: settings path
    assert "route_improves(before, after)" in src


def test_critical_routes_cannot_buy_opens_with_new_errors():
    from rea_hardware.route import route_improves

    base = dict(unconnected=338, errors=0)
    assert not route_improves(base, dict(unconnected=75, errors=1))
    assert not route_improves(base, base)
    assert not route_improves(dict(unconnected=30, errors=1), dict(unconnected=31, errors=0))
    assert route_improves(base, dict(unconnected=66, errors=0))
    assert route_improves(dict(unconnected=30, errors=1), dict(unconnected=30, errors=0))


def test_v170_hs_router_routes_octilinear_and_pairs_together():
    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    pads = [rt.Pad("U1", "1", "D_P", 5, 10, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("U1", "2", "D_N", 5, 10.5, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("U2", "1", "D_P", 25, 14, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("U2", "2", "D_N", 25, 14.5, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("R1", "1", "X", 15, 11.5, 1.0, 3.0, 0, "rect", "smd", ["F.Cu"])]  # an obstacle in the way
    bd = _rt_board(pads, rules={"classes": {"Default": {"name": "Default", "track_width": 0.15, "clearance": 0.15,
                                                        "diff_pair_width": 0.15, "diff_pair_gap": 0.15,
                                                        "via_diameter": 0.6, "via_drill": 0.3}}})
    router = hsroute.Router(bd, hsroute.Settings(res=0.05))
    done, why = hsroute._route_job(router, bd, ["D_P", "D_N"], ["F.Cu"])
    assert done, why
    for r in done:
        assert all(not rt._off45(s["a"], s["b"], tol=1.5) for s in r.segments)
        assert len(r.segments) <= 8  # a few straight runs, not a staircase
    job = router.job_for(["D_P", "D_N"], ["F.Cu"])
    assert hsroute._coupling(done[0], done[1], job.width + 2 * job.gap) > 0.6
    # the obstacle is cleared
    from shapely.geometry import LineString

    ob = pads[-1].geom()
    for r in done:
        for s in r.segments:
            assert LineString([s["a"], s["b"]]).distance(ob) >= 0.15 / 2 + 0.15 - 0.03


def test_v174_fanout_stubs_are_not_routes():
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    pads = _bga(n=6, net=lambda i, j: "DQ0" if (i, j) == (2, 2) else f"S{i}_{j}")
    pads.append(rt.Pad("U2", "1", "DQ0", 30, 12, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]))
    ball = next(p for p in pads if p.net == "DQ0")
    stub = rt.Track("DQ0", "F.Cu", 0.1, (ball.x, ball.y), (ball.x + 0.325, ball.y + 0.325))
    bd = _rt_board(pads, [stub])
    g = SimpleNamespace(name="B0", nets=["DQ0"], kind="length_match", max_vias=2)
    assert rt.hs_routed(bd, [g]) == (0, 1)
    # v183: routed means connected. A long escape that ends short of U2 is not a route (tau-zero's breakout escapes
    # read as 72 of 75 nets routed while KiCad found 73 open) ...
    end = (ball.x + 0.325, ball.y + 0.325)
    bd.vias.append(rt.Via("DQ0", end[0], end[1], 0.25, 0.15, ("F.Cu", "B.Cu")))
    bd.tracks.append(rt.Track("DQ0", "In2.Cu", 0.1, end, (20, 12)))
    assert rt.hs_routed(bd, [g]) == (0, 1)
    # ... and the route that reaches U2's pad (through the fan-out via, then In2, then a via up to F.Cu) is
    bd.tracks.append(rt.Track("DQ0", "In2.Cu", 0.1, (20, 12), (29, 12)))
    bd.vias.append(rt.Via("DQ0", 29, 12, 0.25, 0.15, ("F.Cu", "B.Cu")))
    bd.tracks.append(rt.Track("DQ0", "F.Cu", 0.1, (29, 12), (30, 12)))
    assert rt.hs_routed(bd, [g]) == (1, 1)


def test_v176_router_vias_keep_hole_clearance_from_copper():
    import math

    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    # tau-zero study: hs-route placed vias whose drill sat 0.15-0.16 mm from a neighbouring ball (rule 0.20); KiCad
    # flagged hole_clearance and the DRC step rolled back 30 of 32 nets. A via's drill keeps the hole clearance from
    # other nets' copper, not only its pad the copper clearance.
    pads = [rt.Pad("U1", "1", "A", 5, 5, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"]),
            rt.Pad("U1", "2", "B", 6, 5, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"])]
    bd = _rt_board(pads, rules={"min_clearance": 0.09, "min_via_diameter": 0.25, "min_through_hole_diameter": 0.15,
                                "min_hole_clearance": 0.2,
                                "classes": {"Default": {"name": "Default", "track_width": 0.1, "clearance": 0.09,
                                                        "via_diameter": 0.25, "via_drill": 0.15}}})
    router = hsroute.Router(bd, hsroute.Settings(res=0.025))
    job = router.job_for(["A"], ["F.Cu", "B.Cu"])
    win = hsroute.Window(bd, (4, 4, 7, 6), ["F.Cu", "B.Cu"], 0.025)
    _, via_ok = router._free(win, job, {"A"})
    ok = [(i, j) for j in range(win.H) for i in range(win.W) if via_ok[j * win.W + i]]
    near = min(math.dist(win.xy(i, j), (6, 5)) for i, j in ok) - 0.15  # from pad B's edge to the via centre
    assert near >= 0.15 / 2 + 0.2 - 1e-6  # drill radius + hole clearance (the pad rule alone allowed 0.215)


def test_v176_fanout_gives_both_halves_of_a_pair_a_via():
    from rea_hardware import routing as rt

    # HTX2_N sits in the surface ring, HTX2_P one ring deeper: both get a via, so the pair leaves on one layer
    def net(i, j):
        return {(1, 2): "HTX2_N", (2, 2): "HTX2_P"}.get((i, j), "GND" if min(i, j, 7 - i, 7 - j) >= 2 else f"S{i}_{j}")

    bd = _rt_board(_bga(n=8, net=net), rules={"min_clearance": 0.09, "min_via_diameter": 0.25,
                                              "min_through_hole_diameter": 0.15, "min_via_annular_width": 0.05})
    fp = rt.fanout_plan(bd, "U1", "dogbone", 2)
    got = {v["net"] for v in fp["vias"]}
    assert {"HTX2_P", "HTX2_N"} <= got
    assert "S1_3" not in got  # an unpaired surface-ring signal still escapes on top


def test_v176_plan_puts_groups_on_layers_their_balls_reach():
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    # a lane whose balls are deep in the BGA cannot be planned on the BGA's own outer layer (tau-zero BYTE1 on F.Cu)
    def net(i, j):
        return {(3, 3): "DQ8", (3, 4): "DQ9"}.get((i, j), f"S{i}_{j}")

    pads = _bga(n=8, net=net)
    pads += [rt.Pad("U2", "1", "DQ8", 30, 12, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
             rt.Pad("U2", "2", "DQ9", 30, 13, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
    bd = _rt_board(pads, copper=("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"))
    g = SimpleNamespace(name="DDR_BYTE1", nets=["DQ8", "DQ9"], kind="length_match", max_vias=2)
    assert {n for _, _, n in rt.deep_balls(bd, g.nets)} == {"DQ8", "DQ9"}
    plan = {"order": [{"group": "DDR_BYTE1", "layers": ["F.Cu"], "escape_layers": []}],
            "steps": {}, "escape": [{"ref": "U1", "surface_rings": 2}]}
    msgs = [m for sev, m, _, _ in rt.check_plan(plan, bd, [g]) if sev == "error"]
    assert any("below the surface rings" in m for m in msgs)
    plan["order"][0]["layers"] = ["B.Cu"]
    assert not any("below the surface rings" in m for _, m, _, _ in rt.check_plan(plan, bd, [g]))


def test_v176_routing_progress_is_a_gain_and_tune_findings_wait(tmp_path):
    from rea_hardware import pipeline as pl

    b = pl.FixBudget(tmp_path)

    def rep(errs, routed):
        return {"results": [{"id": "board.ddr", "status": "FAIL", "metrics": {},
                             "findings": [{"severity": "error", "message": "x"}] * errs},
                            {"id": "board.routing_plan", "status": "FAIL", "metrics": {"hs_routed:main": routed},
                             "findings": []}]}

    assert b.no_gain("electrical", rep(20, 10)) == 0
    # more nets routed means more length findings: still progress
    assert b.no_gain("electrical", rep(40, 30)) == 0
    assert b.no_gain("electrical", rep(40, 30)) == 1
    r = {"results": [{"id": "board.ddr", "status": "FAIL", "metrics": {}, "findings": [
        {"severity": "error", "message": "6 DDR nets have no routed track: ['DDR_DQ5']", "where": "", "fix": ""},
        {"severity": "error", "message": "DDR_DQ0 is 161.5 ps longer than DQS DDR_DQS0", "where": "", "fix": ""},
        {"severity": "error", "message": "DDR_CA2 64 ohm on F.Cu", "where": "", "fix": ""}]}]}
    f = pl._routing_focus(r)["results"][0]["findings"]
    assert [x["severity"] for x in f] == ["error", "note"] and "no routed track" in f[0]["message"]
    assert "2 length, skew and impedance findings" in f[1]["message"]


def _rq(tracks, pads, nets, kind="length_match", copper=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), vias=()):
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    bd = _rt_board(pads, tracks, vias, copper=copper)
    g = SimpleNamespace(name="G", nets=nets, kind=kind, max_vias=None)
    return [(s, m) for s, m, _, _ in rt.quality_findings(rt.quality(bd, [g]), [g])]


def _serp(x0, y, n, amp, pitch, w=0.1, net="D0", layer="In2.Cu"):
    """A straight run with ``n`` serpentine bumps (alternating U-turns) of ``amp`` mm, legs ``pitch`` mm apart."""
    from rea_hardware import routing as rt

    pts, x = [(x0, y)], x0 + 1.0
    pts.append((x, y))
    for k in range(n):
        s = 1 if k % 2 == 0 else -1
        pts += [(x, y + s * amp), (x + pitch, y + s * amp), (x + pitch, y)]
        x += pitch
        pts.append((x + pitch, y))
        x += pitch
    pts.append((x + 1.0, y))
    return [rt.Track(net, layer, w, a, b) for a, b in zip(pts, pts[1:], strict=False) if a != b]


def test_v176_route_quality_accepts_arcs_and_serpentines():
    from rea_hardware import routing as rt

    # rounded corners (arc chords, as routing.load reads KiCad arcs) and a tuned serpentine are good routing
    pads = [rt.Pad("U1", "1", "D0", 0, 0, 0.3, 0.3, 0, "rect", "smd", ["In2.Cu"]),
            rt.Pad("U2", "1", "D0", 20, 0, 0.3, 0.3, 0, "rect", "smd", ["In2.Cu"])]
    tr = _serp(0, 0, 6, 0.6, 0.3)
    tr[-1] = rt.Track("D0", "In2.Cu", 0.1, tr[-1].a, (20, 0))
    found = _rq(tr, pads, ["D0"])
    assert not [m for s, m in found if s == "error"], found
    arc = [rt.Track("D0", "In2.Cu", 0.1, (0, 0), (5, 0)), rt.Track("D0", "In2.Cu", 0.1, (5, 0), (5.7, 0.3), uuid="u:arc"),
           rt.Track("D0", "In2.Cu", 0.1, (5.7, 0.3), (6, 1), uuid="u:arc"), rt.Track("D0", "In2.Cu", 0.1, (6, 1), (6, 8))]
    pads2 = [pads[0], rt.Pad("U2", "1", "D0", 6, 8, 0.3, 0.3, 0, "rect", "smd", ["In2.Cu"])]
    assert not [m for s, m in _rq(arc, pads2, ["D0"]) if s == "error"]


def test_v176_route_quality_flags_teeth_width_toggling_split_lanes_and_uneven_vias():
    from rea_hardware import routing as rt

    pads = [rt.Pad("U1", "1", "D0", 0, 0, 0.3, 0.3, 0, "rect", "smd", ["In2.Cu"]),
            rt.Pad("U2", "1", "D0", 20, 0, 0.3, 0.3, 0, "rect", "smd", ["In2.Cu"])]
    # one tall tooth (RK3588's autorouted "tuning"): up 3 mm, over, back down
    tooth = [rt.Track("D0", "In2.Cu", 0.1, a, b) for a, b in
             [((0, 0), (8, 0)), ((8, 0), (8, 3)), ((8, 3), (8.3, 3)), ((8.3, 3), (8.3, 0)), ((8.3, 0), (20, 0))]]
    assert any("tall bumps" in m for s, m in _rq(tooth, pads, ["D0"]) if s == "error")
    # the width toggles along the run (tau-zero: neck, widen, neck ...)
    tog = [rt.Track("D0", "In2.Cu", 0.15 if k % 2 else 0.09, (k * 2.0, 0), (k * 2.0 + 2.0, 0)) for k in range(10)]
    assert any("width changes" in m for s, m in _rq(tog, pads, ["D0"]) if s == "error")
    # a lane of 4 nets, two of them on another layer, with uneven vias
    lp, lt, lv = [], [], []
    for i in range(4):
        n = f"DQ{i}"
        y = i * 0.3
        lp += [rt.Pad("U1", str(i), n, 0, y, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
               rt.Pad("U2", str(i), n, 20, y, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
        lt.append(rt.Track(n, "In2.Cu" if i < 2 else "B.Cu", 0.1, (0, y), (20, y)))
        lv += [rt.Via(n, 0, y, 0.4, 0.2)] * (1 if i < 2 else 3)
    found = [m for s, m in _rq(lt, lp, ["DQ?"], vias=lv) if s == "error"]
    assert any("main layer" in m for m in found) and any("via counts differ" in m for m in found)


def test_v176_failing_groups_are_drawn(tmp_path):
    from types import SimpleNamespace

    from rea_hardware import routing as rt
    from rea_hardware import routing_render as rr

    pads = [rt.Pad("U1", "1", "D0", 0, 0, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
    bd = _rt_board(pads, [rt.Track("D0", "F.Cu", 0.1, (0, 0), (5, 2))])
    out = rr.render_groups(bd, [SimpleNamespace(name="B0", nets=["D0"])], tmp_path)
    assert out and out[0].name == "B0.png" and out[0].stat().st_size > 200


def test_v176_inner_lanes_fan_out_every_ball_and_dram_orientation_is_checked():
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    # DQ0 sits in the surface ring: no via by the ring rule, a via when its lane is planned on an inner layer
    pads = _bga(n=8, net=lambda i, j: "DQ0" if (i, j) == (1, 3) else ("GND" if min(i, j, 7 - i, 7 - j) >= 2
                                                                     else f"S{i}_{j}"))
    bd = _rt_board(pads, rules={"min_clearance": 0.09, "min_via_diameter": 0.25, "min_through_hole_diameter": 0.15,
                                "min_via_annular_width": 0.05})
    g = SimpleNamespace(name="BYTE0", nets=["DQ0"], kind="length_match", max_vias=2)
    plan = {"order": [{"group": "BYTE0", "layers": ["In2.Cu"]}]}
    assert "DQ0" not in {v["net"] for v in rt.fanout_plan(bd, "U1", "dogbone", 2)["vias"]}
    vn = rt.lane_via_nets(bd, plan, [g])
    assert vn == {"DQ0"} and "DQ0" in {v["net"] for v in rt.fanout_plan(bd, "U1", "dogbone", 2, via_nets=vn)["vias"]}
    # a 0.8 x 0.65 mm DRAM whose wide channels run along Y, beside a SoC along X: warned
    dram = [rt.Pad("U2", f"{i}-{j}", f"N{i}_{j}", 30 + i * 0.8, 10 + j * 0.65, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"])
            for i in range(6) for j in range(10)]
    soc = [rt.Pad("U1", f"{i}-{j}", f"N{i}_{j}" if i < 6 else f"X{i}_{j}", 10 + i * 0.65, 10 + j * 0.65, 0.3, 0.3, 0,
                  "circle", "smd", ["F.Cu"]) for i in range(12) for j in range(12)]
    f = rt.orientation_findings(_rt_board(dram + soc))
    assert f and "U2" in f[0][1] and "rotate U2" in f[0][3]


def test_v177_unroute_count_ignores_kicad_exit_warnings(tmp_path, monkeypatch):
    import subprocess

    from rea_hardware import route
    from rea_hardware import routing as rt

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    class R:
        returncode, stderr = 0, ""
        stdout = "978\nswig/python detected a memory leak of type 'PCB_VIA *', no destructor found.\n"
    monkeypatch.setattr(route, "kicad_python", lambda: "python3")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R())
    assert rt.unroute(pcb) == 978



def test_v178_neck_zones_merge_and_branch_nets_get_a_via_per_end():
    from types import SimpleNamespace

    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    # two ball fields 3 mm apart (tau-zero's SoC and DRAM): their neck zones merge, so a track between them does not
    # widen for the half millimetre between the zones and neck again
    pads = _bga(n=6, x0=10.0) + _bga(ref="U2", n=6, x0=10.0 + 5 * 0.65 + 3.0)
    bd = _rt_board(pads)
    z = hsroute.Router(bd)._neck_zone()
    mid_gap = (10.0 + 5 * 0.65 + 1.5, 10.0 + 2 * 0.65)
    from shapely.geometry import Point

    assert z.geom_type == "Polygon" and z.contains(Point(*mid_gap))
    # a CA net to three balls (one SoC, two DRAM channels) with three fan-out vias is within a 2-via group limit
    p3 = [rt.Pad("U1", "1", "CA0", 0, 0, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
          rt.Pad("U2", "1", "CA0", 20, 0, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
          rt.Pad("U2", "2", "CA0", 20, 5, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
    tr = [rt.Track("CA0", "In2.Cu", 0.1, (0, 0), (20, 0)), rt.Track("CA0", "In2.Cu", 0.1, (20, 0), (20, 5))]
    vs = [rt.Via("CA0", 0, 0, 0.4, 0.2), rt.Via("CA0", 20, 0, 0.4, 0.2), rt.Via("CA0", 20, 5, 0.4, 0.2)]
    bd3 = _rt_board(p3, tr, vs)
    g = SimpleNamespace(name="CA", nets=["CA0"], kind="length_match", max_vias=2)
    f = [m for s, m, _, _ in rt.quality_findings(rt.quality(bd3, [g]), [g]) if s == "error"]
    assert not any("vias" in m for m in f), f
    bd3.vias.append(rt.Via("CA0", 10, 0, 0.4, 0.2))
    f = [m for s, m, _, _ in rt.quality_findings(rt.quality(bd3, [g]), [g]) if s == "error"]
    assert any("4 vias" in m for m in f)


def test_v178_router_spends_no_via_beyond_the_budget():
    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    # a direct run on In2 between two fan-out vias exists, and a via-heavy detour would be shorter: with the budget
    # spent by the fan-out vias, the router stays on the layer
    pads = [rt.Pad("U1", "1", "D0", 5, 10, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"]),
            rt.Pad("U2", "1", "D0", 15, 10, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])]
    vias = [rt.Via("D0", 5.4, 10, 0.4, 0.2), rt.Via("D0", 14.6, 10, 0.4, 0.2)]
    stubs = [rt.Track("D0", "F.Cu", 0.1, (5, 10), (5.4, 10)), rt.Track("D0", "F.Cu", 0.1, (14.6, 10), (15, 10))]
    bd = _rt_board(pads, stubs, vias)
    router = hsroute.Router(bd, hsroute.Settings(res=0.05))
    done, why = hsroute._route_job(router, bd, ["D0"], ["In2.Cu", "B.Cu"], via_budget=2)
    assert done, why
    assert not done[0].vias


def test_v179_routing_ratchet_restores_the_best_board(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from rea_hardware import kicad
    from rea_hardware import pipeline as pl

    pcb = tmp_path / "b.kicad_pcb"
    monkeypatch.setattr(pl, "load_spec", lambda ws: SimpleNamespace(product=SimpleNamespace(slug="b"), sub_boards=[]))
    monkeypatch.setattr(kicad, "find_projects", lambda ws, slug, subs: {"main": SimpleNamespace(pcb=pcb)})
    events = []

    def rep(routed, rq):
        return {"results": [{"id": "board.routing_plan", "metrics": {"hs_routed:main": routed}, "findings": []},
                            {"id": "board.route_quality", "metrics": {},
                             "findings": [{"severity": "error", "message": "x"}] * rq}]}

    async def gates(*a, **k):
        return rep(36, 18)

    me = SimpleNamespace(run_dir=tmp_path, ws=tmp_path, gates=gates,
                         rec=SimpleNamespace(event=lambda *a, **k: events.append((a, k)), gate_round=lambda *a: None))
    run = lambda report: asyncio.run(pl.Pipeline._routing_ratchet(me, "electrical", None, report, None, None))  # noqa: E731
    pcb.write_text("good routing")
    assert run(rep(36, 18))[0] == ""  # the best so far is kept
    pcb.write_text("ripped up")
    note, report = run(rep(28, 26))  # tau-zero run 4's fix round: 36 -> 28 nets, 18 -> 26 errors
    assert "put the board back" in note and pcb.read_text() == "good routing"
    assert events and events[-1][0][1] == "routing_ratchet"
    pcb.write_text("re-routing in progress")
    assert run(rep(35, 30))[0] == ""  # within the slack: left alone
    pcb.write_text("better")
    assert run(rep(40, 20))[0] == "" and (tmp_path / "best-routing-main.kicad_pcb").read_text() == "better"


def test_v180_custom_pads_have_their_copper():
    from rea_hardware import routing as rt

    # a USB-C VBUS pad drawn as a custom pad: a 5 um anchor plus a 0.6 x 1.3 mm polygon (TYPEC2 A4B9 on tau-zero)
    p = rt.Pad("J1", "A4B9", "VBUS", 10, 10, 0.005, 0.005, 180, "custom", "smd", ["F.Cu"],
               prims=[("poly", [(0.3, 0.65), (0.3, -0.65), (-0.3, -0.65), (-0.3, 0.65)], 0.1)])
    x0, y0, x1, y1 = p.geom().bounds
    assert abs((x1 - x0) - 0.7) < 0.01 and abs((y1 - y0) - 1.4) < 0.01


def test_v180_a_pair_half_keeps_the_hole_clearance_from_its_partners_vias():
    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    bd = _rt_board([], rules={"min_clearance": 0.09, "min_hole_clearance": 0.2})
    router = hsroute.Router(bd, hsroute.Settings(res=0.025))
    job = hsroute.Job(["N"], 0.1, 0.09, 0.09, 0.1, (0.25, 0.15), ["F.Cu"])
    win = hsroute.Window(bd, (0, 0, 2, 2), ["F.Cu"], 0.025)
    free = [np.ones(win.W * win.H, dtype=np.uint8).tobytes()]
    partner = hsroute.Result("P", True, segments=[], vias=[{"x": 1.0, "y": 1.0, "size": 0.25, "drill": 0.15}])
    out = np.frombuffer(router._minus_result(win, free, partner, job)[0], dtype=np.uint8).reshape(win.H, win.W)
    import math
    near = min(math.dist(win.xy(i, j), (1, 1)) for j in range(win.H) for i in range(win.W) if out[j, i])
    assert near >= 0.15 / 2 + 0.2 + 0.1 / 2 - 1e-6  # drill radius + hole clearance + half the track


def test_v182_carving_opens_a_bga_channel_the_grid_cannot_see():
    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    # tau-zero's DRAM rows: 0.65 mm pitch, dog-bone vias half a pitch off the balls, 0.25/0.15 vias, 0.09 track and
    # clearance, 0.20 hole rule: a track on a ball row clears the vias by 5 um, which the 25 um grid shows as shut
    pads = _bga("U1", n=8, pitch=0.65, x0=10.0, y0=10.0)
    vias = [rt.Via(p.net, p.x + 0.325, p.y + 0.325, 0.25, 0.15) for p in pads]
    bd = _rt_board(pads, vias=vias, rules={"min_clearance": 0.09, "min_track_width": 0.09, "min_hole_clearance": 0.2})
    job = hsroute.Job(["N"], 0.09, 0.09, 0.09, 0.0, (0.25, 0.15), ["In2.Cu"])
    row = 10.0 + 3 * 0.65  # a ball row (empty on In2: the balls are on F.Cu)

    def free_on_row(carve):
        router = hsroute.Router(bd, hsroute.Settings(res=0.025, carve=carve))
        win = hsroute.Window(bd, (9.0, 9.0, 16.0, 16.0), ["In2.Cu"], 0.025, origin=(10.0, 10.0))
        free, _ = router._free(win, job, {"N"})
        if carve:
            free = router._carve(win, free, job, {"N"})
        a = np.frombuffer(free[0], dtype=np.uint8).reshape(win.H, win.W)
        j = win.cell(12.0, row)[1]
        i0, i1 = win.cell(10.5, row)[0], win.cell(14.0, row)[0]
        return a[j, i0:i1].min()

    assert free_on_row(False) == 0  # the plain raster: the channel is cut at every via
    assert free_on_row(True) == 1  # opened end to end after the exact check


def test_v182_byte_lanes_are_held_to_their_fanout_vias():
    from rea_hardware import hsroute

    assert hsroute._is_lane("DDR_BYTE0") and hsroute._is_lane("DDR_DQS1") and hsroute._is_lane("DQS0")
    assert not any(hsroute._is_lane(g) for g in ("DDR_CA", "DDR_CK", "DDR_CKE", "DDR_CTRL", "HDMI_TMDS", "USB_DIFF"))
    bd = _rt_board([])
    r = hsroute.Router(bd, hsroute.Settings(via_hard_mode="lanes"))
    r.hard_nets = {"DDR_DQ0"}
    assert r._hard("DDR_DQ0") and not r._hard("DDR_CA0")
    assert hsroute.Router(bd, hsroute.Settings(via_hard_mode="0"))._hard("DDR_DQ0") is False


def test_v182_escapes_leave_by_the_shortest_way_out():
    from rea_hardware import escape_route
    from rea_hardware import routing as rt

    # a ball one row in from the bottom edge of a field: its escape goes down (short), not across the field
    # toward its far end on the left (tau-zero: long escapes walled in the balls they passed)
    pads = _bga("U1", n=8, pitch=0.8, x0=20.0, y0=10.0, net=lambda i, j: "D" if (i, j) == (4, 6) else f"S{i}_{j}")
    pads.append(rt.Pad("U2", "1", "D", 5.0, 12.8, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"]))
    vias = [rt.Via("D", 20.0 + 4 * 0.8 + 0.4, 10.0 + 6 * 0.8 + 0.4, 0.25, 0.15)]
    bd = _rt_board(pads, vias=vias, rules={"min_clearance": 0.09, "min_track_width": 0.09, "min_hole_clearance": 0.2})
    g = SimpleNamespace(name="G", nets=["D"])
    esc = escape_route.plan_escapes(bd, [g], {"order": [{"group": "G", "layers": ["In2.Cu"]}]})
    assert esc and esc[0].pts[-1][1] > 10.0 + 7 * 0.8  # it ends below the field


def test_v182_freerouting_gets_the_ignored_classes_after_its_jar(monkeypatch, tmp_path):
    import subprocess as sp

    from rea_hardware import route as R

    seen = []

    def fake_run(cmd, *a, **k):
        seen.append(list(cmd))
        if "export" in cmd:
            Path(cmd[4]).write_text("dsn")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(R, "kicad_python", lambda: "python3")
    monkeypatch.setattr(R, "java", lambda: "java")
    monkeypatch.setattr(R, "freerouting_jar", lambda: Path("/x/freerouting.jar"))
    monkeypatch.setattr(sp, "run", fake_run)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("")
    try:
        R.route(pcb, ignore_classes=["HS_DDR", "HS_USB"])
    except Exception:  # noqa: BLE001  (no session file from the fake: only the command line matters)
        pass
    fr = next(c for c in seen if "-jar" in c)
    assert fr[fr.index("-jar") + 1] == "/x/freerouting.jar"  # the jar right after -jar (agent check, 6 Dec)
    assert "--router.autorouter.ignore_net_classes=HS_DDR,HS_USB" in fr and "-inc" not in fr  # v258


def test_v183_impedance_is_measured_to_the_real_planes():
    from rea_hardware import hispeed

    # tau-zero's JLC 3313 stackup: In2 sits 0.55 mm from In1 (GND) and 0.17 mm from In3, a signal layer. Before v183
    # In3 counted as a plane and a 0.09 mm track read ~77 ohm; a field solve gives ~99 ohm.
    st = hispeed.Stack(copper=["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"],
                       cu_t={"F.Cu": 0.035, "B.Cu": 0.035, "In1.Cu": 0.0152, "In2.Cu": 0.0152, "In3.Cu": 0.0152,
                             "In4.Cu": 0.0152},
                       gaps=[(0.0994, 4.05), (0.55, 4.6), (0.1704, 4.2), (0.55, 4.6), (0.0994, 4.05)])
    st.planes = {"In1.Cu": object(), "In4.Cu": object()}
    assert hispeed.reference_layers(st, "In2.Cu") == ["In1.Cu", "In4.Cu"]
    assert 88 < hispeed.z0(st, "In2.Cu", 0.09) < 102
    # JLC 1080C: 0.075 mm cores put each inner signal layer next to its plane: ~55 ohm at 0.09 mm (field solve 54.6)
    st.gaps = [(0.0764, 3.91), (0.075, 4.6), (1.1208, 4.53), (0.075, 4.6), (0.0764, 3.91)]
    assert 51 < hispeed.z0(st, "In2.Cu", 0.09) < 58
    assert hispeed.z0(st, "In2.Cu", 0.11) < 50.5


def test_v183_islands_count_pieces_and_routed_means_connected():
    from types import SimpleNamespace

    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    # a CA net reaches one SoC ball and the DRAM's two channel balls; per part the DRAM was one terminal, so the route
    # stopped at its first ball and the net read as routed (KiCad: 25 of tau-zero's high-speed nets open)
    pads = [rt.Pad("U1", "A1", "CA0", 10, 10, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"]),
            rt.Pad("U2", "A1", "CA0", 20, 10, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"]),
            rt.Pad("U2", "B1", "CA0", 20, 14, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"])]
    bd = _rt_board(pads, [rt.Track("CA0", "F.Cu", 0.1, (10, 10), (20, 10))])
    assert len(hsroute.islands(bd, "CA0")) == 2
    g = SimpleNamespace(name="CA", nets=["CA0"], kind="length_match", max_vias=3)
    assert rt.hs_routed(bd, [g]) == (0, 1)
    assert len(hsroute.island_terminals(bd, "CA0", ["F.Cu"])) == 2
    bd.tracks.append(rt.Track("CA0", "F.Cu", 0.1, (20, 10), (20, 14)))
    assert rt.hs_routed(bd, [g]) == (1, 1)
    # a plane joins every via of its net inside its outline
    from shapely.geometry import box

    vias = [rt.Via("P", 5, 5, 0.4, 0.2), rt.Via("P", 30, 30, 0.4, 0.2)]
    bd2 = _rt_board([rt.Pad("C1", "1", "P", 5, 5, 0.5, 0.5, 0, "rect", "smd", ["F.Cu"]),
                     rt.Pad("C2", "1", "P", 30, 30, 0.5, 0.5, 0, "rect", "smd", ["F.Cu"])], [], vias)
    assert len(hsroute.islands(bd2, "P")) == 2
    assert len(hsroute.islands(bd2, "P", [("In1.Cu", "P", box(0, 0, 40, 40), "")])) == 1


def test_v183_breakout_gives_each_ball_one_exit_and_each_channel_one_track():
    from rea_hardware import breakout
    from rea_hardware import routing as rt

    # a 6x6 field, every signal ball with a dog-bone via: the plan never puts two exits through one ball position of
    # a layer (one track per channel between via rows), and gets every ball out with three routing layers
    pads = _bga(n=6, pitch=0.8, net=lambda i, j: f"S{i}_{j}")
    pads += [rt.Pad("U9", "1", f"S{i}_{j}", 40, 5 + i + j * 0.1, 0.3, 0.3, 0, "rect", "smd", ["F.Cu"])
             for i in range(6) for j in range(6)]
    vias = [rt.Via(p.net, p.x + 0.4, p.y + 0.4, 0.4, 0.2) for p in pads if p.ref == "U1"]
    stubs = [rt.Track(p.net, "F.Cu", 0.1, (p.x, p.y), (p.x + 0.4, p.y + 0.4)) for p in pads if p.ref == "U1"]
    bd = _rt_board(pads, stubs, vias, copper=("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "B.Cu"))
    rep = breakout.plan_breakout(bd, [], None)
    assert rep.wanted == 36
    used = set()
    for e in rep.escapes:
        (bx, by), end = e.pts[1], e.pts[2]
        steps = max(1, round(math.dist((bx, by), end) / 0.8))
        for k in range(steps):
            cell = (e.layer, round(bx + (end[0] - bx) * k / steps, 2), round(by + (end[1] - by) * k / steps, 2))
            assert cell not in used
            used.add(cell)
    assert len(rep.escapes) >= 30


def test_v183_decoupling_audit_flags_far_caps_and_leaves_regulator_caps():
    from rea_hardware import decap
    from rea_hardware import routing as rt

    # a 10x10 BGA at (10..15.85, 10..15.85) with +0V9_VDD_CPU on the centre ball; three 0402 caps on the bottom
    pads = _bga(net=lambda i, j: "+0V9_VDD_CPU" if (i, j) == (5, 5) else ("GND" if (i + j) % 3 == 0 else f"S{i}_{j}"))

    def cap(ref, x, y):
        return [rt.Pad(ref, "1", "+0V9_VDD_CPU", x, y, 0.56, 0.62, 0, "rect", "smd", ["B.Cu"]),
                rt.Pad(ref, "2", "GND", x + 0.96, y, 0.56, 0.62, 0, "rect", "smd", ["B.Cu"])]

    pads += cap("C1", 13.5, 14.0)  # 0.9 mm from the ball: fine
    pads += cap("C2", 40.0, 30.0)  # far away: flagged
    pads += cap("C3", 50.0, 10.0)  # beside the regulator's output pin: the regulator's cap, left alone
    pads.append(rt.Pad("U5", "3", "+0V9_VDD_CPU", 50.0, 11.0, 0.3, 0.6, 0, "rect", "smd", ["F.Cu"]))
    bd = _rt_board(pads)
    bd.footprints = {r: (x, y, 0.0, "B.Cu") for r, x, y in (("C1", 13.98, 14), ("C2", 40.48, 30), ("C3", 50.48, 10))}
    rep = decap.audit(bd)
    assert {c.ref for c in rep.caps} == {"C1", "C2"}
    assert [c.ref for c in rep.far] == ["C2"] and rep.far[0].ball[:2] == ("U1", "5-5")
    assert rep.serving == {"C3": "U5"}


def test_v183_escape_flags_no_layer_headroom_for_memory_lanes():
    from types import SimpleNamespace

    from rea_hardware import routing as rt

    # an SoC (8 signal rings deep) and a DRAM sharing 20 high-speed nets: with two inner signal layers the SoC's escape
    # uses both and the lanes have none to cross on (tau-zero's 6-layer stall); with four there is headroom
    def board(copper, planes):
        ring = lambda i, j: min(i, j, 15 - i, 15 - j)
        soc = _bga("U1", n=16, x0=10.0, y0=10.0,
                   net=lambda i, j: "GND" if ring(i, j) > 3 else (f"D{i}_{j}" if (i + j) % 3 else f"S{i}_{j}"))
        dram = _bga("U2", n=10, x0=30.0, y0=12.0, net=lambda i, j: f"D{i}_{j}")
        bd = _rt_board(soc + dram, copper=copper, rules={"min_hole_clearance": 0.2, "min_clearance": 0.09,
                                                         "min_track_width": 0.09, "min_via_diameter": 0.25,
                                                         "min_through_hole_diameter": 0.15,
                                                         "min_via_annular_width": 0.05})
        bd.power_layers = set(planes)
        return bd

    groups = [SimpleNamespace(name="DDR", kind="length_match", nets=[f"D{i}_{j}" for i in range(10) for j in range(10)],
                              board="main")]
    six = rt.escape(board(("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"), ["In1.Cu", "In4.Cu"]), groups)
    ten = rt.escape(board(("F.Cu",) + tuple(f"In{i}.Cu" for i in range(1, 9)) + ("B.Cu",),
                          ["In1.Cu", "In4.Cu", "In5.Cu", "In8.Cu"]), groups)
    u1 = lambda e: next(r for r in e["arrays"] if r["ref"] == "U1")
    assert u1(ten)["escape_headroom"] > u1(six)["escape_headroom"]
    flagged = lambda e: any("no layer is left for the crossing" in n for n in e["notes"])
    if u1(six)["escape_headroom"] <= 0:
        assert flagged(six)
    assert not flagged(ten)


def test_v183_bit_swap_moves_the_dram_labels_on_its_sheet(tmp_path):
    from rea_hardware import hsroute

    soc = ('(kicad_sch (symbol (property "Reference" "U1")) (global_label "DDR_DQ21" (at 1 2 0)) '
           '(global_label "DDR_DQ23" (at 1 3 0)))')
    dram = ('(kicad_sch (symbol (property "Reference" "UD1")) (global_label "DDR_DQ21" (at 5 2 180)) '
            '(global_label "DDR_DQ23" (at 5 3 180)))')
    (tmp_path / "soc.kicad_sch").write_text(soc)
    (tmp_path / "mem.kicad_sch").write_text(dram)
    out = hsroute.swap_bits_in_schematic(tmp_path, "UD1", [{"a_net": "/DDR_DQ21", "b_net": "DDR_DQ23"}])
    assert out == ["mem.kicad_sch: UD1 pins of DDR_DQ21 and DDR_DQ23 swapped"]
    t = (tmp_path / "mem.kicad_sch").read_text()
    assert t.index('"DDR_DQ23" (at 5 2') < t.index('"DDR_DQ21" (at 5 3')  # the DRAM's pins traded nets
    assert (tmp_path / "soc.kicad_sch").read_text() == soc  # the SoC side is untouched


def test_v183_compiled_astar_matches_python():
    import random

    import pytest

    from rea_hardware import astar_nb, hsroute

    if not astar_nb.AVAILABLE:
        pytest.skip("numba not installed")
    rnd = random.Random(7)
    W, H, L = 60, 40, 2

    class Win:
        pass

    win = Win()
    win.W, win.H, win.res = W, H, 0.025
    free = [bytes(0 if rnd.random() < 0.12 else 1 for _ in range(W * H)) for _ in range(L)]
    free = [bytes([1]) * W + f[W:] for f in free]
    vf = bytes(1 if rnd.random() < 0.3 else 0 for _ in range(W * H))
    cf = [bytes(rnd.choice((0, 0, 0, 1, 2)) for _ in range(W * H)) for _ in range(L)]
    st = hsroute.Settings()
    starts = [(0, 0, 0)]
    goals = {(1 * H + 39) * W + 59, (0 * H + 39) * W + 59}
    gp = [(59, 39)]
    table = [1.0] + [6.0 * (1 + 0.5 * (v - 1)) for v in range(1, 256)]
    a = hsroute._astar_cells_py(win, free, starts, goals, gp, st, vf, [1.0, 1.3], cf, 6.0, cost_table=table)
    b = astar_nb.astar_cells(win, free, starts, goals, gp, st, vf, [1.0, 1.3], cf, 6.0, cost_table=table)
    assert a[0] is not None and len(a[0]) > 60
    assert a[0] == b[0] and a[1] == b[1]


def test_v183_down_via_nets_ball_whose_other_pads_are_underneath():
    from rea_hardware import routing as rt

    # tau-zero RESET: an outer-ring ball whose net goes only to bottom-side parts takes its via at the ball
    pads = _bga(n=8)
    pads.append(rt.Pad("R1", "1", "S0_0", 5, 5, 0.5, 0.5, 0, "rect", "smd", ["B.Cu"]))  # only underneath: needs a via
    pads.append(rt.Pad("R2", "1", "S0_1", 5, 7, 0.5, 0.5, 0, "rect", "smd", ["F.Cu"]))  # on top: escapes on top
    pads.append(rt.Pad("J9", "1", "S0_2", 5, 9, 1.0, 1.0, 0, "circle", "thru_hole", ["F.Cu", "B.Cu"]))  # through
    got = rt.down_via_nets(_rt_board(pads))
    assert got == {"S0_0"}


def test_v183_placefix_esd_data_pin_needs_its_own_way_out():
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree

    from rea_hardware import placefix
    from rea_hardware import routing as rt

    # 14 Dec, tau-zero ED15: turned to face J1 it sat 0.17 mm from the antenna's GND pad and its DP pin was boxed in
    pl = object.__new__(placefix._Placer)
    pl.min_w, pl.clr, pl._Point, pl._Line = 0.1, 0.1, Point, LineString
    esd = [rt.Pad("ED15", "1", "DM", 0, 0, 0.2, 0.665, 270, "rect", "smd", ["F.Cu"]),
           rt.Pad("ED15", "2", "DP", 0, 0.5, 0.2, 0.665, 270, "rect", "smd", ["F.Cu"]),
           rt.Pad("ED15", "3", "GND", 0, 1.0, 0.4, 0.665, 270, "rect", "smd", ["F.Cu"])]
    own = [(p.geom(), p.net) for p in esd]
    pxys = [(p.x, p.y) for p in esd[:2]]

    def ok(copper):
        nets = ["GND"] * len(copper)
        return pl._exits(esd[:2], pxys, own, copper, nets, STRtree(copper) if copper else None)

    assert ok([])
    # a wall left of the pins and one 0.17 mm right of them (the antenna's pad): DP, between DM and GND, is sealed
    walls = [LineString([(-0.6, -2), (-0.6, 3)]).buffer(0.15), LineString([(0.6, -2), (0.6, 3)]).buffer(0.08)]
    assert not ok(walls)


def test_v183_placefix_finds_board_style_passive_refs_and_fine_pitch():
    from rea_hardware import placefix
    from rea_hardware import routing as rt

    # tau-zero names its PMIC caps CP6/CS7 and inductors LP1: the first pattern (letter then digit) missed them all
    assert all(placefix.PASSIVE.match(r) for r in ("C40", "CP6", "CS7", "LP1", "RS8", "FB2"))
    assert not any(placefix.PASSIVE.match(r) for r in ("U2", "J1", "ED15", "Q3"))
    assert placefix.ESD.match("ED15") and not placefix.ESD.match("U2")
    qfn = [rt.Pad("U2", str(i), f"N{i}", 10 + 0.4 * i, 10, 0.2, 0.6, 0, "rect", "smd", ["F.Cu"]) for i in range(5)]
    assert abs(placefix._pitch(qfn) - 0.4) < 1e-9


def test_why_open_names_power_rails_near_a_stuck_net():
    """v183 (15 Dec): chains that signal movers alone could not clear closed once nearby power tracks could move."""
    from types import SimpleNamespace

    from rea_hardware import openfix
    from rea_hardware import routing as rt

    tracks = [rt.Track("+3V3_VCC_IO", "F.Cu", 0.2, (5, 5), (9, 5)), rt.Track("+5V", "F.Cu", 0.3, (40, 30), (50, 30)),
              rt.Track("GND", "F.Cu", 0.2, (5, 6), (9, 6)), rt.Track("SIG", "F.Cu", 0.1, (5, 7), (9, 7))]
    bd = _rt_board([], tracks)
    rules = openfix.Rules(bd, [])
    terms = [SimpleNamespace(centre=(4, 4)), SimpleNamespace(centre=(12, 8))]
    assert openfix._power_near(bd, rules, terms) == ["+3V3_VCC_IO"]
    assert openfix._power_near(bd, rules, []) == []


def test_v183_blind_via_joins_only_layers_inside_its_span():
    """15 Dec: via raster bit 4 = a top blind via fits (F.Cu..In2); it may join window layers 0 and 1 (F, In2) but
    not reach In6/B.Cu, in both A*s."""
    from rea_hardware import astar_nb, hsroute

    W, H, L = 20, 5, 3  # window layers: F.Cu, In2.Cu, B.Cu

    class Win:
        pass

    win = Win()
    win.W, win.H, win.res = W, H, 0.025
    free = [bytes([1]) * (W * H) for _ in range(L)]
    vf = bytearray(W * H)
    vf[2 * W + 10] = 4  # one top blind site, no through site
    st = hsroute.Settings()
    top, bot = [True, True, False], [False, False, True]
    for fn in [hsroute._astar_cells_py] + ([astar_nb.astar_cells] if astar_nb.AVAILABLE else []):
        to_in2 = {(1 * H + 2) * W + 19}
        p, _ = fn(win, free, [(0, 0, 2)], to_in2, [(19, 2)], st, bytes(vf), [1.0, 1.0, 1.0], blind_top=top,
                  blind_bot=bot)
        assert p is not None and any(a[0] != b[0] for a, b in zip(p, p[1:], strict=False))
        to_b = {(2 * H + 2) * W + 19}
        p, _ = fn(win, free, [(0, 0, 2)], to_b, [(19, 2)], st, bytes(vf), [1.0, 1.0, 1.0], blind_top=top,
                  blind_bot=bot)
        assert p is None
        p, _ = fn(win, free, [(0, 0, 2)], to_in2, [(19, 2)], st, bytes(vf), [1.0, 1.0, 1.0])
        assert p is None  # no blind masks given: the blind site is not a via


def test_v183_via_in_pad_uses_a_blind_span_when_a_through_via_cannot_clear(monkeypatch):
    """15 Dec: tau-zero's last open nets start on a 0.4 mm QFN pin and a 0.65 mm BGA ball, where a through via never
    clears the inner layers. via_in_pad tries blind spans first (a span ending on a routed layer before one ending on
    a plane), checks only the layers the via crosses, and accepts any spot inside the pad."""
    from rea_hardware import openfix
    from rea_hardware import routing as rt

    pads = [rt.Pad("U2", "8", "SIG", 10.0, 10.0, 0.665, 0.2, 0, "rect", "smd", ["F.Cu"])]
    tracks = [rt.Track("X", "B.Cu", 0.1, (5, 10), (15, 10)),  # under the pad on the far side: no through via
              rt.Track("Y", "In2.Cu", 0.1, (30, 30), (40, 30))]  # In2 carries tracks; In1 is a plane
    bd = _rt_board(pads, tracks, rules={"min_via_diameter": 0.2, "min_through_hole_diameter": 0.1})
    monkeypatch.setattr(rt, "load", lambda p: bd)
    assert openfix.via_in_pad("x.kicad_pcb", ["U2.8"], size=0.2, drill=0.1, dry_run=True)["placed"] == []
    r = openfix.via_in_pad("x.kicad_pcb", ["U2.8"], size=0.2, drill=0.1, dry_run=True,
                           spans=(("F.Cu", "In1.Cu"), ("F.Cu", "In2.Cu")))
    assert [v["layers"] for v in r["placed"]] == [["F.Cu", "In2.Cu"]]


def test_v183_soft_blind_via_sites_cost_more_and_keep_their_span():
    """15 Dec: in negotiation a blind site over movable copper (32 = soft top span) is usable at the soft via cost, only
    between layers of its span, in both A*s; the soft-mode via raster used to drop the core bit (16) as well."""
    from rea_hardware import astar_nb, hsroute

    W, H, L = 20, 5, 3

    class Win:
        pass

    win = Win()
    win.W, win.H, win.res = W, H, 0.025
    free = [bytes([1]) * (W * H) for _ in range(L)]
    vf = bytearray(W * H)
    vf[2 * W + 10] = 32
    st = hsroute.Settings()
    top, bot = [True, True, False], [False, False, True]
    for fn in [hsroute._astar_cells_py] + ([astar_nb.astar_cells] if astar_nb.AVAILABLE else []):
        to_in2, to_b = {(1 * H + 2) * W + 19}, {(2 * H + 2) * W + 19}
        p, _ = fn(win, free, [(0, 0, 2)], to_in2, [(19, 2)], st, bytes(vf), [1.0, 1.0, 1.0], blind_top=top,
                  blind_bot=bot, via_soft_k=3.0)
        assert p is not None and any(a[0] != b[0] for a, b in zip(p, p[1:], strict=False))
        p, _ = fn(win, free, [(0, 0, 2)], to_b, [(19, 2)], st, bytes(vf), [1.0, 1.0, 1.0], blind_top=top,
                  blind_bot=bot, via_soft_k=3.0)
        assert p is None


def test_v183_pathfinder_conflicts_see_vias_only_on_the_layers_they_span():
    """15 Dec: a blind F.Cu-In1 via does not collide with a B.Cu track under it (it did: every via counted as through,
    and the false conflicts grew PathFinder's cascade); a through via still does, in both directions."""
    from rea_hardware import hsroute
    from rea_hardware import routing as rt

    under = rt.Track("X", "B.Cu", 0.1, (9, 10), (11, 10))
    bd = _rt_board([], [under])
    blind = hsroute.Result("S", True, vias=[{"x": 10, "y": 10, "size": 0.3, "drill": 0.15,
                                             "layers": ("F.Cu", "In1.Cu")}])
    through = hsroute.Result("S", True, vias=[{"x": 10, "y": 10, "size": 0.3, "drill": 0.15}])
    assert hsroute._crossed(bd, blind, {"X"}, 0.1, set()) == set()
    assert hsroute._crossed(bd, through, {"X"}, 0.1, set()) == {"X"}
    seg = hsroute.Result("S", True, segments=[{"layer": "F.Cu", "a": (9, 10), "b": (11, 10), "w": 0.1}])
    bd2 = _rt_board([], [], [rt.Via("X", 10, 10, 0.3, 0.15, ("In2.Cu", "B.Cu"))])
    assert hsroute._crossed(bd2, seg, {"X"}, 0.1, set()) == set()
    bd3 = _rt_board([], [], [rt.Via("X", 10, 10, 0.3, 0.15)])
    assert hsroute._crossed(bd3, seg, {"X"}, 0.1, set()) == {"X"}


def test_v183_a_named_workspace_that_is_missing_is_an_error(tmp_path):
    """15 Dec: after a reboot emptied /tmp, `join --workspace /tmp/agent1` loaded no high-speed groups and re-routed 7
    DDR nets; a named workspace without rea/spec.yaml now stops the command."""
    from rea_hardware import cli

    with pytest.raises(SystemExit):
        cli._ws_of(tmp_path / "b.kicad_pcb", str(tmp_path / "gone"))
    (tmp_path / "ws" / "rea").mkdir(parents=True)
    (tmp_path / "ws" / "rea" / "spec.yaml").write_text("x: 1\n")
    assert cli._ws_of(tmp_path / "b.kicad_pcb", str(tmp_path / "ws")) == tmp_path / "ws"


# ----------------------------------------------------------------------------------------- v184 (16 Dec): review gates
class _Res:
    def __init__(self):
        self.errors, self.warnings, self.metrics = [], [], {}

    def error(self, msg, *a, **k):
        self.errors.append(msg)

    def warn(self, msg, *a, **k):
        self.warnings.append(msg)

    def info(self, msg, *a, **k):
        pass


_CU10 = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 9)] + ["B.Cu"]


def _stack10(gaps=None):
    from rea_hardware import hispeed

    g = gaps or [0.0764, 0.075, 0.2104, 0.075, 0.5208, 0.075, 0.2104, 0.075, 0.0764]
    return hispeed.Stack(copper=list(_CU10), gaps=[(x, 4.4) for x in g],
                         cu_t={c: (0.035 if c in ("F.Cu", "B.Cu") else 0.0152) for c in _CU10})


def test_v184_via_structure_spans_follow_the_declared_build():
    """A reviewer's first point on tau-zero: eight drill spans. The build is declared (fab.hdi) and only its spans
    are allowed: through only, 1+N+1 microvias on the outer pair, 2+N+2 with stacked skips and a buried core."""
    from rea_hardware.gates.fabrication import allowed_spans

    assert set(allowed_spans(_CU10, "none", False)) == {("F.Cu", "B.Cu")}
    assert set(allowed_spans(_CU10, "1+N+1", False)) == {("F.Cu", "B.Cu"), ("F.Cu", "In1.Cu"), ("In8.Cu", "B.Cu")}
    two = allowed_spans(_CU10, "2+N+2", True)
    assert two[("F.Cu", "In2.Cu")] == "stacked laser" and two[("In2.Cu", "In7.Cu")] == "buried core"
    assert ("F.Cu", "In3.Cu") not in two and ("In3.Cu", "In6.Cu") not in two


def _via(top, bot, drill=0.15, pad=0.25, net="N"):
    return dict(top=top, bot=bot, drill=drill, pad=pad, kind="", at=(1.0, 1.0), net=net)


def test_v184_via_structure_errors():
    from rea_hardware.gates.fabrication import check_vias

    fab = {"id": "jlcpcb", "pcb": {"max_via_aspect_ratio": 16},
           "hdi": {"max_order": 3, "laser_drill_mm": [0.075, 0.125], "laser_pad_over_drill_mm": 0.15,
                   "laser_max_dielectric_mm": 0.127}}
    st = _stack10()
    r = _Res()  # tau-zero's mix on a through-only build: every blind/buried span is an error
    check_vias(r, st, [_via("F.Cu", "B.Cu"), _via("F.Cu", "In3.Cu"), _via("In3.Cu", "In6.Cu")], "none", False, fab)
    assert len(r.errors) == 2 and all("not a span of the declared build" in e for e in r.errors)
    r = _Res()  # 1+N+1: a 0.15 mm "microvia" is a mechanical hole; a 0.10/0.25 one is fine
    check_vias(r, st, [_via("F.Cu", "In1.Cu", 0.15, 0.25), _via("In8.Cu", "B.Cu", 0.10, 0.25)], "1+N+1", False, fab)
    assert any("laser vias are" in e for e in r.errors) and all("F.Cu-In1.Cu" in e for e in r.errors)
    r = _Res()  # a laser span over the 0.21 mm prepreg cannot be drilled
    check_vias(r, st, [_via("F.Cu", "In3.Cu", 0.10, 0.25)], "3+N+3", False, fab)
    assert any("dielectric" in e for e in r.errors)
    r = _Res()
    check_vias(r, st, [_via("F.Cu", "B.Cu", 0.15, 0.25), _via("F.Cu", "B.Cu", 0.15, 0.38),
                       _via("F.Cu", "B.Cu", 0.2, 0.45)], "none", False, fab)
    assert not r.errors and r.warnings and "through-via sizes" in r.warnings[0]


def test_v184_gerber_body_ignores_comments_and_dates():
    from rea_hardware import kicad

    a = "G04 made 2026-12-15*\n%TF.CreationDate,2026-12-15*%\nX1Y1D02*\nX2Y2D01*\n"
    b = "G04 made 2026-12-16*\n%TF.CreationDate,2026-12-16*%\nX1Y1D02*\nX2Y2D01*\n"
    assert kicad.gerber_body(a) == kicad.gerber_body(b)
    assert kicad.gerber_body(a) != kicad.gerber_body(b.replace("X2Y2", "X3Y2"))


def test_v184_release_check_blocks_failing_gates_and_files_that_are_not_the_checked_ones(tmp_path):
    """tau-zero went public by hand with failing gates and with a .kicad_pcb whose fills were not the checked state."""
    from rea_hardware import release

    ws, pub = tmp_path / "ws", tmp_path / "pub"
    (ws / "hardware").mkdir(parents=True)
    (pub / "hardware").mkdir(parents=True)
    (ws / "hardware" / "b.kicad_pcb").write_text("checked")
    (pub / "hardware" / "b.kicad_pcb").write_text("checked")
    ok = {"gates": [{"id": "kicad.drc", "status": "PASS", "findings": []}]}
    assert release.check(ws, pub, gates_report=ok) == []
    (pub / "hardware" / "b.kicad_pcb").write_text("edited after the gates")
    assert any("differs from the checked" in p for p in release.check(ws, pub, gates_report=ok))
    bad = {"gates": [{"id": "board.ddr", "status": "FAIL", "findings": [{"severity": "error", "message": "skew"}]}]}
    assert any("board.ddr FAIL" in p for p in release.check(ws, None, gates_report=bad))


def test_v184_decoupling_pads_need_their_own_via_and_rails_need_caps():
    """tau-zero review: 44 of 65 cap GND pads reached ground through the pour, and the DRAM 1.8 V rail had no cap near
    its balls. A pad needs a via of its net (reaching a zone of that net) within 0.7 mm; a BGA rail wants one cap per
    8 balls within 5 mm."""
    from rea_hardware import decap
    from rea_hardware import routing as rt

    balls = [rt.Pad("U1", f"A{i}", "+1V1", 10 + 0.65 * i, 10, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"])
             for i in range(9)]
    cap = [rt.Pad("C1", "1", "+1V1", 11.0, 11.0, 0.5, 0.5, 0, "rect", "smd", ["B.Cu"]),
           rt.Pad("C1", "2", "GND", 12.0, 11.0, 0.5, 0.5, 0, "rect", "smd", ["B.Cu"])]
    vias = [rt.Via("+1V1", 11.0, 11.5, 0.25, 0.15), rt.Via("GND", 14.0, 11.0, 0.25, 0.15)]
    bd = _rt_board(balls + cap, [], vias, copper=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))
    bd.zones = [("In1.Cu", "GND", None, None), ("In2.Cu", "+1V1", None, None)]
    rep = decap.DecapReport(caps=[decap.Cap("C1", "+1V1", "B", 11.5, 11.0, 0, ("U1", "A1", 10.65, 10), 1.2)])
    far = decap.pad_vias(bd, rep)
    assert [(r, n) for r, n, _ in far] == [("C1", "GND")]
    monkey = rt.arrays
    try:
        rt.arrays = lambda b: [SimpleNamespace(ref="U1", pads=balls)]
        thin = decap.coverage(bd, rep, {"C1": "100nF"})
    finally:
        rt.arrays = monkey
    assert thin == [("U1", "+1V1", 9, 1, 2)]
    assert decap.microfarads("100nF") == pytest.approx(0.1) and decap.microfarads("4u7") == pytest.approx(4.7)
    assert decap.microfarads("10k") is None


def test_v184_ddr_paths_follow_a_tree_to_each_end():
    """A CK/CA net that feeds both channels of a x32 LPDDR4 is a tree; its total copper is no path's length. The
    branch here leaves from the middle of the trunk (a T), and one DRAM ball is reached by a via in its pad."""
    from rea_hardware import hispeed
    from rea_hardware.gates import ddr

    st = hispeed.Stack(copper=["F.Cu", "In1.Cu", "B.Cu"], gaps=[(0.1, 4.0), (1.0, 4.0)],
                       cu_t={"F.Cu": 0.035, "In1.Cu": 0.0152, "B.Cu": 0.035})
    S = hispeed.Seg
    segs = [S("CK", "F.Cu", 0.1, (0, 0), (10, 0), 10.0),  # trunk SoC -> DRAM ball A
            S("CK", "F.Cu", 0.1, (4, 0), (4, 3), 3.0),  # T from the middle of the trunk
            S("CK", "F.Cu", 0.1, (4, 3), (8, 3), 4.0)]  # to the via in ball B
    pads = [ddr.Pad("CK", (0, 0), {"F.Cu"}, 0.15, "U1", False), ddr.Pad("CK", (10, 0), {"F.Cu"}, 0.15, "UD1", True),
            ddr.Pad("CK", (8, 3.1), {"B.Cu"}, 0.15, "UD1", True)]
    vias = [ddr.Via("CK", (8, 3), 0.25, ("F.Cu", "B.Cu"), "")]
    b = ddr.BoardDDR(segs, st, vias, pads, [], ["CK"])
    p = ddr.paths(b, "CK")
    assert p[(10, 0)][0] == pytest.approx(10.0)
    assert p[(8, 3.1)][0] == pytest.approx(4 + 3 + 4 + 0.1 + 0.0152 + 1.0 + 0.035, abs=0.02)  # + the via barrel
    assert ddr._branched(b, "CK")


def test_v184_net_classes_skip_planes_and_accept_an_on_target_minimum():
    """tau-zero's DDR classes were solved on In1 (a GND plane); 50 ohm "out of reach" when the 0.09 mm minimum was
    49.6 ohm; a 100 ohm pair came back at a 0.4 mm gap (uncoupled)."""
    from rea_hardware import netclasses as nc

    st = _stack10()
    st.plane_layers = {"In1.Cu", "In4.Cu", "In5.Cu", "In8.Cu"}
    assert nc._inner(st) == ["In2.Cu", "In3.Cu", "In6.Cu", "In7.Cu"]
    from rea_hardware import hispeed

    rules = SimpleNamespace(min_track=0.09, min_clearance=0.09)
    z09 = hispeed.z0(st, "In2.Cu", 0.09)  # the target sits just above what the narrowest track gives
    g = SimpleNamespace(name="BYTE0", impedance_ohm=round(z09 * 1.02, 1), diff_impedance_ohm=None)
    c = nc._single_class(g, ["DQ0"], st, rules, 0.1, 0.65, {"via": 0.25, "drill": 0.15})
    assert c.track == 0.09 and not c.note
    target = round(2 * z09 * 0.99, 1)  # just under two uncoupled halves: the old solver went to its 0.4 mm limit
    gp = SimpleNamespace(name="DQS0", impedance_ohm=None, diff_impedance_ohm=target)
    cp = nc._pair_class(gp, ["P", "N"], st, rules, 0.1, 0.65, {"via": 0.25, "drill": 0.15})
    assert cp.dp_gap <= 0.2 and abs(cp.achieved_ohm - target) <= 0.05 * target
    assert cp.dp_gap >= rules.min_clearance + nc.PAIR_GAP_MARGIN - 1e-9  # bends on the grid close a gap at the rule


def test_v184_tune_keepout_is_per_layer():
    """A BGA's balls are copper on its own outer layer only. tau-zero: the all-layer hull (+0.8 mm) covered the 2 mm
    gap between SoC and DRAM and the DRAM's empty centre cross on every inner layer; 25 of 53 DDR nets found no room."""
    from shapely.geometry import box

    from rea_hardware import tune

    bd = tune.Board(text="", copper=["F.Cu", "In1.Cu", "B.Cu"])
    bd.keepouts = [box(0, 0, 10, 10)]
    bd.keep_layers = [{"F.Cu"}]
    assert bd.keep_on("F.Cu") is not None and bd.keep_on("In1.Cu") is None
    assert bd.keep is not None  # the old all-layer view stays for straightening across a field


def test_v184_pair_serpentine_keeps_the_pair_coupled_and_equal():
    """Both halves of a DQS/CK pair gain the same length and keep their gap; one-sided bumps on each half were
    blocked by the partner on every tau-zero DQS pair."""
    from shapely.geometry import LineString

    from rea_hardware import tune

    bd = tune.Board(text="", clearance=0.09, copper=["In2.Cu"])
    bd.segs = [{"uuid": "p", "net": "P", "layer": "In2.Cu", "width": 0.09, "a": (0, 0), "b": (10, 0)},
               {"uuid": "n", "net": "N", "layer": "In2.Cu", "width": 0.09, "a": (0, 0.21), "b": (10, 0.21)}]
    eds, added = tune.place_pair(bd, "P", "N", 1.0, [])
    lp, ln = LineString(eds[0].points), LineString(eds[1].points)
    assert added == pytest.approx(1.0)
    assert lp.length == pytest.approx(11.0, abs=1e-3) and ln.length == pytest.approx(11.0, abs=1e-3)
    assert lp.distance(ln) == pytest.approx(0.21, abs=1e-3) and {e.kind for e in eds} == {"pair"}


# ----------------------------------------------------------------------------------------- v185 (16 Dec): TI LPDDR4 rules
def _ti_board(dq_len=10.0, dqs_len=10.0, gap=0.45, ck_len=None):
    from rea_hardware import hispeed
    from rea_hardware.gates import ddr

    st = hispeed.Stack(copper=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], gaps=[(0.1, 4.0), (0.2, 4.0), (0.1, 4.0)],
                       cu_t={"F.Cu": 0.035, "In1.Cu": 0.0152, "In2.Cu": 0.0152, "B.Cu": 0.035})
    S = hispeed.Seg
    segs = [S("DDR_DQ0", "In2.Cu", 0.09, (0, 0), (dq_len, 0), dq_len),
            S("DDR_DQS0_P", "In2.Cu", 0.09, (0, gap), (dqs_len, gap), dqs_len),
            S("DDR_DQS0_N", "In2.Cu", 0.09, (0, gap + 0.21), (dqs_len, gap + 0.21), dqs_len)]
    if ck_len is not None:
        segs += [S("DDR_CK_P", "In2.Cu", 0.09, (0, 3), (ck_len, 3), ck_len),
                 S("DDR_CK_N", "In2.Cu", 0.09, (0, 3.21), (ck_len, 3.21), ck_len)]
    nets = [s.net for s in segs]
    pads = []
    vias = []
    for s in segs:
        pads += [ddr.Pad(s.net, s.a, {s.layer}, 0.15, "U1", False),
                 ddr.Pad(s.net, s.b, {s.layer}, 0.15, "UD1", True)]
    b = ddr.BoardDDR(segs, st, vias, pads, [], nets, dram=[("UD1", "MT53E256M32D2DS LPDDR4")], dram_nets=set(nets))
    return b


def test_v185_ti_rules_window_spread_and_spacing():
    """TI SPRAD06C (selected by electrical.ddr_rules: ti-am62x): shortest DQ >= DQS - 49 ps, the byte within 150 ps,
    3w centre to centre within the byte (2w allowed for 12.7 mm)."""
    from rea_hardware.gates import ddr

    r = _Res()
    ddr.check(r, _ti_board(14.0, 14.0, gap=0.46, ck_len=15.0), [], "ti-am62x")
    assert not [e for e in r.errors if "shortest DQ/DM" in e or "spreads" in e or "closer than 3w" in e], r.errors
    assert not any("CK must lead DQS" in e for e in r.errors)
    r = _Res()
    ddr.check(r, _ti_board(14.0, 14.0, gap=0.46, ck_len=13.0), [], "ti-am62x")
    assert any("CK must lead DQS" in e for e in r.errors)
    r = _Res()
    ddr.check(r, _ti_board(2.0, 10.0, gap=0.3), [], "ti-am62x")  # ~55 ps short of its DQS
    assert any("shortest DQ/DM vs its DQS" in e for e in r.errors)
    r = _Res()
    ddr.check(r, _ti_board(14.0, 14.0, gap=0.18), [], "ti-am62x")  # 2w for 14 mm: over the 12.7 mm relaxation
    assert any("closer than 3w" in e for e in r.errors)
    r = _Res()
    ddr.check(r, _ti_board(10.0, 10.0, gap=0.3), [], None)  # Rockchip default keeps its own (no spacing) checks
    assert not any("closer than 3w" in e for e in r.errors)


def test_v185_fanout_puts_vias_into_an_internal_gap():
    """An LPDDR4 has an empty centre column: the balls beside it put their via into it (their channel), not into the
    crowded field (tau-zero: the DRAM's inner columns sealed DQ17/18/21 in)."""
    from rea_hardware import routing as rt

    pads = []
    cols = [0.0, 0.8, 1.6, 4.0, 4.8, 5.6]  # a gap of three pitches between x=1.6 and x=4.0
    for i, x in enumerate(cols):
        for j in range(6):
            pads.append(rt.Pad("UD1", f"{i}_{j}", f"S{i}_{j}", 10 + x, 10 + 0.65 * j, 0.3, 0.3, 0, "circle", "smd",
                               ["F.Cu"]))
    bd = _rt_board(pads, rules={"min_via_diameter": 0.25, "min_through_hole_diameter": 0.15, "min_clearance": 0.09,
                                "min_hole_clearance": 0.2, "min_via_annular_width": 0.05, "min_hole_to_hole": 0.25})
    plan = rt.fanout_plan(bd, "UD1", "dogbone", surface_rings=0)
    via = {v["ball"]: v for v in plan["vias"]}
    assert via["2_3"]["x"] > 11.6 and via["3_3"]["x"] < 14.0  # beside the gap: into it
    assert via["0_3"]["x"] < 10.0  # outer column: outward as before


def test_v185_courtyard_must_enclose_pads():
    """tau-zero: LCSC-converted footprints (AP6256, SOT-23-6, USB-C) drew the courtyard round the body only; their
    pads sat up to 0.9 mm outside it, so courtyard DRC passed with a pad 0.2 mm from the next part's pad."""
    from rea_hardware import sexpr as sx
    from rea_hardware.gates.fabrication import pads_outside_courtyard

    def fp(ref, rot, pad_x):
        return (f'(footprint "x" (at 10 10 {rot}) (property "Reference" "{ref}")'
                f' (fp_rect (start -1 -0.5) (end 1 0.5) (layer "F.CrtYd"))'
                f' (pad "1" smd rect (at {pad_x} 0 {rot}) (size 0.6 0.4) (layers "F.Cu")))')

    root = sx.parse("(kicad_pcb " + fp("OK", 0, 0.5) + fp("OUT", 0, 1.3) + fp("ROT", 90, 0.5) + ")")
    bad = dict(pads_outside_courtyard(root))
    assert "OK" not in bad and "ROT" not in bad  # pad angle includes the footprint's rotation
    assert abs(bad["OUT"] - 0.6) < 1e-6


def test_v185_blind_and_micro_vias_make_the_quote_hdi():
    """tau-zero's mechanical blind/buried vias (0.15 mm drill) were quoted as a plain 10-layer FR-4 board: only laser
    drills counted as HDI."""
    from rea_hardware import kicad
    from rea_hardware import sexpr as sx

    through = sx.parse('(via (at 1 1) (size 0.25) (drill 0.15) (layers "F.Cu" "B.Cu") (net 1))')
    blind = sx.parse('(via blind (at 1 1) (size 0.25) (drill 0.15) (layers "F.Cu" "In3.Cu") (net 1))')
    buried = sx.parse('(via (at 1 1) (size 0.25) (drill 0.15) (layers "In3.Cu" "In6.Cu") (net 1))')
    micro = sx.parse('(via micro (at 1 1) (size 0.25) (drill 0.1) (layers "F.Cu" "In1.Cu") (net 1))')
    assert not kicad._partial_via(through)
    assert kicad._partial_via(blind) and kicad._partial_via(buried) and kicad._partial_via(micro)


def test_v186_tidy_keeps_open_net_escapes_and_rolls_back_new_errors(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rea_hardware import kicad, openfix, routing

    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("original")
    on_board = [routing.Via(net, x, 0, 0.25, 0.15, uuid=net)
                for x, net in enumerate(("DDR_CA1", "OPEN", "QUIET_PLANE", "GND", "+5V", "CONNECTED"))]
    bd = SimpleNamespace(vias=on_board, zones=[("In1.Cu", "QUIET_PLANE", None, False)], span=lambda v: v.layers)
    monkeypatch.setattr(routing, "load", lambda path: bd)
    initial = {
        "violations": [{"type": "via_dangling", "severity": "warning", "items": [{"uuid": v.uuid}]}
                       for v in on_board if v.net != "CONNECTED"],
        "unconnected_items": [{"type": "unconnected_items", "severity": "error",
                               "items": [{"description": "Pad [OPEN]", "uuid": "open-pad"}]}],
    }
    after = dict(initial)
    monkeypatch.setattr(kicad, "drc", lambda *_a, **_kw: initial if pcb.read_text() == "original" else after)

    def remove(path, ids):
        assert ids == {"DDR_CA1"}
        path.write_text("edited")

    monkeypatch.setattr(routing, "remove_items", remove)
    assert openfix.tidy(pcb, dry_run=True)["dangling_vias"] == 1
    assert pcb.read_text() == "original"
    assert openfix.tidy(pcb)["dangling_vias"] == 1
    assert pcb.read_text() == "edited"

    pcb.write_text("original")
    after["unconnected_items"] = [{"type": "unconnected_items", "severity": "error",
                                   "items": [{"description": "Pad [DDR_CA1]", "uuid": "ddr-pad"}]}]
    assert openfix.tidy(pcb)["dangling_vias"] == 0  # same count, but an open was introduced on a different net
    assert pcb.read_text() == "original"


def test_v187_ground_stitch_keeps_only_a_real_ground_connection(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from shapely.geometry import box

    from rea_hardware import kicad, openfix, routing

    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("original")
    ground = {"items": [{"description": "Zone [GND]"}]}
    signal = {"items": [{"description": "Pad [SIGNAL]"}]}
    d0 = {"unconnected_items": [ground]}
    d1 = {"unconnected_items": [signal]}
    monkeypatch.setattr(kicad, "drc", lambda *_a, **_kw: {"original": d0, "bad": d1, "good": {}}[pcb.read_text()])
    pad = SimpleNamespace(net="GND", kind="smd", x=1, y=1, on=lambda l: l == "F.Cu",
                          geom=lambda: box(0.9, 0.9, 1.1, 1.1))
    board = SimpleNamespace(copper=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], vias=[], pads=[pad])
    monkeypatch.setattr(routing, "load", lambda _: board)
    monkeypatch.setattr(routing, "gnd_plane_below", lambda _: {"F.Cu": "In1.Cu"})
    monkeypatch.setattr(routing, "filled_zones",
                        lambda _: [("F.Cu", "GND", box(0, 0, 2, 2), ""), ("In1.Cu", "GND", box(0, 0, 2, 2), "")])
    monkeypatch.setattr(openfix, "_ground_stitch_spots",
                        lambda *_a: iter([{"x": 1, "y": 1}, {"x": 1.5, "y": 1.5}]))

    def via(net, x, y, size, drill, span, micro=False):
        assert (net, size, drill, span, micro) == ("GND", 0.25, 0.10, ("F.Cu", "In1.Cu"), True)
        return "bad" if x == 1 else "good"

    def insert(path, items):
        assert path.read_text() == "original"
        path.write_text(items[0])

    monkeypatch.setattr(routing, "via_sexpr", via)
    monkeypatch.setattr(routing, "insert_items", insert)
    assert openfix.stitch_ground(pcb)["placed"] == [{"x": 1.5, "y": 1.5, "layers": ("F.Cu", "In1.Cu")}]
    assert pcb.read_text() == "good"


def test_v188_drc_distinguishes_new_copper_from_a_complete_net():
    from rea_hardware.hsroute import _check_routed_connections

    txp = {"group": "ETHERNET_PHY", "net": "/IO{slash}External/EPHY_TXP", "length": 25.0}
    txn = {"group": "ETHERNET_PHY", "net": "/IO{slash}External/EPHY_TXN", "length": 28.3}
    report = {"routed": [txp, txn]}
    open_ends = {"items": [
        {"description": "Track [/IO/External/EPHY_TXN] on F.Cu"},
        {"description": "Pad 4 [/IO/External/EPHY_TXN] of ED16 on B.Cu"},
    ]}
    _check_routed_connections(report, {"unconnected_items": [open_ends]}, lambda _: None)

    assert report["routed"] == [txp]
    assert report["partial"] == [{**txn, "unconnected": 1}]


def test_pad_bridge_verdict():
    from rea_hardware.padbridge import assess

    def drc(*nets):
        return {"violations": [], "unconnected_items": [
            {"items": [{"description": f"Pad 2 [{n}] of ED16"}]} for n in nets]}

    base = drc("RX", "RX", "GND")
    partial = assess(base, drc("RX", "GND"), "RX")
    assert partial["status"] == "partial" and len(partial["remaining"]) == 1
    assert assess(base, drc("GND"), "RX")["status"] == "complete"
    assert assess(base, drc("RX", "RX"), "RX")["status"] == "rolled back"
    assert assess(base, drc("TX", "GND"), "RX")["status"] == "rolled back"
    short = dict(drc("GND"), violations=[{"severity": "error"}])
    assert assess(base, short, "RX")["status"] == "rolled back"


def test_pair_trial_locks_chain_and_layer():
    from types import SimpleNamespace

    import pytest

    from rea_hardware.pairtrial import replacements
    from rea_hardware.routing import Track

    board = SimpleNamespace(tracks=[Track("DQS_P", "In2.Cu", 0.1, (1, 0), (0, 0), "p")])
    leg = dict(net="DQS_P", layer="In2.Cu", width=0.1, before=[[0, 0], [1, 0]],
               after=[[0, 0], [0.5, 0.5], [1, 0]])
    removed, added = replacements(board, [leg])
    assert removed == {"p"} and len(added) == 2
    for change in [dict(layer="F.Cu"), dict(width=0.2), dict(net="DQS_N"),
                   dict(after=[[0, 0], [2, 0]]), dict(after=[[0, 0], [0.4, 0.3], [1, 0]])]:
        with pytest.raises(ValueError):
            replacements(board, [dict(leg, **change)])


def test_fab_archive_checks_excellon_and_mask(tmp_path):
    import zipfile

    from rea_hardware.gates.package import _compare_plots, _plot_body

    drill = "; #@! TF.CreationDate,yesterday\n; #@! TF.FileFunction,Plated,1,2,Blind\nT1C0.100\nX2Y3"
    mask = "%TF.CreationDate,yesterday*%\n%TF.FilePolarity,Negative*%\nX10Y20D03*"
    fresh = {"via.drl": _plot_body("via.drl", drill), "top.gts": _plot_body("top.gts", mask)}
    with zipfile.ZipFile(tmp_path / "ok.zip", "w") as z:
        z.writestr("via.drl", drill.replace("yesterday", "today"))
        z.writestr("top.gts", mask.replace("yesterday", "today"))
        assert not _compare_plots(fresh, z)
    for i, wrong in enumerate([drill.replace("1,2", "1,3"), drill.replace("0.100", "0.150"),
                               drill.replace("X2", "X4")]):
        with zipfile.ZipFile(tmp_path / f"wrong{i}.zip", "w") as z:
            z.writestr("via.drl", wrong)
            z.writestr("old.drl", drill)
            z.writestr("top.gts", mask.replace("Negative", "Positive"))
            assert _compare_plots(fresh, z) == ["old.drl", "top.gts", "via.drl"]


def test_postroute_cap_offsets_are_bounded_and_keep_orientation():
    import pytest

    from rea_hardware import decap

    c = decap.Cap("C4", "+1V8", "B.Cu", 10, 7, 90, ("U1", "B3", 10, 8), 1)
    rep = decap.DecapReport(caps=[c])
    assert decap.offset_moves(rep, {"C4": [0.05, -0.1]}) == [("C4", 10.05, 6.9, 90)]
    for bad in [{"U1": [0.1, 0]}, {"C4": [0.6, 0.6]}, {"C4": [float("nan"), 0]}]:
        with pytest.raises(ValueError):
            decap.offset_moves(rep, bad)


def test_same_net_assembly_land_overlap():
    from rea_hardware.gates.package import _land_overlaps
    from rea_hardware.routing import Pad

    def pad(ref, layer, x):
        return Pad(ref, "1", "GND", x, 0, 1, 1, 0, "rect", "smd", [layer])

    pads = [pad("J1", "F.Cu", 0), pad("ANT1", "F.Cu", 0.5), pad("R1", "B.Cu", 0)]
    assert not list(_land_overlaps(pads, {"J1", "R1"}))
    hits = list(_land_overlaps(pads, {"J1", "ANT1", "R1"}))
    assert len(hits) == 1 and hits[0][3] == 0.5


def test_placement_errors_check_position_rotation_and_lcsc(monkeypatch):
    from types import SimpleNamespace

    from rea_hardware import fab
    from rea_hardware.gates.package import _placement_errors

    part = SimpleNamespace(ref="C1", mount="smd", side="bottom", fields={}, x=2, y=3, rot=-90)
    monkeypatch.setattr(fab, "_rows_for_bom", lambda b: [part])
    monkeypatch.setattr(fab, "lcsc_of", lambda fields: "C1")
    board = SimpleNamespace(outline_bbox=(1, 1, 5, 5))
    bom = [{"Designator": "C1", "LCSC Part #": "C1"}]
    row = {"Designator": "C1", "Mid X": "2.0000mm", "Mid Y": "-3.0000mm", "Layer": "Bottom", "Rotation": "270.0"}
    assert not list(_placement_errors(board, bom, [row]))
    assert list(_placement_errors(board, bom, [row], angles={"C1": 90}))
    assert not list(_placement_errors(board, bom, [dict(row, Rotation="90.0")], angles={"C1": 90}))
    assert list(_placement_errors(board, bom, [{k: v for k, v in row.items() if k != "Rotation"}]))
    relative = {**row, "Mid X": "1.0000mm", "Mid Y": "-2.0000mm"}
    assert list(_placement_errors(board, bom, [relative]))
    assert not list(_placement_errors(board, bom, [relative], profile="lioncircuits"))
    assert list(_placement_errors(board, bom, [row, row]))
    assert list(_placement_errors(board, bom, [dict(row, Rotation="90.0")]))
    assert list(_placement_errors(board, bom, [{**row, "Mid X": "1.1000mm"}]))
    assert list(_placement_errors(board, [{**bom[0], "LCSC Part #": "C2"}], [row]))


def test_pad_bridge_offset_stays_inside_source():
    from types import SimpleNamespace

    import pytest
    from shapely.geometry import box

    from rea_hardware.padbridge import landing

    pad = SimpleNamespace(x=119.23, y=104.2, geom=lambda: box(118.8975, 104.1, 119.5625, 104.3))
    assert landing(pad, None) == (119.23, 104.2)
    assert landing(pad, [119.43, 104.2]) == (119.43, 104.2)
    for xy in [(119.6, 104.2), (119.23, 104.3), (float("nan"), 104.2)]:
        with pytest.raises(ValueError, match="source land"):
            landing(pad, xy)


def test_chain_reuses_existing_tee_without_duplicate_copper():
    from types import SimpleNamespace

    from rea_hardware.pairtrial import replacements
    from rea_hardware.routing import Track

    board = SimpleNamespace(tracks=[Track("P", "F.Cu", .09, (0, 0), (2, 2), "old"),
                                    Track("P", "F.Cu", .09, (1, 1), (0, 1), "tee")])
    leg = dict(net="P", layer="F.Cu", width=.09, before=[[0, 0], [2, 2]],
               after=[[0, 0], [0, 1], [1, 1], [2, 2]])
    remove, add = replacements(board, [leg])
    assert remove == {"old"} and len(add) == 2


def test_path_trial_via_slide_only_shortens_the_selected_escape():
    from types import SimpleNamespace

    import pytest

    from rea_hardware.padbridge import slide_escape
    from rea_hardware.routing import Track, Via

    v = Via("VDD", 1, 2, .25, .15, uuid="via")
    t = Track("VDD", "F.Cu", .2, (3, 2), (1, 2), "track")
    board = SimpleNamespace(vias=[v], tracks=[t])
    slide = {"net": "VDD", "from": [1, 2], "to": [1.2, 2]}
    remove, add = slide_escape(board, slide)
    assert remove == {"via", "track"}
    assert len(add) == 2 and "(size 0.25)" in add[0] and "(width 0.2)" in add[1]
    for end in ([1, 2], [3, 2], [1, 3], [4, 2]):
        with pytest.raises(ValueError):
            slide_escape(board, dict(slide, to=end))
    board.tracks.append(Track("VDD", "In2.Cu", .2, (1, 2), (2, 2), "other"))
    with pytest.raises(ValueError, match="single attached"):
        slide_escape(board, slide)


def test_assembly_side_gate_uses_populated_board_parts():
    from types import SimpleNamespace

    from rea_hardware.gates.package import _assembly_sides

    def part(ref, side, dnp=False, attrs=()):
        return SimpleNamespace(ref=ref, side=side, dnp=dnp, pads=2, attrs=attrs, lib_id="Device:R")

    board = SimpleNamespace(footprints=[part("R1", "top"), part("R2", "bottom"), part("C1", "bottom", True),
                                        part("R3", "bottom", attrs=["exclude_from_bom"])])
    assert _assembly_sides(board, ["top"]) == ({"top": 1, "bottom": 1}, ["R2"])
    assert _assembly_sides(board, ["bottom"])[1] == ["R1"]
    assert _assembly_sides(board, ["top", "bottom"])[1] == []


@pytest.mark.parametrize("assembly,retail,expected", [
    (10, 10, "PASS"), (9, 100, "FAIL"), (100, 9, "FAIL"), (None, 100, "FAIL"), (100, None, "FAIL"),
])
def test_jlc_lcsc_stock_boards(tmp_path, monkeypatch, assembly, retail, expected):
    from rea_hardware import lcsc
    from rea_hardware.gates import GateResult, sourcing
    from rea_hardware.spec import Fab

    spec = SimpleNamespace(fab=Fab(jlc_lcsc_stock_boards=5), purchased=[])
    ctx = SimpleNamespace(spec=lambda: spec, offline=False, build=tmp_path)
    # One multi-unit package plus another identical component. Near matches never qualify.
    symbols = [SimpleNamespace(ref=r, fields={"LCSC": "C123"}, value="", lib_id="") for r in ["U1", "U1", "U2"]]
    hits = [lcsc.PartInfo("C1234", True, stock=500)]
    if assembly is not None:
        hits.append(lcsc.PartInfo("C123", True, stock=assembly))
    monkeypatch.setattr(lcsc, "search", lambda code, limit: hits)
    monkeypatch.setattr(lcsc, "_get", lambda url: {"result": {
        "productCode": "C123" if retail is not None else "C1234", "stockNumber": retail or 500}})
    result = GateResult("sourcing.bom", "sourcing", "stock")
    sourcing._lcsc_bom(ctx, result, symbols)
    assert result.status == expected
    evidence = json.loads((tmp_path / "parts.json").read_text())["C123"]
    assert (evidence["required"], evidence["jlc_stock"], evidence["lcsc_stock"]) == (10, assembly, retail)


def test_capped_drc_does_not_certify_missing_branches(monkeypatch):
    from rea_hardware import hsroute

    data = {"unconnected_items": [{"items": []}] * 499}
    nets = [{"net": n, "group": "SDIO"} for n in ("D2", "CLK", "CMD")]
    report = {"routed": nets}
    groups = [["RW4.1"], ["U60.L7"], ["U1.C5"]]
    monkeypatch.setattr(hsroute, "_uncapped_connectivity", lambda *_: {
        "board_opens": 797, "components": {"D2": groups, "CLK": [["U60.M7", "R33.1"]]}})
    hsroute._check_routed_connections(report, data, lambda _: None)
    assert report["routed"] == [nets[1]]
    assert report["partial"] == [{**nets[0], "unconnected": 2, "components": groups}]
    assert report["board_opens"] == 797
    assert report["unverified"] == [nets[2]]

    def missing(*args):
        raise RuntimeError("no pcbnew")

    monkeypatch.setattr(hsroute, "_uncapped_connectivity", missing)
    report = {"routed": nets}
    hsroute._check_routed_connections(report, data, lambda _: None)
    assert not report["routed"] and report["unverified"] == nets


def test_branch_starts_follow_emitted_copper_after_straightening():
    from rea_hardware.hsroute import Window, _branch_cells

    win = Window(None, (0, 0, 12, 12), ["F.Cu", "In2.Cu"], 0.025)
    # The search took a dogleg through (2, 1.15). The emitted run was straightened
    # and snapped to y=2.017. Starting at the old bend would strand the branch.
    segments = [{"layer": "In2.Cu", "a": (1, 2.017), "b": (4, 2.017), "w": .09},
                {"layer": "In2.Cu", "a": (4, 2.017), "b": (5, 3.017), "w": .09}]
    vias = [{"x": 1, "y": 2.017, "layers": ("F.Cu", "B.Cu")}]
    cells = set(_branch_cells(win, segments, vias))
    assert (1, *win.cell(2, 1.15)) not in cells
    assert (1, *win.cell(2, 2.017)) in cells
    assert (1, *win.cell(4.5, 2.517)) in cells
    assert (0, *win.cell(1, 2.017)) in cells
    assert (0, *win.cell(2, 2.017)) not in cells


def test_hs_route_explicit_reservation_near_an_endpoint():
    from rea_hardware.hsroute import Job, Router, Window, _enters_reservation, parse_regions

    bd = SimpleNamespace(pads=[SimpleNamespace(x=1.8, y=2.5, net="feed")])
    regions = parse_regions("4,4,2,2;")
    assert regions == [(2, 2, 4, 4)]
    for bad in ("1,2,3", "1,2,nan,3", "1,2,1,4"):
        with pytest.raises(ValueError):
            parse_regions(bad)
    router = Router.__new__(Router)
    router.bd, router.avoid, router.reserved = bd, [], regions
    win = Window(bd, (0, 0, 5, 5), ["F.Cu"], .025)
    job = Job(["feed"], .108, .09, .09)
    free = router._avoid(win, [bytes([1]) * (win.W * win.H)], job)[0]
    assert not free[100 * win.W + 100]
    assert free[100 * win.W + 72]
    track = {"a": (1, 1.95), "b": (4, 1.95), "w": .108}
    via = {"x": 1.9, "y": 3, "size": .25}
    assert _enters_reservation(bd, job.nets, regions, [track], [])
    assert _enters_reservation(bd, job.nets, regions, [], [via])
    bd.pads[0].x = 2.1
    assert not _enters_reservation(bd, job.nets, regions, [track], [via])


def test_router_reuses_only_identical_same_net_drills():
    from rea_hardware.hsroute import _new_vias
    from rea_hardware.routing import Via

    existing = [Via("wake", 131.7098, 106.6543, .38, .15)]
    via = dict(x=131.70979999, y=106.6543, size=.38, drill=.15)
    assert _new_vias(existing, "wake", [via]) == []
    assert _new_vias(existing, "other", [via, via.copy()]) == [via]
    for change in [dict(x=131.7099), dict(size=.4), dict(drill=.2), dict(layers=["F.Cu", "In1.Cu"])]:
        candidate = {**via, **change}
        assert _new_vias(existing, "wake", [candidate]) == [candidate]
    assert _new_vias([Via("wake", 131.709799, 106.6543, .38, .15)], "wake", [via]) == [via]


def test_hs_trial_timeout_discards_partial_board_and_reports_endpoints(tmp_path, monkeypatch, capsys):
    import argparse
    import json
    import subprocess
    from pathlib import Path

    import pytest
    from rea_hardware import route_trial

    src = tmp_path / "start.kicad_pcb"
    src.write_text("checkpoint")
    dest = tmp_path / "candidate"
    args = argparse.Namespace(pcb=str(src), trial_dir=str(dest), max_seconds=5, dry_run=False, no_verify=False)

    def interrupted(command, seconds):
        assert 0 < seconds <= 5
        root = Path(command[-1]).parent
        (root / "candidate").mkdir()
        (root / "candidate" / src.name).write_text("unfinished")
        (root / "before.json").write_text(json.dumps({"components": {"D": [["U.1"], ["J.2"]]}}))
        raise subprocess.TimeoutExpired(command, seconds)

    monkeypatch.setattr(route_trial, "_run", interrupted)
    assert route_trial.trial(args) == 124
    assert json.loads(capsys.readouterr().out)["before"]["components"]["D"] == [["U.1"], ["J.2"]]
    assert list(tmp_path.iterdir()) == [src] and src.read_text() == "checkpoint"
    dest.mkdir()
    with pytest.raises(SystemExit, match="new trial directory"):
        route_trial.trial(args)


def test_hs_trial_enforces_process_timeout():
    import subprocess
    import sys

    import pytest
    from rea_hardware.route_trial import _run

    with pytest.raises(subprocess.TimeoutExpired):
        _run([sys.executable, "-c", "import time; time.sleep(5)"], .05)


def test_explicit_trace_layers_also_restrict_pad_escapes_and_retries(monkeypatch):
    from rea_hardware import hsroute as hs

    router = hs.Router.__new__(hs.Router)
    router.st = hs.Settings(allowed_layers=("In7.Cu",))
    pad = SimpleNamespace(net="clk", on=lambda layer: layer == "F.Cu")
    router.bd = SimpleNamespace(copper=["F.Cu", "In2.Cu", "In7.Cu", "B.Cu"], pads=[pad], vias=[])
    monkeypatch.setattr(hs.rt, "plane_layers", lambda _: [])
    denied = router.route_net(hs.Job(["clk"], .1, .09, .09, layers=["In2.Cu"]))
    assert not denied.ok and "--layers" in denied.why

    def check_window(nets, layers):
        assert layers == ["In7.Cu"]
        raise RuntimeError("checked search layers")

    router._window = check_window
    with pytest.raises(RuntimeError, match="checked search layers"):
        router.route_net(hs.Job(["clk"], .1, .09, .09, layers=["In7.Cu", "In2.Cu"]))
    monkeypatch.setattr(hs.rt, "load", lambda _: router.bd)
    with pytest.raises(ValueError, match="In70.Cu"):
        hs.route_groups("probe.kicad_pcb", [], st=hs.Settings(allowed_layers=("In70.Cu",)))


def test_via_link_finds_ten_micron_channel_without_new_drills():
    from rea_hardware import hsroute as hs, routing as rt
    from shapely.geometry import box

    pads = [rt.Pad("U", str(i), "D", x, 2., .25, .25, 0, "circle", "smd", ["F.Cu"])
            for i, x in enumerate((1., 3.))]
    vias = [rt.Via("D", p.x, p.y, .25, .15) for p in pads]
    # Across each column of holes only the middle 10 um admit a 90 um trace.
    vias.extend(rt.Via("G", 2., y, .25, .15) for y in (1.025, 1.675, 2.325, 2.975))
    bd = rt.Board(Path("link.kicad_pcb"), ["F.Cu", "In1.Cu", "B.Cu"], pads, [], vias, [],
                  box(0, 0, 4, 4), {"min_hole_clearance": .2, "min_clearance": .09}, SimpleNamespace(planes={}))
    router = hs.Router(bd, hs.Settings(via_link=True, allowed_layers=("In1.Cu",)))
    job = hs.Job(["D"], .09, .09, .09, layers=["In1.Cu", "B.Cu"])
    result = router.route_net(job)
    assert result.ok and not result.vias and result.length == 2.
    assert all(s["layer"] == "In1.Cu" for s in result.segments)
    router.reserved = [(1.9, 0, 2.1, 4)]
    assert not router.route_net(job).ok
    router.reserved = []
    vias[0].layers = ("F.Cu", "F.Cu")
    assert not router.route_net(job).ok
    vias.pop(0)
    assert not router.route_net(job).ok


def test_hynix_lpddr4_identified_by_mpn_without_generic_value():
    from rea_hardware.gates.electrical import is_dram_part

    part = "H9HCNNN8KUMLHR-NME"
    assert is_dram_part(part)
    assert is_dram_part(f"FBGA-200 {part.lower()}")
    assert not is_dram_part(f"SoM with {part}")
    assert not is_dram_part(f"{part}X")


def test_jlc_smd_land_and_body_spacing(tmp_path):
    from rea_hardware.smd_spacing import _minimum, screen

    def part(ref, name, x, layer="F.Cu", attr="smd", rot=0, offset=0):
        return f'''(footprint "{name}" (layer "{layer}") (at {x} 5 {rot})
            (property "Reference" "{ref}") (attr {attr})
            (pad "1" smd rect (at {offset} 0) (size 0.2 0.2) (layers "{layer}")))'''

    path = tmp_path / "smd.kicad_pcb"
    path.write_text("(kicad_pcb (version 20240108)" + "".join([
        part("U6", "VQFN-10_L2.0-W2.0-P0.45-TL", 5, offset=1.4),
        part("R1", "R_0201_0603Metric", 7.4, rot=90),
        part("R2", "R_0201_0603Metric", 7.4, "B.Cu"),
        part("R3", "R_0201_0603Metric", 7.4, attr="smd dnp"),
        part("J1", "unknown", 7.4),
        part("U1", "FBGA-200_L14.5-W10.0", 20, rot=90),
        part("C1", "C_0402_1005Metric", 26.5),
    ]) + ")")
    # Body gap 1.25 mm passes but the QFN land extends another 0.5 mm.
    assert screen(path) == {"checked": 5, "unclassified": ["J1"], "pairs": [
        {"refs": ["R1", "U6"], "side": "top", "gap_mm": 0.75, "recommended_mm": 1.0}
    ]}
    assert _minimum("SOT", "0201") == 0.2
    assert _minimum("QFN", "BGA") == 1.5
    assert _minimum("BGA", "BGA") == 2.0
    assert _minimum("0603", "0201") == 0.18
    assert _minimum("1206", "1206") == 0.35


def test_trial_via_centering_keeps_bends_and_respects_scope():
    from rea_hardware import center_vias as cv
    from rea_hardware import routing as rt

    chain = [rt.Track("PAIR_P", "F.Cu", .09, (.01, 0), (1, 0), "a"),
             rt.Track("PAIR_P", "F.Cu", .09, (1, 0), (2, 1), "b")]
    vias = [rt.Via("PAIR_P", 0, .01, .25, .15), rt.Via("PAIR_P", 2, 1, .25, .15)]
    bd = SimpleNamespace(tracks=chain, vias=vias)
    assert cv.propose(bd, ["PAIR_N"], ["F.Cu"], []) == {}
    assert cv.propose(bd, ["PAIR_P"], ["B.Cu"], []) == {}
    assert cv.propose(bd, ["PAIR_P"], ["F.Cu"], [(0.5, -1, .7, 1)]) == {}
    edits = cv.propose(bd, ["PAIR_P"], ["F.Cu"], [])
    assert edits == {"a": [[0, 10000], [1010000, 10000]],
                     "b": [[1010000, 10000], [2000000, 1000000]]}
    assert chain[0].a == (.01, 0)
    assert not cv.fit(chain, [*vias, rt.Via("PAIR_P", .01, 0, .25, .15)])
    assert not cv.fit([chain[0]], [vias[0], rt.Via("PAIR_P", 1, 0, .25, .15)])
    stub = rt.Track("PAIR_P", "F.Cu", .09, (0, .01), (.01, 0), "stub")
    assert cv.fit([stub], vias) == {"stub": None}
    blind = rt.Via("PAIR_P", 0, .01, .25, .1, ("B.Cu", "In8.Cu"))
    assert not cv.propose(SimpleNamespace(tracks=chain, vias=[blind]), ["PAIR_P"], ["F.Cu"], [])


def test_via_centering_preserves_short_escape_inside_annulus():
    from rea_hardware import center_vias as cv
    from rea_hardware import routing as rt

    via = rt.Via("VCC", 0, 0, .25, .15)
    branch = [
        rt.Track("VCC", "In2.Cu", .12, (0, 0), (0, .04), "escape"),
        rt.Track("VCC", "In2.Cu", .12, (0, .04), (2.05, 2.09), "diagonal"),
        rt.Track("VCC", "In2.Cu", .12, (2.05, 2.09), (2.05, 4.76), "tail"),
    ]
    # The 40 um leg sets the clearance of the diagonal to a neighboring drill.
    for chain in (branch, branch[::-1]):
        assert cv.fit(chain, [via]) == {}
        assert cv.fit(chain, [via, rt.Via("VCC", 2.05, 4.77, .25, .15)]) == {
            "tail": [[2050000, 2090000], [2050000, 4770000]]
        }
    assert cv.fit(branch[:1], [via]) == {"escape": None}


def test_blocked_link_reports_pad_numbers_on_both_islands_without_guessing_a_cause():
    from rea_hardware import hsroute as hs, routing as rt

    pads = [rt.Pad(ref, pin, "D", x, 10, .3, .3, 0, "circle", "smd", ["F.Cu"])
            for ref, pin, x in [("R45", "1", 10), ("U4", "3", 20), ("J2", "A6", 22)]]
    bd = _rt_board(pads, [rt.Track("D", "F.Cu", .1, (20, 10), (22, 10))])
    start, target = hs.island_terminals(bd, "D", ["F.Cu"])
    assert target.ref == "U4#1"  # openfix uses the original component reference
    message = hs._blocked_link([start], target, {"start": 12, "goal": 500})
    assert "R45.1 to J2.A6, U4.3" in message and "12 vs 500" in message
    assert "U4#1" not in message and "walled" not in message
    via = hs.Terminal("island2", [("F.Cu", 3., 4.)], (3., 4.))
    assert "island2 at (3.000, 4.000)" in hs._blocked_link([target], via, {"start": 1, "goal": 1})


def test_route_single_access_first_without_reordering_trees_and_escapes():
    from rea_hardware import hsroute as hs

    ball = hs.Terminal("U1", [("F.Cu", 3., 4.)], (3., 4.))
    header = hs.Terminal("J1", [(l, 8., 4.) for l in ("F.Cu", "B.Cu")], (8., 4.))
    terms = [header, ball]
    assert hs._ordered(terms, narrow_first=True) == [ball, header]
    assert hs._ordered(terms) == terms == [header, ball]
    assert hs._ordered(terms[::-1], narrow_first=True) == [ball, header]
    extra = hs.Terminal("R1", [("B.Cu", 7., 4.)], (7., 4.))
    assert hs._ordered(terms + [extra], narrow_first=True) == hs._ordered(terms + [extra])
    header.points.append(("F.Cu", 9., 4.))
    assert hs._ordered(terms, narrow_first=True) == terms


def test_spacing_numeric_qfn_prefix():
    from rea_hardware.smd_spacing import _package

    assert _package("lcsc:X2QFN-12_L1.6-W1.6-P0.40-TL") == ("QFN", 1.6, 1.6)
    assert _package("X2QFN-12") is None
    assert _package("X2QFNSTYLE-12_L1.6-W1.6") is None


def test_mating_polygons_use_each_board_position_and_local_library_coordinates(tmp_path):
    from rea_hardware import connectors as C
    from rea_hardware import sexpr as sx

    pcb = tmp_path / "pair.kicad_pcb"
    first = _PH_MOD.format(at="(at 20 40 180)")
    second = _PH_MOD.format(at="(at 55 60 90)").replace("J_BAT1", "J_BAT2")
    pcb.write_text(f"(kicad_pcb {first} {second})")
    lib = tmp_path / "lcsc.pretty"
    lib.mkdir()
    mod = lib / "CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN.kicad_mod"
    mod.write_text(_PH_MOD.format(at=""))

    def points(fp):
        zone, = sx.children(fp, "zone")
        pts = sx.child(sx.child(zone, "polygon"), "pts")
        return [(float(p[1]), float(p[2])) for p in sx.children(pts, "xy")]

    for _ in range(2):
        matings = [C.resolve(fp)[0] for fp in sx.children(sx.load(pcb), "footprint")]
        assert C.write_zones(pcb, matings, [lib]) == 2
        a, b = sx.children(sx.load(pcb), "footprint")
        local = points(sx.load(mod))
        assert local == matings[0].zone_local
        assert points(a) == [(round(20-x, 6), round(40-y, 6)) for x, y in local]
        assert points(b) == [(round(55+y, 6), round(60-x, 6)) for x, y in local]


def test_assembly_guide_distinguishes_allowed_and_populated_sides(tmp_path):
    from rea_hardware.assembly_guide import _placement_summary

    cpl = tmp_path / "review-cpl.csv"
    allowed = ["top", "bottom"]
    assert "missing" in _placement_summary(cpl, allowed)
    for rows in ("", "U1,Top\nU2,\n", "U1,Top\nU2,Side\n"):
        cpl.write_text("Designator,Layer\n" + rows)
        assert "Review required" in _placement_summary(cpl, allowed)
    cpl.write_text("Designator,Layer\n" + "".join(f"R{i},Top\n" for i in range(195)))
    assert _placement_summary(cpl, allowed) == "Assemble on top. 195 placements on top, 0 on the bottom."
    cpl.write_text("Designator,Layer\nU1, bottom \n")
    assert "Assemble on bottom." in _placement_summary(cpl, allowed)
    assert "Review required" in _placement_summary(cpl, ["top"])
    cpl.write_text("Designator,Layer\nU1,Bottom\nR1,Top\n")
    assert "Assemble on top and bottom." in _placement_summary(cpl, allowed)


def test_cc_only_port_does_not_supply_or_require_pd_negotiation(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from rea_hardware.gates import GateResult, NotApplicable, electrical

    parts = [SimpleNamespace(ref="U7", value="TUSB320LAIRWBR", lib_id="X2QFN", fields={})]
    monkeypatch.setattr(electrical.kicad, "load_board", lambda _: SimpleNamespace(footprints=parts))
    monkeypatch.setattr(electrical, "per_board", lambda c, r, fn: fn(r, "main", SimpleNamespace(pcb=""), None, 10))
    result = GateResult("board.pd_autonomous", "electrical", "PD")
    with pytest.raises(NotApplicable, match="no USB-PD"):
        electrical.pd_autonomous_gate(None, result)
    assert result.metrics == {"host_driven": [], "autonomous": []}
    parts.append(SimpleNamespace(ref="U8", value="FUSB302B", lib_id="QFN", fields={}))
    electrical.pd_autonomous_gate(None, result)
    assert result.status == "FAIL"
    assert result.metrics == {"host_driven": ["main:U8"], "autonomous": []}


def test_v216_decoupling_counts_copper_terminals_with_separate_paste():
    from rea_hardware import decap
    from rea_hardware import routing as rt

    pads = _bga(net=lambda i, j: "+1V8" if (i, j) == (5, 5) else "GND")
    for ref, x in [("C1", 13.5), ("C2", 30), ("C3", 40)]:
        for num, net, offset in [("1", "+1V8", 0), ("2", "GND", 1)]:
            pads.append(rt.Pad(ref, num, net, x + offset, 14, .5, .6, 0, "rect", "smd", ["F.Cu", "F.Mask"]))
            pads.append(rt.Pad(ref, "", "", x + offset, 14, .4, .5, 0, "rect", "smd", ["F.Paste"]))
    pads.append(rt.Pad("C3", "3", "GND", 41, 15, .5, .6, 0, "rect", "smd", ["F.Cu"]))
    board = _rt_board(pads)
    report = decap.audit(board)
    assert {c.ref for c in report.caps} == {"C1", "C2"}
    assert [c.ref for c in report.far] == ["C2"]
    assert len(decap.pad_vias(board, report)) == 4


def test_v217_critical_warnings_and_stale_or_nonpositive_evidence_fail(tmp_path):
    import json

    from rea_hardware.gates import GateResult, critical, ddr

    assert ddr._DDR_SUPPLY.match("+1V1_VCC_DRAM")
    assert not ddr._DDR_SUPPLY.match("DDR_DQ1")
    result = GateResult("critical", "electrical", "strict")
    spacing = GateResult("spacing", "electrical", "spacing")
    spacing.warn("Unclassified part", "Q1")
    critical._strict(result, spacing)
    assert not result.ok and result.findings[0].where == "Q1"
    (tmp_path / "rea").mkdir()
    for digest, values in (("old", [1]), ("current", []), ("current", [0]), ("current", [1, -1]),
                           ("current", [float("nan")]), ("current", [1])):
        result = GateResult("critical", "electrical", "strict")
        data = {"inputs_sha256": digest, "cases": {"usb": {"margins": values}}}
        (tmp_path / "rea/margins.json").write_text(json.dumps(data))
        critical._evidence(result, tmp_path, ["usb"], "current")
        assert not result.ok  # even positive numbers need a matching report


def test_v217_usb_checks_each_orientation_and_far_protection_pad(monkeypatch):
    from types import SimpleNamespace

    from rea_hardware import routing_metrics
    from rea_hardware.gates import GateResult, critical

    port = critical.Port(controller="U", connector="J", protector="D", nets=["DP", "DM"],
                         contacts=[["A6", "A7"], ["B6", "B7"]], skew_mm=.25, skew_ps=2,
                         branch_mm=2, min_coupling=.5)
    legs = [{"A6": dict(mm=4, ps=24, branches_mm={"1": .1, "6": 3}),
             "B6": dict(mm=5, ps=30, branches_mm={"1": .1})},
            {"A7": dict(mm=4, ps=24, branches_mm={"3": .1}),
             "B7": dict(mm=4, ps=24, branches_mm={"3": .1})}]
    monkeypatch.setattr(critical, "_leg", lambda b, p, i: legs[i])
    monkeypatch.setattr(routing_metrics, "spacing", lambda *a: {"DP": {"share_mate_3w": .9},
                                                              "DM": {"share_mate_3w": .4}})
    result = GateResult("usb", "electrical", "USB")
    critical.check_port(result, None, SimpleNamespace(pads=[]), port)
    assert not result.ok
    assert [f.where for f in result.findings] == ["DP/DM", "J.A6/A7", "J.B6/B7", "J.B6/B7"]


def test_v217_usb_endpoint_identity_and_missing_protection_are_blocking(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from rea_hardware.gates import critical, ddr

    port = critical.Port(controller="U", connector="J", protector="D", nets=["DP", "DM"],
                         contacts=[["A6", "A7"]], skew_mm=.25, skew_ps=2,
                         branch_mm=2, min_coupling=.5)
    board = SimpleNamespace(pads=[ddr.Pad("DP", (x, 0), {"F.Cu"}, .1, ref, False, number)
                                  for x, ref, number in [(0, "U", "1"), (4, "J", "A6"), (6, "D", "2")]])
    monkeypatch.setattr(critical, "_paths", lambda b, n, p: {
        q.xy: (abs(q.xy[0] - p.xy[0]), 0) for q in b.pads if q != p})
    assert critical._leg(board, port, 0)["A6"]["branches_mm"] == {"2": 2}
    board.pads.pop()
    with pytest.raises(ValueError, match="protection"):
        critical._leg(board, port, 0)


def test_v218_ddr_path_ignores_only_confirmed_shunt_resistors():
    from rea_hardware import hispeed
    from rea_hardware.gates import ddr

    st = hispeed.Stack(copper=["F.Cu", "B.Cu"], gaps=[(1.0, 4.0)],
                       cu_t={"F.Cu": .035, "B.Cu": .035})
    net = "DDR_ODT1"
    segs = [hispeed.Seg(net, "F.Cu", .1, (0, 0), (10, 0), 10),
            hispeed.Seg(net, "F.Cu", .1, (3, 0), (3, 6), 6)]
    pads = [ddr.Pad(net, (0, 0), {"F.Cu"}, .1, "U1"),
            ddr.Pad(net, (10, 0), {"F.Cu"}, .1, "UD1", True),
            ddr.Pad(net, (3, 6), {"F.Cu"}, .1, "RD2"),
            ddr.Pad("+1V1_VCC_DRAM", (4, 6), {"F.Cu"}, .1, "RD2")]
    board = ddr.BoardDDR(segs, st, [], pads, [], [net], dram_nets={net})
    assert ddr.measure(board, net).track_mm == 16
    assert ddr.measure(board, net).mm == pytest.approx(10)
    pads[-1].net = "GND"
    assert ddr.paths(board, net)[(10, 0)][0] == pytest.approx(10)
    pads[-1].net = "SERIES"
    assert not ddr.paths(board, net)
    pads[-1].net = "GND"
    pads[2].ref = "U2"
    assert not ddr.paths(board, net)


def test_v219_decoupling_via_must_touch_refilled_rail_on_its_span():
    from shapely.geometry import box

    from rea_hardware import decap
    from rea_hardware import routing as rt

    pad = rt.Pad("C1", "1", "+1V1", 10, 10, 0.5, 0.5, 0, "rect", "smd", ["F.Cu"])
    via = rt.Via("+1V1", 10, 10, 0.25, 0.15, ("F.Cu", "In1.Cu"))
    board = _rt_board([pad], [], [via])
    board.zones = [("In1.Cu", "+1V1", box(5, 5, 15, 15), "")]
    rep = decap.DecapReport(caps=[decap.Cap("C1", "+1V1", "F", 10, 10, 0, ("U1", "A1", 11, 10), 1)])
    fills = [("In1.Cu", "+1V1", box(11, 11, 15, 15), ""),
             ("In2.Cu", "+1V1", box(5, 5, 15, 15), ""),
             ("In1.Cu", "GND", box(5, 5, 15, 15), "")]
    for sample in [[], fills]:
        assert decap.pad_vias(board, rep, fills=sample) == [("C1", "+1V1", None)]
    fills.append(("In1.Cu", "+1V1", box(10.1, 9, 12, 11), ""))
    assert not decap.pad_vias(board, rep, fills=fills)
    board.zones = []  # Routed rail uses the same-net via proximity screen.
    assert not decap.pad_vias(board, rep, fills=[])
    via.layers = ("In2.Cu", "B.Cu")
    assert decap.pad_vias(board, rep, fills=[]) == [("C1", "+1V1", None)]


def test_prototype_is_independent_and_cannot_clear_production(tmp_path):
    import hashlib
    import json

    from rea_hardware.gates import GateResult, critical

    d = tmp_path / "rea" / "evidence"
    d.mkdir(parents=True)
    records = {}
    for case in critical.PROTOTYPE_CASES:
        data = case.encode()
        (d / (case + ".md")).write_bytes(data)
        records[case] = dict(accepted=True, reviewer="reviewer", sha256=hashlib.sha256(data).hexdigest())
    (d.parent / "prototype.json").write_text(json.dumps(dict(inputs_sha256="abc", cases=records)))

    def result():
        return GateResult("test", "electrical", "test")

    r = result()
    critical._prototype(r, tmp_path, "abc")
    assert r.status == "PASS"
    critical._evidence(r, tmp_path, ["read"], "abc")
    assert r.status == "FAIL"
    critical._prototype(r, tmp_path, "abc")
    assert r.status == "FAIL"
    stale = result()
    critical._prototype(stale, tmp_path, "def")
    assert stale.status == "FAIL"
    (d / "pinout.md").write_text("changed")
    altered = result()
    critical._prototype(altered, tmp_path, "abc")
    assert altered.status == "FAIL" and altered.findings[0].where == "pinout"


def test_h616_screen_uses_edge_spacing_and_excludes_mate():
    from types import SimpleNamespace

    from rea_hardware.gates import GateResult, critical

    def trace(n, y):
        return SimpleNamespace(net=n, layer="F.Cu", a=(0, y), b=(5, y), w=0.1)

    b = SimpleNamespace(tracks=[trace("DDR_DQS0_P", 0), trace("DDR_DQS0_N", -0.2),
                                trace("DDR_DQ0", 0.4), trace("DDR_DQ1", 0.7)],
                        vias=[SimpleNamespace(net="USB0_DP")] * 3)
    r = GateResult("test", "electrical", "test")
    critical._h616(r, b, ["USB0_DP"])
    assert r.metrics["h616"]["track_neighbors"] == {"DDR_DQS0_P": ["DDR_DQ0"]}
    assert len(r.findings) == 2 and r.status == "FAIL"


def test_v221_rotated_memory_and_through_hole_header():
    from rea_hardware.gates import GateResult, critical
    from rea_hardware.kicad import Footprint

    ram = Footprint("UD1", "RAM", "donor", 158.98326, 106.535601, -90, "F.Cu", {"LCSC": "C1"})
    header = Footprint("J", "header", "tht", 148.5, 116.49, 180, "F.Cu", {"LCSC": "C2"})
    dims = {"UD1": critical.Body(lcsc="C1", size_mm=(15, 10), source="drawing"),
            "J": critical.Body(lcsc="C2", size_mm=(50.81, 5), source="STEP")}

    def check():
        r = GateResult("test", "electrical", "test")
        critical._packages(r, [ram, header], dims)
        return r

    assert check().metrics["packages"]["overlaps"][0]["area_mm2"] == 0.45601
    ram.y -= .25
    assert check().status == "PASS"
    ram.fields["LCSC Part"] = "C3"
    assert check().status == "FAIL"
    ram.fields.clear()
    assert check().status == "FAIL"


def test_v222_selected_memory_footprint_overrides_donor_size(monkeypatch):
    from types import SimpleNamespace

    from rea_hardware import smd_spacing as spacing
    from rea_hardware.kicad import Footprint
    from rea_hardware.routing import Pad

    parts = [Footprint("UD1", "RAM", "FBGA-200_L14.5-W10.0_", 0, 0, -90, "F.Cu"),
             Footprint("C1", "C", "C_0201", 0, 8.5, 0, "F.Cu")]
    pads = [Pad(f.ref, "1", "GND", f.x, f.y, .2, .2, 0, "rect", "smd", ["F.Cu"]) for f in parts]
    monkeypatch.setattr(spacing.routing, "load", lambda _: SimpleNamespace(pads=pads))
    monkeypatch.setattr(spacing.kicad, "load_board", lambda _: SimpleNamespace(footprints=parts))
    assert not spacing.screen(None)["pairs"]
    assert spacing.screen(None, sizes={"UD1": (15, 10)})["pairs"][0]["gap_mm"] == .85


def test_v223_body_gap_after_nominal_overlap_clears():
    from rea_hardware.gates import GateResult, critical
    from rea_hardware.kicad import Footprint

    dims = {"UD1": critical.Body(lcsc="C1", size_mm=(15, 10), source="drawing", minimum_gap_mm=.2),
            "J": critical.Body(lcsc="C2", size_mm=(50.81, 5), source="STEP")}

    def check(y, side="F.Cu"):
        r = GateResult("test", "electrical", "test")
        critical._packages(r, [
            Footprint("UD1", "RAM", "BGA", 158.98326, y, -90, "F.Cu", {"LCSC": "C1"}),
            Footprint("J", "header", "tht", 148.5, 116.49, 180, side, {"LCSC": "C2"}),
        ], dims)
        return r

    result = check(106.430601)
    assert result.status == "FAIL" and not result.metrics["packages"]["overlaps"]
    assert result.metrics["packages"]["gaps"][0]["gap_mm"] == .059399
    assert check(106.29).status == "PASS"
    assert check(106.49).status == "FAIL"
    assert check(106.49, "B.Cu").status == "PASS"
    assert len(check(106.535601).findings) == 1


def test_jlc_supplier_pad_angles_reject_wrong_pins_and_stale_parts(tmp_path):
    import json
    from types import SimpleNamespace
    import pytest
    from rea_hardware.fab import jlc_rotations

    f = SimpleNamespace(ref="ED20", side="top", fields={"LCSC": "C970028"}, lib_id="local:dfn",
                        x=20, y=10, pads=2, pad_xy={"1": (20, 9.8), "2": (20, 10.2)})
    (tmp_path / "rea").mkdir()
    path = tmp_path / "rea" / "test.jlc-pads.json"
    assert jlc_rotations(tmp_path, "test", [f]) == {}
    item = dict(source="supplier", refs=["ED20"], lcsc="C970028", footprint=f.lib_id,
                pads={"1": [-.2, 0], "2": [.2, 0]})
    path.write_text(json.dumps({"diode": item}))
    assert jlc_rotations(tmp_path, "test", [f]) == {"ED20": 270}
    f.pad_xy = {"1": (20, 10.2), "2": (20, 9.8)}
    assert jlc_rotations(tmp_path, "test", [f]) == {"ED20": 90}
    f.pad_xy["1"] = (20.025, 10.2)
    assert jlc_rotations(tmp_path, "test", [f]) == {"ED20": 90}
    f.pad_xy["1"] = (20.025001, 10.2)
    with pytest.raises(ValueError, match="no unique"):
        jlc_rotations(tmp_path, "test", [f])
    f.pad_xy["1"] = (20, 10.3)
    with pytest.raises(ValueError, match="no unique"):
        jlc_rotations(tmp_path, "test", [f])
    f.fields["LCSC"] = "C1"
    with pytest.raises(ValueError, match="stale"):
        jlc_rotations(tmp_path, "test", [f])


def test_hdi_profile_geometry():
    from types import SimpleNamespace as NS
    from shapely import Point
    from rea_hardware.gates import GateResult, hdi
    profile = hdi.Profile(stack="JLCH10161HN1-1078", front_bgas={"IC": 1})
    gaps = [.0784, .25, .0708, .25, .0708, .25, .0708, .25, .0784]
    pad = NS(kind="smd", ref="IC", num="A1", net="P", x=0, y=0, w=.25, shape="circle",
             on=lambda layer: True, geom=lambda: Point(0, 0).buffer(.125))
    via = NS(net="P", layers=("F.Cu", "B.Cu"), size=.25, drill=.15, x=0, y=0, uuid="v")
    track = NS(layer="F.Cu", a=(-1, .26), b=(1, .26), w=.09, net="Q")
    stack = NS(cu_t=dict(enumerate([.035] + [.0152]*8 + [.035])), gaps=list(zip(gaps, [4]*9)))
    b = NS(copper=range(10), stack=stack, pads=[pad], vias=[via], tracks=[track])
    def check():
        res = GateResult("hdi", "electrical", "test")
        hdi.screen(b, profile, res)
        return res
    assert check().metrics["bga_trace_gap_mm"] == {"IC.A1": .09}
    assert len(check().findings) == 2
    track.net = "P"
    via.size = .30
    assert not check().findings
    pad.w = .30
    via.size = .25
    assert check().metrics["host_land_support"] == [["v", ["IC.A1"]]]
    # Check an in-range laser. Wrong layers and out-of-range holes
    # short-circuit the comparison against the dielectric thickness.
    from shapely import box
    b.outline = box(-2,-2,2,2)
    via.layers = ("F.Cu", "In1.Cu")
    via.drill = .1
    assert not check().findings
    for diameter in (.075, .0784):
        via.drill = diameter
        assert any("drill profile" in f.message for f in check().findings)
    via.drill = .15
    stack.gaps[1] = (.075, 4)
    via.layers = ("F.Cu", "In2.Cu")
    assert len(check().findings) == 2
    profile.stack = "JLCH101611N1-1078D"
    stack.gaps = [(g, 4) for g in [.071, .1, .246, .1, .246, .1, .246, .1, .071]]
    stack.cu_t = dict(enumerate([.035] + [.03]*8 + [.035]))
    via.layers = ("F.Cu", "B.Cu")
    assert not check().findings


def test_blind_hole_limits():
    from types import SimpleNamespace as NS
    from shapely import box
    from rea_hardware.gates import GateResult, hdi
    def hole(x, net):
        return NS(net=net, layers=("F.Cu", "In1.Cu"), x=x, y=1, uuid=str(x), drill=.1)
    b = NS(outline=box(0, 0, 5, 5), vias=[hole(.4, "P"), hole(.63, "P"), hole(.97, "Q")])
    r = GateResult("hdi", "electrical", "test")
    hdi._blind_clearance(b, r)
    assert not r.findings
    assert r.metrics["blind_clearance_mm"] == {"edge": .35, "same_net": .13, "different_net": .24}
    b.vias[0].x -= .01
    b.vias[2].x -= .01
    hdi._blind_clearance(b, r)
    assert len(r.findings) == 2


def test_release_checklist_evidence_and_stages(tmp_path):
    import json
    from rea_hardware.gates import GateResult, checklist
    folder = tmp_path / "rea/reviews"
    folder.mkdir(parents=True)
    path = folder.parent / "checklist.json"
    items = [dict(id=f"01.0{i}", title="Audit", criteria="Inspect", evidence="Report", stage=stage)
             for i, stage in enumerate(("design", "approval", "physical"), 1)]
    path.write_text(json.dumps(items))
    def run(prod=False, expected=None):
        res = GateResult("test", "electrical", "test")
        checklist.check(tmp_path, res, expected or checklist.digest(path), prod)
        return res
    assert len(run().findings) == 1
    assert len(run(True).findings) == 3
    proof = folder / "01.01.md"
    proof.write_text("Revision inspection")
    record = dict(id="01.01", reviewer="test", date="2026-12-18", accepted=True,
                  inputs_sha256=checklist.fingerprint(tmp_path), sha256=checklist.digest(proof))
    (folder / "01.01.json").write_text(json.dumps(record))
    assert not run().findings
    assert len(run(True).findings) == 2
    proof.write_text("tampered")
    assert run().findings
    proof.write_text("Revision inspection")
    (tmp_path / "hardware").mkdir()
    (tmp_path / "hardware/a.kicad_sym").write_text("changed")
    assert run().metrics["checklist"]["items"]["01.01"] == "stale"
    old = checklist.digest(path)
    path.write_text(json.dumps(items[:1]))
    assert run(expected=old).findings
    path.write_text(json.dumps(items + items))
    assert run().findings


def test_jlc_hdi_slots(tmp_path):
    from rea_hardware import routing
    from rea_hardware.gates import GateResult, hdi
    pcb = tmp_path / "slots.kicad_pcb"
    pcb.write_text('''(kicad_pcb (footprint "J" (at 5 6) (layer "F.Cu") (property "Reference" "J1")
        (pad "1" thru_hole oval (at 0 0) (size 1 2) (drill oval 0.8 1.5) (layers "*.Cu"))
        (pad "2" thru_hole oval (at 2 0) (size 2 1) (drill oval 1.3 0.65) (layers "*.Cu"))
        (pad "3" np_thru_hole oval (at 4 0) (size 1 1.2) (drill oval 1 1.2) (layers "*.Cu"))
        (pad "4" thru_hole oval (at 6 0) (size 1 2) (drill 0.7) (layers "*.Cu"))
        (pad "5" thru_hole oval (at 8 0) (size 1 2) (drill oval 0.3 1.5) (layers "*.Cu"))))''')
    r = GateResult("hdi", "electrical", "test")
    hdi._plated_slots(routing.load(pcb), r)
    assert len(r.metrics["plated_slots"]) == 3
    assert [f.where for f in r.findings] == ["J1.1", "J1.5"]


def test_dc_load_line_distinguishes_sensitivity_and_required():
    from types import SimpleNamespace
    import pytest
    from rea_hardware.gates.loadline import Supply, check, solve

    s = Supply(source_V=5, source_A=3, limit_A=2.5, limit_tolerance=.10,
               resistor_tolerance=.01, external_A=.55, bus_floor_V=4.75,
               cases=[dict(name="target", role="required", useful_W=3, efficiency=.8, path_ohm=.15),
                      dict(name="stress", role="sensitivity", useful_W=7, efficiency=.8, path_ohm=.25)])
    errors, notes = [], []
    r = SimpleNamespace(metrics={}, error=lambda m,n: errors.append(n), info=lambda m,n: notes.append(n))
    check(s, r)
    assert errors == [] and notes == ["stress"]
    row = r.metrics["load_line"][1]
    assert row["input_A"] == pytest.approx(2.556, abs=.001)
    assert row["conservative_limit_A"] == pytest.approx(2.25/1.01)
    s.cases[0].path_ohm = .25
    check(s, r)
    assert errors == ["target"] and r.metrics["load_line"][0]["current_margin_A"] > 0
    s.cases[0].path_ohm = 10
    assert not solve(s, s.cases[0])["passed"]
    s.cases[0].role = "sensitivity"
    with pytest.raises(ValueError):
        check(s, r)


def test_hdi_drill_crosses_from_either_side(tmp_path):
    from shapely import STRtree
    from rea_hardware import routing
    from rea_hardware.gates import GateResult, hdi
    pcb = tmp_path / "edge.kicad_pcb"
    pcb.write_text('''(kicad_pcb (footprint "C" (at 0 0) (layer "F.Cu") (property "Reference" "C5")
        (pad "1" smd roundrect (at 0 0 90) (size 0.825 0.95) (layers "F.Cu") (roundrect_rratio 0.25))))''')
    b = routing.load(pcb)
    p, = b.pads
    assert p.corner_ratio == .25
    b.vias = [routing.Via("V", 0, y, .25, .15, ("F.Cu","B.Cu"), str(i))
              for i, y in enumerate([.35, .31, .44, .4875, .3375])]
    assert hdi._inside(p, routing.Via("V", .46, .4, .25, .15, ("F.Cu","B.Cu"), "v")) < 0
    r = GateResult("hdi", "electrical", "test")
    hdi.drill_edges(b, [p], STRtree([p.geom()]), r)
    rows = r.metrics["drill_edge_crossings"]
    assert [(v["center_inside"], v["crossing_mm"]) for v in rows] == [(True,.0125),(False,.0475)]
    assert len(r.findings) == 1


def test_centered_package_tolerances_preserve_nominal_and_screen_each_local_axis():
    from rea_hardware.gates import GateResult, critical
    from rea_hardware.kicad import Footprint

    soc = critical.Body(lcsc="C1", size_mm=(14, 12), max_size_mm=(14.1, 12.1), source="SoC")
    crystal = critical.Body(lcsc="C2", size_mm=(2, 1.6), max_size_mm=(2.1, 1.7),
                            source="Crystal", minimum_gap_mm=.2)
    for bad in [(13.9, 12), (14.1, 11.9), (14.1, math.inf), (14.1, math.nan)]:
        with pytest.raises(ValueError):
            critical.Body(lcsc="C1", size_mm=soc.size_mm, max_size_mm=bad, source="SoC")

    def check(dx, part=crystal, side="F.Cu"):
        r = GateResult("test", "electrical", "test")
        critical._packages(r, [
            Footprint("U1", "chip", "BGA", 0, 0, -90, "F.Cu", {"LCSC": "C1"}),
            Footprint("X", "crystal", "SMD", dx, 0, 90, side, {"LCSC": "C2"}),
        ], {"U1": soc, "X": part})
        return r

    r = check(7.01443)
    assert r.status == "FAIL" and r.findings[0].message.startswith("[heuristic]")
    row, = r.metrics["packages"]["gaps"]
    assert row["gap_mm"] == .21443 and row["screened_gap_mm"] == .11443
    assert row["max_size_refs"] == ["U1", "X"]
    assert check(7.1).status == "PASS"
    assert check(6.8, side="B.Cu").status == "PASS"
    one = check(7.01443, crystal.model_copy(update={"max_size_mm": None}))
    row, = one.metrics["packages"]["gaps"]
    assert row["screened_gap_mm"] == .16443 and row["max_size_refs"] == ["U1"]
    overlap = check(6.85, crystal.model_copy(update={"minimum_gap_mm": 0}))
    assert overlap.status == "FAIL" and not overlap.metrics["packages"]["overlaps"]
    assert overlap.metrics["packages"]["gaps"][0]["screened_overlap_mm2"] == .105
    r = check(6.79)
    assert len(r.findings) == 1 and r.findings[0].message.startswith("[defect]")


def test_escape_fit_follows_mitre_and_keeps_off_centre_usb_t():
    """The far side of a 20 um diagonal lies within its neighbour's round end cap."""
    from rea_hardware import hispeed
    from rea_hardware.gates import ddr

    b = _ti_board()
    net, layer = "D", "In2.Cu"
    points = [(0, 0), (1, 0), (1.014, .014), (1.014, 1.)]
    b.segs = [hispeed.Seg(net, layer, .09, a, z, math.dist(a, z))
              for a, z in zip(points, points[1:], strict=False)]
    b.pads = [ddr.Pad(net, xy, {layer}, .1, ref, dram, pin)
              for ref, pin, xy, dram in [("U1", "1", points[0], False), ("J1", "A", points[-1], True)]]
    routes = {}
    distances = ddr.paths(b, net, traces=routes)
    assert distances[points[-1]][0] == pytest.approx(1.986+.014*math.sqrt(2))
    assert len(routes["J1.A"][2]) == 3
    b.segs.append(hispeed.Seg(net, layer, .09, (.5, .009), (.5, 1), .991))
    b.pads.append(ddr.Pad(net, (.5, 1), {layer}, .1, "J1", True, "B"))
    assert (.5, 1) in ddr.paths(b, net)


def test_escape_fit_requires_each_clock_receiver_and_checks_each_path():
    from rea_hardware import escape_fit as ef
    from rea_hardware.gates import ddr

    b = _ti_board(ck_len=12)
    for net, y, i in [("DDR_CK_P", 3, 8), ("DDR_CK_N", 3.21, 9)]:
        far, = (p for p in b.pads if p.dram and p.net == net)
        far.number = f"P{i}"
        b.pads.append(ddr.Pad(net, (4., y), {"In2.Cu"}, .1, "UD1", True, f"J{i}"))
        # Add a centreline node at each near load.
        seg, = (s for s in b.segs if s.net == net)
        b.segs.remove(seg)
        b.segs.extend([type(seg)(net, seg.layer, .09, seg.a, (4., y), 4.),
                       type(seg)(net, seg.layer, .09, (4., y), seg.b, 8.)])
    cfg = ef.Plan(region_mm=(-1,-1,13,4), moves_mm={"UD1": (0, .1)}, copper_gap_mm=.1, hole_gap_mm=.25,
                  pairs=[("DDR_CK_P","DDR_CK_N")], max_skew_mm=.2)
    for invalid in [[], [("UD1.P8","UD1.P9")], [("UD1.P8","UD1.P9"), ("UD1.J8","UD1.P9")]]:
        cfg.loads = {"DDR_CK_P": invalid}
        with pytest.raises(ValueError, match="Match every receiver"):
            list(ef._pair_map(b, cfg))
    cfg.loads = {"DDR_CK_P": [("UD1.J8","UD1.J9"), ("UD1.P8","UD1.P9")]}
    assert [row[1][0] for row in ef._pair_map(b, cfg)] == [4,12]
    old = {"pins_ps": {"near": {"skew": .003, "skew_mm": .001}, "far": {"skew": .001, "skew_mm": .002}},
           "pairs": {}}
    new = copy.deepcopy(old)
    new["pins_ps"]["near"].update(skew=.02676, skew_mm=.201)
    assert set(ef._regressions(old, new, cfg)) == {"near", "near path length"}


def test_escape_fit_translates_only_free_nodes_and_explains_conflicts(tmp_path):
    from rea_hardware import escape_fit as ef
    from rea_hardware import routing as rt

    pcb = tmp_path / "b.kicad_pcb"
    raw = """(kicad_pcb
        (footprint "C" (at 0 0) (property "Reference" "C1")
          (pad "1" smd circle (at 0 0) (size 0.45 0.45) (layers "F.Cu") (net "A")))
        (segment (start 0 0) (end 3 0) (width 0.1) (layer "F.Cu") (net "A") (uuid "t")))"""
    pcb.write_text(raw)
    cfg = ef.Plan(region_mm=(-1,-1,1,1), moves_mm={"C1": (.1,0)}, copper_gap_mm=.1, hole_gap_mm=.25)
    board = rt.load(pcb)
    result = ef._plan(board, cfg, 5.)
    assert result["status"] == "proposed"
    assert result["motion_nm"] == [["C1", [100000,0]], [(0.,0.), [100000,0]]]
    assert pcb.read_text() == raw
    with pytest.raises(ValueError, match="clearance"):
        ef._plan(board, cfg.model_copy(update={"copper_gap_mm": .09}), 5.)
    for lock in [{"lock_uuids": {"t"}}, {"layers": {"B.Cu"}}]:
        failure = ef._plan(board, cfg.model_copy(update=lock), 5.)
        assert failure["status"] == "blocked" and "motion_nm" not in failure
        assert failure["conflicts"][0]["constraint"] == "C1 / A"
    pcb.write_text(raw.replace('(at 0 0) (property', '(locked yes) (at 0 0) (property'))
    with pytest.raises(ValueError, match="locked"):
        ef._plan(rt.load(pcb), cfg, 5.)


def test_escape_fit_time_limit_is_global_and_preserves_source(tmp_path, capsys):
    from rea_hardware import fit_trial

    source = tmp_path / "board"
    source.mkdir()
    pcb = source / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    args = SimpleNamespace(pcb=str(pcb), trial_dir=str(tmp_path / "out"), max_seconds=1e-7)
    assert fit_trial.trial(args) == 124
    assert json.loads(capsys.readouterr().out)["discarded"]
    assert not Path(args.trial_dir).exists() and pcb.read_text() == "(kicad_pcb)"
    args.trial_dir = str(source / "out")
    with pytest.raises(SystemExit, match="outside"):
        fit_trial.trial(args)


def test_escape_fit_inspects_saved_returns_and_post_save_motion(tmp_path):
    from rea_hardware import escape_fit as ef
    from rea_hardware import routing as rt

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("""(kicad_pcb
      (zone (net "GND")
         (filled_polygon (layer "In1.Cu") (pts (xy 0 -1) (xy .15 -1) (xy .15 1) (xy 0 1))))
      (zone (net "+1V1")
         (filled_polygon (layer "In1.Cu") (pts (xy 0 -1) (xy .20 -1) (xy .20 1) (xy 0 1))))
      (segment (start 0 0) (end .2 0) (width .1) (layer "F.Cu") (net "A") (uuid "t")))""")
    board = rt.load(pcb)
    plane = ef._fills(pcb, "GND")["In1.Cu"]
    assert ef._projection(board.tracks, "A", "F.Cu", plane) == {"share": .75, "uncovered_mm": .05}
    assert ef._projection(board.tracks, "A", "F.Cu", None) is None
    other = copy.deepcopy(board)
    other.tracks[0].a = (.1,0)
    motion = [[[0,0],[100000,0]]]
    ef._verify_motion(board, other, motion)
    other.tracks[0].w = .09
    with pytest.raises(ValueError, match="planned translation"):
        ef._verify_motion(board, other, motion)


def test_escape_fit_rejects_incomplete_kicad_reports(tmp_path, monkeypatch):
    from rea_hardware import fit_trial

    monkeypatch.setattr(fit_trial, "_run", lambda args: None)
    path = tmp_path / "saved.json"
    data = dict(violations=[], schematic_parity=[], unconnected_items=[], ignored_checks=[],
                included_severities=["error"])
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Incomplete"):
        fit_trial._drc("b.kicad_pcb", tmp_path, "saved")
    data.update(included_severities=["error","warning"], unconnected_items=[{"items": ["A","B"]}])
    path.write_text(json.dumps(data))
    result = fit_trial._drc("b.kicad_pcb", tmp_path, "saved")
    assert not result["clean"] and result["remaining"]["unconnected_items"][0]["items"] == ["A","B"]


def test_rect_contacts_hold_drill_edge_and_trace_end_on_rotated_pad(tmp_path):
    from rea_hardware import escape_fit as ef
    from rea_hardware import routing as rt

    path = tmp_path / "test.kicad_pcb"
    path.write_text("""(kicad_pcb
      (footprint "clamp" (at 1 2 90) (property "Reference" "ED1")
        (pad "1" smd rect (at 0 0 90) (size .30 .25) (layers "F.Cu") (net "D"))
        (pad "2" smd rect (at 2 0 90) (size .30 .25) (layers "F.Cu") (net "GND")))
      (segment (start 2 2) (end 1.12 2) (width .1) (layer "F.Cu") (net "D") (uuid "a"))
      (segment (start 1.12 2) (end 1.1 2) (width .1) (layer "F.Cu") (net "D") (uuid "b"))
      (via (at 1.057 0) (size .25) (drill .1) (layers "F.Cu" "B.Cu") (net "GND") (uuid "v")))""")
    board = rt.load(path)
    cfg = ef.Plan(region_mm=(-1,-1,4,4), moves_mm={"ED1": (0,0)}, copper_gap_mm=.1, hole_gap_mm=.25,
                  via_shift_mm=.09, endpoint_shift_mm=.09, land_margin_mm={"ED1.1":.07, "ED1.2":.07})
    # Ignore the intermediate bend 5 um inside the edge. Protect the termination.
    assert ef._margins(board, cfg, []) == {"ED1.1":.025, "ED1.2":.018}
    plan = ef._plan(board, cfg, 5)
    assert plan["status"] == "proposed"
    assert ef._margins(board, cfg, plan["motion_nm"]) == {"ED1.1":.07, "ED1.2":.07}
    cfg.land_margin_mm["ED1.2"] = .076
    assert ef._plan(board, cfg, 5)["status"] == "blocked"
    cfg.land_margin_mm = {"ED1.7": .01}
    with pytest.raises(ValueError, match="Unknown land"):
        ef._plan(board, cfg, 5)


def test_rect_contacts_reject_empty_or_nonrectangular_requests(tmp_path):
    from rea_hardware import escape_fit as ef
    from rea_hardware import routing as rt

    file = tmp_path / "test.kicad_pcb"
    cfg = ef.Plan(region_mm=(-1,-1,4,4), moves_mm={"U1": (0,0)}, copper_gap_mm=.1, hole_gap_mm=.25,
                  land_margin_mm={"U1.1": .02})
    for shape, msg in [("rect", "terminating"), ("roundrect","rectangular")]:
        file.write_text(f"""(kicad_pcb
          (footprint "cap" (at 1 2) (property "Reference" "U1")
            (pad "1" smd {shape} (at 0 0) (size .3 .25) (layers "F.Cu") (net "A"))))""")
        with pytest.raises(ValueError, match=msg):
            ef._plan(rt.load(file), cfg, 5)


def test_escape_fit_recovers_existing_short_ball_gap_and_explains_locks(tmp_path):
    from rea_hardware import escape_fit as ef, routing as rt

    pcb = tmp_path / "ball.kicad_pcb"
    pcb.write_text("""(kicad_pcb
      (footprint "BGA" (at 0 0) (property "Reference" "U1")
        (pad "A1" smd circle (at 0 0) (size .29 .29) (layers "F.Cu") (net "VCC")))
      (segment (start -1 .282) (end 1 .282) (width .09) (layer "F.Cu") (net "DQ") (uuid "t"))
      (segment (start -1 0) (end 1 0) (width .09) (layer "B.Cu") (net "DQ") (uuid "b"))
      (segment (start -1 0) (end 1 0) (width .09) (layer "F.Cu") (net "VCC") (uuid "v")))""")
    board = rt.load(pcb)
    cfg = ef.Plan(region_mm=(-2,-2,2,2), moves_mm={"U1": (0,0)}, copper_gap_mm=.1, hole_gap_mm=.25,
                  pad_to_track_mm={"U1":.1}, ball_track_mm={"U1.A1":.1})
    initial = ef._ball_clearance(board, cfg)["U1.A1"]
    assert abs(initial["gap_mm"] - .092) < 1e-9 and initial["uuid"] == "t"
    # The old policy alone preserves this sub-target starting gap.
    assert ef._plan(board, cfg.model_copy(update={"ball_track_mm":{}}), 5.)["motion_nm"] == []
    solution = ef._plan(board, cfg, 5.)
    assert solution["status"] == "proposed"
    assert dict(solution["motion_nm"]) == {(-1.,.282): [0,8002], (1.,.282): [0,8002]}
    board.tracks[0].a, board.tracks[0].b = (-1.,.290002), (1.,.290002)
    assert ef._ball_clearance(board, cfg)["U1.A1"]["gap_mm"] > .1
    board.tracks[0].a, board.tracks[0].b = (-1.,.29), (1.,.29)
    locked = cfg.model_copy(update={"lock_uuids":{"t"}})
    assert ef._plan(board, locked, 5.)["motion_nm"] == []
    board.tracks[0].a = (-1.,.269)
    assert ef._ball_clearance(board, cfg)["U1.A1"]["gap_mm"] < .1
    blocked = ef._plan(rt.load(pcb), cfg.model_copy(update={"lock_uuids":{"t"}}), 5.)
    assert blocked["status"] == "blocked" and "motion_nm" not in blocked
    assert any("U1.A1 / DQ t" in x["constraint"] for x in blocked["conflicts"])
    with pytest.raises(ValueError, match="Missing ball target"):
        ef._ball_clearance(board, cfg.model_copy(update={"ball_track_mm":{"U1.A2":.12}}))
    board.pads[0].shape = "rect"
    with pytest.raises(ValueError, match="round front"):
        ef._ball_clearance(board, cfg)


def test_escape_fit_locked_pair_retains_residual_but_rechecks_afterward(monkeypatch):
    from types import SimpleNamespace
    from rea_hardware import escape_fit as ef
    from rea_hardware.gates import ddr

    cfg = ef.Plan(region_mm=(-2,-2,2,2), moves_mm={"U1":(0,0)}, copper_gap_mm=.1,
                  hole_gap_mm=.25, copper_pairs=[("P","N")])
    a, b, c, d = (0.,0.), (1.,0.), (0.,1.), (1.000001,1.)
    tree = SimpleNamespace(st=None,segs=[SimpleNamespace(net=net, a=u,b=v,layer="F.Cu",width=.1)
                                        for net,u,v in [("P",a,b),("N",c,d)]])
    monkeypatch.setattr(ddr, "load", lambda _:tree)
    monkeypatch.setattr(ddr, "ps_per_mm",lambda *args:6.)
    monkeypatch.setattr(ddr, "measure", lambda t,n:SimpleNamespace(ps=6 if n=="P" else 6.000006))
    lp = ef._Model()
    nodes = {pt:lp.point(pt,0.,1.) for pt in (a,b,c,d)}
    ef._pair_rows(lp, SimpleNamespace(path="unused"),nodes,cfg)
    assert lp.solve(5.)["motion_nm"] == []
    def metrics(skew):
        return {"pins_ps":{}, "pairs":{"P":{"route_skew_ps":skew}}}
    assert list(ef._regressions(metrics(.000006),metrics(.03),cfg))


def test_ball_clearance_pivots_at_remote_end_without_moving_locked_copper(tmp_path):
    import math
    from types import SimpleNamespace
    from rea_hardware import escape_fit as ef, routing as rt

    pcb = tmp_path / "pivot.kicad_pcb"
    pcb.write_text("""(kicad_pcb
      (footprint "BGA" (at 0 0) (property "Reference" "U1")
        (pad "A1" smd circle (at 0 0) (size .29 .29) (layers "F.Cu") (net "VCC")))
      (segment (start -2 .282) (end .1 .282) (width .09) (layer "F.Cu") (net "DQ") (uuid "t")))""")
    board = rt.load(pcb)
    cfg = ef.Plan(region_mm=(-1,-1,1,1), moves_mm={"U1":(0,0)}, copper_gap_mm=.1, hole_gap_mm=.25,
                  max_bend_deg=.3, bend_nets={"DQ"}, ball_track_mm={"U1.A1":.1})
    # The remote endpoint is beyond the work area. A parallel offset would move it.
    assert ef._plan(board, cfg, 5.)["status"] == "blocked"
    cfg.ball_pivots = {"U1.A1":"t"}
    solved = ef._plan(board, cfg, 5.)
    assert solved["status"] == "proposed"
    (xy, delta), = solved["motion_nm"]
    assert xy == (.1,.282)
    board.tracks[0].b = tuple(a+d/1e6 for a,d in zip(xy, delta, strict=True))
    dx, dy = [b-a for a,b in zip(board.tracks[0].a,board.tracks[0].b,strict=True)]
    assert 0 < math.degrees(math.atan2(dy, dx)) < .3
    assert .100 <= ef._ball_clearance(board,cfg)["U1.A1"]["gap_mm"] < .10001
    with pytest.raises(ValueError,match="deficient pivot"):
        ef._plan(board,cfg,5.)
    cfg.ball_pivots = {"U1.A1":"unknown"}
    with pytest.raises(ValueError,match="Missing nearby pivot"):
        ef._plan(rt.load(pcb),cfg,5.)
    with pytest.raises(ValueError,match="targeted ball"):
        ef.Plan.model_validate({**cfg.model_dump(),"ball_pivots":{"U1.A9":"t"}})
    with pytest.raises(ValueError,match="Neither endpoint"):
        ef._pivot_normal(SimpleNamespace(uuid="short",a=(.1,0),b=(-.1,0)), (0,0), .2, 0, 1)


def test_startup_detects_joint_conflict_on_aliased_rails_without_assumed_delay():
    from types import SimpleNamespace as N
    from rea_hardware.gates import GateResult, sequence as seq

    pins = {"P.1": "IO", "P.2": "PLL", "S.1": "IO", "S.2": "PLL", "W.1": "PLL", "W.2": "BAT"}
    board = N(pads=[N(ref=p[0], num=p[2], net=net) for p, net in pins.items()])

    def rule(name, before, after, role="requirement", **limits):
        return dict(
            id=name,
            role=role,
            before=before + "@rise",
            after=after + "@rise",
            min_ns=0,
            source="fixture",
            **limits,
        )

    profile = seq.Profile(
        pins=pins,
        relations=[
            rule("switch", "P.1", "W.2", "dependency", strict_min=True),
            rule("processor", "S.1", "S.2", max_ns=0),
            rule("radio", "W.2", "W.1"),
        ],
    )
    res = GateResult("sequence", "electrical", "Cold start")
    seq.check(board, profile, res)
    assert res.status == "FAIL"
    assert set(res.metrics["startup"]["conflicts"][0]) == {"processor", "radio", "switch"}
    assert res.metrics["startup"]["relations"]["radio"]["status"] == "unproven"
    # An unverified sequencing promise cannot create evidence for itself.
    profile.relations.pop(0)
    res = GateResult("sequence", "electrical", "Cold start")
    seq.check(board, profile, res)
    assert res.status == "FAIL" and not res.metrics["startup"]["conflicts"]
    board.pads[0].net = "WRONG"
    res = GateResult("sequence", "electrical", "Cold start")
    seq.check(board, profile, res)
    assert res.status == "FAIL" and res.metrics["startup"]["pin_mismatches"] == {"P.1": ["WRONG"]}


def test_startup_propagates_bounds_and_rejects_only_provable_contradictions():
    from types import SimpleNamespace as N
    from rea_hardware.gates import GateResult, sequence as seq

    pins = {"P.1": "A", "P.2": "B", "P.3": "C"}
    board = N(pads=[N(ref="P", num=p[2], net=n) for p, n in pins.items()])

    def check(low, high):
        events = [
            dict(id=i, role="dependency", before=x, after=y, min_ns=10, max_ns=20, source="fixture")
            for i, x, y in [("AB", "P.1@rise", "P.2@valid"), ("BC", "P.2@valid", "P.3@settle")]
        ]
        events.append(
            dict(
                id="AC",
                role="requirement",
                before="P.1@rise",
                after="P.3@settle",
                min_ns=low,
                max_ns=high,
                source="fixture",
            )
        )
        res = GateResult("sequence", "electrical", "Cold start")
        seq.check(board, seq.Profile(pins=pins, relations=events), res)
        return res.status, res.metrics["startup"]["relations"]["AC"]["status"]

    assert check(20, 40) == ("PASS", "implied")
    assert check(20, 39) == ("FAIL", "unproven")
    assert check(21, 40) == ("FAIL", "unproven")
    assert check(41, 42) == ("FAIL", "contradicted")
    assert check(10, 19) == ("FAIL", "contradicted")


def test_startup_rejects_bad_contracts_and_open_zero_cycles():
    from types import SimpleNamespace as N
    from rea_hardware.gates import GateResult, sequence as seq

    pins = {"P.1": "IO", "P.2": "IO"}
    r = dict(id="test", role="requirement", before="P.1@rise", after="P.2@rise", min_ns=0, source="fixture")
    for change in [
        dict(min_ns=-1),
        dict(min_ns=True),
        dict(before="missing"),
        dict(min_ns=None),
        dict(after="P.3@rise"),
        dict(source=""),
        dict(strict_min=True, max_ns=0),
    ]:
        with pytest.raises(ValueError):
            seq.Profile(pins=pins, relations=[{**r, **change}])
    with pytest.raises(ValueError):
        seq.Profile(pins=pins, relations=[r, r])
    board = N(pads=[N(ref="P", num=p[2], net=n) for p, n in pins.items()])
    res = GateResult("sequence", "electrical", "Cold start")
    seq.check(board, seq.Profile(pins=pins, relations=[{**r, "strict_min": True}]), res)
    assert res.status == "FAIL" and res.metrics["startup"]["conflicts"] == [["test"]]


def test_startup_shared_supply_proves_order_only_and_events_remain_distinct():
    from types import SimpleNamespace as N
    from rea_hardware.gates import GateResult, sequence as seq

    pins = {"IC.F7": "MAIN", "IC.F6": "MAIN"}
    board = N(pads=[N(ref="IC", num=p.split(".")[1], net=n) for p, n in pins.items()])
    order = dict(
        id="order", role="requirement", before="IC.F7@rise", after="IC.F6@rise", min_ns=0, source="radio"
    )
    slope = dict(
        id="slope", role="requirement", before="IC.F6@rise", after="IC.F7@full", min_ns=40000, source="radio"
    )

    def assess(*rules):
        result = GateResult("sequence", "electrical", "Cold start")
        seq.check(board, seq.Profile(pins=pins, relations=list(rules)), result)
        return result

    result = assess(order, slope)
    assert result.metrics["startup"]["relations"]["order"]["status"] == "implied"
    assert result.metrics["startup"]["relations"]["slope"]["status"] == "unproven"
    assert result.status == "FAIL"
    assert assess(order, {**slope, "role": "recommendation"}).status == "PASS"
    assert (
        assess(order, slope, {**slope, "id": "known", "role": "dependency", "source": "controller"}).status
        == "PASS"
    )
    board.pads.append(N(ref="IC", num="F6", net="WRONG"))
    assert assess(order).metrics["startup"]["pin_mismatches"] == {"IC.F6": ["MAIN", "WRONG"]}


def test_filled_reference_exposes_splits_hidden_by_zone_outline(tmp_path):
    from rea_hardware import routing as rt
    from rea_hardware.gates import GateResult, reference
    from types import SimpleNamespace as N

    pcb = tmp_path / "return.kicad_pcb"
    # A KiCad fractured outline traverses the same segment in both directions.
    pcb.write_text("""(kicad_pcb
      (zone (net "GND") (layer "In1.Cu")
       (polygon (pts (xy 0 0)(xy 10 0)(xy 10 4)(xy 0 4)))
       (filled_polygon (layer "In1.Cu")(pts (xy 0 0)(xy 10 0)(xy 10 4)(xy 0 4)
         (xy 0 2)(xy 4 2)(xy 4 3)(xy 6 3)(xy 6 1)(xy 4 1)(xy 4 2)(xy 0 2))))
      (zone (net "+3V3")(layer "In1.Cu")(filled_polygon (layer "In1.Cu")
        (pts (xy 0 0)(xy 10 0)(xy 10 4)(xy 0 4)))))""")
    board = N(
        path=pcb,
        copper=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
        vias=[],
        tracks=[
            rt.Track("D+", "F.Cu", 0.1, (1, 2), (5, 2)),
            rt.Track("D+", "F.Cu", 0.1, (9, 2), (5, 2)),
            rt.Track("D-", "F.Cu", 0.1, (1, 3.5), (9, 3.5)),
        ],
    )
    cfg = reference.Profile(layers={"F.Cu": "In1.Cu"}, max_gap_mm=1.0, via_exit_mm=0.25)
    r = GateResult("test", "electrical", "Ground")
    reference.check(board, cfg, {"D+", "D-"}, r)
    assert r.status == "FAIL"
    m = r.metrics["filled_reference"]["nets"]
    assert m["D+"]["uncovered_mm"] == pytest.approx(2)
    assert m["D+"]["longest_gap_mm"] == pytest.approx(2)
    assert m["D-"]["uncovered_mm"] == 0
    assert len(r.findings) == 1
    assert m["D+"]["worst"]["layer"] == "F.Cu"


def test_filled_reference_separates_transition_gaps_and_rejects_missing_data(tmp_path):
    from rea_hardware import routing as rt
    from rea_hardware.gates import GateResult, reference
    from types import SimpleNamespace as N

    pcb = tmp_path / "return.kicad_pcb"
    pcb.write_text("""(kicad_pcb (zone (net 1)(net_name "GND")(layer "B.Cu")
      (filled_polygon (layer "B.Cu") (pts (xy 0.2 -1)(xy 3 -1)(xy 3 1)(xy 0.2 1)))))""")
    via = rt.Via("A", 0, 0, 0.25, 0.15)
    board = N(
        path=pcb,
        copper=["F.Cu", "B.Cu"],
        vias=[via],
        span=lambda _: ["F.Cu", "B.Cu"],
        tracks=[rt.Track("A", "F.Cu", 0.1, (0, 0), (2, 0))],
    )

    def check(nets=("A",)):
        result = GateResult("test", "electrical", "Ground")
        cfg = reference.Profile(layers={"F.Cu": "B.Cu"}, max_gap_mm=0.15, via_exit_mm=0.25)
        reference.check(board, cfg, set(nets), result)
        return result

    r = check()
    assert r.status == "PASS"
    row = r.metrics["filled_reference"]["nets"]["A"]
    assert row["uncovered_mm"] == pytest.approx(0.2) and row["longest_gap_mm"] == 0
    assert check(("absent",)).status == "FAIL"
    via.net = "wrong"
    assert check().status == "FAIL"
    board.tracks[0].layer = "B.Cu"
    assert check().status == "FAIL"
    board.tracks[0].layer = "F.Cu"
    pcb.write_text('(kicad_pcb (zone (net "GND")(layer "B.Cu")(polygon (pts (xy 0 0)(xy 3 0)(xy 0 3)))))')
    assert check().status == "FAIL"
    with pytest.raises(ValueError):
        reference.Profile(layers={"F.Cu": "F.Cu"}, max_gap_mm=0.15, via_exit_mm=0.1)


def test_reference_rejects_unmeasurable_contours_and_skips_islands():
    from rea_hardware import sexpr as sx
    from rea_hardware.gates import reference

    def fills(vertices, flag=""):
        root = sx.parse(
            f'(kicad_pcb (zone (net "GND") (layer "B.Cu") (filled_polygon {flag} (pts {vertices}))))'
        )
        return reference.filled_planes(root, "GND", {"B.Cu"})

    ok = "(xy 0 0)(xy 1 0)(xy 1 1)(xy 0 1)"
    assert fills(ok, "(island yes)") == {}
    assert fills(ok, "island") == {}
    assert fills(ok, "(island no)")["B.Cu"].area == 1
    for bad in (
        "(xy nan 0)(xy 1 0)(xy 1 1)",
        "(xy 0 0)",
        "(arc (start 0 0))",
        "(xy 0 0)(xy 1 1)(xy 0 1)(xy 1 0)",
    ):
        with pytest.raises(ValueError):
            fills(bad)


def test_dc_mesh_matches_sheet_and_barrel():
    from shapely import box

    from rea_hardware.gates import dc_drop as dc

    # Two equal paths with a common feed, full-width equipotential bars.
    mesh = dc.Mesh()
    for lay in ("F.Cu", "B.Cu"):
        mesh.sheet(
            lay,
            box(0, 0, 10, 0.2),
            0.035,
            {"src": box(-0.01, -0.01, 0, 0.21), "out": box(10, -0.01, 10.01, 0.21)},
            0.17,
        )
    mesh.barrel("out", "dst", 1.5, 0.15, "test")
    result = mesh.solve({"src": -1.0, "dst": 1.0}, "src", 20, 20)
    expected = 1.7241e-5 * (10 / (0.2 * 0.035 * 2) + 1.5 / (math.pi * 0.15 * 0.020))
    assert result["drop_mV"]["dst"] == pytest.approx(expected * 1000, rel=1e-6)
    assert result["loss_mW"] == pytest.approx(expected * 1000, rel=1e-6)
    assert result["peak_barrel"]["current_A"] == pytest.approx(1)
    hot = mesh.solve({"src": -1.0, "dst": 1.0}, "src", 85, 20)
    assert hot["loss_mW"] == pytest.approx(expected * 1000 * (1 + 0.00393 * 65), rel=1e-6)
    with pytest.raises(ValueError, match="balanced"):
        mesh.solve({"src": -0.5, "dst": 1.0}, "src", 20, 20)
    with pytest.raises(ValueError, match="unknown"):
        mesh.solve({"src": -1.0, "bad": 1.0}, "src", 20, 20)


def _dc_fixture(tmp_path):
    from rea_hardware import routing as rt

    path = tmp_path / "voltage.kicad_pcb"
    path.write_text("""(kicad_pcb
        (setup (stackup (layer "F.Cu" (type "copper")(thickness 0.035))
         (layer "core" (type "core")(thickness 0.9))
         (layer "B.Cu" (type "copper")(thickness 0.018))))
        (footprint "src" (at 0 0)(property "Reference" "L1")
          (pad "1" smd rect (at 0 0)(size 1 1)(layers "F.Cu")(net "A")))
        (footprint "dst" (at 12 0)(property "Reference" "U1")
          (pad "2" smd circle (at 0 0)(size 0.4 0.4)(layers "B.Cu")(net "A")))
        (segment (start 0 0)(end 8 0)(width 0.25)(layer "F.Cu")(net "A"))
        (via (at 6 0)(size 0.4)(drill 0.2)(layers "F.Cu" "B.Cu")(net "A"))
        (zone (net "A")(layer "B.Cu")(filled_polygon (layer "B.Cu")
            (pts (xy 5 -0.2)(xy 12 -0.2)(xy 12 0.2)(xy 5 0.2)))))""")
    return rt.load(path)


def test_dc_saved_fill_mid_segment_and_isolation(tmp_path):
    from rea_hardware.gates import dc_drop as dc

    b = _dc_fixture(tmp_path)
    mesh = dc.extract(b, "A")
    currents = {"L1.1": -1, "U1.2": 1}
    r = mesh.solve(currents, "L1.1", 20, 20)
    assert 9 < r["layers_mW"]["F.Cu"] < 14 and 12 < r["layers_mW"]["B.Cu"] < 17
    assert r["barrels_mW"] == pytest.approx(1.7241e-5 * 1000 * (0.9 + 0.053 / 2) / (math.pi * 0.2 * 0.020))
    assert r["drop_mV"]["U1.2"] == pytest.approx(r["loss_mW"])
    assert mesh.solve(currents, "U1.2", 20, 20)["drop_mV"]["L1.1"] == pytest.approx(-r["loss_mW"])
    b.tracks[0].b = (5.5, 0)
    with pytest.raises(ValueError, match="disconnected"):
        dc.extract(b, "A").solve(currents, "L1.1", 20, 20)
    b.vias[0].layers = ("F.Cu", "nonexistent")
    with pytest.raises(ValueError, match="span"):
        dc.extract(b, "A")


def test_dc_profiles_fail_closed(tmp_path):
    from rea_hardware.gates import GateResult, dc_drop as dc

    board = _dc_fixture(tmp_path)
    load = dict(
        name="test",
        role="required",
        copper_C=85,
        wall_um=20,
        currents_A={"A": {"L1.1": -1, "U1.2": 1}},
        budgets=[dict(name="drop", path={"A": ["L1.1", "U1.2"]}, available_mV=50, fixed_mV=0)],
    )

    def run(*cases):
        cfg = dc.Profile(rails={"A": {"pitch_mm": 0.1}}, cases=cases)
        res = GateResult("dc", "electrical", "volts")
        dc.check(board, cfg, res)
        return res

    assert run(load).status == "PASS"
    lower = dict(load, budgets=[dict(load["budgets"][0], fixed_mV=30)])
    assert run(lower).status == "FAIL"
    both = run(load, dict(lower, name="stress", role="sensitivity"))
    assert both.status == "PASS" and len(both.findings) == 1
    assert both.metrics["dc_drop"]["stress"]["budgets"]["drop"]["margin_mV"] < 0
    assert run(dict(load, budgets=[dict(load["budgets"][0], path={"A": ["L1.1", "U2.1"]})])).status == "FAIL"
    assert run(dict(load, currents_A={"A": {}})).status == "FAIL"
    with pytest.raises(ValueError):
        run(dict(load, role="sensitivity"))
    with pytest.raises(ValueError):
        run(dict(load, copper_C=float("nan")))
    with pytest.raises(ValueError):
        run(dict(load, currents_A={"B": {"X": -1, "Y": 1}}))


def test_dc_external_contacts_cannot_bridge_an_open_or_cancel_the_load(tmp_path):
    from rea_hardware.gates import dc_drop as dc

    board = _dc_fixture(tmp_path)
    mesh = dc.extract(board, "A")
    mesh.tie_contacts([["L1.1", "U1.2"]])
    with pytest.raises(ValueError, match="collapsed"):
        mesh.solve({"L1.1": -1, "U1.2": 1}, "L1.1", 25, 20)
    board.tracks[0].b = (3, 0)
    with pytest.raises(ValueError, match="disconnected"):
        dc.extract(board, "A").tie_contacts([["L1.1", "U1.2"]])
    board.path.write_text(board.path.read_text().rstrip()[:-1] + '(zone (net "A")(layer "B.Cu")))')
    with pytest.raises(ValueError, match="unfilled"):
        dc.extract(board, "A")


def test_local_pour_does_not_move_the_reference_plane():
    from rea_hardware import hispeed as hs, sexpr as sx

    cu = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    layers = " ".join(f'({i} "{l}" {"power" if i in (1, 4) else "signal"})' for i, l in enumerate(cu))
    stack = "(layer core (type core)(thickness 0.12)(epsilon_r 4.4))".join(
        f'(layer "{l}" (type copper)(thickness 0.018))' for l in cu
    )

    def read(names):
        zones = " ".join(
            f'(zone (net "V")(layer "{l}")(polygon (pts (xy 0 0)(xy 1 0)(xy 1 1))))' for l in names
        )
        return hs.load_stack(sx.parse(f"(kicad_pcb (layers {layers})(setup (stackup {stack})){zones})"))

    baseline = read(["In1.Cu", "In4.Cu"])
    candidate = read(["In1.Cu", "In4.Cu", "In3.Cu", "B.Cu"])
    assert "In3.Cu" in candidate.planes
    assert hs.reference_layers(candidate, "In2.Cu") == ["In1.Cu", "In4.Cu"]
    assert hs.z0(baseline, "In2.Cu", 0.10) == hs.z0(candidate, "In2.Cu", 0.10)
    # A missing designated plane must remain visible to the coverage check.
    missing = read(["In1.Cu", "In3.Cu"])
    assert hs.reference_layers(missing, "In2.Cu") == ["In1.Cu", "In4.Cu"]
    assert "In4.Cu" not in missing.planes


def test_local_pours_use_fills_for_projected_and_same_layer_clearance(tmp_path):
    from rea_hardware import routing as rt
    from rea_hardware.gates import GateResult, reference

    pcb = tmp_path / "board.kicad_pcb"
    board = SimpleNamespace(
        path=pcb,
        power_layers={"In1.Cu"},
        copper=["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "B.Cu"],
        tracks=[rt.Track("D", "In2.Cu", 0.1, (1, 0), (2, 0)), rt.Track("C", "In3.Cu", 0.1, (1, 0), (2, 0))],
        vias=[],
        zones=[("In1.Cu", "GND", None, ""), ("In3.Cu", "BUS", None, "")],
    )

    def run(y):
        plane = "(filled_polygon (pts (xy 0 -1)(xy 3 -1)(xy 3 1)(xy 0 1)))"
        local = "" if y is None else f"(filled_polygon (pts (xy 0 {y})(xy 3 {y})(xy 3 1)(xy 0 1)))"
        pcb.write_text(
            f'(kicad_pcb (zone (net "GND")(layer "In1.Cu"){plane})(zone (net "BUS")(layer "In3.Cu"){local}))'
        )
        cfg = reference.Profile(
            layers={"In2.Cu": "In1.Cu", "In3.Cu": "In1.Cu"},
            via_exit_mm=0.3,
            max_gap_mm=0.5,
            local_pours=dict(coplanar_widths=3, adjacent_mm=0.1),
        )
        r = GateResult("test", "electrical", "local")
        reference.check(board, cfg, {"C", "D"}, r)
        return r

    assert run(0.36).status == "PASS"
    assert len(run(0.19).findings) == 1
    r = run(0.1)
    assert len(r.findings) == 2 and r.status == "FAIL"
    assert len(r.metrics["filled_reference"]["local_pours"][0]["violations"]) == 2
    assert run(None).status == "FAIL"


def test_decap_local_reinforcement_requires_real_entry_and_exit():
    from shapely.geometry import box
    from rea_hardware import decap, routing as rt

    cap = rt.Pad("C1", "1", "V", 0, 0, 0.25, 0.25, 0, "rect", "smd", ["F.Cu"])
    ball = rt.Pad("U1", "D1", "V", 2, 0, 0.3, 0.3, 0, "circle", "smd", ["B.Cu"])
    via = rt.Via("V", 0.5, 0, 0.25, 0.15, ("F.Cu", "B.Cu"))
    src = rt.Track("V", "F.Cu", 0.1, (0, 0), (0.5, 0))
    out = rt.Track("V", "B.Cu", 0.1, (0.5, 0), (2, 0))
    bd = _rt_board([cap, ball], [src, out], [via])
    rep = decap.DecapReport(caps=[decap.Cap("C1", "V", "F", 0, 0, 0, ("U1", "D1", 2, 0), 2)])
    bd.power_layers = {"In1.Cu"}
    bd.zones = [("In2.Cu", "V", box(8, 8, 10, 10), "")]

    def bad():
        return decap.pad_vias(bd, rep, fills=bd.zones)

    assert not bad()  # unrelated local fill
    src.b = (0.2, 0)
    assert bad()  # close via with no connection at the capacitor
    src.b = (0.5, 0)
    out.b = (1.4, 0)
    assert bad()  # nearby stub reaches no other contact
    out.b = (2, 0)
    out.net = "other"
    assert bad()
    out.net = "V"
    via.layers = ("In2.Cu", "B.Cu")
    assert bad()
    via.layers = ("F.Cu", "B.Cu")
    bd.zones.append(("In1.Cu", "V", box(8, 8, 10, 10), ""))
    assert bad()  # an actual plane requires fill contact
    bd.zones.append(("In2.Cu", "V", box(0.4, -0.1, 0.6, 0.2), ""))
    assert bad()  # signal-layer copper cannot substitute for a plane
    bd.zones.append(("In1.Cu", "V", box(0.4, -0.1, 0.6, 0.2), ""))
    assert not bad()


def test_decap_routed_via_in_pad_traces_both_sides_of_unzoned_rail():
    from rea_hardware import decap, routing as rt

    cap = rt.Pad("C1", "1", "V", 0, 0, 0.25, 0.25, 0, "rect", "smd", ["F.Cu"])
    load = rt.Pad("U1", "D1", "V", 1, 0, 0.3, 0.3, 0, "circle", "smd", ["F.Cu"])
    via = rt.Via("V", 0, 0, 0.25, 0.15, ("F.Cu", "B.Cu"))
    tap = rt.Via("V", 1, 0, 0.25, 0.15, ("F.Cu", "B.Cu"))
    bd = _rt_board([cap, load], [rt.Track("V", "In2.Cu", 0.12, (0, 0), (1, 0))], [via, tap])
    bd.power_layers = {"In1.Cu"}
    rep = decap.DecapReport(caps=[decap.Cap("C1", "V", "F", 0, 0, 0, ("U1", "D1", 1, 0), 1)])
    evidence = {}
    assert not decap.pad_vias(bd, rep, fills=[], evidence=evidence)
    assert evidence["C1.1"] == dict(net="V", via_mm=[0, 0], distance_mm=0.0, exit_layer="In2.Cu")
    tap.layers = ("F.Cu", "In1.Cu")
    assert decap.pad_vias(bd, rep, fills=[]) == [("C1", "V", None)]
    # A connection on the entry layer alone does not make this via useful.
    bd.tracks[0].layer = "F.Cu"
    assert decap.pad_vias(bd, rep, fills=[])


def _divider_case():
    from rea_hardware.gates.clock import Clock

    data = dict(
        source="Example source and receiver tables",
        assumptions="Monotone RC response",
        output="Y1.3",
        receiver="U1.1",
        supplies={"U1.2": "V", "Y1.4": "V", "Y1.1": "V", "Y1.2": "GND"},
        ground="GND",
        parts={"Y1": "C1", "U1": "C2", "R1": "C3", "R2": "C4"},
        divider=dict(series="R1", shunt="R2", series_ohm=10000, shunt_ohm=27000, tolerance=0.01),
        oscillator_Hz=32768,
        target_Hz=32768,
        error_ppm={"initial": 10, "thermal": 30, "age": 3},
        max_error_ppm=200,
        supply_V=[3, 3.63],
        source_supply_V=[1.62, 3.63],
        high_fraction=0.9,
        low_fraction=0.1,
        source_duty=[0.45, 0.55],
        source_edge_ns=25,
        source_load_pF=15,
        receiver_min_ohm=100000,
        receiver_max_pF=5,
        parasitic_pF_per_mm=0.18,
        parasitic_pF_per_via=0.45,
        other_pF=1,
        receiver_Vpp=[0.2, 3.3],
        receiver_duty=[0.30, 0.70],
        max_jitter_ppm=10000,
        bounded_jitter_ppm=230,
    )
    return Clock.model_validate(data)


def test_clock_corners_and_division():
    from rea_hardware.gates import clock

    c = _divider_case()
    b = clock.bounds(c, 10, 2)
    assert b["error_ppm"] == pytest.approx(43)
    assert b["load_pF"] == pytest.approx(8.7)
    assert 1.60 < b["swing_Vpp"][0] < 1.64 and 2.66 < b["swing_Vpp"][1] < 2.67
    assert 0.40 < b["duty"][0] < 0.45 and 0.55 < b["duty"][1] < 0.60
    data = c.model_dump()
    data.update(divider=None, parts={"Y1": "C1", "U1": "C2"}, oscillator_Hz=24e6, divide_by=750)
    direct = clock.bounds(clock.Clock(**data), 12, 2)
    assert direct["error_ppm"] > 23437 and direct["max_swing_margin_V"] < 0
    for update in (
        {"supply_V": (3.3, 3)},
        {"source_duty": (0.8, 0.7)},
        {"max_jitter_ppm": float("nan")},
        {"divide_by": 0},
        {"error_ppm": {"trim": -1}},
        {"parts": {"Y1": "X", "U1": "X"}},
    ):
        with pytest.raises(ValueError):
            clock.Clock(**(c.model_dump() | update))
    overloaded = clock.bounds(c, 30000, 2)
    assert overloaded["min_swing_margin_V"] < 0 and overloaded["load_margin_pF"] < 0


def test_clock_physical_parts_and_missing_jitter():
    from rea_hardware.gates import GateResult, clock

    n = SimpleNamespace
    c = _divider_case()
    pins = {
        **c.supplies,
        "Y1.3": "raw",
        "R1.1": "raw",
        "R1.2": "clk",
        "R2.1": "clk",
        "U1.1": "clk",
        "R2.2": "GND",
    }
    board = n(
        pads=[n(ref=k.split(".")[0], num=k.split(".")[1], net=v) for k, v in pins.items()],
        tracks=[n(net=net, a=(0, 0), b=(4, 0)) for net in ("raw", "clk")],
        vias=[n(net="clk")],
    )
    parts = [
        n(ref=k, fields={"LCSC": v}, value={"R1": "10k", "R2": "27k"}.get(k, k), dnp=False)
        for k, v in c.parts.items()
    ]

    def validate(model=c, copper=board, placed=parts):
        res = GateResult("clk", "electrical", "clock")
        clock.check(copper, placed, {"radio": model}, res)
        return res

    r = validate()
    assert r.status == "PASS" and r.metrics["clock_paths"]["radio"]["nets_mm"] == {"raw": 4, "clk": 4}
    assert "[evidence]" in validate(c.model_copy(update={"bounded_jitter_ppm": None})).findings[0].message
    for k, v in [
        ("bounded_jitter_ppm", 10000),
        ("source_load_pF", 5),
        ("oscillator_Hz", 32000),
        ("receiver_Vpp", (0.2, 2.6)),
        ("source_duty", (0.31, 0.699)),
        ("supply_V", (1.4, 3.1)),
    ]:
        assert validate(c.model_copy(update={k: v})).status == "FAIL"
    for field, value in [("dnp", True), ("fields", {"LCSC": "C44"}), ("value", "22k")]:
        changed = copy.deepcopy(parts)
        setattr(changed[-1], field, value)
        assert validate(placed=changed).status == "FAIL"
    for pin in ("Y1.1", "R2.2", "U1.1", "R1.1"):
        changed = copy.deepcopy(board)
        next(p for p in changed.pads if p.ref + "." + p.num == pin).net = "OPEN"
        assert validate(copper=changed).status == "FAIL"
    board.pads.append(n(ref="R3", num="1", net="clk"))
    assert validate().status == "FAIL"


def _smd_land_case():
    from rea_hardware.gates import lands

    fp = """(footprint "lib:example" (layer "F.Cu") (at 11 32 90)
       (property "Reference" "R1") (property "LCSC" "C42")
       (pad "1" smd rect (at -0.325 0 90) (size 0.35 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
       (pad "2" smd rect (at 0.325 0 90) (size 0.35 0.4) (layers "F.Cu" "F.Paste" "F.Mask")))"""
    spec = lands.Drawing(
        source="Yageo p4",
        sha256="1" * 64,
        basis="recommendation",
        parts={"R1": "C42"},
        lands={str(i): dict(at=[x, 0], size=[0.35, 0.40]) for i, x in enumerate((-0.325, 0.325), 1)},
    )
    return fp, spec


def _check_smd(fp, spec, setup="", **extra):
    from rea_hardware import sexpr
    from rea_hardware.gates import GateResult, lands

    r = GateResult("lands", "electrical", "Lands")
    lands.check(sexpr.parse(f"(kicad_pcb (setup {setup}) {fp})"), {"R": spec, **extra}, r)
    return r


def test_smd_drawing_top_view_axes_and_identity():
    fp, c = _smd_land_case()
    assert _check_smd(fp, c).status == "PASS"
    swap = fp.replace("0 90) (size 0.35 0.4)", "0) (size 0.4 0.35)")
    assert _check_smd(swap, c).status == "PASS"
    for x, y in [
        ('(layer "F.Cu")', '(layer "B.Cu")'),
        ('"C42"', '"C24"'),
        ('"R1"', '"R4"'),
        ('"C42")', '"C42") (attr smd dnp)'),
        ('"C42")', '"C42") (property "LCSC Part" "C7")'),
        ('"2" smd', '"1" smd'),
        ('"1" smd', '"1" thru_hole'),
        ("-0.325", "-0.328"),
        ("0 90) (size", "0 135) (size"),
        ("0.35 0.4", "0.4 0.35"),
        ("smd rect", "smd oval"),
        ("smd rect", "smd custom"),
        ('"1" smd', '"" smd'),
        ("(at -0.325", "(at NaN"),
    ]:
        assert _check_smd(fp.replace(x, y, 1), c).status == "FAIL", (x, y)
    r = _check_smd(fp.replace("0.35 0.4", "0.46 0.4"), c)
    assert r.metrics["land_patterns"]["R"]["parts"]["R1"]["deltas"]["1"]["size_error_mm"] == [0.11, 0]
    assert _check_smd(fp + fp, c).status == "FAIL"
    assert _check_smd(fp, c, other=c).status == "FAIL"
    assert _check_smd(fp + fp.replace('"R1"', '"R2"'), c).status == "FAIL"
    assert _check_smd(fp + fp.replace('"R1"', '"R2"').replace("C42", "C66"), c).status == "PASS"


def test_smd_drawing_apertures_and_inputs():
    from rea_hardware.gates import lands

    fp, c = _smd_land_case()
    for layer in ('"F.Mask"', '"F.Paste"', '"F.Cu"'):
        assert _check_smd(fp.replace(layer, ""), c).status == "FAIL"
    for attr in [
        "(solder_paste_margin_ratio -0.1)",
        "(solder_mask_margin 0.02)",
        '(pad "" smd rect (at -0.325 0) (size 0.3 0.3) (layers "F.Paste"))',
        '(fp_rect (layer "F.Mask"))',
    ]:
        assert _check_smd(fp[:-1] + attr + ")", c).status == "FAIL"
    assert _check_smd(fp.replace("(size", "(solder_paste_margin -0.01)(size", 1), c).status == "FAIL"
    assert _check_smd(fp, c, "(pad_to_mask_clearance 0.04)").status == "FAIL"
    assert _check_smd(fp, c, "(pad_to_mask_clearance 0)").status == "PASS"
    for change in (
        {"lands": {}},
        {"parts": {}},
        {"sha256": "missing"},
        {"tolerance_mm": 0.11},
        {"lands": {"1": c.lands["1"], "2": c.lands["1"]}},
    ):
        with pytest.raises(ValueError):
            lands.Drawing(**(c.model_dump() | change))
    for size, shape in [([1, 0.3], "circle"), ([-0.1, 1], "rect"), ([1, 1], "roundrect")]:
        with pytest.raises(ValueError):
            lands.Land(at=[0, 0], size=size, shape=shape)


def test_custom_land_names_keep_assembly_spacing_coverage(tmp_path):
    from rea_hardware import smd_spacing as spacing
    from rea_hardware.gates import critical

    def fp(ref, name, x, sku):
        return f"""(footprint "{name}" (layer "F.Cu") (at {x} 5)
        (property "Reference" "{ref}") (property "LCSC" "{sku}")
        (pad "1" smd rect (at 0 0) (size 0.2 0.2) (layers "F.Cu")))"""

    a = fp("C1", "C_0201", 1, "C1")
    b = fp("R2", "R_Yageo_RC0201", 1.7, "C2")
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb " + a + b + ")")
    size = {"R2": (0.6, 0.3)}
    classes = {"R2": "0201"}
    assert spacing.screen(pcb, sizes=size)["unclassified"] == ["R2"]
    m = spacing.screen(pcb, sizes=size, classes=classes)
    assert m["checked"] == 2 and m["unclassified"] == []
    assert m["declared_classes"] == classes and m["evaluated_refs"] == ["C1", "R2"]
    assert m["pairs"] == [dict(refs=["C1", "R2"], side="top", gap_mm=0.1, recommended_mm=0.15)]
    pcb.write_text("(kicad_pcb " + a + b.replace("R_Yageo_RC0201", "R_0201") + ")")
    assert spacing.screen(pcb, sizes=size, classes=classes) == m
    for sizes, cs in [(None, classes), (size, {"R2": "SOT"}), (size, {"R2": "DFN"}), (size, {"X": "SOT"})]:
        with pytest.raises(ValueError):
            spacing.screen(pcb, sizes=sizes, classes=cs)
    with pytest.raises(ValueError):
        critical.Body(size_mm=(1, 2), lcsc="C4", spacing_class="assume", source="drawing")


def test_jlc_spacing_matrix():
    from rea_hardware.smd_spacing import _minimum

    # JLCPCB, Minimum Spacing Requirements for SMD Components, 2026-09-09.
    kinds = ["0201", "0402", "0603", "0805", "1206", "QFN", "QFP", "SOP", "SOT", "BGA"]
    upper = [
        [0.15, 0.15, 0.18, 0.18, 0.25, 1, 0.5, 0.4, 0.2, 1],
        [0.15, 0.18, 0.18, 0.25, 1, 0.5, 0.4, 0.2, 1],
        [0.18, 0.18, 0.25, 1, 0.5, 0.4, 0.2, 1],
        [0.18, 0.25, 1, 0.5, 0.4, 0.2, 1],
        [0.35, 1, 0.5, 0.4, 0.2, 1],
        [1, 1, 1, 1, 1.5],
        [1.25, 1.25, 1, 1.5],
        [0.5, 0.4, 1],
        [0.4, 1],
        [2],
    ]
    for i, row in enumerate(upper):
        for b, value in zip(kinds[i:], row, strict=True):
            a = kinds[i]
            assert _minimum(a, b) == _minimum(b, a) == value, (a, b)


def test_slot_ring_and_dc_respect_actual_drill_axis(tmp_path):
    from rea_hardware import routing
    from rea_hardware.gates import GateResult, hdi

    def audit(size, drill="0.65 1.7", additional=""):
        pcb = tmp_path / "slot.kicad_pcb"
        pcb.write_text(f"""(kicad_pcb (footprint "J" (at 4 2 90) (layer "F.Cu")
            (property "Reference" "J1")
            (pad "4" thru_hole oval (at 0 0 90) (size {size}) (drill oval {drill})
                (layers "*.Cu") {additional})))""")
        board = routing.load(pcb)
        r = GateResult("hdi", "electrical", "slot")
        hdi._slot_rings(board, r)
        return board.pads[0], r

    p, r = audit("1.06 2.1")
    assert not r.findings
    assert r.metrics["plated_slot_rings"] == [
        dict(pad="J1.4", drill_axis="y", end_mm=0.2, side_mm=0.205, minimum_mm=0.2)
    ]
    left, right = p.slot_centerline()
    assert left == pytest.approx((3.475, 2))
    assert right == pytest.approx((4.525, 2))
    p, r = audit("1.06 2")
    assert [f.severity for f in r.findings] == ["warning"]
    assert r.metrics["plated_slot_rings"][0]["minimum_mm"] == 0.15
    p, r = audit("1.06 2.1", "1.7 .65")
    assert r.metrics["plated_slot_rings"][0]["minimum_mm"] == -0.32
    assert r.findings[0].severity == "error"
    assert p.slot_centerline()[0] == pytest.approx((4, 2.525))
    for drill, extra in [(".65 1.7 (offset .05 0)", ""), (".65 1.7", "(padstack (mode custom))")]:
        p, r = audit("1.06 2.1", drill, extra)
        assert r.status == "FAIL" and not r.metrics["plated_slot_rings"]
        with pytest.raises(ValueError):
            p.slot_centerline()


def test_fit_slot_major_axis_does_not_shadow_its_short_side(tmp_path):
    from rea_hardware import escape_fit as ef, routing

    pcb = tmp_path / "slot.kicad_pcb"
    raw = """(kicad_pcb (footprint "shell" (layer "F.Cu") (at 0 0) (property "Reference" "J1")
            (pad "1" thru_hole oval (at 0 0) (size 1.06 2.1)
                (drill oval .65 1.70) (layers "*.Cu") (net "GND")))
            (segment (start 1 -2) (end 1 2) (width .1) (layer "F.Cu") (net "D") (uuid "t")))"""
    pcb.write_text(raw)
    b = routing.load(pcb)
    for dx, ok in [(0.18, True), (0.35, False)]:
        plan = ef.Plan(
            region_mm=(-1, -1, 2, 3),
            moves_mm={"J1": (dx, 0)},
            copper_gap_mm=0.1,
            hole_gap_mm=0.25,
            lock_uuids={"t"},
        )
        m = ef._plan(b, plan, 5.0)
        assert (m["status"] == "proposed") == ok, m


def _keepout_sample(tmp_path, copper="", *, extra="", code="C101", changes=None, basis="graphic"):
    from rea_hardware import kicad, routing, sexpr
    from rea_hardware.gates import GateResult, package_keepout

    pcb = tmp_path / "wlcsp.kicad_pcb"
    pcb.write_text(f"""(kicad_pcb
      (footprint "ball" (layer "F.Cu") (at 20 10 90)
        (property "Reference" "U1") (property "LCSC" "{code}") {extra}
        (pad "A1" smd circle (at 0 0) (size .2 .2) (layers "F.Cu"))
        (pad "A2" smd circle (at 2 0) (size .2 .2) (layers "F.Cu"))
        (pad "B1" smd circle (at 0 2) (size .2 .2) (layers "F.Cu")))
      {copper})""")
    expected = dict(
        lcsc="C101",
        source="Figure 1",
        sha256="3" * 64,
        basis=basis,
        margin_mm=0.01,
        grid=dict(A1=(0, 0), A2=(2, 0), B1=(0, 2)),
        regions={"a": [(0.8, 0.4), (1.2, 0.4), (1.2, 0.6), (0.8, 0.6)]},
    )
    drawing = package_keepout.Drawing.model_validate({**expected, **(changes or {})})
    result = GateResult("copper", "electrical", "drawing")
    package_keepout.check(
        routing.load(pcb), sexpr.load(pcb), kicad.load_board(pcb).footprints, {"U1": drawing}, result
    )
    return result


def test_package_keepout_rotates_width_and_drill_land_and_screens_margin(tmp_path):
    back = '(segment (start 20.5 7) (end 20.5 11) (width .2) (layer "B.Cu") (uuid "b"))'
    r = _keepout_sample(tmp_path, back)
    assert r.status == "PASS"
    a = r.metrics["package_keepouts"]["U1"]["regions"]["a"]
    assert a["bounds_mm"] == pytest.approx([20.4, 8.8, 20.6, 9.2])
    assert a["gap_mm"] == pytest.approx((0.8**2 + 0.4**2) ** 0.5 - 0.1)
    via = '(via (at 20.745 9) (size .3) (drill .1) (layers "F.Cu" "B.Cu") (uuid "land"))'
    copper = via + back.replace("B.Cu", "F.Cu").replace("20.5", "20.302")
    r = _keepout_sample(tmp_path, copper)
    assert r.status == "FAIL" and r.findings[0].message.startswith("[heuristic]")
    hits = r.metrics["package_keepouts"]["U1"]["regions"]["a"]["findings"]
    assert [(i["id"], i["contact"]) for i in hits] == [("b", True), ("land", True)]
    r = _keepout_sample(tmp_path, via, basis="dimensions")
    assert r.findings[0].message.startswith("[requirement]")
    r = _keepout_sample(tmp_path, via.replace(".745", ".755"), basis="dimensions")
    assert r.findings[0].message.startswith("[heuristic]")
    assert r.metrics["package_keepouts"]["U1"]["regions"]["a"]["gap_mm"] == 0.005
    assert _keepout_sample(tmp_path, via.replace(".745", ".760")).status == "PASS"


def test_package_keepout_rejects_changed_or_distorted_parts(tmp_path):
    for kw in [
        dict(code="C102"),
        dict(extra="(attr smd dnp)"),
        dict(extra='(property "LCSC Part #" "C999")'),
        dict(changes=dict(grid=dict(A1=(0, 0), A2=(2, 0), B1=(0, -2)))),
        dict(changes=dict(grid=dict(A1=(0, 0), A2=(2.1, 0), B1=(0, 2)))),
        dict(changes=dict(grid=dict(A1=(0, 0), A2=(2, 0), B2=(0, 2)))),
    ]:
        r = _keepout_sample(tmp_path, **kw)
        assert r.status == "FAIL" and not r.metrics["package_keepouts"], kw
    for k in [
        dict(grid=dict(A1=(0, 0), A2=(1, 0), A3=(2, 0))),
        dict(regions={"u": [(0, 0), (1, 0), (0, 1), (1, 1)]}),
        dict(sha256="no"),
        dict(margin_mm=-0.01),
    ]:
        with pytest.raises(ValueError):
            _keepout_sample(tmp_path, changes=k)


def test_package_keepout_uses_saved_zone_and_fails_closed(tmp_path):
    zone = """(zone (net "GND") (layer "F.Cu") (uuid "z")
             (filled_polygon (layer "F.Cu") (pts (xy 20 8) (xy 22 8) (xy 22 10) (xy 20 10))))"""
    r = _keepout_sample(tmp_path, zone)
    assert r.metrics["package_keepouts"]["U1"]["regions"]["a"]["findings"][0]["kind"] == "zone"
    assert _keepout_sample(tmp_path, zone.replace("F.Cu", "B.Cu")).status == "PASS"
    for raw in [
        '(zone (net "GND") (layer "F.Cu"))',
        '(gr_line (start 0 0) (end 20 20) (layer "F.Cu"))',
        '(via (at 3 3) (size .2) (drill .1) (layers "F.Cu" "B.Cu") (padstack (mode custom)))',
    ]:
        r = _keepout_sample(tmp_path, raw)
        assert r.status == "FAIL" and r.findings[0].message.startswith("[evidence]")


def _ceramic_result(tmp_path, *, model=None, req=None, change=None):
    from rea_hardware import kicad, routing
    from rea_hardware.gates import GateResult, mlcc

    pcb = tmp_path / "bias.kicad_pcb"
    body = """(kicad_pcb
        (footprint "controller" (layer "F.Cu") (at 0 0)
            (property "Reference" "U1")
            (pad "B7" smd circle (at .4 0) (size .2 .2) (layers "F.Cu") (net "VDD"))
            (pad "A7" smd circle (at .4 .4) (size .2 .2) (layers "F.Cu") (net "GND")))
        (footprint "X5R" (layer "F.Cu") (at 0 2)
            (property "Reference" "C1") (property "Value" "4u7")
            (property "LCSC" "C10") (property "MPN" "ABC")
            (attr smd)
            (pad "1" smd rect (at .0 0) (size .6 .6) (layers "F.Cu") (net "VDD"))
            (pad "2" smd rect (at .8 0) (size .6 .6) (layers "F.Cu") (net "GND"))
            (pad "" smd rect (at .8 0) (size .6 .6) (layers "F.Paste"))))"""
    if change:
        assert change[0] in body
        body = body.replace(*change)
    pcb.write_text(body)
    part = dict(
        source="Chart",
        sha256="4" * 64,
        basis="typical",
        mpn="ABC",
        rated_V=10,
        nominal_uF=4.7,
        tolerance=0.1,
        bias=[[0, 1], [2, 0.6], [4, 0.4]],
    )
    condition = dict(notes="Assumed", role="required", aging=0.05, thermal=0.15, signal=0.2)
    requirement = dict(
        source="Table",
        lcsc="C10",
        electrodes=["1", "2"],
        nets=["VDD", "GND"],
        anchors=["U1.B7", "U1.A7"],
        minimum_rating_V=10,
        max_tolerance=0.1,
        nominal_uF=4.7,
        bias_V=3,
        minimum_uF=1.3,
        max_zero_bias_uF=5.64,
        conditions={"low": condition, "hot": dict(condition, role="sensitivity", signal=0.5)},
    )
    profile = mlcc.Profile(
        parts={"C10": {**part, **(model or {})}}, requirements={"C1": {**requirement, **(req or {})}}
    )
    r = GateResult("mlcc", "electrical", "ceramic")
    mlcc.check(routing.load(pcb), kicad.load_board(pcb).footprints, profile, r)
    return r


def test_ceramic_bias_and_sensitivity_are_distinct(tmp_path):
    r = _ceramic_result(tmp_path)
    row = r.metrics["mlcc"]["C1"]
    assert row["retained"] == pytest.approx(0.5)
    assert row["max_zero_bias_uF"] == pytest.approx(5.17)
    assert row["conditions"]["low"]["effective_uF"] == pytest.approx(4.7 * 0.9 * 0.95 * 0.85 * 0.8 * 0.5)
    assert row["conditions"]["low"]["minimum_retained"] == pytest.approx(
        1.3 / (4.7 * 0.9 * 0.95 * 0.85 * 0.8)
    )
    assert [f.severity for f in r.findings] == ["info"] and r.status == "PASS"
    r = _ceramic_result(tmp_path, req={"minimum_uF": 1.37})
    assert r.status == "FAIL" and r.findings[0].message.startswith("[heuristic]")
    for req in (
        {"bias_V": 4.01},
        {"max_zero_bias_uF": 5.16},
        {"max_tolerance": 0.09},
        {"nominal_uF": 10},
        {"minimum_rating_V": 16},
    ):
        assert _ceramic_result(tmp_path, req=req).status == "FAIL", req


def test_ceramic_rejects_stale_part_or_wrong_return(tmp_path):
    for change in [
        ('"ABC"', '"XYZ"'),
        ('"4u7"', '"1uF"'),
        ('"C10"', '"C11"'),
        ("(attr smd)", "(attr smd dnp)"),
        ("(attr smd)", "(attr through_hole)"),
        ('(net "GND")))', '(net "OTHER")))'),
        ('"2" smd', '"1" smd'),
        ('(net "GND"))\n            (pad ""', '(net "SNS"))\n            (pad ""'),
    ]:
        r = _ceramic_result(tmp_path, change=change)
        assert r.status == "FAIL" and r.findings[0].message.startswith("[evidence]"), change


def test_ceramic_no_extrapolation_and_required_corner(tmp_path):
    for knots in [
        [[0.1, 1], [1, 0.5]],
        [[0, 1], [0, 1]],
        [[0, 1], [1, 0.5], [2, 0.6]],
        [[0, 1], [11, 0.4]],
        [[0, 1], [3, 0]],
    ]:
        with pytest.raises(ValueError):
            _ceramic_result(tmp_path, model={"bias": knots})
    with pytest.raises(ValueError):
        _ceramic_result(
            tmp_path,
            req={"conditions": {"s": dict(role="sensitivity", notes="Stress", aging=0, thermal=0, signal=0)}},
        )
    assert _ceramic_result(tmp_path, req={"anchors": ["C1.1", "U1.A7"]}).status == "FAIL"


def _antenna_layout():
    from shapely import box
    from rea_hardware import routing as rt, sexpr
    from rea_hardware.gates import rf_path

    profile = rf_path.Profile(
        source="drawing",
        sha256="c" * 64,
        antenna="A1",
        window_mm=(6, 0, 9, 2),
        terminals={"1": ("TAIL", (6.5, 1.5)), "2": ("GND", (6.5, 0.5))},
        launch_mm={"TAIL": (6, 1, 7, 2), "GND": (6, 0, 7, 1)},
        line="RF",
        endpoints=("R1.1", "F1.3"),
        width_mm=0.2,
        reference="In1.Cu",
        ground="GND",
        max_bend_deg=45,
    )
    board = rt.Board(
        Path("sample.kicad_pcb"),
        ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
        [
            rt.Pad(r, n, net, x, y, 0.2, 0.2, 0, "rect", "smd", ["F.Cu"])
            for r, n, net, x, y in [
                ("A1", "1", "TAIL", 6.5, 1.5),
                ("A1", "2", "GND", 6.5, 0.5),
                ("F1", "3", "RF", 1, 1.5),
                ("R1", "1", "RF", 5, 1.5),
            ]
        ],
        [
            rt.Track("RF", "F.Cu", 0.2, (1, 1.5), (5, 1.5)),
            rt.Track("TAIL", "F.Cu", 0.2, (5.5, 1.5), (6.5, 1.5)),
        ],
        [],
        [],
        box(0, 0, 10, 5),
        {},
        None,
    )
    root = sexpr.parse("""(kicad_pcb (zone(net "GND")(layer "In1.Cu")(filled_polygon(layer "In1.Cu")
        (pts (xy 0 0)(xy 6 0)(xy 6 5)(xy 0 5)))))""")
    return board, root, profile


def _antenna_review(b, root, cfg):
    from rea_hardware.gates import GateResult, rf_path

    r = GateResult("t", "electrical", "antenna")
    rf_path.check(b, root, cfg, r)
    return r


def test_rf_reference_measures_edges_and_disallows_buried_metal():
    from rea_hardware import sexpr, routing as rt

    b, root, cfg = _antenna_layout()
    r = _antenna_review(b, root, cfg)
    assert r.status == "PASS" and len(r.metrics["rf_path"]["aperture"]) == 4
    # Hole misses the trace centerline but touches the shank. A separate
    # pour in the antenna window must be found even if it is an island.
    b.vias.append(rt.Via("GND", 2, 1.64, 0.3, 0.16))
    root.append(
        sexpr.parse("""(zone(net "+5V")(layer "In2.Cu")(filled_polygon(layer "In2.Cu")
        (island yes)(pts(xy 6 1)(xy 10 1)(xy 10 3)(xy 6 3))))""")
    )
    r = _antenna_review(b, root, cfg)
    row = r.metrics["rf_path"]
    assert r.status == "FAIL" and len(r.findings) == 2
    assert row["aperture"]["In2.Cu"]["unexpected_mm2"] == 3
    assert row["centerline_gap_mm"] == 0 and row["uncovered_mm2"] > 0
    assert row["edge_margin_mm"] == pytest.approx(-0.04)


def test_rf_antenna_launch_does_not_exempt_a_whole_net_or_inner_layers():
    from rea_hardware import routing as rt

    b, root, cfg = _antenna_layout()
    for net, layer, end in [
        ("GND", "B.Cu", (6.5, 0.5)),
        ("TAIL", "In2.Cu", (6.2, 1.5)),
        ("TAIL", "F.Cu", (8, 1.5)),
    ]:
        b.tracks.append(rt.Track(net, layer, 0.1, (6.35, end[1]), end))
        assert _antenna_review(b, root, cfg).status == "FAIL"
        b.tracks.pop()
    b.pads[0].net = "GND"
    assert _antenna_review(b, root, cfg).status == "FAIL"
    b.pads[0].net = "TAIL"
    b.pads[0].x += 0.05
    assert _antenna_review(b, root, cfg).status == "FAIL"
    with pytest.raises(ValueError):
        type(cfg).model_validate({**cfg.model_dump(), "window_mm": (6, 0, 6, 1)})


def test_rf_line_rejects_changed_endpoints_unexpected_branches_and_acute_bends():
    from rea_hardware import routing as rt

    b, root, cfg = _antenna_layout()
    b.tracks[0].w = 0.1
    assert _antenna_review(b, root, cfg).status == "FAIL"
    b.tracks[0].w = 0.2
    b.tracks[0].b = (4, 1.5)
    assert _antenna_review(b, root, cfg).status == "FAIL"
    b.tracks.append(rt.Track("RF", "F.Cu", 0.2, (4, 1.5), (5, 1.5)))
    assert _antenna_review(b, root, cfg).status == "PASS"
    b.tracks.append(rt.Track("RF", "F.Cu", 0.2, (4, 1.5), (3, 2.5)))
    assert _antenna_review(b, root, cfg).status == "FAIL"
    b.tracks.pop()
    b.tracks[0].b = (3, 4)
    b.tracks[-1].a = (3, 4)
    r = _antenna_review(b, root, cfg)
    assert r.status == "FAIL" and r.metrics["rf_path"]["max_bend_deg"] > 90


def test_uniform_modal_fields_in_vacuum_and_buried_dielectric():
    from dataclasses import replace
    from rea_hardware.quasitem import Section, solve

    air = Section(0.12, 0.018, 0.1, 1, lid=0.22)
    for mode in ("single", "odd", "even"):
        geom = replace(air, pair_gap=None if mode == "single" else 0.13)
        u = solve(geom, mode)
        d = solve(replace(geom, dk=4), mode)
        assert u["effective_dk"] == pytest.approx(1)
        assert d["effective_dk"] == pytest.approx(4)
        assert d["modal_ohm"] == pytest.approx(u["modal_ohm"] / 2)
        assert d["delay_ps_mm"] == pytest.approx(2e9 / 299792458)
        assert d["cap_pF_m"] == pytest.approx(4 * u["vacuum_pF_m"])


def test_thin_line_limit_scaling_symmetry_and_mask():
    from dataclasses import replace
    from rea_hardware.quasitem import Section, solve

    # W/H=1, epsilon=4. Compare to thin-conductor Hammerstad-Jensen.
    a = Section(0.1, 0.0001, 0.1, 4.0)
    u, h = 1, 4
    A = 1 + math.log((u**4 + (u / 52) ** 2) / (u**4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3.0) / 18.7
    B = 0.564 * ((h - 0.9) / (h + 3)) ** 0.053
    effective = (h + 1) / 2 + (h - 1) / 2 * (1 + 10 / u) ** (-A * B)
    factor = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    impedance = 59.9585 * math.log(factor / u + math.sqrt(1 + (2 / u) ** 2)) / math.sqrt(effective)
    row = solve(a, resolution=128)
    assert row["modal_ohm"] == pytest.approx(impedance, rel=0.015)
    assert row["effective_dk"] == pytest.approx(effective, rel=0.01)
    b = Section(0.108, 0.035, 0.0764, 3.91)
    m = replace(b, mask=0.01524, mask_base=0.03048)
    assert solve(b)["modal_ohm"] > solve(m)["modal_ohm"] > solve(replace(m, guard_gap=0.15))["modal_ohm"]
    assert solve(b)["modal_ohm"] == pytest.approx(solve(Section(1.08, 0.35, 0.764, 3.91))["modal_ohm"])
    assert solve(m, resolution=96, extent=38)["modal_ohm"] == pytest.approx(
        solve(m, resolution=48)["modal_ohm"], abs=0.25
    )
    p = replace(m, pair_gap=0.13)
    assert solve(p, "odd")["modal_ohm"] < solve(m)["modal_ohm"] < solve(p, "even")["modal_ohm"]
    with pytest.raises(ValueError):
        solve(p)
    with pytest.raises(ValueError):
        solve(m, "odd")
    for changes in (
        dict(dk=0),
        dict(guard_gap=-1),
        dict(mask=float("nan")),
        dict(mask_base=0.12),
        dict(lid=0.1),
    ):
        with pytest.raises(ValueError):
            replace(m, **changes)


def test_parallel_trace_overlap_reports_unmodeled_length_and_fails_wrong_stack():
    from types import SimpleNamespace as N
    from rea_hardware import hispeed, routing as rt
    from rea_hardware.gates import GateResult, line_sections as ls

    st = hispeed.Stack(copper=["F.Cu", "B.Cu"], cu_t={"F.Cu": 0.035, "B.Cu": 0.035}, gaps=[(0.0764, 3.91)])
    p = rt.Track("USB_DP", "F.Cu", 0.1, (0, 0), (6, 0))
    q = rt.Track("USB_DM", "F.Cu", 0.1, (7, 0.21), (1, 0.21))
    b = N(tracks=[p, q], stack=st)
    cfg = ls.Profile(
        groups=["USB"], basis="test", mask_mm=0.01, mask_dk=3.8, tolerance=0.1, report_length_mm=1
    )
    group = N(name="USB", kind="diff_pairs", nets=["USB_DP", "USB_DM"], diff_impedance_ohm=90)

    def check():
        r = GateResult("test", "electrical", "parallel")
        ls.check(b, [group], cfg, r)
        return r

    r = check()
    key = "USB_DP/USB_DM"
    assert r.status == "PASS"
    row = r.metrics["line_sections"]["paths"][key]
    assert row["unmodeled_mm"] == [1, 1] and row["modeled_mm"] == 5
    assert row["sections"][0]["geometry"]["pair_gap"] == pytest.approx(0.11)
    # Second, folded P line faces the same N segment. The two overlaps
    # must never be counted twice, including reversed directions.
    b.tracks.append(rt.Track("USB_DP", "F.Cu", 0.1, (2, 0.4), (4, 0.4)))
    r = check()
    row = r.metrics["line_sections"]["paths"][key]
    assert row["modeled_mm"] == 5 and len(row["sections"]) == 2
    b.tracks.pop()
    q.layer = "B.Cu"
    assert check().status == "FAIL"
    q.layer = "F.Cu"
    q.w = 0.11
    assert check().status == "FAIL"
    q.w = 0.1
    st.gaps = [(0.32, 3.91)]
    assert check().status == "FAIL"
    st.gaps = []
    assert check().status == "FAIL"
    group.name = "other"
    assert check().status == "FAIL"


def test_same_inner_line_changes_with_declared_planes_and_hdi_spacing():
    from rea_hardware import hispeed, quasitem
    from rea_hardware.gates import hdi, line_sections

    cfg = line_sections.Profile(
        basis="controlled comparison",
        extra_ohm={"DQ": 50},
        tolerance=0.1,
        report_length_mm=1,
        mask_mm=0.01524,
        mask_dk=3.8,
    )
    layers = ["F.Cu", *(f"In{i}.Cu" for i in range(1, 9)), "B.Cu"]
    gaps, copper = hdi.dimensions("JLCH10161HN1-1078")
    st = hispeed.Stack(
        copper=layers,
        cu_t=dict(zip(layers, copper, strict=True)),
        gaps=[(d, 4.2) for d in gaps],
        power_layers={"In1.Cu", "In4.Cu"},
    )
    far = line_sections.section(st, "In2.Cu", 0.09, None, cfg)
    assert far.height == 0.25 and far.lid == pytest.approx(0.336)
    st.power_layers = {"In1.Cu", "In3.Cu"}
    near = line_sections.section(st, "In2.Cu", 0.09, None, cfg)
    assert near.height == 0.0708 and near.lid == 0.25
    assert quasitem.solve(near)["modal_ohm"] < quasitem.solve(far)["modal_ohm"] - 15
    assert hdi.dimensions("JLCH101611N1-1078D")[0][2] == 0.246


def test_sheet_kcl_refines_once_and_still_rejects_unstable_solver(monkeypatch):
    from rea_hardware.gates import dc_drop as dc

    mesh = dc.Mesh()
    mesh.barrel("start", "end", 1.5, 0.15, "test")
    args = ({"start": -0.7, "end": 0.7}, "start", 85, 20)
    good = mesh.solve(*args)
    original = dc.spsolve
    calls = []

    def biased_once(mat, b):
        calls.append(1)
        return original(mat, b) + (1e-6 if len(calls) == 1 else 0)

    monkeypatch.setattr(dc, "spsolve", biased_once)
    recovered = mesh.solve(*args)
    assert recovered["refinements"] == 1 and len(calls) == 2
    assert recovered["drop_mV"] == pytest.approx(good["drop_mV"])
    assert recovered["residual_A"] < 1e-6
    monkeypatch.setattr(dc, "spsolve", lambda a, b: original(a, b) + 1e-6)
    with pytest.raises(ValueError, match="unstable DC solve"):
        mesh.solve(*args)


def test_sheet_large_conductance_scale_and_dangling_branch():
    import numpy as np
    from rea_hardware.gates import dc_drop as dc

    mesh = dc.Mesh()
    for key in ("a", "b", "c"):
        mesh._port(key)
    # A 10 mOhm path and a near-perfect short at nearly equal potential.
    mesh.edges.append((np.array([0, 1]), np.array([1, 2]), 1.7241e-5 * np.array([100.0, 1e15]), "L"))
    r = mesh.solve({"a": -0.7, "b": 0.7}, "a", 20, 20)
    assert r["residual_A"] < 1e-6
    assert r["drop_mV"]["b"] == pytest.approx(7, rel=2e-6)
    assert r["drop_mV"]["c"] == pytest.approx(7, rel=2e-6)
    assert r["loss_mW"] == pytest.approx(4.9, rel=2e-6)


def _feedback_design():
    from rea_hardware.gates import feedback as f

    divider = f.Divider(
        source="Test IC",
        assumptions="Independent corners",
        regulator_lcsc="C1",
        regulator_mpn="IC",
        fb="U1.1",
        ground="U1.2",
        output_net="VCC",
        ground_net="GND",
        reference_V=(0.60, 0.60),
        bias_nA=(-50, 50),
        max_delta_K=0,
        upper=f.Resistor(
            lcsc="C2", mpn="Top", outside="R1.1", junction="R1.2", ohm=40000, tolerance=0, tcr_ppm_K=0
        ),
        lower=f.Resistor(
            lcsc="C3", mpn="Bottom", outside="R2.2", junction="R2.1", ohm=10000, tolerance=0, tcr_ppm_K=0
        ),
        loads={
            "device": f.Load(
                lcsc="C4", source="fixture", contacts=("U2.1", "U2.2"), limits_V=(2.9, 3.1), reserve_mV=5
            )
        },
    )
    board = SimpleNamespace(
        pads=[
            SimpleNamespace(ref=ref, num=str(i), net=net, layers=["F.Cu"])
            for ref, nets in [
                ("U1", ["FB", "GND"]),
                ("U2", ["VCC", "GND"]),
                ("R1", ["VCC", "FB"]),
                ("R2", ["FB", "GND"]),
            ]
            for i, net in enumerate(nets, 1)
        ]
    )
    parts = [
        SimpleNamespace(ref=ref, fields={"MPN": mpn, "LCSC": code}, value=value, dnp=False)
        for ref, mpn, code, value in [
            ("U1", "IC", "C1", "test"),
            ("U2", "receiver", "C4", "test"),
            ("R1", "Top", "C2", "40k"),
            ("R2", "Bottom", "C3", "10k"),
        ]
    ]
    drops = {
        "VCC": {"drop_mV": {"R1.1": 10, "U2.1": 35}},
        "GND": {"drop_mV": {"U1.2": -4, "R2.2": -9, "U2.2": -10}},
    }
    return divider, board, parts, drops


def test_feedback_ground_reference_sign_tolerance_bias_and_gauge():
    from rea_hardware.gates import feedback as f

    c, _, _, d = _feedback_design()
    load = c.loads["device"]
    power = d["VCC"]["drop_mV"]
    gnd = d["GND"]["drop_mV"]
    v = f.interval(c, load, power, gnd)
    # 3 V -25 mV supply loss -6 mV return -5 mV shunt rise *4 +/-2 mV bias.
    assert v["min_V"] == pytest.approx(2.947)
    assert v["max_V"] == pytest.approx(2.951)
    assert v["low_margin_mV"] == pytest.approx(42)
    assert (
        f.interval(c, load, {k: x + 50 for k, x in power.items()}, {k: x - 90 for k, x in gnd.items()}) == v
    )
    c.max_delta_K = 60
    c.lower.tcr_ppm_K = 200
    c.upper.tolerance = 0.01
    span = f.interval(c, load, power, gnd)
    assert span["min_V"] < 2.90 and span["max_V"] > 3.0
    c.lower.tcr_ppm_K = 20000
    with pytest.raises(ValueError, match="TCR"):
        f.interval(c, load, power, gnd)


@pytest.mark.parametrize(
    "issue",
    [
        "none",
        "bias",
        "over",
        "dc",
        "shunt",
        "supply",
        "code",
        "mpn",
        "load",
        "value",
        "absent",
        "extra",
        "dnp",
    ],
)
def test_feedback_checks_low_high_and_fitted_terminals(issue):
    from rea_hardware.gates import GateResult, feedback

    cfg, board, parts, drops = _feedback_design()
    r = GateResult("test", "electrical", "limits")
    if issue != "dc":
        r.metrics["dc_drop"] = {"full": {"role": "required", "rails": drops}}
    if issue == "bias":
        cfg.bias_nA = (-1500, 0)
    if issue == "over":
        cfg.loads["device"].limits_V = (2.80, 3.0)  # passes under load, fails on flat copper
    if issue == "shunt":
        board.pads[-1].net = "FB"
    if issue == "supply":
        board.pads[2].net = "OTHER"
    if issue == "code":
        parts[0].fields["LCSC Part"] = "C77"
    if issue == "mpn":
        parts[2].fields["MPN"] = "unknown"
    if issue == "load":
        parts[1].fields["LCSC"] = "C400"
    if issue == "dnp":
        parts[-1].dnp = True
    if issue == "value":
        parts[-1].value = "1k"
    if issue == "absent":
        del drops["GND"]["drop_mV"]["U1.2"]
    if issue == "extra":
        board.pads.append(SimpleNamespace(ref="R3", num="1", net="FB", layers=["F.Cu"]))
    feedback.check(board, parts, {"x": cfg}, r)
    assert (r.status == "PASS") == (issue == "none"), r.findings
    if issue == "none":
        a = r.metrics["feedback"]["x"]["cases"]["full"]["device"]
        assert a["flat_max_V"] == pytest.approx(3.002)
        assert a["controller_minus_shunt_mV"] == -5
    if issue == "over":
        assert "high margin" in r.findings[0].message


def test_smd_drawing_registered_stencil_and_mask():
    from rea_hardware.gates import lands

    fp, c = _smd_land_case()
    aperture = '(pad "" smd roundrect (at -0.325 0 90) (size 0.21 0.21) (layers "F.Paste") (roundrect_rratio 0.2380952381))'
    part = fp.replace('"F.Cu" "F.Paste" "F.Mask")', '"F.Cu" "F.Mask") (solder_mask_margin 0.025)', 1)
    pcb = part[:-1] + aperture + ")"
    stencil = dict(at=[-0.325, 0], size=[0.21, 0.21], shape="roundrect", corner_ratio=0.2380952381)
    data = c.model_dump() | dict(mask_margin_mm={"1": 0.025}, separate_paste={"1": stencil})
    spec = lands.Drawing(**data)
    assert _check_smd(pcb, spec).status == "PASS"
    assert _check_smd(pcb, c).status == "FAIL"
    assert _check_smd(fp, spec).status == "FAIL"
    for bad in (
        part,
        pcb[:-1] + aperture + ")",
        pcb.replace("0.025", "-0.025"),
        pcb.replace("0.025", "0.026"),
        pcb.replace("(solder_mask_margin 0.025)", ""),
        pcb.replace('"F.Cu" "F.Mask"', '"F.Cu" "F.Paste" "F.Mask"'),
        pcb.replace("0.21 0.21", "0.2 0.21"),
        pcb.replace("0.2380952381", "0.15"),
        pcb.replace('(layers "F.Paste")', '(layers "F.Paste" "F.Cu")'),
        pcb.replace('(layers "F.Paste")', '(layers "F.Paste")(net "GND")'),
        pcb.replace("roundrect (at -0.325", "roundrect (at -0.3"),
        pcb.replace("roundrect (at -0.325", "roundrect (at 0.325"),
    ):
        assert _check_smd(bad, spec).status == "FAIL"
    for edit in (
        dict(mask_margin_mm={"3": 0.025}),
        dict(mask_margin_mm={"1": -0.18}),
        dict(separate_paste={"2": stencil}),
    ):
        with pytest.raises(ValueError):
            lands.Drawing(**(data | edit))


def _power_path():
    from types import SimpleNamespace as NS
    from rea_hardware import routing as rt
    from rea_hardware.gates import protection, GateResult, dc_drop

    p = dict(lcsc="C11", mpn="port")
    sw = dict(
        lcsc="C12",
        mpn="switch",
        source="example",
        assumptions="bounded",
        vin="U.1",
        vout="U.2",
        ground="U.3",
        control={"U.4": "ON"},
        unused=["U.5"],
        ilim="U.6",
        resistor=dict(
            lcsc="C13", mpn="resistor", outside="R.2", junction="R.1", ohm=1500, tolerance=0.01, tcr_ppm_K=200
        ),
        delta_K=60,
        gain_A=1.18,
        exponent=1.072,
        error_fraction=0.27,
        domain_kohm=[0.61, 19.2],
        ron_mohm=54,
        ceiling_A=1,
        max_track_mm=2,
        max_vias=0,
        local={"U.1": dict(lcsc="C14", mpn="capacitor", hot="C.1", cold="C.2", min_nominal_uF=1, max_mm=2)},
    )
    cfg = protection.Profile(
        input_pin="J.1",
        return_pin="J.2",
        ground_net="G",
        connector=p,
        supply_V=5,
        switches={"U": sw},
        paths={
            "port": dict(
                chain=["U"], output_pin="K.1", return_pin="K.2", loads_A={"K.1": 0.5}, min_V=4.75, connector=p
            )
        },
    )
    parts = {
        r: NS(ref=r, value=val, fields=dict(LCSC=code, MPN=mpn), dnp=False, side="top")
        for r, (val, code, mpn) in dict(
            J=("J", "C11", "port"),
            K=("K", "C11", "port"),
            U=("sw", "C12", "switch"),
            R=("1.5k", "C13", "resistor"),
            C=("1uF", "C14", "capacitor"),
        ).items()
    }
    pads = {
        f"{ref}.{i}": NS(ref=ref, num=str(i), net=n, layers=["F.Cu"], x=0 if ref != "C" else 1, y=0)
        for ref, nets in dict(J="A G ON", K="B G", U="A B G ON NC SET", R="SET G", C="A G").items()
        for i, n in enumerate(nets.split(), 1)
    }
    board = NS(pads=list(pads.values()), tracks=[rt.Track("SET", "F.Cu", 0.1, (0, 0), (1, 0))], vias=[])
    path = {"A": ("J.1", "U.1"), "B": ("U.2", "K.1"), "G": ("K.2", "J.2")}
    budgets = [dc_drop.Budget(name="port", available_mV=250, fixed_mV=27, path=path)]
    case = dc_drop.Case(
        name="dc",
        role="required",
        copper_C=45,
        wall_um=20,
        currents_A={net: {s: -0.5, t: 0.5} for net, (s, t) in path.items()},
        budgets=budgets,
    )
    solved = {"dc": {"budgets": {"port": dict(available_mV=250, fixed_mV=27, margin_mV=20)}}}

    def check(supply=None):
        result = GateResult("example", "electrical", "test")
        result.metrics["dc_drop"] = solved
        protection.check(board, list(parts.values()), cfg, NS(cases=[case]), result, supply)
        return result

    return NS(**locals())


def test_protection_limits_and_source_headroom():
    t = _power_path()
    result = t.check()
    assert result.status == "PASS"
    row = result.metrics["protection"]["devices"]["U"]
    assert row["min_A"] == pytest.approx(0.544815, abs=1e-6)
    assert row["nominal_A"] == pytest.approx(0.764033, abs=1e-6)
    assert row["max_A"] == pytest.approx(0.993609, abs=1e-6)
    path = result.metrics["protection"]["paths"]["dc"]["port"]
    assert path["extra_source_mohm"] == 40
    assert path["minimum_connector_V"] == pytest.approx(4.98)
    t.cfg.switches["U"].ceiling_A = 0.98
    assert t.check().status == "FAIL"
    t.cfg.switches["U"].ceiling_A = 1.1
    t.cfg.switches["U"].error_fraction = 0.35
    assert t.check().status == "FAIL"
    t.case.role = "sensitivity"
    assert t.check().status == "PASS" and t.check().findings


def test_protection_fitted_parts_and_topology():
    for pin in ("U.1", "U.2", "U.3", "U.4", "U.5", "U.6", "C.1", "C.2", "R.1", "R.2", "J.2", "K.1", "K.2"):
        t = _power_path()
        t.pads[pin].net = "SET" if pin == "U.5" else "OPEN"
        assert t.check().status == "FAIL", pin
    for mutate in (
        lambda t: t.parts["U"].fields.update(MPN="other"),
        lambda t: t.parts["R"].fields.update(JLC="C999"),
        lambda t: setattr(t.parts["C"], "dnp", True),
        lambda t: setattr(t.parts["C"], "value", "0.1uF"),
        lambda t: setattr(t.parts["C"], "side", "bottom"),
        lambda t: setattr(t.pads["C.1"], "x", 4),
        lambda t: setattr(t.parts["R"], "value", "2k"),
        lambda t: t.board.pads.append(t.pads["R.1"]),
        lambda t: t.board.pads.append(t.NS(ref="TP", num="1", net="SET", layers=["F.Cu"])),
        lambda t: t.board.vias.append(t.NS(net="SET")),
        lambda t: t.board.tracks.clear(),
    ):
        t = _power_path()
        mutate(t)
        assert t.check().status == "FAIL"


def test_protection_requires_loaded_case_and_valid_law():
    for mutate in (
        lambda t: t.solved.clear(),
        lambda t: t.case.budgets.clear(),
        lambda t: t.budgets[0].path.clear(),
        lambda t: setattr(t.budgets[0], "fixed_mV", 24),
        lambda t: setattr(t.budgets[0], "available_mV", 251),
        lambda t: t.case.currents_A["B"].update({"K.1": 0.45}),
        lambda t: t.case.currents_A["G"].update({"K.2": -0.4}),
        lambda t: t.case.currents_A["B"].update({"U.2": -0.1}),
        lambda t: t.case.currents_A["A"].update({"U.1": 0.51}),
        lambda t: t.case.currents_A["A"].update({"X.1": -0.03}),
    ):
        t = _power_path()
        mutate(t)
        assert t.check().status == "FAIL"
    t = _power_path()
    for bad in (
        dict(domain_kohm=[1.5, 2]),
        dict(error_fraction=1),
        dict(ground="U.1"),
        dict(unused=["W.5"]),
        dict(gain_A=float("inf")),
    ):
        with pytest.raises(ValueError):
            t.protection.Switch(**(t.sw | bad))
    s = t.NS(limit_A=0.55, source_V=5, external_A=0.5, limit_tolerance=0.1, resistor_tolerance=0.02)
    assert t.check(s).status == "PASS"
    s.external_A = 0.49
    assert t.check(s).status == "FAIL"
    s.external_A = 0.5
    s.limit_A = 1
    assert t.check(s).status == "FAIL"


# ----------------------------------------------------------------------------- v255 (19 Dec): DDR3 point-to-point
def _ddr3_board(dq_len=10.0, dqs_len=10.0, ck_len=10.0, ba_len=10.0, odt_len=10.0):
    from rea_hardware import hispeed
    from rea_hardware.gates import ddr

    st = hispeed.Stack(copper=["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"],
                       gaps=[(0.0994, 4.1), (0.55, 4.6), (0.1088, 4.16), (0.55, 4.6), (0.0994, 4.1)],
                       cu_t={"F.Cu": 0.035, "In1.Cu": 0.0152, "In2.Cu": 0.0152, "In3.Cu": 0.0152, "In4.Cu": 0.0152,
                             "B.Cu": 0.035})
    S = hispeed.Seg
    segs = [S("DDR_DQ0", "F.Cu", 0.12, (0, 0), (dq_len, 0), dq_len),
            S("DDR_DQS0_P", "F.Cu", 0.1, (0, 1.0), (dqs_len, 1.0), dqs_len),
            S("DDR_DQS0_N", "F.Cu", 0.1, (0, 1.25), (dqs_len, 1.25), dqs_len),
            S("DDR_CK_P", "F.Cu", 0.1, (0, 3), (ck_len, 3), ck_len),
            S("DDR_CK_N", "F.Cu", 0.1, (0, 3.25), (ck_len, 3.25), ck_len),
            S("DDR_BA1", "F.Cu", 0.12, (0, 5), (ba_len, 5), ba_len),
            S("DDR_ODT", "F.Cu", 0.12, (0, 6), (odt_len, 6), odt_len)]
    nets = [s.net for s in segs]
    pads = []
    for s in segs:
        pads += [ddr.Pad(s.net, s.a, {s.layer}, 0.15, "U1", False), ddr.Pad(s.net, s.b, {s.layer}, 0.15, "UD1", True)]
    return ddr.BoardDDR(segs, st, [], pads, [], nets, dram=[("UD1", "K4B4G1646E-BYMA")], dram_nets=set(nets))


def test_v255_ddr3_point_to_point_rules():
    """v254 skipped DDR3 ('not LPDDR'). A K4B DDR3 now gets the Micron TN-41-13 budget set: BA/RAS/CAS/WE are
    command/address, ODT is matched with them, DQ within 22 ps of its DQS, CA within 44 ps of CK."""
    from rea_hardware.gates import ddr
    from rea_hardware.gates.electrical import is_dram_part

    assert is_dram_part("K4B4G1646E-BYMA") and is_dram_part("MT41K256M16TW-107 IT:P")
    assert ddr.classify("DDR_BA1").role == "ca" and ddr.classify("DDR_WE_N").role == "ca"
    assert ddr.classify("DDR_RAS_N").role == "ca" and ddr.classify("DDR_CAS_N").role == "ca"
    assert ddr.classify("DDR_VREF").role == "vref" and ddr.classify("DDR_CS_N").role == "cs"
    assert ddr.is_ddr3("K4B4G1646E-BYMA") and not ddr.is_ddr3("MT53E256M32D2DS LPDDR4")
    r = _Res()
    assert ddr.check(r, _ddr3_board(), [], None)
    assert "TN-41-13" in r.metrics["ddr_rules"]
    assert not [e for e in r.errors if "byte's DQS" in e or "vs CK" in e], r.errors
    r = _Res()
    ddr.check(r, _ddr3_board(dq_len=15.0), [], None)  # ~5 mm (> 22 ps) longer than its DQS
    assert any("DDR_DQ0" in e and "byte's DQS" in e and "TN-41-13" in e for e in r.errors), r.errors
    r = _Res()
    ddr.check(r, _ddr3_board(ba_len=20.0, odt_len=20.0), [], None)  # 10 mm (> 44 ps) longer than CK
    assert any("DDR_BA1" in e and "vs CK" in e for e in r.errors) and any("DDR_ODT" in e and "vs CK" in e
                                                                        for e in r.errors), r.errors
    r = _Res()
    ddr.check(r, _ti_board(14.0, 14.0, gap=0.46, ck_len=15.0), [], None)  # LPDDR4 keeps the Rockchip default
    assert "TN-41-13" not in r.metrics["ddr_rules"]
# ---------------------------------------------------------------------- v256 (19 Dec): rule areas are not keepouts
def test_v256_freerouting_export_drops_rule_areas_that_forbid_nothing(tmp_path):
    """A rule area that only scopes DRC rules must not reach FreeRouting as a keepout (tau-zero: 2444 fixed
    violations, both BGA fields walled off); a real track/via keepout still does."""
    import shutil
    import subprocess

    from rea_hardware import route

    py = shutil.which("python3")
    if not py or subprocess.run([py, "-c", "import pcbnew"], capture_output=True).returncode:
        pytest.skip("no system pcbnew")
    pcb = tmp_path / "b.kicad_pcb"
    make = tmp_path / "make.py"
    make.write_text(f'''
import pcbnew
b = pcbnew.BOARD()
for (x0, y0), (x1, y1) in (((0, 0), (20, 0)), ((20, 0), (20, 20)), ((20, 20), (0, 20)), ((0, 20), (0, 0))):
    s = pcbnew.PCB_SHAPE(b); s.SetShape(pcbnew.SHAPE_T_SEGMENT); s.SetLayer(pcbnew.Edge_Cuts)
    s.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(x0), pcbnew.FromMM(y0)))
    s.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(x1), pcbnew.FromMM(y1))); b.Add(s)
for name, forbid in (("neck_U1", False), ("keepout_ant", True)):
    z = pcbnew.ZONE(b); z.SetIsRuleArea(True); z.SetZoneName(name); z.SetLayer(pcbnew.F_Cu)
    z.SetDoNotAllowTracks(forbid); z.SetDoNotAllowVias(forbid); z.SetDoNotAllowZoneFills(False)
    z.SetDoNotAllowPads(False); z.SetDoNotAllowFootprints(False)
    o = z.Outline(); o.NewOutline(); x = 2 if forbid else 10
    for dx, dy in ((0, 0), (5, 0), (5, 5), (0, 5)):
        o.Append(pcbnew.FromMM(x + dx), pcbnew.FromMM(2 + dy))
    b.Add(z)
pcbnew.SaveBoard("{pcb}", b)
''')
    subprocess.run([py, str(make)], check=True, capture_output=True)
    script = tmp_path / "io.py"
    script.write_text(route._PCBNEW)
    dsn = tmp_path / "b.dsn"
    subprocess.run([py, str(script), "export", str(pcb), str(dsn), "0"], capture_output=True)
    text = dsn.read_text()
    assert text.count("keepout") == 1, text[text.find("(structure"):][:1500]


# ---------------------------------------------------------------- v257 (19 Dec): plane taps on standard boards
def test_v257_plane_taps_pick_open_plane_pads():
    """KiCad's unconnected pads of nets that own inner-layer fill are the plane-tap candidates; other nets and
    non-pad items are not."""
    from shapely.geometry import box

    from rea_hardware import planetap

    assert planetap.parse_pad("Pad 2 [GND] of C11 on B.Cu") == ("C11", "2", "GND", "B.Cu")
    assert planetap.parse_pad("Pad A9 [+1V35_VCC_DRAM] of UD1 on F.Cu") == ("UD1", "A9", "+1V35_VCC_DRAM", "F.Cu")
    assert planetap.parse_pad("Track [GND] on F.Cu, length 1.0 mm") is None
    zones = [("In1.Cu", "GND", box(0, 0, 10, 10), ""), ("In4.Cu", "+3V3", box(0, 0, 5, 5), ""),
             ("F.Cu", "SIG", box(0, 0, 1, 1), ""), ("In2.Cu", "GND", box(20, 20, 21, 21), "not_allowed")]
    planes = planetap.plane_nets(zones, {"In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu"})
    assert set(planes) == {"GND", "+3V3"} and planes["GND"].area == 100
    drc = {"unconnected_items": [
        {"items": [{"description": "Pad 2 [GND] of C11 on B.Cu"}, {"description": "Pad 1 [GND] of C12 on F.Cu"}]},
        {"items": [{"description": "Pad 2 [GND] of C11 on B.Cu"}, {"description": "Track [GND] on F.Cu"}]},
        {"items": [{"description": "Pad 1 [SIG] of R1 on F.Cu"}, {"description": "Pad 2 [SIG] of R2 on F.Cu"}]}]}
    assert planetap.open_pads(drc, set(planes)) == [("C11", "2", "GND", "B.Cu"), ("C12", "1", "GND", "F.Cu")]


def test_v258_freerouting_ignores_classes_by_setting_without_fanout():
    from rea_hardware.route import ignore_args

    assert ignore_args(None) == [] and ignore_args([]) == []
    args = ignore_args(["HS_DDR_CA", "Power"])
    assert "--router.autorouter.ignore_net_classes=HS_DDR_CA,Power" in args
    assert "--router.fanout.enabled=false" in args  # the fan-out stage would stub the ignored classes
    assert "-inc" not in args  # deprecated: FreeRouting 2.5 warns and routes every class


def test_v259_lane_target_keeps_short_members_in_window_and_join_keeps_copper():
    from rea_hardware.tune import lane_target

    # tau-zero byte 0 after DQS0 moved to In2 (ps, DQS at 0): members -8..+29, no room to lengthen them
    t = lane_target(0.0, 0.0, [-8, 1, 5, 6, 11, 12, 17, 20, 29], 22.0)
    assert 29 - t <= 22 and t - (-8) <= 22  # every member inside +-22 without touching them
    # members that fit easily: unchanged (reference stays at its own level)
    assert lane_target(0.0, 0.0, [0, 4, 10], 22.0) == 0.0
    # CA against CK, spread 85 ps over +-44 (both 10% margins cannot be kept): centred on the spread
    assert abs(lane_target(0.0, 0.0, [-13, 20, 50, 72], 44.0) - 29.5) < 1e-9
    # a spread rule (lane_spread) keeps the old level: longest member - spread
    assert lane_target(0.0, 0.0, [-30, 40], 22.0, lane_spread=10.0) == 30.0
    # never below the pair's own level
    assert lane_target(50.0, 48.0, [-8, 29], 22.0) == 50.0

    import inspect

    from rea_hardware import cli, hsroute

    # join --layers In2.Cu: the router's contested cells on a pad's own layer (F.Cu) have no grid
    assert "g = grids.get(L)" in inspect.getsource(hsroute.negotiate_open)
    src = inspect.getsource(cli)
    assert '"--keep-copper"' in src and "keep=keep)" in inspect.getsource(cli.cmd_join)
