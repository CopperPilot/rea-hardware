Owner changes for mushak-bms i1 (15 Nov, second review list). The P0s are closed (0 P0). Four P1 are open in
`build/rea/review-main.json`; fix them and re-run the review.

1. **HV overcurrent comparator U18 (LM393):** its inputs must stay inside the LM393's input common-mode range at every
   operating point, and its reference must not depend on the AFE's REG18 (which drops with the AFE): give it its own
   reference.
2. **BAT_FILT backup:** add the stated diode-OR backup from PACK_P into BAT_FILT, and replace Q19 (MMBT5551, SOT-23),
   which overheats supplying +3V3_HV, with a regulator or pass device sized for that load.
3. **Thermistor bias:** NTC_T2, T4 and T6 go to both the mux U3 and the AFE's TS1-TS3 with conflicting bias. Use one
   bias scheme per thermistor (for example, dedicated NTCs for the AFE pins, or the mux reading the AFE-biased node
   without adding its own bias).
4. **TSAL fault lamp:** drive the red fault indicator from the hardware fault comparator U13B (with the MCU as a second
   path), so it lights even if the MCU is hung.

Keep everything else.


**Mounting (owner, 15 Nov):** this board mounts inside the scooter, not as a product of its own: no plastic
enclosure. Model it as the bare board, conformally coated, on metal standoffs at its mounting holes (as it will sit
in the vehicle), with the harness connectors free to mate. It is judged on fit in the rev-7 scooter model, not against
the scooter photos.
