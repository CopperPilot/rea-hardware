The KiCad board is now complete and exported (`build/rea/pcba-*.stl`). The final assembly check with
the real populated PCB fails. Update `case/generate_case.py` (preferred) so the enclosure clears the
real components, regenerate the STLs, and re-run `$rhw gates . --only mech.meshes,mech.openings,integration.assembly,integration.cables,integration.actuators,integration.ports,integration.mating,integration.band,integration.retention`
until it passes. Actuator failures: give the button a plunger/stem that reaches its switch within its travel, sit the crown on
its encoder shaft (a bore that fits it), or ask for a differently oriented part in `rea/blockers.md`. Cable
failures: fix the route and `length_mm` in `rea/spec.yaml` (`cables[].route`) or the
case. If a problem can only be fixed on the PCB (component too tall, connector on the wrong edge, a cable
connector missing or with the wrong pin count/pitch), write it to `rea/blockers.md` instead.

```
$report
```
