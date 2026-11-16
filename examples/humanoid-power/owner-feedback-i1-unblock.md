Owner changes for humanoid-power i1 (16 Nov). Nine electrical rounds have timed out and `hardware/humanoid-oss-pdb.kicad_sch`
still has 0 symbols; the PCB holds only H1-H4. Every round re-reads the same files (spec, PCB, schematic, datasheets,
symbol inventories) and runs out of time before writing anything. The research is done: the parts, pinouts and placements
are already in `rea/spec.yaml` and `.copperpilot/tmp/`.

1. Don't re-read the PCB, the datasheets or the inventories this round. Write the schematic straight into
   `hardware/humanoid-oss-pdb.kicad_sch`, one functional block at a time (pack input + fuse/contactor + e-stop chain,
   then the 4 limb outputs, then the 24/12/5 V rails, then the MCU, CAN FD and telemetry). Save and commit after each block, so a
   timeout never loses work.
2. Use the net names the gates expect for the high-speed pairs: USB_D_P/USB_D_N, CAN_PDB_H/L, BMS_CAN_H/L,
   CAN_LEG_L_H/L, CAN_LEG_R_H/L, CAN_ARM_L_H/L, CAN_ARM_R_H/L.
3. Then update the PCB from the schematic and place J1-J18 and SW1 at their `rea/spec.yaml` board.placement
   coordinates (the mechanical frame and e-stop cap are already sized to them), then route.
Keep everything else (the board outline, the frame, the e-stop cap, the parts already chosen).
