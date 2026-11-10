"""Forced response of the frame to motor-order excitation (S11 modal: frame modes vs motor orders).

The motor (on the swingarm) turns at 10 x wheel speed: its first mechanical order sweeps 73-128 Hz between 40 and
70 km/h. The excitation is the rotor's residual unbalance: a force rotating in the x-z plane (motor axis along y)
F = m_rotor * e * omega^2 = m_rotor * G * omega, with G the ISO 21940-11 balance grade (e * omega, mm/s).
The response is a modal superposition on the kerb vehicle on its tyres (frame + fork + swingarm + motor + pack on
its mounts), modal damping zeta. Outputs per frequency: frame nominal stress amplitude (max over frame elements),
acceleration at rider contact points (seat front, floorboard, handlebar).
"""

from __future__ import annotations

import numpy as np

from . import frame as FR


def unbalance_force(f_hz, rotor_kg: float = 3.0, grade_mm_s: float = 16.0):
    w = 2 * np.pi * np.asarray(f_hz, float)
    return rotor_kg * grade_mm_s * 1e-3 * w


def forced_response(veh: FR.Vehicle, freqs, node: int, rotor_kg=3.0, grade=16.0, zeta=0.01, n_modes=80,
                    probes=None):
    m = veh.model
    K, M = m.assemble()
    fixed = FR.ground_fixed_dofs(veh)
    f_n, phi = m.solve_modal(n_modes, fixed=fixed, K=K, M=M)
    w_n = 2 * np.pi * np.maximum(f_n, 1e-3)
    freqs = np.asarray(freqs, float)
    F_amp = unbalance_force(freqs, rotor_kg, grade)
    frame_e = veh.frame_elements
    probes = probes or {}
    out = {"f_Hz": freqs.tolist(), "force_N": F_amp.tolist(), "stress_amp_MPa": [], "stress_member": [],
           "accel_amp_ms2": {k: [] for k in probes}, "modes_Hz": f_n.tolist(), "zeta": zeta,
           "rotor_kg": rotor_kg, "grade_mm_s": grade}
    # rotating force: x component cos(wt), z component sin(wt) -> complex amplitude F (1, 0, -i) (90 deg apart)
    Fvec = np.zeros(m.ndof, complex)
    Fvec[6 * node + 0] = 1.0
    Fvec[6 * node + 2] = -1j
    q_force = phi.T @ Fvec  # modal forces per unit amplitude
    for k, f in enumerate(freqs):
        w = 2 * np.pi * f
        H = 1.0 / (w_n**2 - w**2 + 2j * zeta * w_n * w)
        u = phi @ (H * q_force) * F_amp[k]
        # stresses from real and imaginary parts (linear); amplitude = max over the cycle of |sigma| <= |re| + |im|
        amp = None
        for part in (u.real, u.imag):
            st = m.element_stresses(part) if amp is None else m.element_stresses(part)
            v = st["vm"][frame_e].max(1)
            amp = v if amp is None else np.hypot(amp, v)
        j = int(np.argmax(amp))
        out["stress_amp_MPa"].append(float(amp[j] / 1e6))
        out["stress_member"].append(m.elements[frame_e[j]].member)
        for name, nd in probes.items():
            a = w**2 * np.abs(u[6 * nd:6 * nd + 3])
            out["accel_amp_ms2"][name].append(float(np.linalg.norm(a)))
    i = int(np.argmax(out["stress_amp_MPa"]))
    out["max_stress_amp_MPa"] = out["stress_amp_MPa"][i]
    out["max_stress_at_Hz"] = float(freqs[i])
    out["max_stress_member"] = out["stress_member"][i]
    out["max_accel_ms2"] = {k: float(max(v)) for k, v in out["accel_amp_ms2"].items()}
    return out
