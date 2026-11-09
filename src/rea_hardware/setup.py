"""Register the rea-hardware MCP server with local agent hosts (backs up any file it edits)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

SERVER_CMD = [sys.executable, "-m", "rea_hardware", "mcp"]


def _backup(p: Path) -> None:
    if p.exists():
        shutil.copy(p, p.with_suffix(p.suffix + f".bak-{time.strftime('%Y%m%d%H%M%S')}"))


def _json_config(path: Path, dry_run: bool) -> str:
    data = json.loads(path.read_text()) if path.exists() else {}
    data.setdefault("mcpServers", {})["rea-hardware"] = {"command": SERVER_CMD[0], "args": SERVER_CMD[1:]}
    if dry_run:
        return f"would write {path}: mcpServers.rea-hardware"
    path.parent.mkdir(parents=True, exist_ok=True)
    _backup(path)
    path.write_text(json.dumps(data, indent=2))
    return f"updated {path}"


def setup(agents: list[str], dry_run: bool = False) -> int:
    rc = 0
    for agent in agents:
        if agent == "claude":
            cmd = ["claude", "mcp", "add", "--scope", "user", "rea-hardware", "--", *SERVER_CMD]
            if dry_run or not shutil.which("claude"):
                print(("would run: " if dry_run else "claude CLI not found; run: ") + " ".join(cmd))
                continue
            p = subprocess.run(cmd, capture_output=True, text=True)
            print(p.stdout.strip() or p.stderr.strip())
            rc |= p.returncode
        elif agent == "codex":
            path = Path.home() / ".codex" / "config.toml"
            block = (f'\n[mcp_servers.rea-hardware]\ncommand = "{SERVER_CMD[0]}"\n'
                     f'args = [{", ".join(json.dumps(a) for a in SERVER_CMD[1:])}]\n')
            if path.exists() and "[mcp_servers.rea-hardware]" in path.read_text():
                print(f"{path}: already registered")
            elif dry_run:
                print(f"would append to {path}:{block}")
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                _backup(path)
                with open(path, "a") as f:
                    f.write(block)
                print(f"updated {path}")
        elif agent == "cursor":
            print(_json_config(Path.home() / ".cursor" / "mcp.json", dry_run))
        elif agent == "gemini":
            print(_json_config(Path.home() / ".gemini" / "settings.json", dry_run))
        else:
            print(f"unknown host {agent}; register manually: {' '.join(SERVER_CMD)}")
            rc = 1
    return rc
