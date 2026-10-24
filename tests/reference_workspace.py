"""Build a rea workspace from the published copperpilot-retro-handheld repo (the hand-steered reference
build). Used as a known-answer test: the gates must find the defects documented in
docs/case-study-retro-handheld.md (schematic parity conflicts, unsourced parts, relaxed rules)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import trimesh
import yaml

REPO = "https://github.com/CopperPilot/copperpilot-retro-handheld.git"
REV = "02ed411"
ROOT = Path(__file__).resolve().parent.parent
CACHE = Path.home() / ".cache" / "rea-hardware" / "refs" / "copperpilot-retro-handheld"
# The reference case STLs are centred on the board; rea's world frame is KiCad's STL frame.
OFFSET = [31.5, -40.0, 0.0]

SPEC = {
    "schema_version": "rea-hardware/spec/v1",
    "product": {"slug": "retro-handheld", "name": "Retro handheld (reference build)",
                "summary": "ESP32-S3 handheld with 2.4in TFT, d-pad, ABXY, start/select, shoulder buttons"},
    "inputs": {"images": ["inputs/front.png", "inputs/rear.png"], "prompt": "inputs/prompt.md"},
    "envelope": {"width_mm": 63, "height_mm": 80, "depth_mm": 18, "corner_radius_mm": 2.5,
                 "front_origin_world_mm": [0.0, 0.0, 6.8]},
    "fidelity": {
        "brand_marks_excluded": ["gkd", "pixel", "game boy", "gameboy", "nintendo"],
        "must_match": [
            {"id": "F1", "name": "display window", "kind": "display", "view": "front",
             "center_mm": [31.5, 25.5], "size_mm": [49, 35], "implement": "purchased"},
            {"id": "F2", "name": "d-pad", "kind": "button", "view": "front", "center_mm": [14.65, 60.96],
             "size_mm": [20, 20], "implement": "pcb+case"},
            {"id": "F3", "name": "A button", "kind": "button", "view": "front", "center_mm": [54.55, 61.83],
             "size_mm": [7, 7], "implement": "pcb+case"},
            {"id": "F4", "name": "B button", "kind": "button", "view": "front", "center_mm": [47.89, 68.02],
             "size_mm": [7, 7], "implement": "pcb+case"},
            {"id": "F5", "name": "X button", "kind": "button", "view": "front", "center_mm": [48.01, 55.42],
             "size_mm": [7, 7], "implement": "pcb+case"},
            {"id": "F6", "name": "Y button", "kind": "button", "view": "front", "center_mm": [41.42, 61.74],
             "size_mm": [7, 7], "implement": "pcb+case"},
            {"id": "F7", "name": "select", "kind": "button", "view": "front", "center_mm": [27.24, 69.42],
             "size_mm": [5, 5], "implement": "pcb+case"},
            {"id": "F8", "name": "start", "kind": "button", "view": "front", "center_mm": [35.26, 69.54],
             "size_mm": [5, 5], "implement": "pcb+case"},
        ],
    },
    "fab": {"profile": "lioncircuits", "layers": 4, "thickness_mm": 1.6, "assembly_sides": ["top", "bottom"]},
    "electrical": {
        "mcu": "ESP32-S3-WROOM-1", "power": "1S LiPo + USB-C charging",
        "blocks": [{"id": "power", "purpose": "USB-C, charger, LDO"}, {"id": "mcu", "purpose": "ESP32-S3"},
                   {"id": "ui", "purpose": "TFT + 14 buttons"}],
    },
    "board": {"width_mm": 63, "height_mm": 80, "corner_radius_mm": 2.5, "placement": []},
    "purchased": [
        {"id": "display", "description": "2.4in ILI9341 SPI TFT module", "url": "https://www.waveshare.com/",
         "dims_mm": [50.0, 35.0, 1.85], "position_mm": [6.5, -43.0, 3.45],
         "dims_source": "copied from the reference repo's test boxes (not a datasheet)"},
        {"id": "battery", "description": "1S LiPo pouch", "url": "https://www.adafruit.com/product/258",
         "dims_mm": [26.0, 38.0, 6.0], "position_mm": [21.5, -67.0, -9.0],
         "dims_source": "reference repo test box (BOM cell is 8 mm thick)"},
    ],
    "enclosure": {
        "process": "fdm", "wall_mm": 1.4, "clearance_floor_mm": 0.05,
        "parts": [
            {"id": "buttons", "file": "case/out/buttons.stl", "role": "button"},
            {"id": "front_shell", "file": "case/out/front_shell.stl", "role": "shell"},
            {"id": "rear_shell", "file": "case/out/rear_shell.stl", "role": "shell"},
            {"id": "battery_door", "file": "case/out/battery_door.stl", "role": "door"},
        ],
    },
    "assembly": [
        {"part": "pcba", "travel_mm": 0},
        {"part": "buttons", "direction": [0, 0, -1], "travel_mm": 40, "may_touch": ["pcba"]},
        {"part": "display", "direction": [0, 0, -1], "travel_mm": 40, "may_touch": ["pcba"]},
        {"part": "front_shell", "direction": [0, 0, -1], "travel_mm": 40,
         "may_touch": ["pcba", "buttons", "display"]},
        {"part": "battery", "direction": [0, 0, 1], "travel_mm": 40, "may_touch": ["pcba"]},
        {"part": "rear_shell", "direction": [0, 0, 1], "travel_mm": 40,
         "may_touch": ["pcba", "front_shell", "battery"]},
        {"part": "battery_door", "direction": [0, 0, 1], "travel_mm": 30, "may_touch": ["rear_shell", "battery"]},
    ],
    "decisions": [{"question": "fab", "choice": "lioncircuits", "reason": "reference build targeted it"}],
}

CASE = {
    "buttons_dpad_abxy_sest_shoulders.stl": "buttons.stl",
    "case_front_bezel.stl": "front_shell.stl",
    "case_rear_grooved.stl": "rear_shell.stl",
    "case_battery_door.stl": "battery_door.stl",
}


def ensure_clone() -> Path:
    if not (CACHE / ".git").exists():
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", REPO, str(CACHE)], check=True)
    subprocess.run(["git", "-C", str(CACHE), "checkout", "-q", REV], check=True)
    return CACHE


def build(dest: Path) -> Path:
    src = ensure_clone()
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "hardware").mkdir(parents=True)
    for f in src.iterdir():
        if f.suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb") or f.name in ("fp-lib-table", "sym-lib-table"):
            shutil.copy(f, dest / "hardware" / f.name)
    shutil.copytree(src / "libs", dest / "hardware" / "libs")
    (dest / "case" / "out").mkdir(parents=True)
    for name, out in CASE.items():
        m = trimesh.load(src / "case" / "models" / name, force="mesh")
        m.apply_translation(OFFSET)
        m.export(dest / "case" / "out" / out)
    shutil.copytree(ROOT / "examples" / "retro-handheld" / "inputs", dest / "inputs")
    (dest / "rea").mkdir()
    (dest / "rea" / "spec.yaml").write_text(yaml.safe_dump(SPEC, sort_keys=False))
    return dest


if __name__ == "__main__":
    import sys

    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rea-ref-handheld")))
