Owner changes for rk3588-devboard i1 (resumed). Three board sessions produced no schematic in `hardware/`. The
staged copy still has 3 symbols from 02:12. The sessions went into reading pipeline code and earlier logs, and
setting an A0 sheet failed on the server (`set_kicad_project_page_settings`). The spec is fine: keep it as it is.
Change how the schematic is built:

1. **Hierarchical schematic, default sheet size.** Use the default page size; do not change page settings. Make
   a root sheet with one sub-sheet per block, in this order:
   1. `power.kicad_sch`: USB-C power-in, HUSB238, the 12 V to 5 V buck, RK806-1, RK860-2 and RK860-3, test points;
   2. `soc.kicad_sch`: the RK3588 power, ground and decoupling units, the 24 MHz and 32.768 kHz crystals, reset,
      maskrom and power buttons, LEDs;
   3. `ddr.kicad_sch`: the RK3588 DDR0/DDR1 units and both K4UBE3D4AB-MGCL;
   4. `storage.kicad_sch`: eMMC and microSD;
   5. `hdmi.kicad_sch`;
   6. `ethernet.kicad_sch`: RTL8211F, 25 MHz crystal, RJ45 with magnetics;
   7. `usb.kicad_sch`: USB 3 host, USB 2 host, USB-C device, power switches, ESD;
   8. `gpio_debug.kicad_sch`: the 40-pin header, UART header, fan header.

   Connect the sheets with hierarchical or global labels named as in the spec's nets.
2. **Save each sheet into `hardware/` as soon as it passes ERC on its own.** Do not keep finished work in a
   staging copy across turns: turns are cut at 45 minutes, and only `hardware/` counts. Each turn must end with
   at least one more finished sheet in `hardware/` than it started with.
3. **Do not read the pipeline's source code, earlier session logs or chat history.** Everything you need is in
   `rea/spec.yaml`, `hardware/pinout-rk3588.md` (the verified RK3588 ball table), the reference schematics named
   in the spec, and the gate messages. Run the gates (`rea-hw gates`) to check your work.
4. **Use the verified RK3588 part** (`rea_refs:Rockchip-RK3588`, 14 units) exactly as installed. Place each unit on
   the sheet of its block.
5. **Lay out the PCB after the schematic is complete.**
   - Place the parts first: the SoC, both DRAM packages tight to it, then the PMIC and RK860s by the SoC power
     balls, then the connectors on the edges the spec gives.
   - Then route the DDR byte lanes and CA groups to the `board.ddr` rules, then HDMI and USB 3, then the rest.

Keep everything else in the spec.
