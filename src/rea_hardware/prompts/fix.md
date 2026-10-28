The deterministic gates for your phase are failing. Fix exactly these problems in the design (not in
the rules, tests, spec dimensions of purchased parts, or fab profile), then re-run
`$rhw gates . $gate_args` until it passes, and reply with the final gate output.

```
$report
```

If a change needs re-routing, run `$rhw route <board>.kicad_pcb` (FreeRouting) and finish its few leftovers by hand.
