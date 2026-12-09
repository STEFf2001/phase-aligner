"""
demo_milestone1.py - Scenari sintetici con ritardi e polarita' NOTI.
Stampa una tabella: valore vero vs stimato, polarita', correlazione prima/dopo.

    python demo_milestone1.py
"""

import aligner as al
import synth

SR = 48000
DUR = 4.0
N = int(SR * DUR)


def scenarios():
    snare = synth.make_drum_bursts(SR, DUR, kind="snare", seed=3)
    kick = synth.make_drum_bursts(SR, DUR, kind="kick", seed=4)
    gtr = synth.make_guitar_bursts(SR, DUR, seed=5)
    drums = dict(lag_min_ms=-25.0, lag_max_ms=60.0)
    guitar = dict(lag_min_ms=-15.0, lag_max_ms=30.0)

    snare_top = synth.render(snare, SR, N) + 0.1 * synth.render(kick, SR, N, 25.0)

    d = 4.37
    bottom = -synth.zero_phase_band(synth.render(snare, SR, N, d), SR, 300, None, order=2)
    bottom += 0.25 * synth.render(kick, SR, N, 31.0) + synth.noise(N, 1e-3, 12)
    yield "Snare Top -> Snare Bottom", snare_top, bottom, d, True, drums

    d = al.ms_to_samples(3.1, SR)
    oh = synth.zero_phase_band(synth.render(snare, SR, N, d), SR, 150, 16000)
    oh += 0.5 * synth.render(kick, SR, N, d + 60.0) + synth.noise(N, 5e-3, 13)
    yield "Snare Top -> Overhead", snare_top, oh, d, False, drums

    d = al.ms_to_samples(18.6, SR)
    room = 0.4 * synth.zero_phase_band(synth.render(snare, SR, N, d), SR, 100, 8000)
    room += 0.3 * synth.zero_phase_band(synth.render(snare, SR, N, d + 400.0), SR, 100, 4000)
    room += synth.noise(N, 5e-3, 14)
    yield "Snare Top -> Room", snare_top, room, d, False, drums

    kick_in = synth.render(kick, SR, N)
    d = 52.6
    kick_out = -synth.zero_phase_band(synth.render(kick, SR, N, d), SR, None, 3000)
    kick_out += synth.noise(N, 1e-3, 15)
    yield "Kick In -> Kick Out", kick_in, kick_out, d, True, drums

    di = synth.render(gtr, SR, N) + synth.noise(N, 1e-4, 20)
    d = al.ms_to_samples(2.73, SR)
    cab = synth.zero_phase_band(synth.render(gtr, SR, N, d), SR, 90, 5000) + synth.noise(N, 2e-3, 21)
    yield "Guitar DI -> Cab Mic", di, cab, d, False, guitar

    m1 = synth.zero_phase_band(synth.render(gtr, SR, N), SR, 70, 7000) + synth.noise(N, 1e-3, 22)
    d = 0.37
    m2 = -0.6 * synth.zero_phase_band(synth.render(gtr, SR, N, d), SR, 120, 4500)
    m2 += synth.noise(N, 1e-3, 23)
    yield "Cab Mic 1 -> Cab Mic 2", m1, m2, d, True, guitar


def main():
    hdr = (f"{'Coppia':28s} {'vero[smp]':>10s} {'stima[smp]':>11s} {'err[smp]':>9s} "
           f"{'ms':>8s} {'cm':>8s} {'pol':>5s} {'ok':>3s} {'PSR':>6s} "
           f"{'corr pre':>9s} {'corr post':>9s}")
    print(f"Sample rate: {SR} Hz  |  convenzione: lag>0 = Target in ritardo sul Reference\n")
    print(hdr)
    print("-" * len(hdr))
    for name, ref, tgt, true_d, true_inv, win in scenarios():
        r = al.analyze_pair(ref, tgt, SR, **win)
        ok = "si" if r.polarity_inverted == true_inv else "NO"
        print(f"{name:28s} {true_d:10.3f} {r.lag_samples:11.3f} {r.lag_samples - true_d:+9.4f} "
              f"{r.lag_ms:8.3f} {r.lag_cm:8.2f} {r.polarity_deg:4d}° {ok:>3s} "
              f"{r.peak_to_sidelobe:6.2f} {r.corr_before:+9.3f} {r.corr_after:+9.3f}")


if __name__ == "__main__":
    main()
