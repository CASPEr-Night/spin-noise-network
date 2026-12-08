# Magritek Spinsolve port (Work Package B)

**Status (2026-12-07): bench-tested on one instrument; a good start, not
more.** The fixed-field path of the macro ran end to end on a Spinsolve 80
Ultra with SpinsolveExpert 2.02.19 (one afternoon, one unit, water samples):
gain ladder, small-flip reference, no-pulse noise blocks, closing reference,
files on disk, session packed and passed through `--selftest`. A spin-noise
feature at the water line was seen in a bench quick-look; preliminary,
internal. What that session found and fixed is in
[Bench session 2026-12-07](#bench-session-2026-12-07). What it did **not**
cover:

- other Spinsolve models and other Expert versions (the gain menu alone is
  model-specific);
- a working field sweep: the loop ran once and wrote its files, but the
  field did not go where it was told (see [Field sweep](#field-sweep));
- the compiled `SpinNoiseNoPulse` path (`useNoPulseSeq = "yes"`);
- an upload of a real bundle, and unattended running;
- the analysis: `analysis/facility_report.py` cannot read Spinsolve raw
  data yet, so a Spinsolve bundle is stored but not reported on.

Before the bench session a documentation-verification pass (2026-08-26, log
below) had checked the macro construct by construct against Magritek's
manuals and public SpinsolveExpert macros. That pass got the architecture
right and several details wrong; the bench section lists them.
Maintainer contact: jwbquantum@gmail.com.

## Contents

| file | what it is | status |
|---|---|---|
| `spin_noise_run_spinsolve.mac` | SpinsolveExpert automation script, version 0.3.1. **Windows (CRLF) line endings, keep them** | fixed-field path ran on one Spinsolve 80 Ultra (Expert 2.02.19); time stamps ran once (sweep test); field sweep does not work yet |
| `magritek_reader.py` | acqu.par + .1d parser and bundle packer adapter | tested against synthetic data and against one real session of the macro (packs, passes `--selftest`) |
| `quicklook_spinsolve.py` | bench quick-look: averaged noise power spectrum around the water line, a fit, and the same fit at off-line control frequencies (numpy, scipy, matplotlib) | tested on synthetic data and on that instrument's sessions; not the network report |
| `make_synthetic_magritek_data.py` | builds fake Spinsolve sessions for testing, in the original layout and in the layout the macro really writes | working |
| `test_magritek_chain.sh` | synthetic sessions → pack → uploader `--selftest`, all layouts | working, run it |
| `BENCHTOP_FEASIBILITY.md` + `benchtop_feasibility.py` | the physics memo and its calculation | done before the bench session; inputs still unmeasured |

## Why a benchtop port at all

Spinsolve instruments sit at 43 / 60 / 80 / 90 (and 100) MHz ¹H — permanent
Halbach magnets at 1.0–2.1 T, always at field, no cryogens, thousands
deployed in teaching and industrial labs. In axion-mass coordinates that is
0.18–0.37 μeV, beginning just above (within ~7% of) the previous
highest-mass nuclear-spin search at 0.166 μeV. The physics memo in this directory shows the expected
water spin-noise feature on a benchtop is a *large* uniform-temperature
Guéron dip (radiation-damping dominated, depth plausibly 40–75%), i.e. a
benchtop is potentially the easiest place in the entire network to see spin
noise — and the cleanest calibration anchor for the temperature-contrast law,
because coil, sample, and magnet share one regulated temperature.

## What maps 1:1 from the Bruker/TopSpin protocol

The science protocol survives the port unchanged:

- **Block structure**: setup → receiver-gain ladder → opening small-flip
  reference → N no-pulse noise acquisitions → closing reference. Same roles,
  same `meta.json` role names (`setup`, `rg_ladder`, `reference_open`,
  `noise`, `reference_close`).
- **Operator questions**: facility, sample composition (H₂O fraction — the
  2022 lesson applies with full force), temperature, lock state, run
  duration, contact/consent. Six questions, same as TopSpin.
- **Answers file**: the macro writes `answers.par` in the session directory
  (JSON text under a `.par` name, because Prospa's `save()` refuses a
  `.json` name); the packer merges it with the parsed acquisition
  parameters. This is the
  same division of labor as `spin_noise_run.py` (dialogs → meta) on Bruker.
- **Bundle contract**: `magritek_reader.py` emits schema **2.0** bundles
  (`vendor: "magritek"`, `instrument.magritek` block) validated by
  `uploader/upload_bundle.py --selftest`; upload chain, checksums, filename
  convention (`spinnoise_<slug>_<stamp>_<4hex>.zip`) all unchanged.
- **Interleaved references** as the drift check, and the receiver-gain
  ladder as the linearity check — both concepts port directly (gain is
  `rxGain` in dB here instead of Bruker's linear RG; see mapping below).

## What differs on a Spinsolve (and why no cable detach exists or is needed)

- **No transmitter cable to detach.** On the 2020 Bruker pilot the TX cable
  was physically detached to guarantee zero transmitter leakage, and the
  detach events visibly pulled the tuning state. A benchtop has no user
  -accessible TX path — probe, magnet, and electronics are one sealed box.
  The equivalent guarantee is expressed in software: the noise block either
  uses a compiled pulse program containing **no pulse event at all**
  (`useNoPulseSeq = "yes"`; whether the compiler accepts a pulse-free event
  list is bench item 3), or — the default, runnable day one — the stock
  Proton experiment with `90Amplitude1H = -85`, which the Pulse Programming
  Guide documents as **"no power"** (V1.40 p10; the amplitude scale is
  −85…0 dB). The residual excitation (~1e-5 deg tip with the 0.5 µs minimum
  pulse) is logged in `answers.par` as a built-in micro-reference — the
  2022 attenuator lesson applied. No detach also means no detach-induced
  tuning-state steps, removing the pilot's main line-motion systematic.
- **No BSMS, no deuterium lock — but there IS a lock.** Spinsolve uses an
  *external hardware lock*: a separate reference sample and channel built
  into the magnet, no D₂O needed (vendor-documented across the family). On
  the 80 Ultra at the bench it is a ¹⁹F lock at 75.3495 MHz (¹H at
  80.0855 MHz) acting through a DAC-driven offset coil, which is also what
  makes a small field sweep possible (see [Field sweep](#field-sweep)). The
  Bruker failure mode "field sweep left running" (the 2022 kHz-smearing
  lesson) has no direct equivalent; the analogous questions here are
  (i) whether the external lock actively steps B₀ during a noise block and
  (ii) how the magnet temperature regulation moves the line between blocks.
  Both are recorded (`environment.locked`, operator notes) and both are
  exactly what the interleaved references measure. The documentation pass
  found that programmatic lock control **exists**: Magritek's own experiment
  macros call `ucsUtilities:suspendLock()` / `resumeLock()` around every
  acquisition (real V2.02.27 macro), i.e. the lock control loop is normally
  *suspended while acquiring* — encouraging for noise blocks. **Bench session
  must still confirm** this holds for long acquisitions run via `RunExpt`,
  whether the lock channel emits RF near the ¹H band, and whether the lock
  can stay frozen across an entire noise series (checklist item 5).
- **Permanent magnet thermal drift** replaces superconducting-magnet
  stability. Spinsolve regulates magnet temperature; residual drift between
  references is a fit parameter, not a surprise.
- **Receiver gain** is `rxGain` in dB (name confirmed in a real Spinsolve
  acqu.par, where `rxGain = 70` was observed). Legal values are a
  model-specific **discrete menu** (`$gData->rxGainMenu$` in the stock
  interface files), so the macro's gain parameters use that same menu. On
  the Spinsolve 80 Ultra the menu runs −10 … 35 dB in 3 dB steps; the
  ladder is now [−1, 8, 20, 35] dB, the reference gain 8 dB and the noise
  gain 35 dB, all on that menu. Another model needs its own check against
  the dropdown (checklist item 4). The bundle stores Bruker-comparable
  *linear amplitude* gain `rg = 10^(rxGain_dB/20)` per experiment and the
  raw dB value in `instrument.magritek.rx_gain`.
- **N separate 1D noise acquisitions** instead of one pseudo-2D: Prospa
  saves each acquisition as a folder (`acqu.par` + `data.1d`), so the noise
  block is N repeated experiments, each a `meta.json` `experiments[]` entry
  with role `noise`. The packer preserves acquisition order via `expno`.
- **Console clock audit**: same wall-clock-vs-acquisition-duration trick as
  TopSpin in principle. Prospa has a verified `time()` function (used as a
  seconds-valued clock in real Kea and SpinsolveExpert macros: `time(0)` /
  `t1 = time()` / `while(time()-t1 < …)`); the macro records per-block
  start/end from it and the packer forwards them. Bench: `time()` counts
  seconds since Prospa started, so it gives durations, not dates; macro
  0.3.1 adds the PC's local date and time as text (`getdate()`,
  `gettime()`) once per block, from which the packer builds the clock
  audit. That addition has not run on the instrument yet (item 7). SpinsolveExpert's own experiment folders
  are named `yymmdd-hhmmss …` (User Manual App. A), giving a 1 s absolute
  anchor if needed.

## Two automation paths (research summary)

1. **SpinsolveExpert + Prospa automation script (the path this port takes).**
   SpinsolveExpert is Magritek's scripting-capable software: pulse-program
   editing/compilation plus the Prospa macro language (the same language as
   Magritek Kea consoles). The User Manual (V1.41 §4 "Automation using a
   script") documents exactly the mechanism this port needs: a script macro
   with entry/`interface`/`getPlotInfo`/`backdoor` procedures, added to the
   Expert menu by drag-and-drop, which runs experiments with
   `(result, acqPar) = RunExpt(protocol, ["name = value", …])` — parameter
   overrides per call, `saveData` control, and the time-domain data returned
   in `result->tData`. The macro now has that documented shape. Only this
   path can express a no-pulse acquisition and direct `rxGain` control.
2. **Standard Spinsolve software remote API** (XML messages over TCP;
   protocols like `SHIM` with `CheckShim`/`QuickShim`/`PowerShim` options and
   `1D EXTENDED+`, verified against an open-source autosampler client). This
   path can automate shimming and reference spectra from a workstation
   Python script **but cannot run a no-pulse acquisition** — standard
   protocols always pulse. It remains useful as a setup/reference fallback
   on facilities without an Expert license; noise blocks require Expert.

## Operator flow (as it ran on 2026-12-07; attended)

1. Copy `spin_noise_run_spinsolve.mac` to the Spinsolve PC **without
   changing its line endings**. A git checkout of this repository gives the
   right (CRLF) endings; if the file went through an editor or a tool that
   normalises to Unix endings, the script will load silently and do nothing
   (first entry of the Spinsolve part of `docs/TROUBLESHOOTING.md`).
2. Fill a standard 5 mm tube with water; record what it is. Plain water and
   5 % H₂O in D₂O behave very differently here (see the bench section).
3. Load the sample, lock and shim the usual way. For a field sweep also run
   Setup > Find lock signal in this Expert session.
4. In SpinsolveExpert: put the macro in a folder of its own, drag that
   folder onto the menu bar (User Manual V1.41 §4.2), pick
   `spin_noise_run_spinsolve` from the new menu. The command line prints
   "spin_noise_run_spinsolve: added to the experiment list" when the file
   was parsed. Fill in the parameter list, press Run, confirm the summary
   dialog.
5. The macro runs ladder → reference → N noise blocks → closing reference,
   each block in a numbered folder under
   `C:/SpinNoiseNetwork/spinnoise_<slug>_<tag>/`, and rewrites
   `answers.par` after every block, so a session that stops early can
   still be packed. With the defaults (12 noise blocks of 6.55 s) a session
   takes a few minutes; 100 blocks took about a quarter of an hour.
6. Copy the session folder to any machine with Python 3. A look at the
   bench (needs numpy, scipy, matplotlib):
   `python3 vendors/magritek/quicklook_spinsolve.py <session_dir> --seg-hz 0.3`
   Then `python3 vendors/magritek/magritek_reader.py pack <session_dir>` →
   `spinnoise_*.zip`, and the normal
   `python3 uploader/upload_bundle.py <zip>` (`--selftest` first).

Not done yet, and therefore not promised: unattended overnight running, and
the compiled `SpinNoiseNoPulse` experiment (copy the Proton experiment
files, reduce the pulse program to the acquire-only body in the macro
header, compile, set `useNoPulseSeq = "yes"`). The default path needs no
compilation.

## File-format facts used by the reader (with provenance)

- Session data files: `acqu.par` (acquisition parameters) and `data.1d`
  (FID) per experiment folder; `spectrum.1d`/`spectrum_processed.1d` and
  `.pt1` files are processed products and are ignored by the packer.
  [Sources: nmrglue `fileio/spinsolve.py` (BSD-3); SpinsolveExpert User
  Manual V1.41 App. A ("data.1d (MNova compatible data files)"); real
  V2.02.27 experiment folders.]
- `acqu.par` is plain text, one `key = value` per line; values in double
  quotes are strings, otherwise int-then-float-then-string. [nmrglue;
  **confirmed against a real Spinsolve-written acqu.par**, 2026-08-26 log
  below.] Real files can repeat keys (`duration` appeared 4×); the reader's
  last-value-wins behavior matches a sequential read.
- `.1d` binary layout: 32-byte header of eight 4-byte little-endian fields
  `[owner, format, version, dataType, xDim, yDim, zDim, qDim]`, then IEEE
  float32 little-endian payload; for a 1D acquisition of N complex points
  the payload is 3N floats — N x-axis values followed by interleaved
  re/im pairs. [nmrglue; **confirmed on a real data.1d** — the reader's
  `inspect` reports `structure_ok` with `n_complex_points` matching the
  file's `nrPnts`.] The header magic words decode as ASCII `PROS`, `DATA`,
  `V1.1`, with `dataType = 504` for a 1D complex FID (observed, not
  vendor-documented); the reader still checks structural consistency
  rather than magic values.
- **What the macro's own save path writes is different** (bench
  2026-12-07, Expert 2.02.19): `ucsFiles:saveMNovaData(result->tData,
  "data.1d", …)` called from a script gives `dataType = 501` and a payload
  of **2N floats**, the interleaved re/im pairs with no x axis. The reader
  accepts both layouts and reports which one it found (`inspect` shows
  `layout`). The same call rewrites `acqu.par` in the folder.
- `acqu.par` from `save("acqu.par", list(acqPar))` carries the ¹H frequency
  as `b1Freq1H`, and Prospa prints a double with a trailing `d`
  (`b1Freq1H = 80.0855942999999968d`). The reader takes `b1Freq`, else
  `b1Freq1H`, and reads the `d` form as a number. The same trailing `d`
  appears in numbers the macro interpolates into `answers.par`; the reader
  strips it there too.
- `answers.par` is JSON text. Blocks written by macro 0.3.1 carry
  `prospa_start_s`, `prospa_end_s` (seconds since Prospa started),
  `end_date_local` (e.g. `07-Dec-26`) and `end_time_local` (`15:22:14`);
  the session carries `lock_offset_1h_hz`. Files from the 0.2.x bench
  drafts carry `wall_start_ms` / `wall_end_ms`, which are relative
  (milliseconds since Prospa started) and are therefore not used for the
  clock audit.
- A field-sweep run is a parent folder with `step0`, `step1`, … and a
  `lock_at_start.par`; every step folder is a session of its own and is
  packed on its own. `pack` on the parent stops and says so.
- Parameter names and units are now confirmed twice over: `b1Freq` (MHz),
  `rxGain` (dB), `rxPhase`, `nrPnts`, `nrScans`, `dwellTime` (µs),
  `bandwidth` (kHz), `lowestFrequency`, `rxChannel`, plus `acqTime` (ms),
  `experiment`, `expName`, `dataDirectory`, `softwareVersion`, `specID`,
  `specType` — all present in a real Spinsolve acqu.par; and the Pulse
  Programming Guide V1.40 (p11) explicitly defines `dwellTime` as "the
  sampling interval in microseconds", `acqTime` in ms, `bandwidth` in kHz
  (= 1000/dwellTime). The reader still parses leniently and records what
  it finds verbatim.

## Bench session 2026-12-07

One afternoon at a Spinsolve 80 Ultra, SpinsolveExpert 2.02.19, plain water
and 5 % H₂O in D₂O in 5 mm tubes. Everything below was seen on that one
instrument; none of it has been repeated elsewhere. Each line is a finding
and what was changed.

| # | what happened | cause | change |
|---|---|---|---|
| 1 | Picking the script from the menu did nothing; the command line said "Procedure 'interface' not found" | the file had Unix line endings; Prospa then reads the whole file as one line | the macro is kept with CRLF endings, `.gitattributes` pins them, `testing/static_check.py` checks them, and the entry procedure prints a line so a parsed file is visible in the CLI |
| 2 | the parameter interface did not build from a 5-column matrix | Expert 2.02.19 wants the flat list, five strings per row, of Magritek's V5 interface descriptions, and the batch-list procedures (`addCommand`, `renameCommand`, `parameterChanged`, `expectedDuration`) | `interface()` rewritten in that form, the four procedures added |
| 3 | "more variables specified than returned" from `ucsPlot:getPlotReferences`, then "null variable -> class function" | the stock Proton experiment asks for a time-domain and a frequency-domain plot; the script offered one region | two plot regions (`["pt1";"pt2"]`), `InitPlot` in `backdoor`, and a guard that stops the run when `RunExpt` returns nothing |
| 4 | "invalid operator" on the summary-dialog text | a string with several `$…$` substitutions between loose words did not parse | one substitution per line |
| 5 | "rxGain index is not valid - resetting to -1 dB" (and "… 8 dB") | gains off this model's menu. The menu is −10 … 35 dB in 3 dB steps. The message is not fatal: Expert carries on at another gain, which is worse than stopping | ladder [−1, 8, 20, 35] dB, reference 8 dB, noise 35 dB |
| 6 | "invalid extension for this data" | `save()` refuses a `.json` file name | the answers file is `answers.par` (JSON text), written inside `try`; the reader takes either name |
| 7 | the session folders held `acqu.par` but no `data.1d` | `ucsFiles:saveMNovaData` writes only when the parameter list it is given has `saveData = "true"`, with `dataDirectory` and `expName` pointing at the folder | the macro sets all three before the call |
| 8 | `data.1d` did not have the layout the reader expected | from a script the file is `dataType` 501 with 2N floats (re/im pairs, no x axis) | reader and quick-look accept both layouts |
| 9 | the reader found no ¹H frequency and could not read some numbers | the real key is `b1Freq1H`; Prospa prints doubles with a trailing `d` | reader handles both |
| 10 | block times in the answers file were small numbers | `time()` is seconds since Prospa started, not a date | macro 0.3.1 records `time()` at both ends of a block and the local date and time text from `getdate()` / `gettime()`; the reader ignores the relative values of older files. **Not yet run on the instrument** |
| 11 | calibrated-pulse key | `gData->getXChannelParameters("1H")` gives `PulseLength_1H` (10.9 µs on this unit), as guessed from the ¹⁹F name | confirmed; a 5° reference is 0.61 µs, above the 0.5 µs floor |

What the afternoon showed besides syntax:

- The whole fixed-field sequence ran repeatedly, the longest record being 93
  noise blocks (about ten minutes of noise) that ended early when the
  sample was taken out, so it has no closing reference. That session packs
  (198 files) and passes `--selftest`.
- A coherent average of the no-pulse blocks on plain water showed no line:
  no residual excitation was seen from the −85 dB, 0.5 µs event at that
  depth. Transmitter output was not measured directly.
- Sample composition matters more than anything in the script. The
  reference signal decayed at about 2 /s for 5 % H₂O in D₂O and about
  11 /s for plain water: radiation damping, as the feasibility memo
  expects, and plain water is the sample to use.
- A spin-noise feature at the water line was seen in a bench quick-look of
  the plain-water record; preliminary, internal. It has not been through
  the network analysis, which cannot read these files yet.
- The lock stayed on throughout. Whether the lock channel puts anything
  into the ¹H band during a noise block was not looked at.

## Field sweep

**Does not work yet. Leave `sweepSteps = 1`.** The loop ran once at the
bench on 2026-12-07 (3 steps of 50 Hz, 4 noise blocks per step, 10 s
settle). The mechanics were right: three step folders, references and
noise blocks in each, the same carrier in all three, and each step packs.
The field was not:

| step | offset asked for (at ¹H) | water line from the carrier |
|---|---|---|
| 0 | 0 Hz | +94.6 Hz |
| 1 | 50 Hz | +912.9 Hz |
| 2 | 100 Hz | +840.0 Hz |

Within each step the opening and closing references agree to one bin
(0.6 Hz), so the line was not still moving; it was simply somewhere else.
After the sweep the lock frequency was not the starting one, and Lock and
Calibrate then returned a value 115 Hz (at the lock) below the start. The
cause is not established. `setLockParameters` switches the lock off,
writes the settings and switches it on again; one reading is that the lock
does not re-capture after a changed frequency and the magnet sits near its
uncorrected field. The lock indicator was not watched during the test.

Earlier the same day one step of 50 Hz was made by hand with the commands
below and the line moved, but the two records either side of it were
separated by the sample being taken out and put back, so that is not a
clean measurement of the step either.

Next test, by hand, lock indicator in view: a 10 Hz step, a Proton scan at
once and again after 30 s, then a further 40 Hz, then Lock and Calibrate.

How it works on this instrument, read from Magritek's own macros in the
Expert install (`Macros/Spinsolve-Expert/Classes/seLock.mac`):

- The lock is an internal ¹⁹F reference; the lock loop holds the field by
  driving an offset coil from a DAC. The DAC's total range corresponds to
  2320 Hz. Changing the lock's *target frequency* therefore moves the
  field while the lock stays closed.
- Expert has a function meant for this, `gLock->offsetLockFrequency(Hz)`.
  On 2.02.19 it fails ("Invalid variable name 'gData->lockPref'"). The
  three commands the macro uses instead (they run without an error; what
  they do to the field is the open question above):

  ```
  p = gLock->uBPar
  p->b1Freq = p->b1Freq + 50e-6d
  gLock->setLockParameters(p, gData->specParameters)
  ```

  `b1Freq` is the lock (¹⁹F) frequency in MHz, so `50e-6d` is 50 Hz at the
  lock and about 53 Hz at ¹H (ratio 80.0855 / 75.3495). The macro takes its
  step size at the ¹H frequency and converts.
- `gLock->uBPar` exists only after **Setup > Find lock signal** has run in
  the current Expert session. Without it the macro stops with a message
  before acquiring anything.
- `print(gLock->uBPar->b1Freq)` shows where the lock is. Write the number
  down before a sweep.

What the macro does with `sweepSteps = N`, `sweepStep_Hz = s`:

- step `k` sits at `k·s` Hz (at ¹H) from the starting field; after each
  move it waits `sweepSettle_s`;
- each step is a complete session in `<session>/step<k>/` (reference, noise
  blocks, closing reference; the gain ladder only in step 0), with the
  offset recorded as `lock_offset_1h_hz` in that step's `answers.par`. The
  references of each step measure where the line really went;
- the starting lock frequency is written to `<session>/lock_at_start.par`;
- the starting frequency is written back at the end and after Stop. Prospa
  cannot nest `try` statements, so a macro error inside the loop aborts
  before that. In the bench test the write-back did not leave the lock
  where it started; run Lock and Calibrate after any sweep attempt;
- the total excursion is limited to 500 Hz in the macro. The usable range
  on a given magnet, how long the lock needs to settle, and whether the
  shims hold across it are all unmeasured.

Pack each step folder on its own; `pack` on the parent folder says so.

## Documentation verification log (2026-08-26)

*Historical: this is the pre-bench record. Where it and the bench section
disagree, the bench section is right. In particular corrections 3 and 7
below were overtaken (`save()` does refuse `.json`; `getdate()` and
`gettime()` exist), and the 5-column `ctrlLayout` taken from S4 did not
work on Expert 2.02.19.*

The original plan assumed an expert human reviewer for the draft macro; none
was available, so public documentation became the reviewer. Every construct
in `spin_noise_run_spinsolve.mac` was checked against the sources below; the
macro was then rewritten in the documented SpinsolveExpert automation-script
shape. No Prospa syntax below is invented: every construct in the macro now
either appears verbatim in a cited source or carries an `UNVERIFIED(n)` mark
keyed to the bench checklist.

### Sources

- **S1 — SpinsolveExpert User Manual V1.41** (Magritek, Sept 2020; PDF in
  the public repo `github.com/the-iron-ryan/MQST_Winter2023_Lab`). Used: §3
  (batch list, WaitTime/StartAtTime, loops), §4 (automation scripts: script
  template with entry/`interface`/`getPlotInfo`/`backdoor` procedures;
  `RunExpt` example with `nrPnts`/`repTime`/`nrScans`/`dwellTime`/
  `pulseLength1H`/`saveData` overrides; `result->tData`; `assignstruct`;
  `mergelists`/`getsublist`/`list()`; `ucsFiles:saveAcquPar`/`savePlot`/
  `saveMNovaData`; menu drag-and-drop install), Appendix A (data storage:
  `yymmdd-hhmmss Protocol (comment)` folders; acqu.par + data.1d + proc.par
  contents), Appendix B (plot layout lists, `listto2d`).
- **S2 — SpinsolveExpert Pulse Programming Guide V1.40** (Magritek, March
  2020; same repo). Used: pulse-program commands (App. A: `initpp`/`endpp`,
  `acquire(mode, points[, duration])`, `delay` (2 µs–327 ms), `wait`
  (2 µs–167 s), `pulse`, `txon`/`txoff`, `loop`/`endloop`, `cleardata`,
  `setrxfreq`/`settxfreq`); variable-class prefixes (aXXX amplitude in dB,
  **range −85 (no power) to 0 (max)**; dXXX µs; nXXX integer; pNNN phase);
  interface control types (tb/tm/cb/rb/bt/dv) and datatypes (`string`,
  `float,[a,b]`, `integer`, `pulselength` 0.5–1000 µs, `pulseamp`,
  `reptime`; checkbox `"no,yes"` convention) (pp. 9–10); the Proton
  relationships table naming `90Amplitude1H`/`pulseLength1H` and defining
  `dwellTime` (µs), `acqTime` (ms), `bandwidth` (kHz) (p. 11); the
  run-sequence (§5: the framework creates the data folder and writes
  acqu.par before `backdoor` runs; `execpp` argument conventions); `ucsRun`
  helper list (App. C); Prospa language notes (App. D: Matlab-like, 500
  built-ins listed by `listcom`, F1 help, matrix syntax).
- **S3 — Real SpinsolveExpert V2.02.27 output + Magritek stock macros**
  (`github.com/fionnf/Nmr-simple-plotter`, experiment folders dated
  2026-07-15, 80 MHz system SPA4236): a genuine Spinsolve-written
  `acqu.par` (all parameter names/units above; `rxGain = 70` observed;
  `softwareVersion = "2.02.27"` machine-readable), a genuine `data.1d`
  (verified with `magritek_reader.py inspect`: `structure_ok`, header magic
  ASCII `PROS`/`DATA`/`V1.1`, dataType 504), a real `proc.par` whose
  on-disk lines match the `save()` string-list call in the macro that wrote
  it (verifying `save()` as the text-writer), and Magritek's autogenerated
  V5 experiment macros (`Fluorine1D.mac`, `_interface.mac`, `_pp.mac`):
  `gExpt->addExperiment`, `gSeq->initAndRunPP`, `ucsUtilities:isLockEnabled/
  suspendLock/resumeLock`, `gData->getXChannelParameters("19F")` with
  `PulseLength_19F`/`PowerLevel_19F`, `$gData->rxGainMenu$`/`nrPntsMenu`/
  `dwellTimeMenu` interface menus, `assignlist`, `struct()`, `->` access,
  `round()`, `getlistindex`, `isfile`/`load`/`rmfile`, `cd`, string
  interpolation in list items. (The .mac comments show local edits, but the
  architecture is Magritek's autogenerated form and the data alongside it
  is real instrument output.)
- **S4 — `github.com/migjet492/Thesis_mig40`** (`Chapter5_WaitTime_StopFlow
  .mac`, a real Expert batch command): script entry with 5-argument
  `gExpt->addExperiment(getmacropath(), name, parameters, ctrlLayout,
  plotLayout)`, 5-column `ctrlLayout` row, `backdoor(parameters)` +
  `assignstruct`, `time()` as a seconds clock, `pause()`, `while/endwhile`,
  `wvExpStatus == "stop"` abort check, `print`, serial I/O.
- **S5 — `github.com/murbanczyk/cat_on_mouse`** (Kea Prospa MOUSE macros,
  incl. Magritek-style UF sequences): **`query("Title","Message …")`
  two-argument form returning `"yes"`/`"no"`** (twice), `mkdir(name)` /
  `mkdir("$expNr$")` / `cd` / `getcwd()`, numbered per-experiment folders,
  `save("GUI.par", guipar)`, `time(0)`/`t1 = time()`, `message(…,"info")`
  and `message(…,"error")`, `size()`, vector element assignment
  (`dur[0] = …`), `depthArray[z]` indexing, `import1d`, `eval`, `scanstr`.
- **S6 — `github.com/Greerm2/Hand-Held-MRI`** (Kea imaging macro):
  procedure definitions with default arguments and multi-value
  `endproc(a,b,c)` returns, `(x,y) = :proc()` calls, `elseif`, single-line
  `try; …; catch; endtry`, `for … next` with expression bounds, 2D list
  literals, `message("Error","…\r…","error")`, expression interpolation
  (`"$128*1024/nrPnts$"`).
- **S7 — `github.com/murbanczyk/nhphip_spinsolve`** and
  **`github.com/NichVC/SpinsolveExpert-pulse-sequences`** (published
  SpinsolveExpert custom sequences, incl. paper supplementaries): the
  experiment-macro architecture (`getseqpar`/`initAndRunPP`/`execpp`,
  `_pp.mac` with `initpp … endpp(0)`), `getPlotInfo` pattern.
- **S8 — nmrglue `fileio/spinsolve.py`** (BSD-3, already cited in the
  reader) — cross-checked against S3's real files as described above.

### Resolved (construct → source)

| construct in the macro | resolution |
|---|---|
| script shape: entry + `interface` + `getPlotInfo` + `backdoor` | S1 §4 (documented template), S4 (real example) |
| `gExpt->addExperiment(path, name, parameters, ctrlLayout, plotLayout)` | S4 verbatim; 3-arg form in S3 |
| `RunExpt(protocol, ["name = value", …])` → `(result, acqPar)` | S1 §4.1 verbatim example |
| parameter overrides incl. `saveData=\"false\"`, `pulseLength1H`, `nrPnts`, `dwellTime`, `nrScans`, `repTime` | S1 §4.1 verbatim |
| `rxGain` as a settable experiment parameter | S3 (`rxGain` row in the stock interface + real acqu.par); mechanism per S1 §4.1 ("the second argument is a list of parameters to set") |
| pulse program body for the no-pulse sequence (`initpp`/`wait`/`acquire("overwrite",n)`/`endpp`) | S2 App. A + S3/S7 `_pp.mac` files (every command verbatim) |
| −85 dB = "no power" minimum amplitude (fallback noise path) | S2 p10 (`pulseamp` datatype) & p4 (aXXX range) |
| `pulselength` floor 0.5 µs (small-flip scaling clamp) | S2 p10 |
| `query(title, text)` two-arg confirm returning "yes"/"no" | S5 (twice, verbatim) |
| `message(title, text, "info"/"error")` | S5 |
| `mkdir`/`cd`/`getcwd()`; numbered folders `mkdir("$expno$")` | S5 verbatim |
| `save(filename, stringList)` writing verbatim text lines | S3 (macro list matches on-disk proc.par), S5 (`GUI.par`) |
| `list(acqPar)` = acqu.par-shaped string list | S1 §4.1 (`mergelists(list(acqPar), …)` → `ucsFiles:saveAcquPar`) |
| `ucsFiles:saveMNovaData(matrix, filename, list(acqPar), …)` | S1 §4.1 (writes `data.2d`; 1D use is bench item 6) |
| `time()` seconds clock for block stamps | S4, S5 |
| `wvExpStatus == "stop"` abort check between blocks | S4 |
| `assignstruct(parameters)` / `assignlist()` / `struct` `->` access | S1 §4.1, S3, S4 |
| `gData->getXChannelParameters(nucleus)` for the calibrated pulse | S3 (19F version verbatim; 1H key name is bench item 8) |
| interface control/datatype vocabulary used in `interface()` | S2 pp9–10 + S3 stock interface rows (incl. `$gData->rxGainMenu$` etc.) |
| `listto2d(["pt1"])` plot layout | S1 App. B, S4 verbatim |
| `try; …; catch; endtry`, `elseif`, `for…next`, `while/endwhile`, multi-value `endproc` returns, `(a,b) = :proc()`, `$var$` and `$expression$` interpolation, `\"` escapes, `round()`, `getlistindex`, list literals/indexing, `null` | S1/S2 App. D + S3–S7 (all verbatim) |
| `b1Freq`, `softwareVersion` read from returned `acqPar` | field names confirmed in S3's real acqu.par |
| acqu.par + data.1d as the packer's input files | S1 App. A + S3 real folder + S8 |

### Corrections (constructs the documentation contradicted)

1. `query("…", txt, "yesno")` (3-arg) → **2-arg form** per S5; no 3-arg
   dialog form found anywhere.
2. Invented pseudo-entry `expert:runExperiment(seq, par, dest)` → the
   documented **`RunExpt`** (S1 §4.1).
3. `fopen`/`fprintf`/`fclose` for answers.json: **no evidence in any public
   Prospa source**; replaced with the verified `save(filename, stringList)`
   text writer (S3/S5). The one residue — whether `save()` accepts a
   `.json` filename — is bench item 6.
4. List-append `ex = [ex, expno]` in `recordBlock`: no list-append idiom
   found in any source; replaced with plain string accumulation of the JSON
   block records (interpolation + `+` concatenation, both verified).
5. Bare top-level procedure → the **documented script-template shape**
   (S1 §4); a bare macro is a Kea/Prospa-standalone idiom, not how Expert
   runs automation.
6. `message(…,"warning")` → `"info"`/`"error"` (the two icon strings
   actually observed; "warning" icon unevidenced).
7. Placeholder helpers `getB1Freq`/`timeStamp`/`wallClockMs` deleted:
   `b1Freq`/`softwareVersion` now come from the returned `acqPar` (S3),
   block times from `time()` (S4/S5), and the session name from an operator
   tag because **no wall-clock datetime-string command could be verified**
   (bench item 7).
8. Reference tip was a raw degrees parameter with no mechanism → tip is now
   set the documented way: scaled `pulseLength1H` at calibrated amplitude,
   clamped to the documented 0.5 µs floor, with the *achieved* tip recorded
   in answers.json.
9. Single-shot `mkdir(session)` on a nested path → stepwise `mkdir`/`cd`
   with `try/catch` (S5 idiom; nested-path mkdir unevidenced).
10. `magritek_reader.py`: clock-audit now accepts float ms (Prospa number
    formatting in interpolated JSON is not guaranteed integer-literal), and
    `instrument.magritek.spinsolve_software_version` now prefers the real
    acqu.par `softwareVersion` field (S3) over the answers.json value.

### Honest limits of this pass

- The manuals found are **V1.40/V1.41 (2020)**; the real instrument output
  seen is **V2.02.27 (2026)** with V5-generation stock macros. The script
  mechanism (`RunExpt` etc.) appears in both eras' artifacts, but no V2-era
  *manual* was found; version drift is folded into bench items 1–2.
- S3's stock macros carry local-edit comments; only constructs consistent
  with Magritek's autogenerated architecture (and/or repeated in S1/S2/S7)
  were treated as verified.
- No public evidence was found for: a datetime-string command, `save()`
  behavior on non-`.par`/`.1d` extensions, list-append, a compiled
  pulse-free event list, or the script `ctrlLayout` column convention at
  this row count. All remain marked and bench-listed. Documentation on the
  pure-Prospa built-in command set (the ~500 `listcom` commands) is thin on
  the public web; the bench session has the full help viewer (F1) and
  should use it to close items 6–8 quickly.

## Validation checklist

The original first-bench list, with what the session of 2026-12-07 did to
each item. "Done" means done on that one instrument (Spinsolve 80 Ultra,
Expert 2.02.19); another model or version starts the list again, and should
go faster.

1. [x] Script installs and loads. Done, after the line-ending, interface
       and plot-layout fixes (bench table 1–3).
2. [~] `RunExpt` semantics. `rxGain` override honoured for menu values;
       `result->tData` comes back with the requested number of complex
       points. Not checked: that it is free of any filtering or phase
       correction; Stop pressed in mid-session (the one interrupted run
       ended by removing the sample).
3. [~] Noise path. Default path (`90Amplitude1H = -85`, 0.5 µs): no line
       in a coherent average of the noise blocks on plain water. Still
       open: a direct look at transmitter output during a noise block, and
       the compiled `SpinNoiseNoPulse` experiment, which was not tried.
4. [x] `rxGain` values. Menu −10 … 35 dB in 3 dB steps; ladder [−1, 8, 20,
       35]; noise blocks at 35 dB, the top of the menu; 65536 points at
       100 µs accepted. Still worth a look on any unit: that the 35 dB
       noise record is nowhere near the ADC limits.
5. [~] Lock. It is a ¹⁹F lock; it stayed on through the noise series and
       the references stayed put. Open: whether the lock loop is suspended
       during the 6.5 s acquisitions under `RunExpt`, and whether the lock
       channel shows up in the ¹H band.
6. [x] Macro-written files. `save("acqu.par", list(acqPar))` works;
       `saveMNovaData` writes `data.1d` once `saveData`, `dataDirectory`
       and `expName` are set (2N layout, bench table 7–8); `save()` refuses
       `.json`, hence `answers.par`.
7. [~] Timestamps. `time()` is relative. Macro 0.3.1 wrote block records
       with `getdate()` / `gettime()` once (the sweep test). The date text
       follows the PC's regional setting: this PC wrote `26-12-07`
       (yy-mm-dd), not the documented `dd-mmm-yy`; the reader accepts both.
       The PC clock's own accuracy is unknown.
8. [x] Calibrated-pulse key `PulseLength_1H` confirmed (10.9 µs).
9. [~] Full chain on real data: session → `pack` → `--selftest` done on a
       real session. Not done: an upload to the staging endpoint, and a
       report (the analysis cannot read these files yet).
10. [ ] Loaded Q and η not measured. A spin-noise feature at the water line
        was seen in a bench quick-look; preliminary, internal.
11. [ ] Field sweep. Loop and files ran once; the field steps were wrong
        (see [Field sweep](#field-sweep)). Not usable yet.

## Bundle mapping summary (schema 2.0)

| meta.json field | source |
|---|---|
| `vendor` | `"magritek"` |
| `instrument.magritek.spinsolve_software_version` | acqu.par `softwareVersion` (verbatim; present in framework-saved folders, absent from the macro's own acqu.par on 2.02.19), else the answers file, else "unknown" |
| `instrument.magritek.rx_gain` | acqu.par `rxGain` (dB, verbatim) |
| `instrument.magritek.data_format` | `"prospa-1d"` |
| `spectrometer.h1_freq_mhz` | acqu.par `b1Freq`, else `b1Freq1H` (MHz; 80.0855 on the bench unit) |
| `spectrometer.field_tesla` | `b1Freq`/42.5774689 |
| `spectrometer.probe_type` | `"permanent-magnet-benchtop"` (2.0; the 1.2 fallback uses `"RT"`, the closest 1.x enum value) |
| `experiments[].td` | 2 × `nrPnts` (Bruker TD convention: re+im points) |
| `experiments[].sw_hz` | 1e6 / `dwellTime`[μs] |
| `experiments[].rg` | 10^(`rxGain`/20) (linear amplitude, Bruker-comparable) |
| `experiments[].aq_s_per_row` | `nrPnts` × `dwellTime` × 1e-6 |
| `checksums` | SHA-256 of every packed `data/…` file |

Schema note: if a facility must run the pre-2.0 toolchain, the packer can
emit a 1.2-shaped bundle with `--schema-version 1.2` (topspin_version field
carries `"n/a (Magritek Spinsolve)"`); 2.0 is the default and the right
target.

---

*Maintained by John W. Blanchard (jwbquantum@gmail.com), with Claude
(Anthropic, San Francisco, California, USA).*
