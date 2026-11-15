Owner changes for mushak-dash i1 (15 Nov). The build passed every gate and the judge except the datasheet review:
2 P0 and 4 P1 are open in build/rea/review-main.json. Fix them one at a time and save after each.

P0:
1. ESP32-S3-WROOM-1-N16R8 strapping pin IO45 is driven/loaded by LCD_R7, which conflicts with the module's 1.8 V
   octal PSRAM/flash VDD_SPI setting: keep every strapping pin at its required level during reset (move LCD_R7 to a
   free non-strapping GPIO, or isolate it until boot).
2. The TFT bias rails V_AVDD, V_VGH and V_VGL can't meet the panel's voltage or current and collapse under load: size
   the bias generator from the panel datasheet's AVDD/VGH/VGL voltages and currents.

P1:
3. D16 (BZT52C30, 500 mW) as the open-LED clamp on the TPS61165 backlight boost overheats if the TFT FPC is unplugged:
   use the boost's own OVP or a clamp rated for the full open-LED energy.
4. Reset sequencing between the ESP32-S3 (EN, 220 ms) and the STM32G473 (10 ms): C11 (22 µF) on ESP_EN discharges into
   U1; give each reset its own correct RC (or a supervisor) per its datasheet.
5. Input TVS D9 is SMBJ16A instead of SMBJ24A: use the 24 V part so it doesn't conduct on 12 V charging transients,
   within U7 (TPS54302) limits.
6. CAN2 (J1.8/J1.9): add ESD protection and the specified termination, and use an automotive-rated transceiver with
   bus-fault protection.

Keep everything else.
