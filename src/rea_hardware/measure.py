"""Deterministic photo measurement: product outline + contrasting features, in mm from one known size.

Scope agents otherwise write ad-hoc numpy scripts for every photo. This gives them a consistent first
pass in seconds: an annotated image with numbered regions and a table of centres/sizes in the
product front-view frame (origin top-left of the product, x right, y down).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage


@dataclass
class Region:
    id: int
    center: tuple[float, float]  # mm (or px if no scale) in product frame
    size: tuple[float, float]
    area_frac: float
    fill: float  # area / bbox area: ~1 rectangle, ~0.785 circle, ~0.55 cross
    shade: str  # darker | lighter than the body
    shape: str


def _background_mask(rgb: np.ndarray, tol: float) -> np.ndarray:
    h, w, _ = rgb.shape
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]).astype(float)
    bg = np.median(border, axis=0)
    dist = np.linalg.norm(rgb.astype(float) - bg, axis=2)
    return dist > tol


def measure(image: str | Path, known: dict | None = None, out_dir: str | Path | None = None,
            min_area_frac: float = 0.002, tol: float = 38.0) -> dict:
    """``known`` = {"width_mm": 63} or {"height_mm": 80} sets the scale from the product bbox."""
    img = Image.open(image).convert("RGB")
    scale_px = 1.0
    if max(img.size) > 1400:
        scale_px = 1400 / max(img.size)
        img = img.resize((int(img.width * scale_px), int(img.height * scale_px)))
    rgb = np.asarray(img)
    fg = _background_mask(rgb, tol)
    fg = ndimage.binary_closing(fg, iterations=3)
    fg = ndimage.binary_fill_holes(fg)
    k = max(3, int(0.012 * max(rgb.shape[:2])))
    core = ndimage.binary_opening(fg, structure=np.ones((k, k)))  # break thin bridges to icons/shadows
    lab, n = ndimage.label(core)
    if n == 0:
        return {"error": "no foreground found"}
    sizes = ndimage.sum(core, lab, range(1, n + 1))
    main = int(np.argmax(sizes)) + 1
    obj = ndimage.binary_dilation(lab == main, structure=np.ones((k, k))) & fg
    lab = np.where(obj, main, 0)
    rows = np.nonzero(obj.sum(axis=1) > 0.25 * obj.sum(axis=1).max())[0]
    cols = np.nonzero(obj.sum(axis=0) > 0.25 * obj.sum(axis=0).max())[0]
    x0, x1, y0, y1 = cols.min(), cols.max(), rows.min(), rows.max()
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    mm_per_px = None
    if known:
        if "width_mm" in known:
            mm_per_px = known["width_mm"] / bw
        elif "height_mm" in known:
            mm_per_px = known["height_mm"] / bh
    unit = mm_per_px or 1.0
    body = rgb[y0:y1 + 1, x0:x1 + 1].astype(float)
    lum = body @ np.array([0.299, 0.587, 0.114])
    inside = (lab[y0:y1 + 1, x0:x1 + 1] == main)
    # Body colour: the most common shade in a ring just inside the outline (screens/buttons sit further in).
    m = max(3, int(0.07 * min(bw, bh)))
    ring = inside & ~ndimage.binary_erosion(inside, iterations=m)
    hist, edges = np.histogram(lum[ring if ring.any() else inside], bins=64, range=(0, 255))
    body_lum = float(edges[np.argmax(hist)] + 2)  # the body colour is the most common shade
    delta = 38.0
    regions: list[Region] = []
    for shade, mask in (("darker", lum < body_lum - delta), ("lighter", lum > body_lum + delta)):
        mask = mask & inside
        mask = ndimage.binary_opening(mask, iterations=1)
        rl, rn = ndimage.label(mask)
        for k, sl in enumerate(ndimage.find_objects(rl), start=1):
            if sl is None:
                continue
            comp = rl[sl] == k
            area = comp.sum()
            if area < min_area_frac * bw * bh:
                continue
            ry0, ry1, rx0, rx1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
            w, h = rx1 - rx0, ry1 - ry0
            fill = area / float(w * h)
            if w > 0.97 * bw and h > 0.97 * bh:
                continue
            shape = "rect" if fill > 0.9 else "round" if 0.68 < fill <= 0.9 and 0.75 < w / h < 1.33 else \
                "cross" if 0.4 < fill < 0.68 and 0.8 < w / h < 1.25 else "irregular"
            regions.append(Region(0, ((rx0 + w / 2) * unit, (ry0 + h / 2) * unit), (w * unit, h * unit),
                                  round(area / float(bw * bh), 4), round(fill, 2), shade, shape))
    regions.sort(key=lambda r: (round(r.center[1] / (0.05 * bh * unit)), r.center[0]))
    for i, r in enumerate(regions, start=1):
        r.id = i
    result = {
        "image": str(image),
        "product_bbox_px": [int(x0 / scale_px), int(y0 / scale_px), int(bw / scale_px), int(bh / scale_px)],
        "aspect_h_over_w": round(bh / bw, 4),
        "units": "mm" if mm_per_px else "px (pass --width-mm or --height-mm for mm)",
        "product_size": [round(bw * unit, 2), round(bh * unit, 2)],
        "regions": [{**asdict(r), "center": [round(c, 2) for c in r.center], "size": [round(s, 2) for s in r.size]}
                    for r in regions],
        "note": "Frame: origin at the product's top-left in this view, x right, y down. Regions are contrast blobs; "
                "map them to features yourself (screen, buttons, ports) and ignore glare/labels/logos.",
    }
    if out_dir:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ann = img.copy()
        dr = ImageDraw.Draw(ann)
        dr.rectangle([x0, y0, x1, y1], outline=(0, 160, 255), width=3)
        for r in regions:
            cx, cy = r.center[0] / unit + x0, r.center[1] / unit + y0
            w, h = r.size[0] / unit, r.size[1] / unit
            dr.rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], outline=(255, 40, 40), width=2)
            dr.text((cx - w / 2 + 3, cy - h / 2 + 2), str(r.id), fill=(255, 220, 0))
        path = out_dir / f"measure-{Path(image).stem}.png"
        ann.save(path)
        result["annotated"] = str(path)
        (out_dir / f"measure-{Path(image).stem}.json").write_text(json.dumps(result, indent=1))
    return result
