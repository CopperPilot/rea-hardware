"""KiCad interpreter worker for the private copy owned by route_trial."""

import json
import sys

import pcbnew


def apply(path, edits):
    board = pcbnew.LoadBoard(path)
    for t in list(board.GetTracks()):
        uid = t.m_Uuid.AsString()
        if uid not in edits:
            continue
        if t.IsLocked() or t.GetParentGroup() or t.Type() != pcbnew.PCB_TRACE_T:
            raise SystemExit(f"Cannot edit locked, grouped or non-straight item {uid}")
        change = edits.pop(uid)
        if change is None:
            board.Remove(t)
        else:
            t.SetStart(pcbnew.VECTOR2I(*change[0]))
            t.SetEnd(pcbnew.VECTOR2I(*change[1]))
    if edits or not pcbnew.SaveBoard(path, board):
        raise SystemExit("Missing track UUID or failed save")


if __name__ == "__main__":
    apply(sys.argv[1], json.load(sys.stdin))
