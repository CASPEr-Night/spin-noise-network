#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
static_check.py -- Tier-0 static checks for topspin/spin_noise_run.py.

The run script executes only inside TopSpin's embedded Jython, so it can
never be imported or unit-tested here. What CAN be checked from plain
Python 3, and is checked, in order:

  1. SYNTAX: the script compiles. Jython-compat note: the script targets
     Jython 2.x, and the only Python-2-only construct it uses is the
     print STATEMENT (verified by inspection; no `except X, e`, no
     backticks, no octal 0NNN literals). We mechanically rewrite
     `print <args>` -> `print(<args>)` before handing the source to
     compile(), so a pass means "valid Python apart from py2 prints" --
     the closest available proxy for Jython syntax without a Jython.
  2. VERSION SYNC: SCRIPT_VERSION in the script equals the repository
     VERSION file, UPLOADER_VERSION in uploader/upload_bundle.py and
     PACKER_VERSION in packer/pack_bundle.py equal the VERSION file.
     SCHEMA SYNC: the shipped schema const is the current schema (2.0,
     vendor-neutral, written by the packer); the TopSpin orchestrator
     still writes 1.2 (the last Bruker-only schema), so its
     SCHEMA_VERSION must be a member of the uploader's
     SUPPORTED_SCHEMA_VERSIONS, and the packer's SCHEMA_VERSION must
     equal the schema const.
  3. HARDWARE GUARDING: every spectrometer-hardware command goes through
     the guarded wrapper (safe_hw_cmd / the hw_skip()-guarded ZG() in
     run_zg_and_wait), so SIMULATE and DESKTEST can never touch hardware:
       - XCMD( appears only inside safe_xcmd / _xcmd_once (and the
         desk-test stub); _xcmd_once( is called only from safe_xcmd;
       - safe_xcmd( is called only from safe_hw_cmd;
       - safe_hw_cmd checks hw_skip() before delegating;
       - ZG() appears only inside run_zg_and_wait, after an
         `if hw_skip():` guard that returns;
       - every command named in HW_COMMANDS has at least one callsite
         routed via safe_hw_cmd(...) or xcmd_or_dialog(...).
  4. META STAMPING: the meta.json writer emits the schema-1.1 "software"
     object with script_version/schema_version/script_sha256, and the
     schema-1.2 "clock_audit" object (blocks + NTP status), with every
     audited acquisition wrapped in clock_block_begin/_end.
  5. PULSE PROGRAMS (v0.7.6): the texts embedded in the script equal the
     shipped topspin/pp/ files byte for byte, neither project pulse
     program computes a delay (Bruker's zg2d does -- "DELTA=d20-..." --
     and failed at Torino), the installer writes both files, every
     reference block names PP_REF_NAME (zgref2d), and the timing model
     is the one the harness, the report parser and the physics fixture
     are pinned to.
  6. DATA TRANSFER AND CONTENT (v0.7.7): both pulse programs write their
     row during the data-transfer delay d11 ('d11 wr'), the script sets
     and reads back D 11, the row probe walks ROW_PROBE_LADDER at expno
     17 and decides by the LAST row's content, every pseudo-2D block is
     content-checked after zg, the unattended blocks never dialog, the
     mocked acquisition writes a raw-data file, the stub models the
     refusing receiver unit (legacy-dru flavors), the schema knows the
     row_probe role and record, and the report drops all-zero rows.

Usage:  python3 testing/static_check.py     (exit 0 iff all green)
"""

import json
import io
import os
import re
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SCRIPT_PATH = os.path.join(REPO, "topspin", "spin_noise_run.py")
VERSION_PATH = os.path.join(REPO, "VERSION")
SCHEMA_PATH = os.path.join(REPO, "schema", "meta.schema.json")
UPLOADER_PATH = os.path.join(REPO, "uploader", "upload_bundle.py")
PACKER_PATH = os.path.join(REPO, "packer", "pack_bundle.py")
ENTRY_PATH = os.path.join(REPO, "testing", "jython_entry.py")
STUB_PATH = os.path.join(REPO, "testing", "topspin_stub.py")
HARNESS_SH_PATH = os.path.join(REPO, "testing", "run_jython_harness.sh")

FAILURES = []


def check(name, ok, detail=""):
    tag = "PASS" if ok else "FAIL"
    line = "%s : %s" % (tag, name)
    if detail and not ok:
        line += "\n       %s" % detail
    print(line)
    if not ok:
        FAILURES.append(name)


# --------------------------------------------------------------------------
# Load the source
# --------------------------------------------------------------------------

with open(SCRIPT_PATH, "r", encoding="utf-8") as fh:
    SRC = fh.read()
LINES = SRC.splitlines()


def is_comment(line):
    return line.lstrip().startswith("#")


# --------------------------------------------------------------------------
# 1. Syntax via compile(), after py2-print rewrite
# --------------------------------------------------------------------------

def rewrite_prints(lines):
    """Rewrite py2 `print <args>` statements (incl. backslash
    continuations) into `print(<args>)` calls, purely for compile()."""
    out = []
    i = 0
    pat = re.compile(r"^(\s*)print\s+(?!\()(.*)$")
    while i < len(lines):
        line = lines[i]
        m = pat.match(line)
        if m and not is_comment(line):
            indent, payload = m.group(1), m.group(2)
            parts = [payload]
            while parts[-1].rstrip().endswith("\\"):
                parts[-1] = parts[-1].rstrip()[:-1]
                i += 1
                parts.append(lines[i].strip())
                out.append("")  # keep the line count stable
            out.append("%sprint(%s)" % (indent, " ".join(p.strip() for p in parts)))
        else:
            out.append(line)
        i += 1
    return "\n".join(out) + "\n"


syntax_ok, syntax_err = True, ""
try:
    compile(rewrite_prints(LINES), SCRIPT_PATH, "exec")
except SyntaxError as exc:
    syntax_ok, syntax_err = False, "line %s: %s" % (exc.lineno, exc.msg)
check("syntax: compiles after py2-print rewrite (Jython-compat proxy)",
      syntax_ok, syntax_err)

# Jython 2.2 grammar guards that a Python-3 compile() cannot catch: a
# conditional expression (PEP 308, Python 2.5+) bricks the whole module
# at load on TopSpin 2.x consoles -- the review of 2026-09-03 caught
# exactly this in a fresh edit. AST-based: comments/strings never
# false-positive.
_tree = None
try:
    import ast
    _tree = ast.parse(rewrite_prints(LINES))
    _ternaries = [n.lineno for n in ast.walk(_tree)
                  if isinstance(n, ast.IfExp)]
    _withs = [n.lineno for n in ast.walk(_tree)
              if isinstance(n, (ast.With, ast.GeneratorExp, ast.SetComp,
                                ast.DictComp))]
    check("jython 2.2: no conditional expressions (PEP 308) in the "
          "orchestrator", not _ternaries, "lines %s" % _ternaries)
    check("jython 2.2: no with/genexp/set-comp/dict-comp in the "
          "orchestrator", not _withs, "lines %s" % _withs)
except SyntaxError:
    pass          # already reported by the compile check above

# Gyromagnetic-ratio table consistency: h1_freq_mhz (the cross-site
# field coordinate) is computed from this table, so its entries must
# stay on the IUPAC frequency-ratio system to ~1e-5 -- a mixed-
# provenance value puts a 19F session's coordinate ~3e-4 off its own
# magnet's 1H sessions (review finding, 2026-09-03).
m = re.search(r"NUC_GAMMA_MHZ_T\s*=\s*\{(.*?)\}", SRC, re.S)
gamma_ok, gamma_msg = False, "table not found"
if m:
    entries = dict(re.findall(r'"([^"]+)":\s*(-?[0-9.]+)', m.group(1)))
    iupac_xi = {"1H": 100.000000, "19F": 94.094011, "2H": 15.350609,
                "13C": 25.145020, "31P": 40.480742, "15N": -10.136767,
                "7Li": 38.863797, "23Na": 26.451900}
    bad = []
    for k, xi in iupac_xi.items():
        if k in entries:
            want = xi / 100.0 * 42.5774806
            got = float(entries[k])
            if abs(got - want) > 1e-4 * abs(want):
                bad.append("%s: %.6f vs IUPAC %.6f" % (k, got, want))
    gamma_ok, gamma_msg = not bad, "; ".join(bad)
check("gamma table: NUC_GAMMA_MHZ_T consistent with IUPAC frequency "
      "ratios (1e-4)", gamma_ok, gamma_msg)


# --------------------------------------------------------------------------
# 2. Version sync
# --------------------------------------------------------------------------

with open(VERSION_PATH, "r", encoding="utf-8") as fh:
    version_file = fh.read().strip()

m = re.search(r'^SCRIPT_VERSION\s*=\s*"([^"]+)"', SRC, re.M)
script_version = m.group(1) if m else None
check("version: SCRIPT_VERSION (%r) == VERSION file (%r)"
      % (script_version, version_file),
      script_version == version_file and script_version is not None)

m = re.search(r'^PROGRAM_VERSION\s*=\s*SCRIPT_VERSION', SRC, re.M)
check("version: no PROGRAM_VERSION alias (TopCmds exports a function of that "
      "name; meta.json takes SCRIPT_VERSION directly)",
      re.search(r"^PROGRAM_VERSION\s*=", SRC, re.M) is None
      and '"program_version": SCRIPT_VERSION' in SRC)

with open(UPLOADER_PATH, "r", encoding="utf-8") as fh:
    UPLOADER_SRC = fh.read()
m = re.search(r'^UPLOADER_VERSION\s*=\s*"([^"]+)"', UPLOADER_SRC, re.M)
uploader_version = m.group(1) if m else None
check("version: uploader UPLOADER_VERSION (%r) == VERSION file (%r)"
      % (uploader_version, version_file),
      uploader_version == version_file and uploader_version is not None)

with open(PACKER_PATH, "r", encoding="utf-8") as fh:
    PACKER_SRC = fh.read()
m = re.search(r'^PACKER_VERSION\s*=\s*"([^"]+)"', PACKER_SRC, re.M)
packer_version = m.group(1) if m else None
check("version: packer PACKER_VERSION (%r) == VERSION file (%r)"
      % (packer_version, version_file),
      packer_version == version_file and packer_version is not None)

with open(SCHEMA_PATH, "r", encoding="utf-8") as fh:
    schema = json.load(fh)
schema_const = schema.get("properties", {}).get("schema_version", {}).get("const")
check("schema: shipped schema const is the current schema ('2.0', got %r)"
      % schema_const, schema_const == "2.0")

m = re.search(r'^SCHEMA_VERSION\s*=\s*"([^"]+)"', PACKER_SRC, re.M)
packer_schema = m.group(1) if m else None
check("schema: packer SCHEMA_VERSION (%r) == schema const (%r)"
      % (packer_schema, schema_const),
      packer_schema == schema_const and packer_schema is not None)

# The TopSpin orchestrator deliberately still writes 1.2 (the last
# Bruker-only schema; a vendor-less bundle IS a Bruker bundle) -- it must
# stay within the uploader's supported set so its bundles keep validating.
m = re.search(r'^SUPPORTED_SCHEMA_VERSIONS\s*=\s*\(([^)]*)\)', UPLOADER_SRC, re.M)
supported = re.findall(r'"([^"]+)"', m.group(1)) if m else []
check("schema: uploader supports the current schema (%r in %r)"
      % (schema_const, supported), schema_const in supported)

m = re.search(r'^SCHEMA_VERSION\s*=\s*"([^"]+)"', SRC, re.M)
script_schema = m.group(1) if m else None
check("schema: orchestrator SCHEMA_VERSION (%r) is uploader-supported (%r)"
      % (script_schema, supported),
      script_schema in supported and script_schema is not None)

check("schema: vendor enum required with bruker/jeol/magritek/agilent/nanalysis (v2.0)",
      "vendor" in schema.get("required", [])
      and schema.get("properties", {}).get("vendor", {}).get("enum")
      == ["bruker", "jeol", "magritek", "agilent", "nanalysis"]
      and "instrument" in schema.get("required", []))

check("schema: every vendor enum value has an instrument.<vendor> block",
      set(schema.get("properties", {}).get("vendor", {}).get("enum") or [])
      <= set(schema.get("properties", {}).get("instrument", {})
             .get("properties", {})))


# --------------------------------------------------------------------------
# 3. Hardware guarding
# --------------------------------------------------------------------------

def owner_map(lines):
    """Map line index -> name of the top-level function owning it (or
    None at module level). Indentation-based; good enough for this file,
    which defines only flat module-level functions."""
    owners, current = [], None
    for line in lines:
        if re.match(r"^def\s+(\w+)", line):
            current = re.match(r"^def\s+(\w+)", line).group(1)
        elif line.strip() and not line[0].isspace() and not is_comment(line):
            current = None
        owners.append(current)
    return owners


OWNERS = owner_map(LINES)


def find_offenders(token, allowed_owners, skip_def_of=None):
    """Non-comment lines containing token whose owning function is not in
    allowed_owners. Lines defining skip_def_of are ignored."""
    bad = []
    for idx, line in enumerate(LINES):
        if token not in line or is_comment(line):
            continue
        if skip_def_of and re.match(r"^\s*def\s+%s\s*\(" % skip_def_of, line):
            continue
        if OWNERS[idx] not in allowed_owners:
            bad.append("line %d (in %s): %s"
                       % (idx + 1, OWNERS[idx], line.strip()))
    return bad


bad = find_offenders("XCMD(", {"safe_xcmd", "_xcmd_once", "XCMD"},
                     skip_def_of="XCMD")
check("guard: XCMD( only inside safe_xcmd / _xcmd_once (+ desk stub)",
      not bad, "; ".join(bad))

bad = find_offenders("_xcmd_once(", {"safe_xcmd"}, skip_def_of="_xcmd_once")
check("guard: _xcmd_once( called only from safe_xcmd",
      not bad, "; ".join(bad))

bad = find_offenders("safe_xcmd(", {"safe_hw_cmd"}, skip_def_of="safe_xcmd")
check("guard: safe_xcmd( called only from safe_hw_cmd",
      not bad, "; ".join(bad))

bad = find_offenders("ZG()", {"run_zg_and_wait"})
check("guard: ZG() only inside run_zg_and_wait", not bad, "; ".join(bad))


def function_body(name):
    idxs = [i for i, o in enumerate(OWNERS) if o == name]
    return [LINES[i] for i in idxs], idxs


body, idxs = function_body("safe_hw_cmd")
text = "\n".join(body)
check("guard: safe_hw_cmd checks hw_skip() before delegating",
      "if hw_skip():" in text and text.find("if hw_skip():") < text.find("safe_xcmd("))

body, idxs = function_body("run_zg_and_wait")
guard_line = zg_line = ret_line = None
for j, line in enumerate(body):
    if "if hw_skip():" in line and guard_line is None:
        guard_line = j
    if guard_line is not None and ret_line is None and re.match(r"^\s+return\b", line):
        ret_line = j
    if "ZG()" in line and not is_comment(line) and zg_line is None:
        zg_line = j
check("guard: run_zg_and_wait has `if hw_skip(): ... return` before ZG()",
      guard_line is not None and ret_line is not None and zg_line is not None
      and guard_line < ret_line < zg_line)

m = re.search(r'^HW_COMMANDS\s*=\s*\(([^)]*)\)', SRC, re.M)
hw_commands = re.findall(r'"([^"]+)"', m.group(1)) if m else []
check("guard: HW_COMMANDS tuple declared", bool(hw_commands),
      "HW_COMMANDS not found")

# TopSpin's Jython namespace shadows the bare name Exception with
# java.lang.Exception, so an except clause naming bare Exception misses
# every Python exception on a real console (Torino, TopSpin 4.4.0,
# 2026-09-17).  Catch-alls must use the module's CATCHABLE tuple, which
# names both worlds.  AST-based, so comments and strings never
# false-positive, and so the tuple form `except (X, Exception):`,
# `raise Exception(...)` and `isinstance(e, Exception)` are all caught:
# EVERY bare-Name use of `Exception` in code is an offender (the tuple
# itself uses the attribute forms exceptions.Exception and
# java.lang.Exception).  A bare `except:` is refused too: it swallows
# SystemExit, i.e. abort()/EXIT().
if _tree is not None:
    _bare_exception = sorted(set(
        n.lineno for n in ast.walk(_tree)
        if isinstance(n, ast.Name) and n.id == "Exception"))
    _bare_except = sorted(set(
        h.lineno for n in ast.walk(_tree) if isinstance(n, ast.Try)
        for h in n.handlers if h.type is None))
    check("guard: no bare-name 'Exception' anywhere in the TopSpin script "
          "code (use CATCHABLE)", not _bare_exception,
          "lines %s -- TopSpin shadows Exception with java.lang.Exception"
          % _bare_exception)
    check("guard: no bare 'except:' in the TopSpin script (swallows SystemExit)",
          not _bare_except, "lines %s" % _bare_except)
check("guard: CATCHABLE = (exceptions.Exception, java.lang.Exception) declared, "
      "with the no-java fallback (exceptions module, not __builtin__)",
      re.search(r"^import exceptions\s*$", SRC, re.M) is not None
      and re.search(r"CATCHABLE\s*=\s*\(exceptions\.Exception,"
                    r"\s*java\.lang\.Exception\)", SRC) is not None
      and re.search(r"CATCHABLE\s*=\s*\(exceptions\.Exception,\)", SRC)
      is not None,
      "CATCHABLE tuple, its fallback, or 'import exceptions' not found")
check("guard: no '__builtin__.Exception' in the TopSpin script (a console "
      "may install java.lang names into __builtin__)",
      "__builtin__.Exception" not in SRC)
# The self-test must be at module level and fatal (EXIT() inside its block).
_st = [i for i, ln in enumerate(LINES)
       if ln.startswith("if not _catchable_selftest():")]
_st_fatal = False
if _st:
    j = _st[0] + 1
    while j < len(LINES) and (LINES[j].startswith((" ", "\t"))
                              or LINES[j].strip() == ""):
        if LINES[j].strip() == "EXIT()":
            _st_fatal = True
        j += 1
check("guard: import-time CATCHABLE self-test present at module level and "
      "fatal (EXIT())",
      "def _catchable_selftest():" in SRC and bool(_st) and _st_fatal)

# The harness can only see this bug class because it reproduces TopSpin's
# namespace and answers the temperature dialog blank; pin both so a later
# cleanup of jython_entry.py cannot silently revert the reproduction.
with open(ENTRY_PATH, "r", encoding="utf-8") as fh:
    ENTRY_SRC = fh.read()
check("guard: the Jython harness shadows Exception in the script's globals "
      "(reproduces the TopSpin namespace)",
      re.search(r'script_globals\["Exception"\]\s*=\s*java\.lang\.Exception',
                ENTRY_SRC) is not None,
      "testing/jython_entry.py no longer injects java.lang.Exception")
check("guard: the Jython harness answers the probe-temperature dialog blank "
      "(the Torino input)",
      re.search(r'"spin-noise run: probe temperatures \(optional\)":\s*'
                r'\[u"",\s*u""\]', ENTRY_SRC) is not None,
      "testing/jython_entry.py no longer leaves the temperature fields blank")
# TopSpin validates enumerated parameters written from Python by NAME
# (Torino, TopSpin 4.4.0, 2026-09-18: PUTPAR("PARMODE", "1") raised; the
# same console rejected "1 FnMODE"), and every rejected PUTPAR pops the
# console's own error dialog.  PARMODE and the F1 parameters may therefore
# be set only through the dialect-aware helpers (name only, readback-
# verified, reload after the switch, each rejected form probed once, the
# first switch while the operator is present), FnMODE is never written
# (Bruker: 'undefined' is mandatory without an mc statement), and what
# the console accepted is stamped into meta.json.
bad = find_offenders('putpar("PARMODE"', {"set_parmode"})
check("guard: putpar(\"PARMODE\" only inside set_parmode", not bad,
      "; ".join(bad))
bad = find_offenders("PUTPAR(", {"putpar"}, skip_def_of="PUTPAR")
check("guard: PUTPAR( only inside putpar (+ desk stub)", not bad,
      "; ".join(bad))
bad = find_offenders('"1 TD"', {None, "set_f1_td", "f1_td_readback",
                                "f1_td_form_rejected"})
check("guard: F1 TD addressed only via set_f1_td / f1_td_readback "
      "(verified readback, bounded operator fallback)", not bad,
      "; ".join(bad))
# FnMODE may be read AND written only inside the F1-file helpers -- the
# copy path (ensure_f1_files), the inherited-file path
# (ensure_f1_fnmode_undefined), the shared edit (_set_fnmode_undefined),
# its recorder (_record_fnmode_edit) and make_2d, which orders them --
# and there only as a plain text edit of the acqu2 file: a library set or
# a 2D template carries the mode of ITS experiment, and Bruker's rule is
# that 'undefined' (0) must be used when the pulse program has no mc
# statement, true of zgref2d and zgnoise2d.  Never through the parameter API:
# TopSpin 4.4.0 rejected PUTPAR("1 FnMODE", ...) (Torino, 2026-09-18) and
# v0.7.3's rule 'never PUTPAR FnMODE' stands.
_FN_OWNERS = {"ensure_f1_files", "ensure_f1_fnmode_undefined",
              "_set_fnmode_undefined", "_record_fnmode_edit", "make_2d"}
bad = find_offenders("FnMODE", _FN_OWNERS)
_fn_api = [ln for own in _FN_OWNERS for ln in function_body(own)[0]
           if "FnMODE" in ln and not is_comment(ln)
           and re.search(r"(putpar|PUTPAR|getpar|GETPAR)\s*\(", ln)]
_fn_body = "\n".join(function_body("_set_fnmode_undefined")[0])
check("guard: FnMODE read/written only inside the F1-file helpers and "
      "make_2d, never through the parameter API (Bruker requires "
      "'undefined' without an mc statement; v0.7.3: never PUTPAR FnMODE); "
      "the edit is binary in and out so line endings survive a Windows "
      "console, and reports whether it wrote anything",
      not bad and not _fn_api and 'tag = "##$FnMODE="' in _fn_body
      and 'tag + " 0\\n"' in _fn_body
      and 'open(acqu2_path, "rb")' in _fn_body
      and 'open(acqu2_path, "wb")' in _fn_body
      and 'open(acqu2_path, "r")' not in _fn_body
      and 'open(acqu2_path, "w")' not in _fn_body
      and 'if seen and was == "0":' in _fn_body
      and "return was, 0" in _fn_body and "return was, 1" in _fn_body
      and re.search(r"\b(putpar|PUTPAR|getpar|GETPAR)\s*\(", _fn_body) is None,
      "; ".join(bad + _fn_api))
_ef0 = "\n".join(function_body("ensure_f1_files")[0])
_rec = "\n".join(function_body("_record_fnmode_edit")[0])
check("guard: ensure_f1_files sets FnMODE undefined in the copy BEFORE the "
      "dataset is re-read (RE) and records the edit (f1_fnmode_edits; "
      "f1_fnmode_copied keeps the first file's value)",
      0 < _ef0.find("_set_fnmode_undefined(acqu2)")
      < _ef0.find("_record_fnmode_edit(was)")
      < _ef0.find("reload_current_dataset()")
      and 'PARAM_API["f1_fnmode_edits"]' in _rec
      and 'PARAM_API["f1_fnmode_copied"]' in _rec
      and 'if PARAM_API["f1_fnmode_edits"] == 1:' in _rec)
_efn = "\n".join(function_body("ensure_f1_fnmode_undefined")[0])
check("guard: ensure_f1_fnmode_undefined edits an INHERITED acqu2 that says "
      "anything but 0 (absent = undefined, left alone), never the "
      "operator's template dataset, by the same file edit BEFORE one RE, "
      "and reloads nothing when nothing changed; no dialog",
      0 < _efn.find("SESSION_TEMPLATE[0]")
      < _efn.find('jcamp_value(acqu2, "FnMODE")')
      < _efn.find('if was is None or was == "0":')
      < _efn.find("_set_fnmode_undefined(acqu2)")
      < _efn.find("if not changed:")
      < _efn.find("_record_fnmode_edit(was)")
      < _efn.find("reload_current_dataset()")
      and "CONFIRM(" not in _efn and "MSG(" not in _efn)
# Only the parameter files travel with the copy: a status file (acqu2s /
# proc2s) describes acquired data -- zg writes it -- and a copied one would
# describe the library set's experiment.
check("guard: the F1-file copy carries acqu2 and proc2 only, never the "
      "status files acqu2s / proc2s",
      re.search(r'^F1_ACQ_FILES\s*=\s*\("acqu2",\)', SRC, re.M) is not None
      and re.search(r'^F1_PROC_FILES\s*=\s*\("proc2",\)', SRC, re.M) is not None
      and "acqu2s" not in "\n".join(function_body("_copy_f1_files")[0])
      and "proc2s" not in "\n".join(function_body("_copy_f1_files")[0]))
bad = find_offenders("GETACQUDIM(", {"acqu_dim_readback"})
check("guard: GETACQUDIM( only inside acqu_dim_readback (wrapped: absent "
      "on old TopSpin)", not bad, "; ".join(bad))
_re_bad = []
for _idx, _line in enumerate(LINES):
    if is_comment(_line) or not re.search(r"(?<![A-Za-z0-9_])RE\(", _line):
        continue
    if re.match(r"^\s*def\s+RE\s*\(", _line):
        continue
    if OWNERS[_idx] not in (None, "open_expno", "reopen_expno",
                            "reload_current_dataset"):
        _re_bad.append("line %d (in %s): %s"
                       % (_idx + 1, OWNERS[_idx], _line.strip()))
check("guard: RE( only inside open_expno / reopen_expno / "
      "reload_current_dataset (+ desk stub)", not _re_bad, "; ".join(_re_bad))
_m2 = "\n".join(function_body("make_2d")[0])
_m1 = "\n".join(function_body("make_1d")[0])
_sp = "\n".join(function_body("set_parmode")[0])
_sf = "\n".join(function_body("set_f1_td")[0])
_po = "\n".join(function_body("parmode_operator_dialog")[0])
check("guard: make_2d/make_1d route PARMODE through set_parmode + "
      "parmode_operator_dialog and make_2d verifies F1 TD",
      "set_parmode(2)" in _m2 and "parmode_operator_dialog(2)" in _m2
      and "set_f1_td(rows)" in _m2
      and "set_parmode(1)" in _m1 and "parmode_operator_dialog(1)" in _m1)
# Oulu, TopSpin 3.7.0, 2026-09-25: PARMODE 2D accepted, acqu2 never
# created; the console popped its own dialog once per run (trigger not
# established -- an F1 GETPAR is one candidate) and every parameter write
# into the dataset was lost silently.  make_2d must make
# the file exist between the switch and the row count, the F1 readback
# must never GETPAR while it is absent, and TD/RG must be read back after
# writing (RG only through set_rg, tolerant of the console's gain ladder).
_fr = "\n".join(function_body("f1_td_readback")[0])
_ef = "\n".join(function_body("ensure_f1_files")[0])
_sc = "\n".join(function_body("set_common_acq")[0])
check("guard: make_2d calls ensure_f1_files, then ensure_f1_fnmode_undefined, "
      "between the PARMODE switch and set_f1_td (the F1 parameter file must "
      "exist, and say FnMODE undefined, before any F1 access)",
      0 < _m2.find("parmode_operator_dialog(2)") < _m2.find("ensure_f1_files(")
      < _m2.find("ensure_f1_fnmode_undefined()")
      < _m2.find("set_f1_td(rows)"))
check("guard: f1_td_readback skips GETPAR while acqu2 is absent (a "
      "candidate trigger of the console dialog Oulu saw; TopSpin 3.7.0)",
      0 < _fr.find("if d and not f1_files_present(d):")
      < _fr.find("raw = GETPAR(name)"))
check("guard: ensure_f1_files copies acqu2 from template / session expno / "
      "the console's parameter library, reloads (RE), records the source, "
      "and falls back to the operator's parmode ONCE per session (a later "
      "make_2d runs unattended: no dialog there)",
      "_f1_source_candidates(" in _ef and "reload_current_dataset()" in _ef
      and 'PARAM_API["f1_files_source"]' in _ef
      and 'PARAM_API["f1_files_created"]' in _ef
      and "parmode_operator_dialog(" in _ef
      and 0 < _ef.find('if PARAM_API["f1_files_source"] == "operator":')
      < _ef.find("parmode_operator_dialog(")
      and '"template"' in SRC and '"expno:%d"' in SRC and '"par:"' in SRC
      and "find_tshome_candidates()" in "\n".join(
          function_body("_f1_source_candidates")[0]))
check("guard: find_pp_user_dir shares TSHOME discovery with the parameter-"
      "library lookup (find_tshome_candidates)",
      "find_tshome_candidates()" in "\n".join(function_body("find_pp_user_dir")[0])
      and 'getProperty("XWINNMRHOME")' in "\n".join(
          function_body("find_tshome_candidates")[0]))
bad = find_offenders('putpar("RG"', {"set_rg"})
check("guard: RG written only through set_rg (readback-verified within one "
      "console gain step)", not bad, "; ".join(bad))
check("guard: set_common_acq verifies TD by readback (verify_acq_write) and "
      "the mocked rga writes RG like the real one",
      'verify_acq_write("TD", td, "int")' in _sc and "set_rg(1)" in _sc
      and "set_rg(101.0)" in "\n".join(function_body("run_rga")[0]))
check("guard: verify_acq_write reloads and rewrites once, then counts "
      "(acq_write_mismatch / last_acq_write_mismatch), never dialogues",
      'PARAM_API["acq_write_mismatch"]' in "\n".join(
          function_body("verify_acq_write")[0])
      and 'PARAM_API["last_acq_write_mismatch"]' in "\n".join(
          function_body("verify_acq_write")[0])
      and "reload_current_dataset()" in "\n".join(
          function_body("verify_acq_write")[0])
      and "CONFIRM(" not in "\n".join(function_body("verify_acq_write")[0]))
check("meta: schema documents the v0.7.5 param_api keys",
      all(k in json.dumps(schema["properties"]["software"]["properties"]
                          ["param_api"])
          for k in ("f1_files_created", "f1_files_source",
                    "f1_fnmode_edits", "f1_fnmode_copied",
                    "acq_write_mismatch", "last_acq_write_mismatch")))
check("guard: set_parmode recognises an already-2D dataset, writes the enum "
      "NAME, reloads (RE) and reads back; never re-probes a rejected form",
      "if acqu_dim_readback() == ndim:" in _sp
      and "PARMODE_NAME[ndim]" in _sp and "reload_current_dataset()" in _sp
      and "_form_has_failed(" in _sp and '"ordinal"' not in _sp)
_ar = "\n".join(function_body("acqu_dim_readback")[0])
check("guard: dimensionality readback consults GETPAR PARMODE (console-"
      "confirmed ordinal) before GETACQUDIM, and honours the unreliable flag",
      0 < _ar.find('pm = getpar("PARMODE")') < _ar.find("d = to_int(GETACQUDIM(), None)")
      and 'if PARAM_API["dim_readback_unreliable"]:' in _ar)
check("guard: a readback that contradicts the operator twice is flagged "
      "unreliable (no repeated dialogs later)",
      'PARAM_API["dim_readback_unreliable"] = 1' in _po
      and 'PARAM_API["f1_readback_unreliable"] = 1' in _sf
      and 'if PARAM_API["f1_readback_unreliable"]:'
      in "\n".join(function_body("f1_td_readback")[0]))
check("guard: set_f1_td recognises an F1 TD that already reads rows "
      "(inherited / probed) before writing",
      _sf.find("rb, src = f1_td_readback(td_direct)") < _sf.find('putpar("1 TD"'))
check("guard: every pseudo-2D / quick-1D creation WR()s from a template of "
      "the right dimensionality (no PARMODE write per dataset)",
      "ensure_template_dim(template, dsname, 1)"
      in "\n".join(function_body("acquire_quick_1d")[0])
      and "ensure_template_dim(template, dsname, 2)"
      in "\n".join(function_body("run_field_sweep")[0])
      and SRC.count("ensure_template_dim(template, dsname, 2)") >= 3)
check("guard: the probe clears the template's raw data before the switch "
      "and warns the operator when their help was needed",
      SRC.find("clear_raw_data(ds_path(cd_probe))") < SRC.find("make_2d(REF_ROWS)")
      and "dataset setup on this console" in SRC)
check("guard: operator fallbacks are bounded (attempts >= 2) in set_f1_td "
      "and parmode_operator_dialog",
      "attempts >= 2" in _sf and "attempts >= 2" in _po)
check("guard: F1 TD readback distrusts a value equal to the direct TD "
      "(prefix-ignoring console) and never traps the operator",
      "str(v) != str(td_direct)" in "\n".join(function_body("f1_td_readback")[0]))
_i_probe = SRC.find("dialect probe: creating expno")
_i_p90 = SRC.find('"spin-noise run: 90-degree pulse"')
check("guard: the first dimensionality switch (dialect probe) happens "
      "BEFORE the 90-degree dialog, while the operator is present",
      0 < _i_probe < _i_p90)
check("guard: the setup expno and every ladder rung are made 1D whatever the "
      "template was (make_1d after their open_expno)",
      SRC.count("    clear_raw_data(setup_dir)\n    make_1d()\n") == 1
      and "        cd = open_expno(template, dsname, expno)\n        make_1d()" in SRC)
check("guard: meta program_version takes SCRIPT_VERSION directly (TopCmds "
      "exports a PROGRAM_VERSION function that clobbers an alias)",
      '"program_version": SCRIPT_VERSION' in SRC
      and re.search(r"^PROGRAM_VERSION\s*=", SRC, re.M) is None)
check("guard: the opening reference is created once (at the probe) and "
      "RE-opened, not WR-overwritten, in section 9",
      SRC.count("= open_expno(template, dsname, EXP_REF_OPEN)") == 1
      and "cd = reopen_expno(template, dsname, EXP_REF_OPEN)" in SRC)
check("meta: software.param_api stamped (what this console accepted)",
      '"param_api": PARAM_API' in SRC)
check("meta: schema documents software.param_api (optional)",
      "param_api" in schema.get("properties", {}).get("software", {})
      .get("properties", {})
      and "param_api" not in schema["properties"]["software"].get("required", []))
# Pin the harness reproduction of the 4.4 console, as for the namespace bug.
with open(STUB_PATH, "r", encoding="utf-8") as fh:
    STUB_SRC = fh.read()
with open(HARNESS_SH_PATH, "r", encoding="utf-8") as fh:
    SH_SRC = fh.read()
check("guard: the stub models the console -- PARMODE by name only "
      "(GetEnuOrd), ordinal readback, GETACQUDIM, the missing/stale F1 map, "
      "the strict and echo variants",
      "GetEnuOrd[PARMODE]" in STUB_SRC
      and "parameter not found in map" in STUB_SRC
      and "FnMODE deliberately absent" in STUB_SRC
      and "_PARMODE_TO_ORDINAL" in STUB_SRC and "def GETACQUDIM" in STUB_SRC
      and "_F1_FRESH" in STUB_SRC and '"ts44-strict"' in STUB_SRC
      and '"ts44-f1echo"' in STUB_SRC and '"ts44-dimlie"' in STUB_SRC
      and '"ts44-f1route"' in STUB_SRC and '"ts44-f1mismatch"' in STUB_SRC
      and 'raise NameError("GETACQUDIM")' in STUB_SRC)
check("stub: exports SPIN_NOISE_STUB (the non-modal operator window must "
      "never open under the harness) and the script opens it only when "
      "IN_TOPSPIN and not STUBBED",
      '"SPIN_NOISE_STUB"' in STUB_SRC and "SPIN_NOISE_STUB = 1" in STUB_SRC
      and "if IN_TOPSPIN and not STUBBED:" in SRC
      and "STUBBED = int(SPIN_NOISE_STUB)" in SRC)
check("guard: the stub models the observed consoles (3.7.0 Oulu, 4.4.0 "
      "Torino) on EVERY flavor -- PARMODE 2D accepted, no acqu2 from a "
      "scripted write, the console's dialog on F1 access, every write into "
      "the dataset dropped -- the F1 files only the operator's parmode "
      "creates, and an existing acqu2 keeping its FnMODE",
      '"legacy-noacqu2"' in STUB_SRC and "STRAY_DIALOGS" in STUB_SRC
      and "The requested format file is invalid" in STUB_SRC
      and "PUTPAR-DROPPED" in STUB_SRC and "def _write_f1_files" in STUB_SRC
      and "return _is_2d(params) and not _has_acqu2(dsdir)" in STUB_SRC
      and 'FLAVOR[0] == "legacy-noacqu2" and _is_2d' not in STUB_SRC
      and "def _existing_fnmode" in STUB_SRC
      and '_stray_dialog(dsdir, "PUTPAR", _u(name))' in STUB_SRC)
check("guard: the harness runs all ten console flavors (the Oulu model in "
      "both modes), the feature variant also under the strict flavor",
      all(f in SH_SRC for f in ('"legacy simulate"', '"legacy desktest"',
                                '"ts44 desktest"', '"ts44-stale desktest"',
                                '"ts44-strict desktest"',
                                '"ts44-f1echo desktest"',
                                '"ts44-dimlie desktest"',
                                '"ts44-f1route desktest"',
                                '"ts44-f1mismatch desktest"',
                                '"legacy-noacqu2 simulate"',
                                '"legacy-noacqu2 desktest"',
                                '"ts44-strict desktest rdopt sweep autostep"'))
      and "HARNESS_TS_FLAVOR" in SH_SRC and "HARNESS_TS_FLAVOR" in ENTRY_SRC,
      "testing/run_jython_harness.sh or jython_entry.py no longer run the flavors")
check("guard: the harness fails on stray console dialogs and lost writes, "
      "checks acqu2 in the bundle and the recorded td/rg/pulprog per role",
      "STRAY_DIALOGS" in ENTRY_SRC and "PUTPAR-DROPPED" in ENTRY_SRC
      and '"data/%d/acqu2" % _e' in ENTRY_SRC
      and "recorded acquisition parameters match" in ENTRY_SRC
      and '"legacy-noacqu2"' in ENTRY_SRC)
check("guard: the harness runs the 2D-template flavor, checks per-expno "
      "dimensionality, and asserts the FnMODE normalisation per flavor "
      "(f1_fnmode_edits, FnMODE 0 on disk, the template file untouched)",
      '"legacy-2dtemplate desktest"' in SH_SRC
      and "whatever the template was" in ENTRY_SRC
      and "f1_fnmode_edits" in ENTRY_SRC
      and "template acqu2 is untouched" in ENTRY_SRC
      and "TEMPLATE_ACQU2" in ENTRY_SRC)
check("guard: the harness asserts probed-once, an actual readback, the "
      "attended operator steps and the unreliable-readback flags",
      "no stray dialog repeats" in ENTRY_SRC
      and "readback actually happened" in ENTRY_SRC
      and "operator steps happen BEFORE the 90-degree" in ENTRY_SRC
      and "flagged unreliable after two" in ENTRY_SRC)
for cmd in hw_commands:
    routed = re.search(
        r'(safe_hw_cmd|xcmd_or_dialog)\(\s*\n?\s*"%s' % re.escape(cmd), SRC)
    check("guard: '%s' issued via safe_hw_cmd/xcmd_or_dialog" % cmd,
          routed is not None)

check("guard: DESKTEST flag exists and hw_skip() covers SIMULATE and DESKTEST",
      re.search(r"^DESKTEST\s*=", SRC, re.M) is not None
      and "if SIMULATE:" in "\n".join(function_body("hw_skip")[0])
      and "if DESKTEST:" in "\n".join(function_body("hw_skip")[0]))


# --------------------------------------------------------------------------
# 4. Meta stamping
# --------------------------------------------------------------------------

check("meta: software object emitted with script_version/schema_version/sha256",
      '"software": {' in SRC
      and '"script_version": SCRIPT_VERSION' in SRC
      and '"schema_version": SCHEMA_VERSION' in SRC
      and '"script_sha256": script_self_sha256()' in SRC)

check("meta: schema requires the software object (v1.1)",
      "software" in schema.get("required", []))

check("meta: clock_audit object emitted with blocks + NTP status (v1.2)",
      '"clock_audit": {' in SRC
      and '"blocks": CLOCK_BLOCKS' in SRC
      and '"ntp_status_raw": ntp_raw' in SRC
      and '"workstation_time_source": ntp_source' in SRC)

check("meta: schema keeps clock_audit OPTIONAL (backward compatible)",
      "clock_audit" in schema.get("properties", {})
      and "clock_audit" not in schema.get("required", []))

n_begin = len(re.findall(r"clock_block_begin\(", SRC))
n_end = len(re.findall(r"clock_block_end\(", SRC))
# 4 call sites for each (setup, ladder loop, acquire_quick_1d, and
# acquire_block -- every pseudo-2D block and row-probe attempt goes
# through it since v0.7.7) plus the two function definitions themselves.
check("clock audit: every audited block has a begin AND an end "
      "(%d/%d call sites)" % (n_begin - 1, n_end - 1),
      n_begin == n_end and n_begin >= 5)

_ma = "\n".join(function_body("mock_acquisition")[0])
check("clock audit: mocked acquisitions feed the harness clock "
      "(harness_clock_advance wired into mock_acquisition, which "
      "run_zg_and_wait's hw_skip branch calls)",
      "harness_clock_advance(ocxo_s)" in _ma
      and "mock_acquisition(expno_dir, rows, ocxo_s)"
      in "\n".join(function_body("run_zg_and_wait")[0]))


# --------------------------------------------------------------------------
# 5. Pulse programs (v0.7.6).  Torino, Avance Neo 400, TopSpin 4.4.0,
#    2026-09-25, first live run: both reference blocks failed at zg because
#    Bruker's library zg2d computes "DELTA=d20-((d1+aq)*(ns+ds))-30m" and
#    spends it per row, while the run script never sets d20 -- "Cannot load
#    line: duration is negative (-21166512.000000 us) In 'zg2d': line 24".
#    The references now use the project's own zgref2d (zg2d without that
#    line).  Pinned here: the embedded texts equal the shipped files byte
#    for byte, neither project pulse program computes a delay (a quoted
#    name=expression other than acqt0, which is the receiver's time-origin
#    constant, not a delay), the installer writes both files, every
#    reference block names PP_REF_NAME, the timing model carries zgref2d's
#    fixed 30 ms per row explicitly, and the harness, the report's
#    pulse-program parser and the physics fixture agree with it.
# --------------------------------------------------------------------------

PP_DIR = os.path.join(REPO, "topspin", "pp")
REPORT_PATH = os.path.join(REPO, "analysis", "facility_report.py")
PHYS_PATH = os.path.join(REPO, "testing", "make_physics_bundle.py")


def embedded_pp(varname):
    m = re.search(r'^%s = """(.*?)"""' % varname, SRC, re.M | re.S)
    return m.group(1) if m else None


def pp_code_lines(text):
    """The statements of a pulse program: non-blank lines that are not
    ';' comments, stripped."""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s and not s.startswith(";"):
            out.append(s)
    return out


_PP_DEFINE = re.compile(r'^"\s*([A-Za-z_]\w*)\s*=')
_PP_FILES = {}
for var, name in (("PP_TEXT", "zgnoise2d"), ("PP_REF_TEXT", "zgref2d")):
    with open(os.path.join(PP_DIR, name), "rb") as fh:
        pp_bytes = fh.read()
    _PP_FILES[name] = pp_bytes.decode("ascii", "replace")
    emb = embedded_pp(var)
    check("pulse program: embedded %s equals topspin/pp/%s byte for byte"
          % (var, name),
          emb is not None and emb.encode("utf-8") == pp_bytes,
          "embedded %d bytes vs file %d bytes" % (len(emb or ""), len(pp_bytes)))
    check("pulse program: topspin/pp/%s is ASCII with LF line endings and a "
          "final newline" % name,
          all(b < 128 for b in pp_bytes) and b"\r" not in pp_bytes
          and pp_bytes.endswith(b"\n"))
    code = pp_code_lines(_PP_FILES[name])
    computed = [ln for ln in code
                if _PP_DEFINE.match(ln) and _PP_DEFINE.match(ln).group(1) != "acqt0"]
    check("pulse program: %s computes no delay (no quoted name=expression "
          "other than acqt0 -- zg2d's DELTA is what failed at Torino)" % name,
          not computed, "; ".join(computed))
    check("pulse program: %s has no d20 / DELTA dependence and no include "
          "beyond Avance.incl" % name,
          re.search(r"\b(d20|DELTA)\b", "\n".join(code)) is None
          and [ln for ln in code if ln.startswith("#")] == ["#include <Avance.incl>"])

check("pulse program: zgref2d is Bruker's zg2d minus the DELTA line, its "
      "row written during d11 (v0.7.7) -- 1 ze / 30m / 2 d1 / p1 ph1 / "
      "go=2 ph31 / d11 wr #0 if #0 ze / lo to 2 times td1 / exit, ph1=0, "
      "ph31=0, acqt0 as in zg/zg2d",
      pp_code_lines(_PP_FILES["zgref2d"]) == [
          "#include <Avance.incl>", '"acqt0=-p1*2/3.1416"', "1 ze", "30m",
          "2 d1", "p1 ph1", "go=2 ph31", "d11 wr #0 if #0 ze",
          "lo to 2 times td1", "exit", "ph1=0", "ph31=0"],
      repr(pp_code_lines(_PP_FILES["zgref2d"])))
check("pulse program: zgnoise2d writes its row during d11 (v0.7.7) and "
      "carries \"acqt0=0\" before 1 ze (Bruker's idiom for a pulse-free "
      "acquisition -- cp, zgesgppe, cosyetgp, hmqcet -- which also silences "
      "rga's 'acqt0 not set' warning) -- 1 ze / 2 d1 / go=2 ph31 / d11 wr "
      "#0 if #0 ze / lo to 2 times td1 / exit, ph31=0, no pulse",
      pp_code_lines(_PP_FILES["zgnoise2d"]) == [
          "#include <Avance.incl>", '"acqt0=0"', "1 ze", "2 d1", "go=2 ph31",
          "d11 wr #0 if #0 ze", "lo to 2 times td1", "exit", "ph31=0"],
      repr(pp_code_lines(_PP_FILES["zgnoise2d"])))
check("pulse program: both headers state the Oulu evidence honestly -- the "
      "DRUCONTR text, first row acquired and the abort mid-second-row, "
      "baseopt vs digital as the leading explanation, d11 as insurance, the "
      "row probe as the safety net",
      all("DRUCONTR" in _PP_FILES[n] and "SECOND row" in _PP_FILES[n]
          and "baseopt" in _PP_FILES[n] and "digital" in _PP_FILES[n]
          and "insurance" in _PP_FILES[n] and "safety net" in _PP_FILES[n]
          and "WEAKEST" in _PP_FILES[n] for n in ("zgnoise2d", "zgref2d"))
      and "acqt0 not set in pulse program" in _PP_FILES["zgnoise2d"])
check("pulse program: PP_REF_NAME = \"zgref2d\"; the references never name "
      "Bruker's zg2d (dialect probe, section 9 and section 11 all write "
      "PP_REF_NAME; the row probe, the noise block and the sweep write "
      "PP_NAME)",
      re.search(r'^PP_REF_NAME\s*=\s*"zgref2d"', SRC, re.M) is not None
      and 'putpar("PULPROG", "zg2d")' not in SRC
      and SRC.count('putpar("PULPROG", PP_REF_NAME)') == 3
      and SRC.count('putpar("PULPROG", PP_NAME)') == 3)
_ip = "\n".join(function_body("install_pulse_program")[0])
check("pulse program: install_pulse_program writes BOTH files (or the "
      "operator confirms both are in place)",
      "((PP_NAME, PP_TEXT), (PP_REF_NAME, PP_REF_TEXT))" in _ip
      and "zgnoise2d and zgref2d pre-installed" in _ip
      and "BOTH 'zgnoise2d'" in _ip)
_oe = "\n".join(function_body("ocxo_expected_s")[0])
_ab = "\n".join(function_body("acquire_block")[0])
check("timing: ocxo_expected_s takes fixed_s_per_row; every pseudo-2D block "
      "(references, noise, sweep, row probe) goes through acquire_block, "
      "which passes ONE d1 and the session's d11 as the fixed per-row term; "
      "the 1D rungs pass 0, as do the nutation steps (v0.8.2: TD_NUTATION, "
      "NUTATION_D1_S); REF_ROW_FIXED_S (the 30m of v0.7.6) is gone",
      "def ocxo_expected_s(td, swh, ns, rows, d1_s, d1_per_row, fixed_s_per_row):"
      in SRC
      and "return rows * (ns * (aq + d1_per_row * d1_s) + fixed_s_per_row)" in _oe
      and "ocxo_expected_s(td, SWH_HZ, 1, rows, d1_s, 1, d11_s)" in _ab
      and "REF_ROW_FIXED_S" not in SRC
      and "D1_NOISE_S, 2, 0.0" not in SRC
      and SRC.count("ocxo_expected_s(TD_LADDER, SWH_HZ, 1, 1, D1_REF_S, 1, 0.0)") == 3
      and re.search(r"ocxo_expected_s\(TD_NUTATION, SWH_HZ, 1, 1, "
                    r"NUTATION_D1_S,\s*1, 0\.0\)", SRC) is not None
      and len(re.findall(r"ocxo_expected_s\(", SRC)) == 6)
check("harness: the references are expected as zgref2d, both pulse programs "
      "are checked in the fake TSHOME pp/user, and the recorded expectations "
      "are checked against the per-role timing model",
      '"reference_open": "zgref2d", "reference_close": "zgref2d"' in ENTRY_SRC
      and '("zgnoise2d", ";zgnoise2d"),' in ENTRY_SRC
      and '("zgref2d", ";zgref2d")):' in ENTRY_SRC
      and "follow the per-role timing model" in ENTRY_SRC)
with open(REPORT_PATH, "r", encoding="utf-8") as fh:
    REPORT_SRC = fh.read()
check("report: the pulse-program parser skips the acqt0 definition (a "
      "time-origin constant, no duration) and refuses any other computed "
      "delay, so zgref2d and Bruker's zg are modelable and zg2d is not",
      'if m.group(1) == "acqt0":' in REPORT_SRC
      and "computed delay definition" in REPORT_SRC)
check("report: the pulse-program text is read from pulseprogram OR the "
      "TopSpin 4.x pulseprogram.precomp (Torino's bundle has only the "
      "latter), and the fixture can write either layout",
      '_PP_FILES = ("pulseprogram", "pulseprogram.precomp")' in REPORT_SRC
      and "def pulseprogram_source" in REPORT_SRC
      and '"--pp-layout", choices=("topspin3", "topspin4")'
      in open(PHYS_PATH, encoding="utf-8").read()
      and "--pp-layout topspin4" in open(
          os.path.join(REPO, "testing", "run_jython_harness.sh"),
          encoding="utf-8").read())
with open(PHYS_PATH, "r", encoding="utf-8") as fh:
    PHYS_SRC = fh.read()
check("fixture: make_physics_bundle writes the SHIPPED zgref2d/zgnoise2d "
      "texts (read from topspin/pp/), models one d1 + d11 per row for both "
      "(D11_TRANSFER_S, written into acqus D[11]), never zg2d, no 30m per row",
      '_project_pp("zgref2d")' in PHYS_SRC and '_project_pp("zgnoise2d")' in PHYS_SRC
      and '"zg2d"' not in PHYS_SRC and "D11_TRANSFER_S" in PHYS_SRC
      and "REF_ROW_FIXED_S" not in PHYS_SRC)


# --------------------------------------------------------------------------
# 6. Data transfer and data content (v0.7.7).  Oulu, University of Oulu,
#    Avance III HD 500 (AQS DRU-E), TopSpin 3.7.0, 2026-09-30, first live
#    run: every pseudo-2D block was refused at zg -- "Exception in DRUCONTR
#    1: Your pulse program produces too much data for the LAN capacity.
#    ->Experiment aborted by DRU1!" -- the 64 kB 1D rungs passed, and
#    TopSpin left full-size ser files (first row acquired, rows 2..N zeros)
#    that the v0.7.6 existence check took for data.  Pinned here: the d11
#    transfer delay is set and read back with the common parameters, the
#    row probe and the content checks decide by the LAST row's content,
#    the unattended blocks never dialog, the mocked acquisition writes a
#    file, and the harness / stub / schema / packer / report / docs all
#    know the new role, record and failure mode.
# --------------------------------------------------------------------------

check("transfer: D11_TRANSFER_S = 1.0, ROW_PROBE_LADDER starts at the default "
      "geometry (262144, 1.0), EXP_ROW_PROBE = 17, probe rows >= 2",
      re.search(r"^D11_TRANSFER_S\s*=\s*1\.0\b", SRC, re.M) is not None
      and re.search(r"^ROW_PROBE_LADDER\s*=\s*\[\(262144,\s*1\.0\),\s*\(262144,\s*3\.0\)",
                    SRC, re.M) is not None
      and re.search(r"^EXP_ROW_PROBE\s*=\s*17\b", SRC, re.M) is not None
      and re.search(r"^ROW_PROBE_MIN_ROWS\s*=\s*2\b", SRC, re.M) is not None)
_sc = "\n".join(function_body("set_common_acq")[0])
check("transfer: set_common_acq writes D 11 with the other common parameters "
      "and reads it back exactly (verify_acq_write kind float)",
      'putpar("D 11", "%.4f" % d11_s)' in _sc
      and 'verify_acq_write("D 11", d11_s, "float")' in _sc
      and 'if kind == "float":' in "\n".join(function_body("verify_acq_write")[0])
      and len(re.findall(r"set_common_acq\([^)]*\)", SRC)) >= 8
      and re.search(r"set_common_acq\([^)]*\bD1_[A-Z_]+\)", SRC) is None)
_sr = "\n".join(function_body("ser_row_has_data")[0])
_bd = "\n".join(function_body("block_data_check")[0])
_rmb = "\n".join(function_body("raw_row_min_bytes")[0])
_ab_body = "\n".join(function_body("acquire_block")[0])
check("content: ser_row_has_data reads a few kB at the start and middle of "
      "the row at stride = size / n_rows, binary, every read guarded, with "
      "the SHORT-FILE guard (a ser smaller than n_rows x TD x 4 -- x 8 for "
      "acqus DTYPA 2 -- cannot hold its last row: 0, never 'acquired', on a "
      "console that does not pre-allocate); block_data_check asks for row 0 "
      "and row rows-1 with that minimum, acquire_block hands it the TD",
      "stride = size // n_rows" in _sr and 'open(path, "rb")' in _sr
      and "os.path.getsize(path)" in _sr and "except CATCHABLE:" in _sr
      and 'buf.count("\\x00") != len(buf)' in _sr
      and "size < n_rows * min_row_bytes" in _sr
      and "stride = min_row_bytes" in _sr
      and "if (row_index + 1) * stride > size:" in _sr
      and 0 < _sr.find("size < n_rows * min_row_bytes") < _sr.find('open(path, "rb")')
      and "mrb = raw_row_min_bytes(expno_dir, td)" in _bd
      and "ser_row_has_data(path, 0, rows, mrb)" in _bd
      and "ser_row_has_data(path, rows - 1, rows, mrb)" in _bd
      and '_acqus_scalar(expno_dir, "DTYPA", 0)) == 2' in _rmb
      and "return td * bps" in _rmb
      and "block_data_check(expno_dir, rows, td)" in _ab_body)
_rz = "\n".join(function_body("run_zg_and_wait")[0])
check("content: run_zg_and_wait decides on the FILE only (raw_data_file), "
      "dialogs only when attended, says WARNING otherwise, and its docstring "
      "names the full-size ser of zeros a refused zg leaves on TopSpin 3.x",
      "raw_data_file(expno_dir) is None" in _rz
      and 0 < _rz.find("if attended:") < _rz.find("CONFIRM(")
      and _rz.count("CONFIRM(") == 1
      and 'say("WARNING: no raw-data file' in _rz
      and "full-size ser of zeros" in _rz
      and "os.path.exists" not in _rz)
_rp = "\n".join(function_body("run_row_probe")[0])
_an = "\n".join(function_body("acquire_noise_block")[0])
_rnp = "\n".join(function_body("run_noise_phase")[0])
check("probe: run_row_probe walks ROW_PROBE_LADDER at EXP_ROW_PROBE with "
      "PP_NAME, decides by acquire_block's LAST row (last == 1), records "
      "attempts, keeps one clock block, WARNs (no dialog) when none passes "
      "and falls back to the first setting",
      "for e in ROW_PROBE_LADDER" in _rp and "open_expno(template, dsname, EXP_ROW_PROBE)" in _rp
      and 'putpar("PULPROG", PP_NAME)' in _rp and "if last == 1:" in _rp
      and "CLOCK_BLOCKS.remove(last_cb)" in _rp
      and 'ROW_PROBE["attempts"].append(' in _rp
      and 'say("WARNING: row probe' in _rp and "td, d11 = ROW_PROBE_LADDER[0]" in _rp
      and "CONFIRM(" not in _rp and "MSG(" not in _rp
      and 'meta["calibration"]["row_probe"] = ROW_PROBE' in _rp)
check("probe: the row probe runs after the RG ladder and before the opening "
      "reference; its (td_row, d11_s) reaches reference_open, the noise "
      "block, reference_close and the sweep; the probe expno is bundled",
      0 < SRC.find("td_row, d11_s = run_row_probe(meta, template, dsname, o1_hz)")
      < SRC.find('say("expno %d: reference_open')
      and SRC.find("RG ladder (4 quick 1D acquisitions)")
      < SRC.find("td_row, d11_s = run_row_probe(")
      and SRC.count("set_common_acq(o1_hz, td_row, SWH_HZ, 1, D1_REF_S, d11_s)") == 2
      and "duration, td_row, d11_s, max_rg, ref_rows)" in SRC
      and "td, d11 = td_row, d11_s" in _rnp
      and "set_common_acq(o1_hz, td, SWH_HZ, 1, D1_NOISE_S, d11)" in _rnp
      and "set_common_acq(o1_step, td_row, SWH_HZ, 1, D1_NOISE_S, d11_s)" in SRC
      and "noise_secs, max_rg, bf1, AUTOSTEP, td_row, d11_s)" in SRC
      and "+ [EXP_ROW_PROBE, EXP_REF_OPEN] + noise_expnos" in SRC)
check("content: every pseudo-2D block is content-checked after zg "
      "(note_block_data for reference_open, reference_close, the probe and "
      "acquire_noise_block); the noise blocks retry ONCE with the next ladder "
      "setting, rows recomputed, then WARN; unattended blocks pass attended=0",
      'note_block_data(EXP_REF_OPEN, "reference_open"' in SRC
      and 'note_block_data(EXP_REF_CLOSE, "reference_close"' in SRC
      and 'note_block_data(EXP_ROW_PROBE, "row_probe"' in _rp
      and "next_ladder_setting(td, d11_s)" in _an
      and "rows = noise_rows_for(noise_secs, td, d11_s)" in _an
      and _an.count("acquire_block(") == 2
      and "D1_NOISE_S, d11_s, 0)" in _an
      and "CONFIRM(" not in _an and "MSG(" not in _an
      and "td_row, ref_rows, D1_REF_S, d11_s, 0)" in SRC
      and "td_row, ref_rows, D1_REF_S, d11_s, 1)" in SRC
      and SRC.count("acquire_noise_block(") == 3
      and 'PARAM_API["blocks_without_data"].append(expno)'
      in "\n".join(function_body("note_block_data")[0]))
check("content: block durations are kept whatever the row -- noise rows from "
      "noise_rows_for(secs, td, d11), reference rows from ref_rows_for "
      "(REF_BLOCK_SECS = 170), probe rows from probe_rows_for",
      re.search(r"^REF_BLOCK_SECS\s*=\s*170\.0\b", SRC, re.M) is not None
      and "REF_BLOCK_SECS / (aq_row_s(td) + D1_REF_S + d11_s)"
      in "\n".join(function_body("ref_rows_for")[0])
      and "aq_row_s(td) + D1_NOISE_S + d11_s + ROW_OVERHEAD_S"
      in "\n".join(function_body("noise_row_secs")[0])
      and "ref_rows = ref_rows_for(td_row, d11_s)" in SRC
      and "rows_time = noise_rows_for(noise_secs, td, d11_s)"
      in "\n".join(function_body("size_noise_phase")[0])
      and "sz = size_noise_phase(noise_secs, td_row, d11_s, bpp, block_max," in _rnp
      and "n_rows = noise_rows_for(per_secs, td_row, d11_s)" in SRC)
check("mock: mock_acquisition offers the HARNESS_MOCK_ACQ seam (NameError-"
      "guarded) and otherwise advances the clock and writes a raw-data file "
      "of rows x TD int32 (Java IntStream, Python fallback), never fatal",
      "HARNESS_MOCK_ACQ(expno_dir, td, rows, d11, ocxo_s)" in _ma
      and "except NameError:" in _ma and "mock_write_raw_data(expno_dir, td, rows)" in _ma
      and "rnd.ints(long(td), -2000000, 2000000).toArray()"
      in "\n".join(function_body("_mock_write_java")[0])
      and "_mock_write_python(path, td, rows)"
      in "\n".join(function_body("mock_write_raw_data")[0])
      and "except CATCHABLE:" in "\n".join(function_body("mock_write_raw_data")[0]))
check("meta: schema knows the row_probe role (experiments and clock_audit), "
      "calibration.row_probe and param_api.blocks_without_data",
      "row_probe" in schema["properties"]["experiments"]["items"]["properties"]["role"]["enum"]
      and "row_probe" in schema["properties"]["clock_audit"]["properties"]["blocks"]["items"]["properties"]["role"]["enum"]
      and "row_probe" in schema["properties"]["calibration"]["properties"]
      and "blocks_without_data" in schema["properties"]["software"]["properties"]["param_api"]["description"])
# 6. Acquisition mode (v0.7.7; read before written since v0.7.8).  Oulu,
#    2026-09-30: every expno ran DIGMOD baseopt / DSPFIRM rectangle from
#    the operator's parameter set and the DRU aborted every 262144-point
#    pseudo-2D row after the first; Torino's digital / sharp rows
#    acquired; 2026-10-02: the operator's manual check in digital mode
#    acquired the refused row (confirmed), and the v0.7.7 desktest showed
#    that on 3.7.0 the DIGMOD write alone moves DSPFIRM to sharp while
#    PUTPAR DSPFIRM "sharp" pops "GetEnuOrd[DSPFIRM]: enumeration name
#    sharp not found" WITHOUT raising (putpar_failures 0) -- a dialog per
#    acquired expno.  Pinned: set_digital_mode (first thing in
#    set_common_acq) reads both before writing anything, writes DIGMOD
#    digital by enum NAME only when the readback is not digital, writes
#    DSPFIRM only when the readback after that is still not sharp -- by
#    the ladder "sharp(standard)" then "sharp", each at most once per
#    session (failed_forms) -- judges every write by readback (never by
#    the absence of an exception), accepts the ordinal or the name on
#    readback, never insists (digmod_mismatch counted, no dialog),
#    records the outcome in param_api (dspfirm_form added), the schema
#    documents the keys, the stub models the enum (ordinal readback,
#    ts44-strict rejection, the documented coupling, Oulu's 3.7.0 dialog
#    on "sharp", the non-coupling legacy-nocouple console) and the
#    harness checks every dataset's mode and the write counts.
_sdm = "\n".join(function_body("set_digital_mode")[0])
_ram = "\n".join(function_body("_read_acq_mode")[0])
_sca = "\n".join(function_body("set_common_acq")[0])
check("acquisition mode (v0.7.8): read before written -- DIGMOD digital by "
      "enum name (putpar) only when the readback is not digital, DSPFIRM "
      "only when the readback after the DIGMOD write is still not sharp, by "
      "the ladder sharp(standard) then sharp, each name at most once "
      "(failed_forms), every write judged by readback; never insisted on "
      "(digmod_mismatch); called first in set_common_acq -- the one code "
      "path every acquired dataset takes",
      'DIGMOD_NAME  = "digital"' in SRC
      and 'DSPFIRM_NAME_LADDER = ["sharp(standard)", "sharp"]' in SRC
      and 'DSPFIRM_NAME = "sharp"' not in SRC
      and 'DIGMOD_DIGITAL_READBACKS = ("1", "digital")' in SRC
      and 'DSPFIRM_SHARP_READBACKS  = ("0", "sharp", "sharp(standard)")' in SRC
      and 'putpar("DIGMOD", DIGMOD_NAME)' in _sdm
      and 'putpar("DSPFIRM", name)' in _sdm
      and _sdm.count('putpar("DSPFIRM"') == 1
      and _sdm.index("_read_acq_mode()") < _sdm.index('putpar("DIGMOD"')
      and _sdm.index('putpar("DIGMOD"') < _sdm.index('putpar("DSPFIRM"')
      and _sdm.count("_read_acq_mode()") == 3
      and "for name in names:" in _sdm
      and '_form_failed("DIGMOD", "name")' in _sdm
      and '_form_failed("DSPFIRM", name)' in _sdm
      and '_form_has_failed("DIGMOD", "name")' in _sdm
      and '_form_has_failed("DSPFIRM", name)' in _sdm
      and 'PARAM_API["dspfirm_form"] = "coupled"' in _sdm
      and 'PARAM_API["digmod_form"] = "already"' in _sdm
      and 'PARAM_API["digmod_mismatch"] = PARAM_API["digmod_mismatch"] + 1' in _sdm
      and 'PARAM_API["digmod_readback"] = dm' in _ram
      and 'PARAM_API["dspfirm_readback"] = df' in _ram
      and "CONFIRM(" not in _sdm and "SELECT(" not in _sdm
      and _sca.index("set_digital_mode()") < _sca.index('putpar("TD"')
      and SRC.count("    set_digital_mode()\n") == 1)
check("acquisition mode: the WHY is in the file -- Oulu's DIGMOD 3 / DSPFIRM 4 "
      "against Torino's 1 / 0, Bruker's '16 times more data points' and the "
      "DRU memory statement, DE's return to its plain value, the coupling of "
      "DSPFIRM and DIGMOD, the 2026-10-02 hardware confirmation, the "
      "GetEnuOrd[DSPFIRM] dialog and the rule 'decide by readback, never by "
      "the absence of an exception'",
      "16 times more data points" in SRC and "DIGMOD 3" in SRC
      and "memory on the DRU" in SRC and "DE returns to its plain value" in SRC
      and "rectangle selects DIGMOD baseopt" in SRC
      and "2026-10-02" in SRC
      and "GetEnuOrd[DSPFIRM]: enumeration name sharp not found" in SRC
      and "decide by readback, never by the absence of an" in SRC)
check("meta: PARAM_API carries digmod_form / dspfirm_form / digmod_readback / "
      "dspfirm_readback / digmod_mismatch and the schema documents them",
      all(('"%s":' % k) in SRC for k in ("digmod_form", "dspfirm_form",
                                         "digmod_readback",
                                         "dspfirm_readback", "digmod_mismatch"))
      and all(k in schema["properties"]["software"]["properties"]["param_api"]["description"]
              for k in ("digmod_form", "dspfirm_form", "digmod_readback",
                        "dspfirm_readback", "digmod_mismatch", "coupled",
                        "sharp(standard)", "GetEnuOrd[DSPFIRM]")))
check("stub: models DIGMOD / DSPFIRM as enums (name written, ordinal read "
      "back, ts44-strict rejects the names, the documented coupling), Oulu's "
      "3.7.0 of 2026-10-02 (PUTPAR DSPFIRM sharp -> GetEnuOrd dialog, write "
      "dropped, no exception; sharp(standard) accepted) and the non-coupling "
      "legacy-nocouple console; the harness template carries Oulu's baseopt "
      "/ rectangle, checks every dataset's mode and runs legacy-nocouple",
      "_DIGMOD_TO_ORDINAL" in STUB_SRC and "_DSPFIRM_TO_ORDINAL" in STUB_SRC
      and "def _couple_acq_mode" in STUB_SRC
      and 'n in (u"DIGMOD", u"DSPFIRM")' in STUB_SRC
      and "_DSPFIRM_NAMES_TS3" in STUB_SRC and "_DSPFIRM_NAMES_TS44" in STUB_SRC
      and 'u"sharp(standard)"' in STUB_SRC
      and "GetEnuOrd[DSPFIRM]: enumeration name %s not found" in STUB_SRC
      and '"legacy-nocouple"' in STUB_SRC
      and '"DIGMOD": u"baseopt"' in ENTRY_SRC
      and '"DSPFIRM": u"rectangle"' in ENTRY_SRC
      and "acquisition mode[" in ENTRY_SRC
      and '"legacy-nocouple"' in ENTRY_SRC
      and '"DIGMOD:name", "PARMODE:name"' in ENTRY_SRC
      and '"legacy-nocouple desktest"' in SH_SRC)
check("report: the software-test report runs the raw-data content check "
      "(report.json raw_data_check: the shared refusal / rows / all-zeros "
      "flags) and the harness reads it for the legacy-dru-refused bundle",
      "def software_test_raw_data_check" in REPORT_SRC
      and 'report["raw_data_check"] = software_test_raw_data_check(bundle, meta)'
      in REPORT_SRC
      and "def _raw_data_refusal_flags" in REPORT_SRC
      and "def _raw_data_rows_flags" in REPORT_SRC
      and "def _row_probe_flags" in REPORT_SRC
      and REPORT_SRC.count("    _raw_data_rows_flags(bundle, meta, add)\n") == 2
      and 'rep.get("raw_data_check")' in SH_SRC)
check("stub: models the refusing receiver unit -- flavors legacy-dru and "
      "legacy-dru-refused, HARNESS_MOCK_ACQ, the DRUCONTR text, first row "
      "acquired and the rest zeros",
      '"legacy-dru"' in STUB_SRC and '"legacy-dru-refused"' in STUB_SRC
      and "def HARNESS_MOCK_ACQ" in STUB_SRC and "DRUCONTR" in STUB_SRC
      and "DRU_LAN_BPS" in STUB_SRC and "setLength" in STUB_SRC)
check("nutation (v0.8.2): section 8c runs only at the calibrated power -- "
      "set_full_power never dialogs, run_nutation skips with the recorded "
      "reason ('p90 power unknown' / 'nonutation flag'), rga runs on the "
      "1.0 step with RG 1 as the fallback, role 'nutation' is clock-audited, "
      "the packer adds the expnos, 80..95 reserved",
      "def set_full_power(p90_db, db_parname):" in SRC
      and "MSG(" not in "\n".join(function_body("set_full_power")[0])
      and "ask_" not in "\n".join(function_body("run_nutation")[0])
      and 'why = "p90 power unknown"' in SRC
      and 'why = "nonutation flag"' in SRC
      and '{"skipped": True, "why": why}' in SRC
      and "EXP_NUTATION  = range(80, 96)" in SRC
      and "NUTATION_MULT = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, "
          "3.0]" in SRC
      and "NUTATION_D1_S = 20.0" in SRC and "TD_NUTATION   = TD_LADDER" in SRC
      and 'clock_block_begin(expno, "nutation", ocxo_s)' in SRC
      and 'record_experiment(meta, expno, "nutation", t0, now_local(), 1)'
          in SRC
      and "+ nutation_expnos + [EXP_ROW_PROBE, EXP_REF_OPEN]" in SRC
      and "rg = 1.0" in "\n".join(function_body("run_nutation")[0]))
check("nutation (v0.8.2): the stub writes the physics FID for a full-power "
      "zg 1D only (HARNESS_MOCK_ACQ) and models the failing rga "
      "(HARNESS_MOCK_RGA, NameError-guarded in run_rga; flavor "
      "legacy-rgafail); the harness runs that flavor and the nonutation "
      "variant and fits the amplitudes back to the stub's P90_true",
      "def HARNESS_MOCK_RGA" in STUB_SRC and "NUTATION_P90_TRUE_US" in STUB_SRC
      and '"legacy-rgafail"' in STUB_SRC and "_mock_full_power_1d(" in STUB_SRC
      and "HARNESS_MOCK_RGA()" in "\n".join(function_body("run_rga")[0])
      and "except NameError:" in "\n".join(function_body("run_rga")[0])
      and '"legacy-rgafail desktest"' in SH_SRC
      and '"legacy desktest nonutation"' in SH_SRC
      and "NUTATION_FIDS" in ENTRY_SRC and "NUTATION_P90_TRUE_US" in ENTRY_SRC)
_dl = "\n".join(function_body("run_dense_ladder")[0])
check("dense RG ladder (v0.8.2 addendum): section 8d after the four legacy "
      "rungs (unchanged) and before the nutation block -- expnos 300..363 "
      "reserved, two levels per octave from 1 to max_rg plus max_rg/4 and "
      "max_rg as explicit levels, two visits (seeded permutation then its "
      "reverse, seed = the session date, recorded), small-flip rungs exactly "
      "like the legacy ones (role rg_ladder), entries appended with 'visit', "
      "calibration.rg_ladder_dense or the 'sparseladder flag' skipped form, "
      "packer all_expnos and passthrough",
      "EXP_LADDER_DENSE = range(300, 364)" in SRC
      and "DENSE_LADDER_PER_OCTAVE = 2" in SRC and "DENSE_LADDER_VISITS = 2" in SRC
      and "def dense_ladder_levels(max_rg):" in SRC
      and "def seeded_permutation(n, seed):" in SRC
      and 'why = "sparseladder flag"' in _dl
      and '{"expno": expno, "rg": level, "tip_deg": 1.0, "visit": visit}' in _dl
      and 'clock_block_begin(expno, "rg_ladder", ocxo_s)' in _dl
      and 'record_experiment(meta, expno, "rg_ladder", t0, now_local(), 1)' in _dl
      and "set_small_flip(p90_us, p90_db, db_par)" in _dl
      and "set_rg(level)" in _dl and "ask_" not in _dl and "MSG(" not in _dl
      and '"levels": levels,' in _dl and '"seed": seed,' in _dl
      and '"visits": DENSE_LADDER_VISITS,' in _dl
      and "ladder_seed = to_int(dsname[10:18], None)" in SRC
      and SRC.find("dense_expnos = run_dense_ladder(") < SRC.find(
          "nutation_expnos = run_nutation(")
      and "EXP_LADDER + dense_expnos + rdopt_expnos" in SRC
      and '"rg_ladder_dense")' in PACKER_SRC
      and '"legacy desktest sparseladder"' in SH_SRC
      and "rg_ladder_dense" in ENTRY_SRC and "_lcg_permutation" in ENTRY_SRC)
check("harness: runs both DRU flavors, expects expno 17 / role row_probe, "
      "checks calibration.row_probe, the row geometry per block and the "
      "data files' content",
      '"legacy-dru desktest"' in SH_SRC and '"legacy-dru-refused desktest"' in SH_SRC
      and '"row_probe"' in ENTRY_SRC and "row_probe" in ENTRY_SRC
      and "blocks_without_data" in ENTRY_SRC and "DRU-REFUSED" in ENTRY_SRC)
check("report: rows that are all zeros are dropped and counted (n_rows_zero), "
      "a block without a data row is refused, and qa_flags raises the "
      "'raw data all zeros' FAIL; the row probe is compared like the other "
      "pseudo-2D roles",
      "n_rows_zero" in REPORT_SRC and "raw data all zeros" in REPORT_SRC
      and '"row_probe")' in REPORT_SRC)
check("packer: accepts the row_probe role and passes calibration.row_probe "
      "(and rd_optimize) through",
      '"row_probe"' in PACKER_SRC and "row_probe" in PACKER_SRC
      and "rd_optimize" in PACKER_SRC)
with open(os.path.join(REPO, "docs", "TROUBLESHOOTING.md"), encoding="utf-8") as fh:
    _TS = fh.read()
_INST = open(os.path.join(REPO, "topspin", "INSTALL.md"), encoding="utf-8").read()
check("docs: TROUBLESHOOTING has the DRUCONTR entry (evidence stated: first "
      "row acquired, abort mid-second-row, baseopt vs digital confirmed by "
      "the operator's manual check on expno 12 of SPINNOISE_20260930_1201 "
      "on 2026-10-02, d11 insurance, probe safety net), the rga 'acqt0 not "
      "set' entry and the GetEnuOrd[DSPFIRM] entry keyed on the exact dialog "
      "text; INSTALL.md maps expno 17, names DIGMOD and the dialog",
      "DRUCONTR" in _TS and "acqt0 not set" in _TS and "baseopt" in _TS
      and "SPINNOISE_20260930_1201" in _TS and "digmod" in _TS
      and "insurance" in _TS and "safety net" in _TS
      and "2026-10-02" in _TS
      and "GetEnuOrd[DSPFIRM]: enumeration name sharp not found" in _TS
      and "| 17 |" in _INST and "DIGMOD" in _INST
      and "GetEnuOrd[DSPFIRM]" in _INST)


# --------------------------------------------------------------------------
# 7. Report: Bruker reference power and the clock audit (v0.7.9).  Oulu,
# Avance III HD 500, TopSpin 3.7.0, the first complete Bruker sessions
# (2026-10-05/06, script v0.7.8).  (a) TopSpin 3.x/4.x set the channel
# power through PLW (watts) and leave the legacy PL array at its 120 dB
# 'never set' sentinel; the v0.7.8 report read PL first and derived a
# 1.77e-5 degree reference tip (kappa*M0 5.7e4 too large, the exclusion
# 5.7e4 too strong).  (b) TopSpin 3.x's preprocessor inserts 'dccorr'
# into every stored pulse program; the timing parser refused it, every
# usable block kept the script-recorded expectation (AQ from the
# REQUESTED SWH) and +1.06e-3 was declared a conclusive clock offset.
_rep_fn = re.search(r"def bruker_power_level_db\(acq, idx\):.*?\n(?=\n\ndef )",
                    REPORT_SRC, re.S)
_rep_fn = _rep_fn.group(0) if _rep_fn else ""
check("report: Bruker channel power read PLW (watts) -> PLdB -> legacy PL, "
      "the 120 dB sentinel never taken for an attenuation; "
      "analyze_reference_exp uses it and records pl1_source",
      "BRUKER_PL_UNSET_DB = 120.0" in REPORT_SRC
      and _rep_fn.index('_jcamp_array(acq, "PLW")')
      < _rep_fn.index('_jcamp_array(acq, "PLdB")')
      < _rep_fn.index('_jcamp_array(acq, "PL")')
      and "BRUKER_PL_UNSET_DB" in _rep_fn
      and "pl1_db, pl1_src = bruker_power_level_db(acq, 1)" in REPORT_SRC
      and 'res["pl1_source"] = pl1_src' in REPORT_SRC
      and '"power_source":' in REPORT_SRC)
_zero = re.search(r"_PP_ZERO = re\.compile\((.*?)\)\n", REPORT_SRC, re.S)
check("report: the timing parser knows TopSpin 3.x's auto-inserted dccorr "
      "as a zero-duration pre-loop statement",
      _zero is not None and "dccorr" in _zero.group(1))
_m_rep = re.search(r"^PROTOCOL_SWH_HZ\s*=\s*([0-9.]+)", REPORT_SRC, re.M)
_m_scr = re.search(r"^SWH_HZ\s*=\s*([0-9.]+)", SRC, re.M)
check("report: PROTOCOL_SWH_HZ (%s) == the script's SWH_HZ (%s) -- the SW_h "
      "correction of script-recorded clock expectations rests on it"
      % (_m_rep.group(1) if _m_rep else None,
         _m_scr.group(1) if _m_scr else None),
      _m_rep is not None and _m_scr is not None
      and float(_m_rep.group(1)) == float(_m_scr.group(1)))
check("report: clock audit SW_h-corrects unmodelable blocks, gates an "
      "implausible significant offset as 'expectation model incomplete' "
      "(CLOCK_OFFSET_PLAUSIBLE_MAX 1e-5) and lists the per-block excess",
      "def swh_corrected_expectation(bundle, exps_by_no, block):" in REPORT_SRC
      and "CLOCK_OFFSET_PLAUSIBLE_MAX = 1e-5" in REPORT_SRC
      and '"SW_h-corrected"' in REPORT_SRC
      and "expectation model incomplete" in REPORT_SRC
      and "unassessed (expectation model incomplete)" in REPORT_SRC
      and 'out["per_block_excess"]' in REPORT_SRC
      and 'out["model_incomplete"] = bool(significant and implausible)'
      in REPORT_SRC)
_HARN = open(os.path.join(REPO, "testing", "run_jython_harness.sh"),
             encoding="utf-8").read()
check("tests: testing/test_report_bruker_refs.py exists and the harness "
      "runs it",
      os.path.exists(os.path.join(REPO, "testing",
                                  "test_report_bruker_refs.py"))
      and "test_report_bruker_refs.py" in _HARN)
_CI = open(os.path.join(REPO, ".github", "workflows", "ci.yml"),
           encoding="utf-8").read()
check("tests: testing/test_wind_sidereal.py exists (spec Sec. 7 (v)/(vi): "
      "wind-aware halo construction + sidereal-modulation fit) and both "
      "the harness and the CI numpy step run it",
      os.path.exists(os.path.join(REPO, "testing", "test_wind_sidereal.py"))
      and "test_wind_sidereal.py" in _HARN
      and "testing/test_wind_sidereal.py" in _CI)

# 7. NOISE PHASE (v0.8.3): the weekend choice, the bundle-size and disk caps,
# the opt-in split with its deadline guard, the zg-return lag.
def _int_const(name, src=SRC):
    m = re.search(r"^%s\s*=\s*(.+?)\s*(#.*)?$" % name, src, re.M)
    if not m:
        return None
    try:
        return int(eval(m.group(1), {"__builtins__": {}}))
    except Exception:
        return None


_cw = "\n".join(function_body("choose_duration")[0])
_snp = "\n".join(function_body("size_noise_phase")[0])
_m_up = re.search(r"^MULTIPART_MAX_BYTES\s*=\s*(.+?)\s*(#.*)?$", UPLOADER_SRC, re.M)
_up_max = int(eval(_m_up.group(1), {"__builtins__": {}})) if _m_up else None
_blk = _int_const("NOISE_BLOCK_MAX_BYTES")
_ses = _int_const("NOISE_SESSION_MAX_BYTES")
_base = _int_const("EXP_NOISE_MORE_BASE")
_nmax = _int_const("NOISE_BLOCKS_MAX")
check("noise phase (v0.8.3): the duration dialog offers 'Weekend (until "
      "Monday 07:00)' (DURATION_SECS None, resolved by choose_duration "
      "against wall_clock_ms, refused with a MSG outside 1-72 h before "
      "Monday 07:00 or under the sweep, the overnight after three "
      "refusals); main calls choose_duration",
      '"Weekend (until Monday 07:00)"' in SRC
      and re.search(r"^DURATION_SECS\s*=\s*\[1800, 3600, 10800, 36000, "
                    r"None\]", SRC, re.M) is not None
      and "duration = choose_duration()" in SRC
      and "weekend_end_epoch(now_s)" in _cw and "wall_clock_ms()" in _cw
      and "left > WEEKEND_MAX_S" in _cw and "left < WEEKEND_MIN_S" in _cw
      and "if SWEEP:" in _cw and "MSG(" in _cw
      and "DURATION_OVERNIGHT" in _cw)
check("noise phase (v0.8.3): size caps -- raw noise <= NOISE_SESSION_MAX_BYTES "
      "(%r) with half of it under the uploader's MULTIPART_MAX_BYTES (%r): "
      "pulse-free rows zip to ~44%%; the disk shortens only a weekend, a "
      "fixed duration gets disk_short" % (_ses, _up_max),
      _ses is not None and _up_max is not None and _ses * 0.5 < _up_max
      and "if weekend:" in _snp and "disk_short = 1" in _snp
      and 'capped_by = "bundle_size"' in _snp
      and 'capped_by = "disk_space"' in _snp)
check("noise phase (v0.8.3): splitnoise is OFF by default (SPLITNOISE = 0, "
      "argv 'splitnoise'); blocks of NOISE_BLOCK_MAX_BYTES (%r) < 2 GiB at "
      "EXP_NOISE_MORE_BASE (%r) .. +%r, clear of the dense ladder (300..363) "
      "and the nutation block (80..95)" % (_blk, _base, _nmax),
      re.search(r"^SPLITNOISE = 0\b", SRC, re.M) is not None
      and '"splitnoise", "--splitnoise", "--split-noise"' in SRC
      and _blk is not None and _blk < (1 << 31)
      and _base is not None and _nmax is not None
      and _base > 363 and _base + _nmax <= 500)
check("noise phase (v0.8.3): run_noise_phase is UNATTENDED (no dialog), "
      "rga once on block 1 and that RG for every block, the deadline guard "
      "before every later block, the zg-return lag on each block and its "
      "clock-audit entry, meta.noise_plan recorded",
      not [d for d in ("CONFIRM(", "MSG(", "SELECT(", "INPUT_DIALOG(",
                       "ask_select")
           if d in _rnp]
      and _rnp.count("run_rga()") == 1 and "set_rg(noise_rg)" in _rnp
      and "if fit < NOISE_MIN_BLOCK_ROWS:" in _rnp
      and 'plan["stopped_early"] = (' in _rnp
      and "lag, lag_basis = zg_return_lag_s(ds_path(cd), t_ms, cb)" in _rnp
      and 'cb["zg_return_lag_s"] = lag' in _rnp
      and 'meta["noise_plan"] = plan' in _rnp
      and 'acquire_noise_block(meta, expno, "noise", what' in _rnp)
check("noise phase (v0.8.3): schema documents noise_plan and "
      "clock_audit.blocks[].zg_return_lag_s; the report emits "
      "science.noise_plan only when meta has one; docs: PROTOCOL (weekend), "
      "INSTALL (expnos 400-499), TROUBLESHOOTING (late zg, weekend refused); "
      "the harness runs the weekend / latezg variants and "
      "test_split_noise_report.py, which CI runs too",
      "noise_plan" in schema.get("properties", {})
      and "zg_return_lag_s" in schema["properties"]["clock_audit"][
          "properties"]["blocks"]["items"]["properties"]
      and "def noise_plan_section(meta, bundle=None)" in REPORT_SRC
      and "if noise_plan is not None:" in REPORT_SRC
      and "**weekend** (v0.8.3)" in open(os.path.join(
          REPO, "PROTOCOL.md"), encoding="utf-8").read()
      and "| 400–499 |" in _INST
      and "TopSpin only reported it\ncomplete when you came in" in _TS
      and "**The weekend choice says it \"cannot run now\".**" in _TS
      and '"legacy desktest weekend"' in _HARN
      and '"legacy desktest splitnoise latezg"' in _HARN
      and "test_split_noise_report.py" in _HARN
      and "testing/test_split_noise_report.py" in _CI)
# Ticket 20261113 (Oulu 400, TopSpin 3.2): acqus DATE there is stamped about
# one row after zg STARTS and there is no DATE_START, so "now - DATE" is the
# block's own length (1687 s recorded, a false late-return WARNING).
_zrl = "\n".join(function_body("zg_return_lag_s")[0])
_np_props = schema.get("properties", {}).get("noise_plan", {})
check("zg-return lag (ticket 20261113, TopSpin 3.2): now - acqus DATE only "
      "where acqus has DATE_START (basis acqus_date), else the clock-audit "
      "wall time less ocxo_expected_s (basis wall_less_ocxo), the basis "
      "recorded on the block; the report re-derives a 0.8.3 bundle's lag "
      "(_ts32_lag_fix) and keeps late_returns_recorded; schema, "
      "TROUBLESHOOTING and the harness (ts32date, with and without latezg) "
      "carry it",
      '_acqus_scalar(expno_dir, "DATE_START", None) is not None' in _zrl
      and 'basis = "acqus_date"' in _zrl
      and 'basis = "wall_less_ocxo"' in _zrl
      and 'cb.get("ocxo_expected_s")' in _zrl
      and 'rec["zg_return_lag_basis"] = lag_basis' in _rnp
      and "def _ts32_lag_fix(meta, bundle, blocks)" in REPORT_SRC
      and 'out["late_returns_recorded"] = plan.get("late_returns")'
      in REPORT_SRC
      and "zg_return_lag_basis" in _np_props.get("description", "")
      and "wall_less_ocxo" in _np_props.get("description", "")
      and "blocks[].zg_return_lag_basis`" in _TS.replace("\n", " ")
      and "stamps `DATE` about one row after zg starts" in _TS.replace(
          "\n", " ")
      and '"legacy desktest ts32date"' in _HARN
      and '"legacy desktest latezg ts32date"' in _HARN)


# Ticket 20261118 (Oulu 500, first complete live sweep): no WR() of a
# dataset onto itself, and a signed, re-calibrated FIELD fallback.
_oe = SRC[SRC.index("def open_expno("):SRC.index("def open_expno(") + 3000]
check("ticket 20261118: open_expno never WR()s the current dataset onto "
      "itself; the FIELD fallback's Hz per unit is signed, quoted in whole "
      "units from the baseline value and re-calibrated from a measured "
      "step; the stub models the wrpa window; TROUBLESHOOTING carries both",
      "if dataset_is_current(name, expno):" in _oe
      and _oe.index("if dataset_is_current(name, expno):")
      < _oe.index('WR(target, "y")')
      and "SWEEP_FU_HZ_EST = -7.1" in SRC
      and "def sweep_field_calibrate(target_hz, measured_hz, fu_hz):" in SRC
      and "fu_new = sweep_field_calibrate(target, measured, fu)" in SRC
      and 'sweep["field_fallback"]["hz_per_unit"] = fu' in SRC
      and "target / fu_est" not in SRC
      and 'LOG.append(("WR_IDENTICAL", _u(dst)))' in STUB_SRC
      and "def _ticket_20261118_checks(check, script_globals):" in ENTRY_SRC
      and "source and target identical" in _TS
      and "-7.09 Hz per unit" in _TS.replace("\n", " "))


# v0.8.6: no noise file above the single-file ceiling (Torino's "Reading
# off file limits"), and a plain stop on a data directory that cannot be
# written (Oulu 400, "Read-only file system").
_rnp6 = SRC[SRC.index("def run_noise_phase("):
            SRC.index("def run_noise_phase(") + 9000]
_f1td = SRC[SRC.index('stop_if_unwritable("setting the number of rows (F1 TD)")'):
            SRC.index('stop_if_unwritable("setting the number of rows (F1 TD)")')
            + 200]
check("v0.8.6: the noise phase is split by the script itself when one file "
      "would exceed NOISE_SINGLE_MAX_BYTES (1 GiB), 'splitnoise' and "
      "'singlenoise' override, the plan records the basis; a failed write "
      "meets stop_if_unwritable before the F1 TD and PARMODE dialogs, in "
      "open_expno and around the noise block; schema, TROUBLESHOOTING, "
      "INSTALL and the harness (weekend autosplit, with and without "
      "singlenoise) carry it",
      "NOISE_SINGLE_MAX_BYTES = 1 << 30 " in SRC
      and "def noise_split_decision(single_bytes, single_max, force_split,"
      in SRC
      and "single_bytes, single_max, SPLITNOISE, SINGLENOISE)" in _rnp6
      and '"split_basis": split_basis,' in _rnp6
      and "SINGLENOISE = 1" in SRC
      and "def stop_if_unwritable(what, path=None):" in SRC
      and 'CONFIRM("spin_noise_run: set F1 TD (number of rows)"' in _f1td
      and 'stop_if_unwritable("switching the dataset to %s" % label)' in SRC
      and 'stop_if_unwritable("starting the %s" % what, expno_dir)' in SRC
      and 'stop_if_unwritable("writing the %s" % what, expno_dir)' in SRC
      and 'stop_if_unwritable("creating dataset %s/%s" % (name, expno),'
      in SRC
      and "split_basis" in _np_props.get("description", "")
      and "Reading off file limits" in _TS
      and "Read-only file system" in _TS
      and "singlenoise" in io.open(
          os.path.join(REPO, "topspin", "INSTALL.md"),
          encoding="utf-8").read()
      and '"ts44 desktest weekend autosplit"' in _HARN
      and '"legacy desktest singlenoise weekend autosplit"' in _HARN
      and "def _v086_checks(check, script_globals, _mo, sweep_on," in ENTRY_SRC
      and 'if plan.get("split_basis") == "auto_file_above_limit"' in REPORT_SRC)


# Data policy v1.1: uploading is the agreement, so the version the software
# names must be the version of DATA_POLICY.md.
with open(os.path.join(REPO, "DATA_POLICY.md"), "r", encoding="utf-8") as fh:
    _DP = fh.read()
_dpv = re.search(r"^Version (\d+\.\d+), ", _DP, re.MULTILINE)
with open(UPLOADER_PATH, "r", encoding="utf-8") as fh:
    _UP6 = fh.read()
check("data policy: DATA_POLICY.md's version is the one the acquisition "
      "script's greeting and the uploader's notice name, the bundle records "
      "it (meta data_policy), and the policy says uploading is the agreement",
      _dpv is not None
      and ('DATA_POLICY_VERSION = "%s"' % _dpv.group(1)) in SRC
      and ('DATA_POLICY_VERSION = "%s"' % _dpv.group(1)) in _UP6
      and '"data_policy": {"version_shown": DATA_POLICY_VERSION,' in SRC
      and "print(DATA_POLICY_NOTICE)" in _UP6
      and "uploading a\nbundle means the facility agrees" in _DP
      and "data_policy" in schema.get("properties", {}))


# --------------------------------------------------------------------------
# Magritek Prospa macros (bench session 2026-12-07, Spinsolve 80 Ultra,
# SpinsolveExpert 2.02.19): a macro saved with Unix line endings is read
# as one long line -- selecting it from the menu does nothing and the
# command line reports "Procedure 'interface' not found". Every .mac under
# vendors/magritek must therefore be pure ASCII with CRLF line endings
# throughout (.gitattributes pins eol=crlf for the checkout), and every
# procedure( must be closed by an endproc(.
# --------------------------------------------------------------------------
import glob as _glob

_MAC_FILES = sorted(_glob.glob(os.path.join(REPO, "vendors", "magritek",
                                            "*.mac")))
check("magritek: at least one Prospa macro under vendors/magritek/*.mac",
      len(_MAC_FILES) >= 1)
for _mac in _MAC_FILES:
    _rel = os.path.relpath(_mac, REPO)
    with open(_mac, "rb") as fh:
        _mb = fh.read()
    _bad = [i for i, b in enumerate(_mb) if b >= 128]
    check("magritek: %s is pure ASCII" % _rel, not _bad,
          "first non-ASCII byte at offset %s" % (_bad[0] if _bad else ""))
    _bare_lf = len(re.findall(br"(?<!\r)\n", _mb))
    _bare_cr = len(re.findall(br"\r(?!\n)", _mb))
    check("magritek: %s has CRLF line endings throughout (Prospa reads a "
          "Unix-ending macro as one line) and ends with one" % _rel,
          _bare_lf == 0 and _bare_cr == 0 and _mb.endswith(b"\r\n"),
          "%d bare LF, %d bare CR" % (_bare_lf, _bare_cr))
    _mt = _mb.decode("ascii", "replace")
    _n_proc = len(re.findall(r"^[ \t]*procedure\(", _mt, re.MULTILINE))
    _n_end = len(re.findall(r"^[ \t]*endproc\(", _mt, re.MULTILINE))
    check("magritek: %s closes every procedure( with an endproc("
          % _rel, _n_proc >= 1 and _n_proc == _n_end,
          "%d procedure( vs %d endproc(" % (_n_proc, _n_end))
with open(os.path.join(REPO, ".gitattributes"), "r", encoding="utf-8") as fh:
    _GA = fh.read()
check("magritek: .gitattributes pins vendors/magritek/*.mac to CRLF",
      re.search(r"^vendors/magritek/\*\.mac\s+text\s+eol=crlf\s*$", _GA,
                re.MULTILINE) is not None)


# --------------------------------------------------------------------------
print("")
if FAILURES:
    print("%d CHECK(S) FAILED" % len(FAILURES))
    sys.exit(1)
print("ALL CHECKS PASSED")
sys.exit(0)
