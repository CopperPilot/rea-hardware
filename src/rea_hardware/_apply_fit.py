"""KiCad Python subprocess for escape_fit. Only ever run in the disposable copy."""
import json
import sys
from pathlib import Path


def apply(path, changes):
    import pcbnew as k

    board = k.LoadBoard(str(path))
    movable = {}
    seen = set()
    for point, delta in changes:
        shift = k.VECTOR2I(*delta)
        if isinstance(point, str):
            part = board.FindFootprintByReference(point)
            if not part or part.IsLocked():
                raise ValueError(f"Cannot move footprint {point}")
            part.Move(shift)
        else:
            key = tuple(round(v*1e6) for v in point)
            if key in movable:
                raise ValueError(f"Ambiguous nanometre coordinates {key}")
            movable[key] = shift

    def moved(p, item):
        key = p.x, p.y
        if key not in movable:
            return p
        if item.IsLocked() or isinstance(item, k.PCB_ARC):
            raise ValueError(f"Motion includes a locked item or arc at {key}")
        seen.add(key)
        return p + movable[key]

    for item in board.GetTracks():
        if isinstance(item, k.PCB_VIA):
            item.SetPosition(moved(item.GetPosition(), item))
        else:
            a = k.VECTOR2I(*item.GetStart())
            z = k.VECTOR2I(*item.GetEnd())
            aa, zz = moved(a, item), moved(z, item)
            if aa != a:
                item.SetStart(aa)
            if zz != z:
                item.SetEnd(zz)
    if seen != movable.keys():
        raise ValueError("Source copper point missing in KiCad")
    if not k.SaveBoard(str(path), board):
        raise ValueError("Could not save the staged board")


if __name__ == "__main__":
    apply(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_bytes()))
