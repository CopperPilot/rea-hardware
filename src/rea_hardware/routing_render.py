"""Pictures of high-speed routing, one per group (v176): the group's nets in colour on every layer they use, other
copper grey, so an agent (or a reviewer) can see what the numbers of ``board.route_quality`` say: a lane split over
two layers, a loop round the DRAM, a pair that drifts apart. Drawn with PIL (no plotting dependency).

Good routing, for comparison, is a ribbon of parallel tracks on one layer at a steady pitch, bending together, with
its serpentines grouped in one tuning zone (see the hs-routing skill's reference pictures)."""

from __future__ import annotations

from pathlib import Path

COLORS = [(230, 25, 75), (60, 180, 75), (67, 99, 216), (245, 130, 49), (145, 30, 180), (66, 212, 244),
          (240, 50, 230), (191, 239, 69), (250, 190, 212), (70, 153, 144), (220, 190, 255), (154, 99, 36)]
BG, GREY, PAD, TXT = (17, 17, 17), (110, 110, 110), (107, 93, 58), (220, 220, 220)


def render_group(bd, nets: list[str], out: Path, title: str = "", margin: float = 2.0, px_per_mm: float = 40.0,
                 max_px: int = 1100) -> Path | None:
    """Draw ``nets`` (one colour per net) on each layer they use, side by side, cropped to their copper."""
    from PIL import Image, ImageDraw

    want = set(nets)
    mine = [t for t in bd.tracks if t.net in want]
    if not mine:
        return None
    xs = [x for t in mine for x in (t.a[0], t.b[0])]
    ys = [y for t in mine for y in (t.a[1], t.b[1])]
    x0, x1, y0, y1 = min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin
    scale = min(px_per_mm, max_px / max(x1 - x0, 1e-3), max_px / max(y1 - y0, 1e-3))
    W, H = int((x1 - x0) * scale) + 1, int((y1 - y0) * scale) + 1
    layers = [L for L in bd.copper if any(t.layer == L for t in mine)]
    col = {n: COLORS[i % len(COLORS)] for i, n in enumerate(sorted(want))}
    head = 22
    img = Image.new("RGB", (W * len(layers) + 8 * (len(layers) - 1), H + head), BG)
    d = ImageDraw.Draw(img)

    def P(x, y, ox):
        return (ox + (x - x0) * scale, head + (y - y0) * scale)

    inbox = lambda x, y: x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1  # noqa: E731
    for k, L in enumerate(layers):
        ox = k * (W + 8)
        d.rectangle([ox, head, ox + W, head + H], fill=BG)
        for p in bd.pads:
            if not inbox(p.x, p.y) or not (p.on(L) or p.kind == "thru_hole"):
                continue
            g = p.geom()
            if g.geom_type == "Polygon":
                d.polygon([P(x, y, ox) for x, y in g.exterior.coords], fill=PAD)
        for t in bd.tracks:
            if t.layer != L or not (inbox(*t.a) or inbox(*t.b)):
                continue
            c = col.get(t.net, GREY)
            w = max(1, int(round(t.w * scale)))
            d.line([P(*t.a, ox), P(*t.b, ox)], fill=c, width=w)
            if t.net in want and w > 2:  # round the joints
                for q in (t.a, t.b):
                    cx, cy = P(*q, ox)
                    d.ellipse([cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2], fill=c)
        for v in bd.vias:
            if not inbox(v.x, v.y):
                continue
            cx, cy = P(v.x, v.y, ox)
            r = max(1.5, v.size / 2 * scale)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255) if v.net in want else (150, 150, 150))
        d.text((ox + 4, 4), f"{L}", fill=TXT)
    if title:
        d.text((img.width - 8 - 6 * len(title), 4), title, fill=TXT)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def render_groups(bd, groups: list, outdir: Path, only: set[str] | None = None, limit: int = 8) -> list[Path]:
    """One picture per group (``only``: those group names), at most ``limit``."""
    from . import hispeed

    nets = sorted(bd.nets())
    done = []
    for g in groups:
        if only is not None and g.name not in only:
            continue
        if len(done) >= limit:
            break
        members = hispeed.match(nets, g.nets)
        p = render_group(bd, members, Path(outdir) / f"{g.name}.png", title=g.name)
        if p:
            done.append(p)
    return done

