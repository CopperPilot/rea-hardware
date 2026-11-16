Owner changes for humanoid-jointbus i1 (16 Nov). The build ended with 28 errors because the PCB holds only the mounting
holes: the schematic (`hardware/humanoid-jointbus.kicad_sch`) was never pushed to the board. The review (2 P0, 4 P1 in
`build/rea/review-main.json`) and the film findings follow from that.

1. Don't re-read datasheets or the whole schematic this round. Update the PCB from the schematic (same footprints,
   same nets), place the connectors at their `rea/spec.yaml` board.placement coordinates, then route. Commit after
   placement and again after routing, so a timeout never loses work.
2. Then fix the review P0s and P1s in `build/rea/review-main.json`, one at a time, committing each.
Keep everything else (outline, parts, the mount, the guard parts).
