Owner changes for humanoid-foot i1 (16 Nov). Eight electrical rounds have timed out with the same 7 errors: the PCB
holds only the mounting holes, so 34 footprints (and J1-J5, U7) are missing. The schematic is already in
`hardware/humanoid-oss-foot-sensor.kicad_sch`; a newer, larger merge sits unapplied in
`.copperpilot/tmp/staging/merge-units/candidate/`.

1. Decide which schematic is current (apply the staged merge if it is the better one), commit it, and don't re-read
   datasheets or the whole PCB this round.
2. Update the PCB from the schematic (same footprints, same nets), place J1-J4 (load cells), J5 (ankle CAN FD + power)
   and U7 (IMU) at their `rea/spec.yaml` board.placement coordinates, then route. Commit after placement and again
   after routing, so a timeout never loses work.
Keep everything else (outline, parts, the mount).
