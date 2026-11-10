"""rea_hardware.vehicle: deterministic vehicle physics (docs/vehicle/DESIGN.md section 4).

Phase 0 (dynamics):
    model/      parameter file -> VehicleModel            (data/rough_scooter.yaml, data/benchmark_bicycle.yaml)
    dynamics/   multibody two-wheeler, MF tyres, enveloping road, linear stability
    rider/      path follower, roll -> steer, speed loop, motor and brakes
    events/     D1, D3, D7 -> HDF5 replay + metrics.json     (python -m rea_hardware.vehicle.events)
    render/     replay -> MP4 with telemetry                  (python -m rea_hardware.vehicle.render)
    parity/     reference-parity gate + sim scorecard          (python -m rea_hardware.vehicle.parity run | judge)
"""
