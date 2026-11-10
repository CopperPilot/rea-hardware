The deterministic gates for your phase are failing. Fix exactly these problems in the design (not in
the rules, tests, spec dimensions of purchased parts, or fab profile), then re-run
`$rhw gates . $gate_args` until it passes, and reply with the final gate output.

```
$report
```

If a change needs re-routing, run `$rhw route <board>.kicad_pcb` (FreeRouting) and finish its few leftovers by hand with KiCad tools (draw the tracks; kicad-cli is `/usr/bin/kicad-cli`, no need to look for it). Do not write your own router: the VR rims (10 Nov) spent 8 turns on hand-written A* routers and no edit reached the board. If the leftovers will not fit, move parts, or write the problem to `rea/blockers.md`.
Turns are cut at 45 minutes and only the files under hardware/ count: if you work on a staging copy, copy each result back into hardware/ as soon as it checks out (laptop i12's usb_left lost two 45-minute turns of GND stitching to a staging copy that never reached hardware/).
