#!/usr/bin/env python3
"""quicklook_spinsolve.py -- bench quick-look for a Spinsolve spin-noise session.

    python3 vendors/magritek/quicklook_spinsolve.py <session_dir> [--out DIR]
            [--noise NAME ...] [--ref NAME ...] [--seg-hz 1.0] [--zoom-hz 300]

Reads every sub-folder of <session_dir> that holds acqu.par + data.1d
(Prospa .1d: 32-byte header, then float32: either N x-axis values and N
interleaved re/im pairs, or the N re/im pairs alone, which is what the
macro's save path writes), averages the POWER spectra of the noise blocks, finds the
water line in the pulsed reference, and fits a Lorentzian dip/bump with a
dispersive admixture to the noise floor around it.

Roles: numeric folders follow the macro's convention (10/14/15/16 ladder,
11/13 reference, >= 20 noise). Any other folder name (SpinsolveExpert's
own timestamped folders) is classified from the data: a record whose
first 5 % carries much more power than its second half is a pulsed FID,
otherwise noise. --noise / --ref override by folder name.

This is a bench quick-look, NOT the network report: no calibration, no
exclusion, no QA, and nothing it prints is a result. It answers one
question at the bench: is there a spin-noise feature at the water
frequency, how deep, how wide, and how does the fit there compare with
the same fit at off-line control frequencies. (analysis/facility_report.py
cannot read Spinsolve raw data yet; until it can, this is the only look
at a Spinsolve session the repository offers.)

Tested on synthetic sessions and on the sessions of one instrument
(Spinsolve 80 Ultra, SpinsolveExpert 2.02.19, bench session 2026-12-07).
The verdict thresholds were set on those few sessions and are a guide
for the person at the bench, not a detection criterion.

Needs numpy, scipy, matplotlib. Writes quicklook.png and quicklook.json
into --out (default: <session_dir>_quicklook, never inside the session).
"""
from __future__ import print_function

import argparse
import json
import os
import struct
import sys

import numpy as np

LADDER = (10, 14, 15, 16)
REFS = (11, 13)


def parse_acqu_par(path):
    out = {}
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if v.startswith('"') and v.endswith('"'):
                out[k] = v[1:-1]
                continue
            try:
                out[k] = int(v)
            except ValueError:
                try:
                    out[k] = float(v)
                except ValueError:
                    out[k] = v
    return out


def read_fid(path):
    """Return (x_axis, complex FID) from a Prospa .1d file."""
    with open(path, "rb") as fh:
        hdr = struct.unpack("<8I", fh.read(32))
        payload = np.frombuffer(fh.read(), dtype="<f4")
    n = hdr[4]
    if n > 0 and payload.size == 3 * n:        # x axis + interleaved re/im
        x = payload[:n].astype(float)
        ri = payload[n:].astype(float)
    elif n > 0 and payload.size == 2 * n:      # interleaved re/im, no axis
        x = np.zeros(0)
        ri = payload.astype(float)
    else:
        raise ValueError("%s: payload %d floats, header %r (expected 3 or 2 "
                         "x xDim) -- not a 1D complex layout"
                         % (path, payload.size, hdr))
    return x, ri[0::2] + 1j * ri[1::2]


def looks_pulsed(fid):
    n = fid.size
    head = np.mean(np.abs(fid[: max(8, n // 20)]) ** 2)
    tail = np.mean(np.abs(fid[n // 2:]) ** 2)
    return head > 3.0 * tail


def load_session(session, force_noise, force_ref):
    recs = []
    for name in sorted(os.listdir(session)):
        d = os.path.join(session, name)
        ap, dp = os.path.join(d, "acqu.par"), os.path.join(d, "data.1d")
        if os.path.isdir(d) and not os.path.isfile(dp):
            dp = os.path.join(d, "fid.1d")       # Prospa's own save()
        if not (os.path.isdir(d) and os.path.isfile(dp)):
            continue
        acqu = parse_acqu_par(ap) if os.path.isfile(ap) else {}
        try:
            x, fid = read_fid(dp)
        except Exception as exc:                       # noqa
            print("SKIP %s: %s" % (name, exc))
            continue
        dwell_us = acqu.get("dwellTime")
        if not isinstance(dwell_us, (int, float)) or dwell_us <= 0:
            # fall back on the stored x axis (seconds or ms: decide by size)
            dx = float(np.median(np.diff(x))) if x.size > 1 else 0.0
            dwell_us = dx * 1e6 if dx < 1e-2 else dx * 1e3
            print("NOTE %s: dwellTime missing in acqu.par; %.3f us taken "
                  "from the data x axis" % (name, dwell_us))
        if name in force_noise:
            role = "noise"
        elif name in force_ref:
            role = "reference"
        elif name.isdigit():
            e = int(name)
            role = ("ladder" if e in LADDER else "reference" if e in REFS
                    else "noise" if e >= 20 else "other")
        else:
            role = "reference" if looks_pulsed(fid) else "noise"
        recs.append({"name": name, "role": role, "fid": fid,
                     "fs": 1e6 / float(dwell_us), "acqu": acqu})
    return recs


def welch(fid, fs, seg_hz):
    """Hann-windowed, 50 %-overlap averaged periodogram. Returns f, P, nseg."""
    nseg = int(2 ** np.round(np.log2(max(64.0, fs / seg_hz))))
    nseg = min(nseg, fid.size)
    step = nseg // 2
    w = np.hanning(nseg)
    acc, k = np.zeros(nseg), 0
    for s in range(0, fid.size - nseg + 1, step):
        seg = fid[s:s + nseg]
        seg = seg - seg.mean()
        acc += np.abs(np.fft.fft(seg * w)) ** 2
        k += 1
    f = np.fft.fftshift(np.fft.fftfreq(nseg, 1.0 / fs))
    return f, np.fft.fftshift(acc) / max(k, 1), k, nseg


def ref_line(fid, fs):
    """Peak frequency and power-FWHM of the pulsed reference."""
    n = int(2 ** np.ceil(np.log2(fid.size)) * 4)
    spec = np.abs(np.fft.fftshift(np.fft.fft(fid - fid[-fid.size // 8:].mean(),
                                             n))) ** 2
    f = np.fft.fftshift(np.fft.fftfreq(n, 1.0 / fs))
    i = int(np.argmax(spec))
    half = spec[i] / 2.0
    lo = i
    while lo > 0 and spec[lo] > half:
        lo -= 1
    hi = i
    while hi < n - 1 and spec[hi] > half:
        hi += 1
    med = float(np.median(spec))
    return f[i], f[hi] - f[lo], spec[i] / med, f, spec


def model(f, a, b, fc, hw, c0, c1, c2):
    x = (f - fc) / hw
    u = (f - fc) / 1000.0
    return (c0 + c1 * u + c2 * u * u) * (1.0 + (a + b * x) / (1.0 + x * x))


def fit_feature(f, p, f0, zoom, n_avg, cwin):
    """cwin: how far (Hz) the fitted centre may sit from f0. Tight when a
    pulsed reference fixed f0, so the fit cannot wander to a noise spike."""
    from scipy.optimize import curve_fit
    m = np.abs(f - f0) <= zoom
    ff, pp = f[m], p[m]
    c0 = float(np.median(pp))
    sig = pp / np.sqrt(max(n_avg, 1))
    best = None
    for hw0 in (0.5, 3.0, 10.0, 30.0):
        for a0 in (-0.4, 0.4):
            try:
                popt, pcov = curve_fit(
                    model, ff, pp, p0=[a0, 0.0, f0, hw0, c0, 0.0, 0.0],
                    sigma=sig, absolute_sigma=True, maxfev=20000,
                    bounds=([-1.0, -5.0, f0 - cwin, max(0.1, 0.5 * abs(f[1] - f[0])), 0, -np.inf, -np.inf],
                            [50.0, 5.0, f0 + cwin, zoom / 2, np.inf,
                             np.inf, np.inf]))
            except Exception:                              # noqa
                continue
            chi2 = float(np.sum(((pp - model(ff, *popt)) / sig) ** 2))
            if best is None or chi2 < best[2]:
                best = (popt, pcov, chi2)
    if best is None:
        return None
    popt, pcov, chi2 = best
    # null model: baseline only
    A = np.vstack([np.ones_like(ff), (ff - f0) / 1000.0,
                   ((ff - f0) / 1000.0) ** 2]).T
    coef = np.linalg.lstsq(A / sig[:, None], pp / sig, rcond=None)[0]
    chi2_0 = float(np.sum(((pp - A.dot(coef)) / sig) ** 2))
    dof = ff.size - 7
    # Hann 50 % overlap correlates neighbouring bins and segments: rescale
    # by the reduced chi2 of the full fit so the significance is honest.
    red = max(chi2 / max(dof, 1), 1.0)
    err = np.sqrt(np.diag(pcov) * red)
    return {"a": popt[0], "a_err": err[0], "b": popt[1], "fc": popt[2],
            "fc_err": err[2], "hw": popt[3], "hw_err": err[3],
            "chi2_red": chi2 / max(dof, 1),
            "delta_chi2": (chi2_0 - chi2) / red,
            "popt": [float(v) for v in popt], "ff": ff, "pp": pp}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("session")
    ap.add_argument("--out")
    ap.add_argument("--noise", nargs="*", default=[])
    ap.add_argument("--ref", nargs="*", default=[])
    ap.add_argument("--seg-hz", type=float, default=1.0,
                    help="spectral resolution of the averaged PSD (Hz)")
    ap.add_argument("--zoom-hz", type=float, default=300.0,
                    help="half-width of the fit window around the line (Hz)")
    ap.add_argument("--f0", type=float, default=None,
                    help="line offset from the carrier (Hz) when there is "
                         "no usable reference")
    args = ap.parse_args(argv)

    session = os.path.abspath(args.session)
    out = args.out or session.rstrip("/\\") + "_quicklook"
    os.makedirs(out, exist_ok=True)

    recs = load_session(session, set(args.noise), set(args.ref))
    if not recs:
        sys.exit("no folders with data.1d under %s" % session)
    print("%-28s %-10s %8s %9s %10s %10s" % ("folder", "role", "points",
                                              "fs (Hz)", "rms", "max|x|"))
    for r in recs:
        a = np.abs(r["fid"])
        print("%-28s %-10s %8d %9.1f %10.4g %10.4g  rxGain=%s"
              % (r["name"], r["role"], r["fid"].size, r["fs"],
                 np.sqrt(np.mean(a ** 2)), a.max(),
                 r["acqu"].get("rxGain", "?")))

    noise = [r for r in recs if r["role"] == "noise"]
    refs = [r for r in recs if r["role"] == "reference"]
    if not noise:
        sys.exit("no noise blocks found (use --noise NAME ...)")
    fs = noise[0]["fs"]
    noise = [r for r in noise if abs(r["fs"] - fs) < 1e-6 * fs]

    # average the POWER spectra of all noise blocks
    def avg_psd(blocks):
        acc, ntot, floors = None, 0, []
        for r in blocks:
            f_, p, k, _ = welch(r["fid"], fs, args.seg_hz)
            if acc is None:
                acc = np.zeros_like(p)
            if p.size != acc.size:
                print("SKIP %s: different length" % r["name"])
                continue
            acc += p * k
            ntot += k
            floors.append(float(np.median(p)))
        return f_, acc / ntot, ntot, floors
    f, psd, nseg_tot, per_block_floor = avg_psd(noise)
    # effective number of independent averages (Hann, 50 % overlap)
    n_eff = max(1.0, nseg_tot * 0.9)
    t_noise = sum(r["fid"].size for r in noise) / fs

    result = {"session": session, "n_noise_blocks": len(noise),
              "noise_seconds": t_noise, "fs_hz": fs,
              "resolution_hz": fs / psd.size,
              "floor_spread_pct": 100.0 * float(np.std(per_block_floor)
                                                / np.mean(per_block_floor))}

    f0, ref = args.f0, None
    if refs:
        r0 = refs[0]
        fpk, fwhm, snr, fr, sr = ref_line(r0["fid"], r0["fs"])
        ref = {"folder": r0["name"], "f_hz": float(fpk),
               "fwhm_hz": float(fwhm), "peak_over_median": float(snr)}
        if len(refs) > 1:
            fpk2 = ref_line(refs[-1]["fid"], refs[-1]["fs"])[0]
            ref["f_close_hz"] = float(fpk2)
            ref["drift_hz"] = float(fpk2 - fpk)
        result["reference"] = ref
        if f0 is None:
            if snr > 50:
                f0 = float(fpk)
            else:
                print("WARNING: the reference carries no clear line "
                      "(peak/median %.1f); pass --f0" % snr)
    blind = False
    if f0 is None:
        # blind: strongest smooth deviation from the median-filtered floor
        from scipy.ndimage import median_filter, uniform_filter1d
        base = median_filter(psd, size=int(2000.0 / (fs / psd.size)) | 1,
                             mode="nearest")
        dev = uniform_filter1d(psd / base - 1.0,
                               size=max(3, int(10.0 / (fs / psd.size))))
        inner = np.abs(f) < 0.4 * fs
        i = int(np.argmax(np.abs(dev) * inner))
        f0, blind = float(f[i]), True
        print("no reference line: blind search picked %.1f Hz" % f0)

    fit = fit_feature(f, psd, f0, args.zoom_hz, n_eff,
                      args.zoom_hz / 2 if blind else min(40.0, args.zoom_hz / 2))
    if fit:
        a, hw = fit["a"], fit["hw"]
        sig = abs(a) / fit["a_err"] if fit["a_err"] > 0 else float("nan")
        kind = "DIP" if a < 0 else "BUMP"
        result["feature"] = {
            "kind": kind.lower(), "depth_fraction": float(a),
            "depth_err": float(fit["a_err"]), "dispersive_b": float(fit["b"]),
            "centre_hz": float(fit["fc"]), "centre_err_hz": float(fit["fc_err"]),
            "offset_from_reference_hz": (float(fit["fc"] - ref["f_hz"])
                                         if ref else None),
            "fwhm_hz": float(2 * hw), "fwhm_err_hz": float(2 * fit["hw_err"]),
            "amplitude_sigma": float(sig),
            "delta_chi2_vs_flat": float(fit["delta_chi2"]),
            "chi2_red": float(fit["chi2_red"]), "blind": blind}

    # ---- controls: the identical fit at off-line frequencies, and halves
    controls = []
    if fit and not blind:
        for c in np.arange(-0.3 * fs, 0.3 * fs + 1, 0.6 * fs / 48.0):
            if abs(c - f0) < 2.5 * args.zoom_hz or abs(c) < 1.5 * args.zoom_hz:
                continue      # skip the line itself and the DC notch
            rc = fit_feature(f, psd, float(c), args.zoom_hz, n_eff,
                             min(40.0, args.zoom_hz / 2))
            if rc:
                controls.append(rc["delta_chi2"])
    halves = []
    if fit and len(noise) >= 8:
        h = len(noise) // 2
        for part in (noise[:h], noise[h:]):
            fh_, ph_, nh_, _ = avg_psd(part)
            rh = fit_feature(fh_, ph_, f0, args.zoom_hz, max(1.0, nh_ * 0.9),
                             min(40.0, args.zoom_hz / 2))
            if rh:
                halves.append({"a": float(rh["a"]), "b": float(rh["b"]),
                               "centre_hz": float(rh["fc"]),
                               "fwhm_hz": float(2 * rh["hw"]),
                               "delta_chi2": float(rh["delta_chi2"])})
    if fit:
        ft_ = result["feature"]
        ft_["control_delta_chi2"] = {
            "n": len(controls),
            "median": float(np.median(controls)) if controls else None,
            "max": float(np.max(controls)) if controls else None,
            "n_ge_line": int(np.sum(np.array(controls)
                                    >= ft_["delta_chi2_vs_flat"]))
            if controls else None}
        ft_["halves"] = halves
        # peak-to-trough of the fitted shape, in units of the floor
        xs = np.linspace(-20, 20, 4001)
        shp = (fit["a"] + fit["b"] * xs) / (1.0 + xs * xs)
        ft_["shape_max"] = float(shp.max())
        ft_["shape_min"] = float(shp.min())

    # ---- text summary
    print()
    print("noise: %d blocks, %.1f s, fs %.1f Hz, resolution %.2f Hz, "
          "%d averaged segments" % (len(noise), t_noise, fs,
                                    fs / psd.size, nseg_tot))
    print("block-to-block floor spread: %.2f %%" % result["floor_spread_pct"])
    if ref:
        print("reference (%s): line at %+.2f Hz from carrier, power FWHM "
              "%.2f Hz%s" % (ref["folder"], ref["f_hz"], ref["fwhm_hz"],
                             ", drift to close %+.2f Hz" % ref["drift_hz"]
                             if "drift_hz" in ref else ""))
    if fit:
        ft = result["feature"]
        print("FEATURE: %s  depth %+.3f +- %.3f of the floor (%.1f sigma, "
              "delta-chi2 %.0f)" % (kind, ft["depth_fraction"],
                                    ft["depth_err"], ft["amplitude_sigma"],
                                    ft["delta_chi2_vs_flat"]))
        print("         centre %+.2f +- %.2f Hz%s, FWHM %.1f +- %.1f Hz, "
              "dispersive b %+.2f, chi2/dof %.2f"
              % (ft["centre_hz"], ft["centre_err_hz"],
                 " (%+.2f Hz from the reference)"
                 % ft["offset_from_reference_hz"] if ref else "",
                 ft["fwhm_hz"], ft["fwhm_err_hz"], ft["dispersive_b"],
                 ft["chi2_red"]))
        print("         shape: highest %+.3f, lowest %+.3f of the floor"
              % (ft["shape_max"], ft["shape_min"]))
        cc = ft["control_delta_chi2"]
        if cc["n"]:
            print("         controls: same fit at %d off-line frequencies: "
                  "delta-chi2 median %.0f, max %.0f; %d of them >= the line"
                  % (cc["n"], cc["median"], cc["max"], cc["n_ge_line"]))
        for i, hv in enumerate(ft["halves"]):
            print("         half %d: a %+.3f  b %+.2f  centre %+.2f Hz  FWHM "
                  "%.1f Hz  delta-chi2 %.0f" % (i + 1, hv["a"], hv["b"],
                                                hv["centre_hz"], hv["fwhm_hz"],
                                                hv["delta_chi2"]))
        strong = (cc["n"] and ft["delta_chi2_vs_flat"] > 2.0 * cc["max"]
                  and ft["delta_chi2_vs_flat"] > 60)
        weak = (cc["n"] and cc["n_ge_line"] == 0
                and ft["delta_chi2_vs_flat"] > 30)
        if blind:
            print("         -> blind search: no verdict without a reference")
        elif strong:
            print("         -> FEATURE at the water line: more than twice the "
                  "strongest control")
        elif weak:
            print("         -> SUGGESTIVE: stronger than every control, not "
                  "yet conclusive; record longer")
        else:
            print("         -> NOT significant: no spin-noise feature "
                  "established in this record")
        if ft["fwhm_hz"] >= 0.95 * args.zoom_hz:
            print("         -> width at the fit bound: treat as baseline "
                  "curvature, not a line")
    else:
        print("fit did not converge")

    # ---- figure
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.8))
    ax[0].semilogy(f, psd, lw=0.6, color="#33415c")
    ax[0].axvline(f0, color="#c1121f", lw=0.8, ls="--")
    ax[0].set_xlabel("offset from carrier (Hz)")
    ax[0].set_ylabel("averaged noise power (arb.)")
    ax[0].set_title("full band: %d blocks, %.0f s" % (len(noise), t_noise))
    m = np.abs(f - f0) <= args.zoom_hz
    if fit:
        base = model(f[m], 0.0, 0.0, *fit["popt"][2:])
        ax[1].plot(f[m] - f0, psd[m] / base, lw=0.7, color="#33415c",
                   label="noise / baseline")
        ax[1].plot(f[m] - f0, model(f[m], *fit["popt"]) / base, lw=1.6,
                   color="#c1121f",
                   label="fit: a %+.2f, b %+.2f, FWHM %.1f Hz, $\\Delta\\chi^2$ %.0f"
                         % (fit["a"], fit["b"], 2 * fit["hw"],
                            fit["delta_chi2"]))
    else:
        ax[1].plot(f[m] - f0, psd[m] / np.median(psd[m]), lw=0.7,
                   color="#33415c", label="noise / median")
    if ref:
        mr = np.abs(fr - f0) <= args.zoom_hz
        lo, hi = ax[1].get_ylim()
        ax[1].plot(fr[mr] - f0, lo + (hi - lo) * 0.25 * sr[mr] / sr[mr].max(),
                   lw=0.8, color="#2a9d8f", alpha=0.8,
                   label="pulsed reference (scaled)")
    ax[1].axhline(1.0, color="0.6", lw=0.6)
    ax[1].set_xlabel("offset from the %s (Hz)"
                     % ("reference line" if ref and not blind else "search centre"))
    ax[1].set_ylabel("noise power / floor")
    ax[1].set_title("around the water line")
    ax[1].legend(loc="best", fontsize=8)
    fig.suptitle("Spinsolve spin-noise quick-look (not a network report): %s"
                 % os.path.basename(session), fontsize=10)
    fig.tight_layout()
    png = os.path.join(out, "quicklook.png")
    fig.savefig(png, dpi=150)
    with open(os.path.join(out, "quicklook.json"), "w") as fh:
        json.dump(result, fh, indent=2)
    print("\nwrote %s" % png)
    return 0


if __name__ == "__main__":
    sys.exit(main())
