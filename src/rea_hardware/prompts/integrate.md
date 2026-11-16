The KiCad board is now complete and exported (`build/rea/pcba-*.stl`). The final assembly check with
the real populated PCB fails. Update `case/generate_case.py` (preferred) so the enclosure clears the
real components, regenerate the STLs, and re-run `$rhw gates . --only mech.meshes,mech.openings,integration.assembly,integration.cables,integration.actuators,integration.ports,integration.mating,integration.band,integration.retention,integration.battery_fill,integration.camera_view,integration.containment`
until it passes. Actuator failures: give the button a plunger/stem that reaches its switch within its travel, sit the crown on
its encoder shaft (a bore that fits it), or ask for a differently oriented part in `rea/blockers.md`. Cable
failures: fix the route and `length_mm` in `rea/spec.yaml` (`cables[].route`) or the
case. If a problem can only be fixed on the PCB (component too tall, connector on the wrong edge, a cable
connector missing or with the wrong pin count/pitch, a connector or switch facing the wrong way), write it to `rea/blockers.md` instead. Ask for a real change: rotate or move the footprint, use a differently oriented part (vertical/top-entry receptacle, side-actuated switch, side-shaft encoder), or add a small daughter board at that wall. Never ask for a 3D model's rotation or offset to change: the model shows where the real part is, and `kicad.models` fails a model moved off its footprint.

```
$report
```
