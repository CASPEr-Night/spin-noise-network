#!/usr/bin/env bash
# test_magritek_chain.sh -- prove the Magritek adapter + packer + uploader
# selftest chain works today, without hardware.
#
#   bash vendors/magritek/test_magritek_chain.sh [workdir]
#
# Steps:
#   1. build a synthetic Spinsolve session (make_synthetic_magritek_data.py)
#   2. pack it (magritek_reader.py pack, schema 2.0)
#   3. validate the bundle with uploader/upload_bundle.py --selftest
#   4. same again with the --schema-version 1.2 fallback
#   5. sanity-assert key meta.json fields (vendor, run_mode, mapping)
#   6. the same for sessions shaped as the macro writes them on a real
#      instrument (bench session 2026-12-07): answers.par, 2N data.1d,
#      b1Freq1H with Prospa's trailing d; the 0.2.x answers.par with
#      relative times; and a field-sweep folder (pack refuses the parent,
#      packs a step)
#
# Exits non-zero on any failure.

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK="${1:-$(mktemp -d)}"
mkdir -p "$WORK"

echo "workdir: $WORK" >&2

SESSION=$(python3 "$REPO/vendors/magritek/make_synthetic_magritek_data.py" --out-dir "$WORK")
echo "session: $SESSION" >&2

BUNDLE=$(python3 "$REPO/vendors/magritek/magritek_reader.py" pack "$SESSION" --out-dir "$WORK")
echo "bundle (2.0): $BUNDLE" >&2
python3 "$REPO/uploader/upload_bundle.py" "$BUNDLE" --selftest

BUNDLE12=$(python3 "$REPO/vendors/magritek/magritek_reader.py" pack "$SESSION" --out-dir "$WORK" --schema-version 1.2)
echo "bundle (1.2 fallback): $BUNDLE12" >&2
python3 "$REPO/uploader/upload_bundle.py" "$BUNDLE12" --selftest

# Central packer path (packer/pack_bundle.py MagritekReader adapter),
# when the central packer is present (it lands with package A).
if [ -f "$REPO/packer/pack_bundle.py" ]; then
    BUNDLEP=$(cd "$WORK" && python3 "$REPO/packer/pack_bundle.py" "$SESSION" \
        --answers "$SESSION/answers_packer.json" --vendor magritek \
        --out-dir "$WORK" | tail -1)
    echo "bundle (central packer): $BUNDLEP" >&2
    python3 "$REPO/uploader/upload_bundle.py" "$BUNDLEP" --selftest
    python3 - "$BUNDLEP" <<'EOF'
import json, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as zf:
    meta = json.loads(zf.read("meta.json").decode("utf-8"))
assert meta["vendor"] == "magritek"
assert meta["software"]["run_mode"] == "desktest"
assert meta["software"]["writer"] == "packer/pack_bundle.py"
assert meta["instrument"]["magritek"]["data_format"] == "prospa-1d"
assert meta["instrument"]["magritek"]["rx_gain"] == 60.0
noise = [e for e in meta["experiments"] if e["role"] == "noise"][0]
assert noise["td"] == 2 * 8192, noise["td"]
assert abs(noise["rg"] - 10.0 ** (60.0 / 20.0)) < 1e-9, noise["rg"]
assert abs(meta["spectrometer"]["h1_freq_mhz"] - 60.0) < 1e-9
print("central-packer meta.json assertions: all OK")
EOF
else
    echo "central packer not present; skipped that path" >&2
fi

python3 - "$BUNDLE" <<'EOF'
import json, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as zf:
    meta = json.loads(zf.read("meta.json").decode("utf-8"))
    names = set(zf.namelist())

assert meta["schema_version"] == "2.0", meta["schema_version"]
assert meta["vendor"] == "magritek"
assert meta["instrument"]["magritek"]["data_format"] == "prospa-1d"
assert meta["software"]["run_mode"] == "desktest", (
    "synthetic bundle MUST be stamped desktest, got %r"
    % meta["software"]["run_mode"])
assert meta["software"]["writer"] == "vendors/magritek/magritek_reader.py"

roles = [e["role"] for e in meta["experiments"]]
assert roles == (["rg_ladder"] * 4 + ["reference_open"]
                 + ["noise"] * 3 + ["reference_close"]), roles

# mapping spot-checks against the generator's constants
noise = [e for e in meta["experiments"] if e["role"] == "noise"][0]
assert noise["td"] == 2 * 8192, noise["td"]
assert abs(noise["sw_hz"] - 1.0e6 / 100.0) < 1e-6, noise["sw_hz"]
assert abs(noise["rg"] - 10.0 ** (60.0 / 20.0)) < 1e-9, noise["rg"]
assert abs(noise["aq_s_per_row"] - 8192 * 100.0e-6) < 1e-9
assert abs(meta["spectrometer"]["h1_freq_mhz"] - 60.0) < 1e-9
assert abs(meta["spectrometer"]["field_tesla"] - 60.0 / 42.5774689) < 1e-9
assert meta["spectrometer"]["probe_type"] == "permanent-magnet-benchtop"

# clock audit present and self-consistent
audit = meta["clock_audit"]
assert len(audit["blocks"]) == 9
for blk in audit["blocks"]:
    assert blk["wall_end_ms"] > blk["wall_start_ms"]
    assert blk["ocxo_expected_s"] and blk["ocxo_expected_s"] > 0

# every data file present and checksummed
for arc in meta["checksums"]:
    assert arc in names, arc
assert "data/20/data.1d" in meta["checksums"]
assert "data/answers.json" in meta["checksums"]

print("meta.json assertions: all OK")
EOF

# --- sessions in the layout the macro writes on hardware -----------------

GEN="$REPO/vendors/magritek/make_synthetic_magritek_data.py"
READER="$REPO/vendors/magritek/magritek_reader.py"

SESSION_M=$(python3 "$GEN" --out-dir "$WORK" --variant macro)
BUNDLE_M=$(python3 "$READER" pack "$SESSION_M" --out-dir "$WORK")
echo "bundle (macro 0.3.1 layout): $BUNDLE_M" >&2
python3 "$REPO/uploader/upload_bundle.py" "$BUNDLE_M" --selftest

SESSION_D=$(python3 "$GEN" --out-dir "$WORK" --variant dsuffix)
BUNDLE_D=$(python3 "$READER" pack "$SESSION_D" --out-dir "$WORK")
echo "bundle (0.2.x answers.par, trailing d): $BUNDLE_D" >&2
python3 "$REPO/uploader/upload_bundle.py" "$BUNDLE_D" --selftest

SESSION_S=$(python3 "$GEN" --out-dir "$WORK" --variant sweep)
set +e
SWEEP_MSG=$(python3 "$READER" pack "$SESSION_S" --out-dir "$WORK" 2>&1 >/dev/null)
SWEEP_RC=$?
set -e
if [ "$SWEEP_RC" -eq 0 ]; then
    echo "FAIL: pack accepted a field-sweep parent folder" >&2
    exit 1
fi
case "$SWEEP_MSG" in
    *"field-sweep session"*) ;;
    *) echo "FAIL: sweep parent refused without the field-sweep message:" >&2
       echo "$SWEEP_MSG" >&2
       exit 1 ;;
esac
BUNDLE_S=$(python3 "$READER" pack "$SESSION_S/step0" --out-dir "$WORK")
echo "bundle (sweep step0): $BUNDLE_S" >&2
python3 "$REPO/uploader/upload_bundle.py" "$BUNDLE_S" --selftest

python3 - "$BUNDLE_M" "$BUNDLE_D" "$BUNDLE_S" "$SESSION_M/20/data.1d" "$READER" <<'EOF'
import json, subprocess, sys, zipfile

def load(path):
    with zipfile.ZipFile(path) as zf:
        return (json.loads(zf.read("meta.json").decode("utf-8")),
                set(zf.namelist()))

B1 = 80.0855942999999968

# --- macro 0.3.1 layout ---
meta, names = load(sys.argv[1])
assert meta["vendor"] == "magritek"
assert meta["software"]["run_mode"] == "desktest"
assert abs(meta["spectrometer"]["h1_freq_mhz"] - B1) < 1e-9, (
    "b1Freq1H with trailing d not read: %r"
    % meta["spectrometer"]["h1_freq_mhz"])
roles = [e["role"] for e in meta["experiments"]]
assert roles == (["rg_ladder"] * 4 + ["reference_open"]
                 + ["noise"] * 3 + ["reference_close"]), roles
noise = [e for e in meta["experiments"] if e["role"] == "noise"][0]
assert noise["td"] == 2 * 8192, noise["td"]
assert abs(noise["rg"] - 10.0 ** (35.0 / 20.0)) < 1e-9, noise["rg"]
assert meta["instrument"]["magritek"]["rx_gain"] == 35.0
assert meta["environment"]["locked"] is True
assert "data/answers.par" in meta["checksums"]
assert "data/answers.json" not in meta["checksums"]
assert "data/answers.par" in names and "data/20/data.1d" in names
audit = meta["clock_audit"]
assert len(audit["blocks"]) == 9, len(audit["blocks"])
for blk in audit["blocks"]:
    for key in ("wall_start_ms", "wall_end_ms"):
        assert isinstance(blk[key], int), (key, blk[key])
        assert blk[key] > 1.0e11, "not epoch ms: %r" % blk[key]
    dur_ms = blk["wall_end_ms"] - blk["wall_start_ms"]
    assert 1000 <= dur_ms <= 3000, dur_ms
    assert blk["ocxo_expected_s"] > 0
assert noise["started_local"] < noise["finished_local"], noise

# --- 0.2.x answers.par: parses, relative times not used as a clock ---
meta_d, names_d = load(sys.argv[2])
assert "clock_audit" not in meta_d, (
    "relative wall_*_ms from a 0.2.x answers.par must not become a "
    "clock audit")
assert meta_d["facility"]["facility_slug"] == "ci-magritek", (
    "answers.par with trailing-d numbers was not parsed")
assert meta_d["software"]["run_mode"] == "desktest"
assert abs(meta_d["calibration"]["p90_us"] - 10.9) < 1e-9
assert abs(meta_d["spectrometer"]["h1_freq_mhz"] - B1) < 1e-9
assert "data/answers.par" in names_d

# --- sweep step ---
meta_s, names_s = load(sys.argv[3])
assert meta_s["software"]["run_mode"] == "desktest"
assert len(meta_s["experiments"]) == 9
assert "clock_audit" in meta_s

# --- 2N data.1d layout ---
out = subprocess.check_output([sys.executable, sys.argv[5], "inspect",
                               sys.argv[4]])
one_d = json.loads(out.decode("utf-8"))
assert one_d["structure_ok"] is True
assert one_d["header"]["dataType"] == 501, one_d["header"]
assert one_d["n_complex_points"] == 8192
assert one_d["payload_floats"] == 2 * 8192
assert one_d["layout"] == "interleaved re/im", one_d["layout"]

print("real-layout assertions: all OK")
EOF

echo "MAGRITEK CHAIN TEST: PASS" >&2
