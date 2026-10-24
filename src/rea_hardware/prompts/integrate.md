The KiCad board is now complete and exported (`build/rea/pcba-*.stl`). The final assembly check with
the real populated PCB fails. Update `case/generate_case.py` (preferred) so the enclosure clears the
real components, regenerate the STLs, and re-run `$rhw gates . --only mech.meshes,mech.openings,integration.assembly`
until it passes. If a collision can only be fixed on the PCB (component too tall, connector on the wrong
edge), write it to `rea/blockers.md` instead.

```
$report
```
