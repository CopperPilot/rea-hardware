The deterministic gates for your phase are failing. Fix exactly these problems in the design (not in
the rules, tests, spec dimensions of purchased parts, or fab profile), then re-run
`$rhw gates . $gate_args` until it passes, and reply with the final gate output.

```
$report
```

If a change needs re-routing, `$rhw route <board>.kicad_pcb` (FreeRouting) is available, and kicad-cli and the pcbnew Python API are installed. What matters is that the fix lands in the board files: earlier builds that wrote their own routers (the VR rims, 10 Nov) spent many turns with nothing reaching the board. If the leftovers will not fit, move parts, or write the problem to `rea/blockers.md`. For length-matching failures (byte lanes, P/N skew), the `length-tune` skill in `.copperpilot/skills/` adds the serpentines and says per net what still needs room.
Turns are cut at 45 minutes and only the files under hardware/ count: if you work on a staging copy, copy each result back into hardware/ as soon as it checks out (laptop i12's usb_left lost two 45-minute turns of GND stitching to a staging copy that never reached hardware/).
The pipeline copies a staged schematic or board into hardware/ itself between turns, but only when the live file is empty or under two thirds of it: do not rely on that for edits to a file that already holds a design. Never delete or recreate a staging folder that holds more than hardware/ does: continue in it (quantum-linux-kit-oss restarted five staging folders for one board and lost each one).
