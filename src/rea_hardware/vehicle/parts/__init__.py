"""Bought chassis parts for mushak-e-scooter: catalogue (data/parts/catalogue.yaml) -> parametric OCP/CadQuery-
kernel models -> STEP / STL / GLB with PBR materials and mass properties (data/parts/mass_properties.yaml).

    catalogue.py   load the YAML (no CAD kernel needed): parts, materials, interfaces, generated mass properties
    occ.py         thin OpenCASCADE (OCP) layer: primitives, booleans, sweeps, coloured STEP
    wheels.py      tyres (with tread), alloy wheels (spokes, rim, hub, disc bosses / integral drum), disc, caliper,
                   drum shoes
    chassis.py     fork, head bearings, monoshock (helical spring), handlebar, switch housings, master cylinder,
                   CBS lever, mirrors, seat, side and centre stands
    model.py       PartModel: bodies + materials -> mass properties, STEP / STL / GLB export
    build.py       build everything (python -m rea_hardware.vehicle.parts build | sheet)
    sheet.py       labelled pyvista contact sheet
"""
