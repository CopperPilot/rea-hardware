"""Renderer: config YAML round trip, stand-in geometry, dummy posing, and a 2-frame smoke render with the quality
gate (skipped when the phase-1 replays are not on this machine)."""

from pathlib import Path

import numpy as np
import pytest

from rea_hardware.vehicle.render.config import RenderConfig, preset

RUN = Path("/media/NG/rea-hardware/runs/mushak-phase1/dynamics")


def test_config_yaml_round_trip():
    c = preset("D3")
    c.vehicle.body_panels = "section"
    c.look.environment = "studio"
    c2 = RenderConfig.from_yaml(c.to_yaml())
    assert c2.to_dict() == c.to_dict()
    c3 = c.update({"overlays": {"com_marker": True}, "vehicle": {"frame_colouring": "von_mises"}})
    assert c3.overlays.com_marker and c3.vehicle.frame_colouring == "von_mises" and c3.look.environment == "studio"
    with pytest.raises(KeyError):
        RenderConfig.from_dict({"look": {"no_such_field": 1}})


def test_standin_geometry_and_dummy_pose():
    from rea_hardware.vehicle import model as vm
    from rea_hardware.vehicle.render import vehicle_geom as VG
    from rea_hardware.vehicle.render.dummy import Dummy
    from rea_hardware.vehicle.render.engine import RIDER_ANKLE

    m = vm.load("rough_scooter")
    g = VG.build(m.raw, m.hardpoints)
    bodies = g.by_body()
    for b in ("chassis", "steer", "forklow", "fwheel", "rwheel", "swingarm"):
        assert bodies.get(b), b
    assert any(p.group == "frame" for p in g.parts) and any(p.group == "panel" for p in g.parts)
    d = Dummy()
    I = np.eye(4)  # noqa: E741
    J = d.joints(I, I, (g.points["grip_L"], g.points["grip_R"]), m.hardpoints["seat"], RIDER_ANKLE)
    s = d.occ.seg
    for side in ("L", "R"):  # limb IK keeps segment lengths (within reach)
        assert np.linalg.norm(J[f"KNEE_{side}"] - J[f"HIP_{side}"]) == pytest.approx(s["thigh"]["L"], abs=1e-6)
        assert np.linalg.norm(J[f"EL_{side}"] - J[f"SH_{side}"]) == pytest.approx(s["upper_arm"]["L"], abs=1e-6)
        assert J[f"ANK_{side}"][2] > g.points["floor_z"]  # feet on, not through, the floorboard
    assert J["MIDH"][2] > g.points["seat_top"]  # pelvis above the cushion
    assert len(d.matrices(J)) == len(d.segments)


@pytest.mark.slow
@pytest.mark.skipif(not (RUN / "d7_speed_breaker_30kmh" / "replay.h5").exists(), reason="no phase-1 replay")
def test_smoke_render_and_quality_gate(tmp_path):
    from rea_hardware.vehicle.render import render_replay

    c = preset("D7")
    c.look.width, c.look.view_width, c.look.height, c.look.ssaa, c.look.fps = 960, 640, 540, False, 10
    c.telemetry.font_px = 13
    mp4, stills, rep = render_replay(RUN / "d7_speed_breaker_30kmh" / "replay.h5", tmp_path / "x.mp4", c,
                                     stills=(1.3,), t_range=(1.25, 1.45))
    assert mp4.exists() and len(stills) == 1
    for q in ("Q1_vehicle_present", "Q2_dummy_present", "Q3_no_interpenetration"):
        assert rep[q]["pass"], rep[q]


@pytest.mark.skipif(not Path("/media/NG/rea-hardware/runs/mushak-phase1/parts/front_tyre.json").exists(),
                    reason="no parts export")
def test_catalogue_parts_mounted_at_interfaces():
    from rea_hardware.vehicle import model as vm
    from rea_hardware.vehicle.render import vehicle_geom as VG

    m = vm.load("rough_scooter")
    g = VG.build(m.raw, m.hardpoints)
    tyre = next(p for p in g.parts if p.name == "front_tyre:tyre")
    c = np.array(tyre.mesh.center)
    assert np.allclose(c[[0, 2]], m.hardpoints["front_axle"][[0, 2]], atol=2e-3)  # wheel frame on the axle
    assert tyre.body == "fwheel" and next(p for p in g.parts if p.name == "front_fork:slider_left").body == "forklow"
    assert g.shock["source"] == "catalogue:rear_shock" and len(g.shock["parts"]) >= 5
    for p in g.parts:  # every catalogue mesh in metres (a mm mesh would be ~1000x too big)
        assert np.max(np.ptp(np.asarray(p.mesh.points), axis=0)) < 2.0, p.name


def test_pillion_does_not_overlap_rider():
    from rea_hardware.vehicle import model as vm
    from rea_hardware.vehicle.render import vehicle_geom as VG
    from rea_hardware.vehicle.render.dummy import Dummy
    from rea_hardware.vehicle.render.engine import RIDER_ANKLE
    from rea_hardware.vehicle.render.quality import dummy_overlaps

    m = vm.load("rough_scooter")
    g = VG.build(m.raw, m.hardpoints)
    I = np.eye(4)  # noqa: E741
    r, p = Dummy(), Dummy(role="pillion")
    Jr = r.joints(I, I, (g.points["grip_L"], g.points["grip_R"]), m.hardpoints["seat"], RIDER_ANKLE)
    waist = [Jr["OMPH"] + 0.03 * Jr["up_c"] + s * 0.175 * Jr["lat_c"] - 0.05 * Jr["fwd_c"] for s in (1, -1)]
    hip = g.points.get("pillion_hip", np.array([0.20, 0.0, 0.845]))
    Jp = p.joints(I, I, waist, hip, g.points["pegs"] + np.array([-0.06, 0.03, 0.05]), knee_hint=(0.55, 1.4, 0.35))
    assert dummy_overlaps(Jr, Jp) == []
    assert Jp["MIDH"][0] < Jr["MIDH"][0] - 0.25  # seated on the rear half of the seat
