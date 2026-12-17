"""Run via KiCad's Python when the CLI's list of open connections may be truncated."""
import json
import sys

import pcbnew


def inspect_board(path, nets):
    board = pcbnew.LoadBoard(path)
    if board.GetAreaCount():
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        board.BuildConnectivity()
    graph = board.GetConnectivity()
    items = {n: {} for n in nets}
    for item in [*board.GetPads(), *board.GetTracks()]:
        name = item.GetNetname()
        if name in items:
            items[name][item.m_Uuid.AsString()] = item
    groups = {}
    for name, remaining in items.items():
        groups[name] = []
        while remaining:
            uid, seed = next(iter(remaining.items()))
            connected = {i.m_Uuid.AsString() for i in graph.GetConnectedItems(seed)} | {uid}
            labels = []
            for key in connected.intersection(remaining):
                item = remaining.pop(key)
                if item.Type() == pcbnew.PCB_PAD_T:
                    labels.append(item.GetParentFootprint().GetReference() + "." + item.GetNumber())
            groups[name].append(sorted(labels) or ["isolated copper " + uid])
    return {"board_opens": graph.GetUnconnectedCount(False), "components": groups}


if __name__ == "__main__":
    print(json.dumps(inspect_board(sys.argv[1], json.load(sys.stdin))))
