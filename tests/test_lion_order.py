"""Lion Circuits order files: their BOM columns, the profile merge that lets older workspaces get them, and the
assembly guide."""

from __future__ import annotations

import csv
from types import SimpleNamespace

import yaml


def _fp(ref, mpn, side="top", value="100nF", pads=2, lib="lcsc:C0402", desc=""):
    from rea_hardware.kicad import Footprint

    return Footprint(ref=ref, value=value, lib_id=lib, x=0, y=0, rot=0, layer="B.Cu" if side == "bottom" else "F.Cu",
                     fields={"MPN": mpn, "Manufacturer": "Murata", "Description": desc}, pads=pads)


def test_lion_bom_groups_by_mpn_with_side_and_pin_count(tmp_path):
    from rea_hardware.fab import LION_BOM_COLUMNS, lion_bom

    parts = [_fp("C10", "GRM155R71H104KE14D"), _fp("C2", "GRM155R71H104KE14D"),
             _fp("J6", "10164227-1001A1RLF", side="bottom", value="conn", pads=100, lib="lcsc:CONN-100P"),
             _fp("R1", "", value="10k", lib="lcsc:R0402")]
    out = tmp_path / "bom.csv"
    lion_bom(parts, out)
    rows = list(csv.reader(out.open()))
    assert rows[0] == LION_BOM_COLUMNS
    by = {r[1] or r[2]: r for r in rows[1:]}
    assert by["GRM155R71H104KE14D"][2] == "C2, C10" and by["GRM155R71H104KE14D"][3] == "2"
    assert by["10164227-1001A1RLF"][6] == "Bottom" and by["10164227-1001A1RLF"][7] == "100"
    assert by["R1"][1] == ""  # a part without an MPN is listed, not dropped, so the upload shows it
    assert [r[0] for r in rows[1:]] == ["1", "2", "3"]


def test_workspace_profile_copy_keeps_new_packaged_keys(tmp_path):
    from rea_hardware.gates import load_fab_profile

    (tmp_path / "fab").mkdir()
    old = load_fab_profile("lioncircuits")
    old["assembly"].pop("bom_format")
    old["pcb"]["min_track_mm"] = {"two_layer": 0.2, "multilayer": 0.2}  # a design-specific override
    (tmp_path / "fab" / "lioncircuits.yaml").write_text(yaml.safe_dump(old))
    got = load_fab_profile("lioncircuits", tmp_path)
    assert got["assembly"]["bom_format"] == "lioncircuits" and got["assembly"]["pos_per_side"] is True
    assert got["pcb"]["min_track_mm"]["two_layer"] == 0.2


def test_assembly_guide_lists_boards_bought_parts_and_steps(tmp_path):
    from rea_hardware import assembly_guide
    from rea_hardware.spec import AssemblyStep, Enclosure, EnclosurePart, Fab, Purchased

    (tmp_path / "fab").mkdir()
    (tmp_path / "hardware").mkdir()
    (tmp_path / "hardware" / "cam.kicad_pcb").write_text("")
    (tmp_path / "fab" / "cam-cpl.csv").write_text("Designator,Layer\nC1,Top\nJ6,Bottom\nC2,Top\n")
    spec = SimpleNamespace(
        product=SimpleNamespace(name="Camera", slug="cam"),
        fab=Fab(profile="lioncircuits", layers=4, assembly_sides=["top", "bottom"]),
        purchased=[Purchased(id="cm5", description="Compute Module 5", mpn="CM5104016", dims_mm=[1, 1, 1],
                             position_mm=[0, 0, 0], connects_to="pcba")],
        enclosure=Enclosure(parts=[EnclosurePart(id="front_shell", file="case/out/front_shell.stl")]),
        assembly=[AssemblyStep(part="front_shell", travel_mm=0, held_by="base"),
                  AssemblyStep(part="pcba", held_by="captured", note="seat it on the spacers"),
                  AssemblyStep(part="cm5", held_by="screw", held_with=["m25_screws"])])
    out = assembly_guide.write(tmp_path, spec, {"files": ["cam-gerbers.zip"], "panel": {"boards": 2,
                                                                                     "size_mm": [113, 56]}})
    text = out.read_text()
    assert "4 layers" in text and "2 placements on top, 1 on the bottom" in text and "`fab/cam-gerbers.zip`" in text
    assert "| cm5 | CM5104016 |" in text and "2 boards, 113 x 56 mm" in text
    assert "1. **front_shell (fdm)**. The base the rest is built on." in text
    assert "3. **cm5 (Compute Module 5)**: insert along +Z (30 mm travel). Screwed down with m25_screws." in text
    assert "   seat it on the spacers" in text and "| front_shell | 1 | fdm |" in text


def test_drill_maps_stay_out_of_the_gerber_zip():
    from pathlib import Path

    from rea_hardware.fab import _drill_map

    assert _drill_map(Path("cam-PTH-drl_map.gbr")) and _drill_map(Path("cam-NPTH-drl_map.gbr"))
    assert not _drill_map(Path("cam-PTH.drl")) and not _drill_map(Path("cam-Edge_Cuts.gm1"))


def test_film_captions_name_the_boards_fab_house():
    from types import SimpleNamespace as NS
    from rea_hardware.render import fab_house
    assert fab_house(NS(fab=NS(profile="lioncircuits"))) == "Lion Circuits"
    assert fab_house(NS(fab=NS(profile="jlcpcb"))) == "JLCPCB"
