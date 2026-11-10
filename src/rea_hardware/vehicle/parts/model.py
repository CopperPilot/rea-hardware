"""Part model container: named solid bodies with materials, mass properties and exports (STEP, STL, GLB)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import catalogue as C
from . import occ


@dataclass
class Body:
    name: str
    shape: Any  # TopoDS_Shape
    material: str


@dataclass
class PartModel:
    key: str
    bodies: list[Body] = field(default_factory=list)
    # measured features the tests compare against the catalogue (mm), filled by the builder
    features: dict[str, Any] = field(default_factory=dict)

    def add(self, name: str, shape: Any, material: str) -> Body:
        if material not in C.materials():
            raise KeyError(f"{self.key}.{name}: unknown material {material!r}")
        b = Body(name, shape, material)
        self.bodies.append(b)
        return b

    def body(self, name: str) -> Body:
        return next(b for b in self.bodies if b.name == name)

    # ------------------------------------------------------------------ mass properties

    def body_props(self) -> list[dict[str, Any]]:
        out = []
        for b in self.bodies:
            rho = C.materials()[b.material]["density"] * 1e-6  # g/cm^3 -> kg/mm^3
            v, c, j = occ.props_arrays(occ.volume_props(b.shape))
            out.append({"name": b.name, "material": b.material, "volume_mm3": v, "mass_kg": v * rho,
                        "com_mm": c, "inertia_kgmm2": j * rho})
        return out

    def mass_properties(self) -> dict[str, Any]:
        """Total mass (kg), CoM (mm, part frame) and inertia about the CoM (kg m^2, part axes)."""
        bp = self.body_props()
        m = sum(b["mass_kg"] for b in bp)
        com = sum(b["mass_kg"] * b["com_mm"] for b in bp) / m
        J = np.zeros((3, 3))
        for b in bp:
            d = b["com_mm"] - com
            J += b["inertia_kgmm2"] + b["mass_kg"] * (float(d @ d) * np.eye(3) - np.outer(d, d))
        return {"mass_kg": m, "com_mm": com, "inertia_kgm2": J * 1e-6,
                "bodies": {b["name"]: {"material": b["material"], "mass_kg": b["mass_kg"]} for b in bp}}

    def bbox(self) -> tuple[np.ndarray, np.ndarray]:
        return occ.bbox(occ.compound([b.shape for b in self.bodies]))

    # ------------------------------------------------------------------ export

    def export(self, out_dir: Path, stl_tol: float = 0.25) -> dict[str, Path]:
        """STEP (named, coloured bodies), one binary STL per body, and a GLB with PBR materials."""
        out_dir = Path(out_dir)
        mats = C.materials()
        paths = {"step": occ.write_step_coloured(
            [(b.name, b.shape, mats[b.material]["base_color"]) for b in self.bodies],
            out_dir / f"{self.key}.step", name=self.key)}
        for b in self.bodies:
            occ.write_stl([b.shape], out_dir / "stl" / f"{self.key}__{b.name}.stl", tol=stl_tol)
        paths["glb"] = self.write_glb(out_dir / f"{self.key}.glb", tol=stl_tol)
        mp = self.mass_properties()
        meta = {"key": self.key, "units": "mm, kg",
                "bodies": [{"name": b.name, "material": b.material, **{k: mats[b.material][k] for k in
                            ("base_color", "metallic", "roughness")},
                            "stl": f"stl/{self.key}__{b.name}.stl"} for b in self.bodies],
                "mass_kg": mp["mass_kg"], "com_mm": mp["com_mm"].tolist(),
                "inertia_kgm2": mp["inertia_kgm2"].tolist()}
        paths["json"] = out_dir / f"{self.key}.json"
        paths["json"].write_text(json.dumps(meta, indent=1))
        return paths

    def meshes(self, tol: float = 0.25) -> list[tuple[Body, np.ndarray, np.ndarray]]:
        return [(b, *occ.triangles(b.shape, tol)) for b in self.bodies]

    def write_glb(self, path: Path, tol: float = 0.25) -> Path:
        """glTF binary in metres, y-up converted (glTF is y-up: x_gl = x, y_gl = z, z_gl = -y)."""
        import trimesh
        from trimesh.visual.material import PBRMaterial

        mats = C.materials()
        scene = trimesh.Scene()
        R = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
        for b, v, f in self.meshes(tol):
            m = mats[b.material]
            mesh = trimesh.Trimesh(vertices=(v @ R.T) * 1e-3, faces=f, process=True)
            mesh.visual = trimesh.visual.TextureVisuals(material=PBRMaterial(
                name=b.material, baseColorFactor=[*m["base_color"], 1.0], metallicFactor=m["metallic"],
                roughnessFactor=m["roughness"]))
            scene.add_geometry(mesh, node_name=b.name, geom_name=b.name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(scene.export(file_type="glb"))
        return path
