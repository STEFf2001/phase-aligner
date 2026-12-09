"""
demo_milestone3.py - Picchi alternativi, periodicita' e ottimizzazione all-pass
su scenari sintetici con risposta NOTA.

    python demo_milestone3.py
"""

import numpy as np

import aligner as al
import spectral as sp
import synth

SR = 48000
DUR = 4.0
N = int(SR * DUR)


def show_peaks(title, r):
    extra = f"  [periodo rilevato {r.periodicity_ms:.2f} ms]" if r.periodicity_ms else ""
    print(f"\n{title}{extra}")
    print(f"  {'#':>2s} {'lag[smp]':>10s} {'ms':>8s} {'offset ms':>10s} {'forza':>6s} {'pol':>5s} {'corr':>7s}")
    for c in r.alternatives:
        print(f"  {c.rank:2d} {c.lag_samples:10.3f} {c.lag_ms:8.3f} {c.offset_from_main_ms:+10.3f} "
              f"{c.strength:6.2f} {180 if c.polarity_inverted else 0:4d}° {c.corr_if_applied:+7.3f}")


def main():
    # 1) Room con tre arrivi: diretto 18 ms + due riflessioni
    b = synth.make_drum_bursts(SR, DUR, kind="snare", seed=3)
    ref = synth.render(b, SR, N)
    room = (0.5 * synth.render(b, SR, N, 864) + 0.35 * synth.render(b, SR, N, 1100)
            + 0.25 * synth.render(b, SR, N, 1500) + synth.noise(N, 1e-3, 2))
    show_peaks("Snare Top -> Room (arrivi veri: 864, 1100, 1500 smp)", al.analyze_pair(ref, room, SR))

    # 2) Riff stazionario su E2 (82.41 Hz): picchi periodici ogni 12.13 ms
    t = np.arange(N) / SR
    x = sum(np.sin(2 * np.pi * 82.41 * h * t + h) / h for h in range(1, 25))
    x *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t)
    y = al.shift_signal(x, 131.0)
    r = al.analyze_pair(x + synth.noise(N, 1e-3, 1), y + synth.noise(N, 1e-3, 2), SR,
                        lag_min_ms=-15, lag_max_ms=30)
    show_peaks("Riff stazionario E2, ritardo vero 131 smp (periodo vero 12.13 ms)", r)

    # 3) All-pass: rotazioni note da recuperare
    print("\nOttimizzazione all-pass (Stadio 5)")
    k = synth.render(synth.make_drum_bursts(SR, DUR, kind="kick", seed=4), SR, N)
    cases = [("Kick: AP2 120 Hz Q0.70 sul Reference", sp.apply_allpass(k, [sp.AllpassSection(2, 120, 0.7)], SR), k),
             ("Kick: AP1 200 Hz sul Reference", sp.apply_allpass(k, [sp.AllpassSection(1, 200)], SR), k),
             ("Kick: nessuna rotazione", k, k.copy())]
    for name, rr, tt in cases:
        res = sp.optimize_allpass(rr, [tt], SR, f_range=(30, 800))
        print(f"  {name:38s} -> {res.label():22s} corr {res.corr_before:+.3f} -> {res.corr_after:+.3f} "
              f"({'applicato' if res.applied else res.reason})")


if __name__ == "__main__":
    main()
