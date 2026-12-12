"""Fail-closed guards for the foul-predictor study (`foul-predictor-v1`).

Three guards, all owner rules from 2026-12-11:

1. Legacy outcome artifacts. Foul-study code must never open the old outcome
   files: root ``wmi_*.csv``, anything under ``site-data/``,
   ``research/hypotheses_2026_09_12/cdnnba_*_games.csv``, and the L2M
   ``box.csv`` (never for crews; it also holds scores and crews) and
   ``attendance.csv``. The one exception (Stage 2, 2026-12-11) is
   ``allow_l2m_attendance``: only ``foul_crowd.read_attendance`` may use it, it
   verifies the file's sha256 against the source manifest, and it returns only
   the id/date/home/away/attendance columns (``L2M_ATTENDANCE_COLUMNS``). Plain
   opens of those files stay refused, inside its ``with`` block too.
   ``install()`` wraps ``builtins.open``/``io.open``/``_io.open``, ``os.open``,
   ``io.FileIO``/``_io.FileIO``, ``tarfile``'s captured ``bltn_open``,
   ``pathlib.Path.open``/``read_text``/``read_bytes`` and the pandas readers so
   that any such path raises ``LegacyOutcomeAccess``. Matching is by file name
   anywhere (so a copy or symlink is also refused) and by any ``site-data``
   path component, case-insensitively. Every refusal is also recorded in
   ``violations()`` so a caller that swallows the exception is still caught.
   Every ``foul_*`` module with a ``main()`` calls ``install()`` first, and
   every process pool is built with ``initializer=install`` and runs its tasks
   through ``call_guarded`` (macOS starts workers with ``spawn``, so a worker
   does not inherit the parent's guard); a refusal in a worker, even a
   swallowed one, fails the task in the parent.

2. Outcome lock. ``assert_no_protected_summary`` refuses to summarize outcomes
   when protected seasons are present (phase 1: 2022-23 to 2025-26; phase 2:
   2024-25 and 2025-26, from ``foul_archives``). Unknown seasons fail closed.
   Stage 2 extends this helper; it does not replace it: ``foul_lock`` derives
   the phase in force from git and stores every outcome-bearing table one
   season per file: targets as ``targets/<season>.pkl`` and the feature, state,
   tally, crowd and event-history tables as ``locked/<table>/<season>[.<part>].pkl``
   or ``.npz`` (they reproduce the targets or hold foul counts, foul-based rates
   or scores). The guard refuses all of those files (``is_target_file``) except
   inside ``allow_target_files``, which only ``foul_lock`` may use, so they are
   read only through ``foul_lock``'s season-checked loaders. The guard sees opens,
   not ``stat``: ``foul_lock`` pads every such file to a size fixed by its row
   count, so ``ls -l`` reveals no outcome either.
   Stage 1's cohort tables hold every season's targets and foul counts
   (``outcome``, ``defense_counted_fouls``, ``counted_foul_events``, team-foul
   states): ``rows.selected.jsonl``, ``rows_<archive>.jsonl``,
   ``team_foul_states.jsonl`` and the cohort's per-archive parts
   (``COHORT_OUTCOME_PATTERNS``). They are refused by name anywhere (Stage 2 second
   review, 2026-12-11) except inside ``allow_cohort_files`` (only ``foul_lock`` may
   use it: hashes, identity fields, or full rows for the registered builders) and
   for the Stage 1 functions in ``COHORT_FILE_USERS``, recognised on the call stack
   because editing them would change the Stage 1 receipts' module hashes; they
   write these files or keep only identity fields and hashes. Superseded Stage 2
   runs (``SUPERSEDED_STAGE2_RUNS``, relative to the repository root) are refused
   whole: their receipts, reports and logs hold per-season file sizes, protected
   L2M counts, pooled rates or outcome-dependent missingness, and the unpadded
   locked files keep a per-season size channel until the owner deletes them.
   Copies of Stage 2 outputs outside the bound runs (amendment foul-predictor-v1.1,
   2026-12-12; ``stage2_artifact_kind``) are refused anywhere under the repository:
   every outcome-bearing file a Stage 2 build writes, matched by name and context
   (``STAGE2_ARTIFACT_PATTERNS``; ``receipt.json`` only in a Stage 2 run directory,
   ``result.json`` only in a ``dev_sanity`` directory; Stage 2 build logs), except in
   the bound runs and their six console logs, the committed Stage 2 report, the
   bound Stage 1 outputs, a prospective Stage 2 build, and the ``output`` directory
   a registered builder (``STAGE2_BUILDERS``, on the call stack) is writing.

3. Forbidden predictors. ``assert_no_forbidden_predictors`` refuses a feature set
   that contains the target or a whole-game quantity derived from recorded calls
   (play-by-play ``officialId`` appears only on events an official called), or a
   source/missingness flag whose meaning differs by source. Any column whose name
   has a ``pbp`` word (``*_pbp``, ``crew_pbp*``, ``n_pbp_*``) is refused too,
   unless the caller opts into the play-by-play crew sensitivity analysis
   (``allow_pbp_sensitivity=True``; the exact names above stay refused). Every
   design-matrix builder calls it.
"""

from __future__ import annotations

import _io
import builtins
import contextvars
import fnmatch
import functools
import hashlib
import io
import json
import os
import pathlib
import re
import sys
import tarfile
from collections.abc import Iterable, Mapping

from whistle_research import foul_archives

# Legacy outcome files; L2M box scores (never a crew source); L2M attendance (only via
# ``allow_l2m_attendance``).
FORBIDDEN_NAME_PATTERNS = ("wmi_*.csv*", "cdnnba_*_games.csv*", "box.csv*", "attendance.csv*")
FORBIDDEN_DIR = "site-data"
# The only columns ``allow_l2m_attendance`` returns, per file (never scores, crews or box stats).
L2M_ATTENDANCE_COLUMNS = {
    "box.csv": ("GAME_ID", "date", "home", "away", "ATTENDANCE"),
    "attendance.csv": ("bkref_id", "date", "home", "away", "attendance"),
}
# Per-season outcome files written by ``foul_lock.write_targets``.
TARGET_DIR_NAME = "targets"
_TARGET_FILE = re.compile(r"^\d{4}-\d{2}\.pkl$")
# Outcome-bearing tables of the pre-review Stage 2 runs (one file for every season, unguarded by name): the
# feature/state tables reproduce the targets. Refused by name anywhere, with no allowance, until deleted.
SUPERSEDED_STAGE2_PATTERNS = ("features.pkl", "state.pkl", "player_game.pkl", "team_game.pkl", "game.pkl",
                              "crowd.pkl", "events_cdnnba_*.npz", "*.targets_raw.pkl")
# Per-season outcome-bearing tables written by ``foul_lock.write_locked_*``: ``locked/<table>/<file>``.
LOCKED_DIR_NAME = "locked"
_LOCKED_FILE = re.compile(r"^\d{4}-\d{2}(\.[A-Za-z0-9_-]+)?\.(pkl|npz)$")
# Stage 1 cohort tables holding every season's targets and foul counts (``outcome``, ``defense_counted_fouls``,
# ``counted_foul_events``, team-foul states), and the cohort's per-archive parts. Refused by name anywhere
# except inside ``allow_cohort_files`` (``foul_lock`` only) and for ``COHORT_FILE_USERS``.
COHORT_OUTCOME_PATTERNS = ("rows.selected.jsonl", "rows_*.jsonl", "team_foul_states.jsonl", "*.selected.jsonl",
                           "*.states.jsonl")
# Stage 1 functions (file, function) that write the cohort files or keep only identity fields and hashes. They
# cannot be edited without changing the Stage 1 receipts' module hashes, so an open is allowed while one of
# them is on the call stack. Their callers get no outcome value back.
COHORT_FILE_USERS = (("foul_cohort.py", "process_archive"), ("foul_cohort.py", "_merge_selected"),
                     ("foul_stage1.py", "read_selected"), ("foul_stage1.py", "_sha"))
# Superseded Stage 2 runs (relative to the repository root), refused whole until the owner deletes them: their
# receipts, reports and logs hold per-season file sizes, protected-season L2M counts, a pooled L2M agreement
# rate, outcome-dependent missingness and event positions (``index.npz``), and their locked files are unpadded.
# The ``features_v3``/``report_v3``/``dev_sanity_v3`` runs are superseded by the ``_v4`` runs (Stage 3,
# 2026-12-11: the owner's crew rule and recent_foul in the history group), and those by the ``_v5`` runs (Stage 3
# review, 2026-12-11: ``report_v4``'s lineup audit gives the protected playoffs' known-lineup foul counts back by
# integer search; ``features_v5`` is the same ``foul-features-v4`` table, rebuilt so its receipt and data dictionary
# match the reviewed modules); they are refused so no model is fitted on an old table. ``state_v3``,
# ``sequences_v3`` and ``crowd_v3`` stay authoritative.
SUPERSEDED_STAGE2_RUNS = tuple(f"output/foul-study/stage2/{name}" for name in (
    "state", "features", "sequences", "sequences_v1", "crowd", "crowd_v1", "dev_sanity", "state_v2", "features_v2",
    "sequences_v2", "crowd_v2", "report_v2", "dev_sanity_v2", "state.console.log", "features.console.log",
    "sequences.console.log", "crowd.console.log", "dev_sanity.console.log", "report.console.log",
    "state_v2.console.log", "features_v2.console.log", "sequences_v2.console.log", "crowd_v2.console.log",
    "report_v2.console.log", "dev_sanity_v2.console.log", "features_v3", "report_v3", "dev_sanity_v3",
    "features_v3.console.log", "report_v3.console.log", "dev_sanity_v3.console.log", "features_v4", "report_v4",
    "dev_sanity_v4", "features_v4.console.log", "report_v4.console.log", "dev_sanity_v4.console.log"))
# The authoritative Stage 2 runs (named in refusals).
CURRENT_STAGE2_RUNS = ("state_v3", "sequences_v3", "crowd_v3", "features_v5", "report_v5", "dev_sanity_v5")
# --- Copies of Stage 2 outputs (amendment foul-predictor-v1.1, 2026-12-12) ---
# Development copies of full Stage 2 runs (every season, the test seasons' targets, locked tables, lineups and the
# sequence index included) were found under output/foul-study/stage4dev and removed; the guard refused their target
# and locked files by name but not their lineups.pkl, index.npz, receipts or build logs. Every outcome-bearing file a
# Stage 2 build writes is now refused anywhere under the repository (``STAGE2_COPY_EXEMPT_DIRS`` aside) outside the
# allowed places below. Matching is by name and context, so Stage 4 outputs (model directories with their own
# receipt.json and manifest.json, runner and replay results, freeze files) are never refused by this rule.
STAGE2_RUN_DIR = "output/foul-study/stage2"
# Names only Stage 2 builds write: the sequence index (event positions of every season), the pre-review lineup table,
# state tables, the crowd receipt (protected-season L2M counts, pooled agreement rate) and the Stage 2 report (lineup
# audit rates whose denominators count fouls, outcome-dependent missingness).
STAGE2_ARTIFACT_PATTERNS = ("index.npz", "lineups.pkl", "state*.pkl", "crowd_report.json", "alignment.json",
                            "lineup_audit.csv", "feature_coverage.csv")
# Entries that make a directory a Stage 2 run (or a copy of one): foul_lock's stores, the names above and the
# outcome-free vocabulary.json (sequences) and data_dictionary.json (features), which are markers only.
STAGE2_RUN_MARKERS = (TARGET_DIR_NAME, LOCKED_DIR_NAME, "index.npz", "lineups.pkl", "crowd_report.json",
                      "alignment.json", "lineup_audit.csv", "feature_coverage.csv", "vocabulary.json",
                      "data_dictionary.json")
# Generic names refused only in context: a Stage 2 receipt (state, features, sequences: per-season coverage, lineup
# audit rates, event counts) is a receipt.json in a Stage 2 run directory; a Stage 2 sanity result is a result.json
# in a dev_sanity[_<suffix>] directory.
STAGE2_RECEIPT_NAME = "receipt.json"
STAGE2_SANITY_RESULT = "result.json"
_STAGE2_SANITY_DIR = re.compile(r"^dev_sanity([_.].*)?$")
# Stage 2 build logs (builder stdout for every season): ``<run>.console.log`` and ``s<N>_<run>.log`` where <run>
# names a Stage 2 run (state, features, sequences, crowd, dev_sanity, report, with any ``_``/``.`` suffix, or
# stage2*), and the bare ``<builder>[_v<N>].log``. Stage 1 and Stage 4 also write report*.console.log, so a report log
# is a Stage 2 log only beside a Stage 2 run directory (its own <run>/ or any other) or another Stage 2 build log.
_STAGE2_LOG = re.compile(r"^(?:s\d+_(?P<step>.+)\.log|(?P<run>.+)\.console\.log"
                         r"|(?P<bare>(?:state|features|sequences|crowd|dev_sanity)(?:_v\d+)?)\.log)$")
_STAGE2_LOG_RUN = re.compile(r"^(?:(?P<builder>state|features|sequences|crowd|dev_sanity|report)(?:[_.].*)?|stage2.*)$")
# Allowed places (relative to the repository root): the bound runs and their six console logs (beside them), the
# committed Stage 2 report (foul_spec.STAGE2_DIR) and the bound Stage 1 outputs the loaders and builders read
# (foul_stage1.METADATA_DIR and COHORT_DIR, foul_spec.STAGE1_DIR); all checked by foul_spec.
STAGE2_REPORT_DIR = "research/foul_predictors_2026_12_11/stage2"
STAGE1_BOUND_DIRS = ("output/foul-study/stage1/metadata_v2", "output/foul-study/stage1/cohort_v8_r2",
                     "research/foul_sources_2026_12_11")
STAGE2_ALLOWED_DIRS = (*(f"{STAGE2_RUN_DIR}/{name}" for name in CURRENT_STAGE2_RUNS), STAGE2_REPORT_DIR,
                       *STAGE1_BOUND_DIRS)
STAGE2_ALLOWED_FILES = tuple(f"{STAGE2_RUN_DIR}/{name}.console.log" for name in CURRENT_STAGE2_RUNS)
# Prospective Stage 2 builds (foul-predictor-v1.1), located as foul_prospective.verify_stage2_manifest locates them:
# the nearest directory above the file holding foul_prospective.BUILD_FILE, the file inside one of its STAGE2_DIRS; the
# record must be a regular file of the build schema, season and registry directory (checked against foul_prospective by
# foul_spec). foul_lock still reads 2026-27 only from a build that foul_prospective.verify_stage2 accepts.
PROSPECTIVE_BUILD_FILE = "prospective_build.json"
PROSPECTIVE_BUILD_SCHEMA = "foul-prospective-build-v1"
PROSPECTIVE_REGISTRY_DIR = "research/foul_prospective_2026_27"
PROSPECTIVE_STAGE2_DIRS = ("state", "sequences", "features")
# Registered builders (file, function): while one is on the call stack, Stage 2 files under the ``output`` directory
# it is writing (its own new run; every one takes an ``output`` argument, checked by foul_spec) may be opened.
STAGE2_BUILDERS = (("foul_state.py", "run"), ("foul_sequences.py", "run"), ("foul_features.py", "run"),
                   ("foul_crowd.py", "run"), ("foul_stage2.py", "report"), ("foul_stage2.py", "dev_sanity"),
                   ("foul_prospective.py", "build_stage2"))
STAGE2_BUILDER_OUTPUT_ARG = "output"
# Tool-managed trees the rule never inspects (never study output).
STAGE2_COPY_EXEMPT_DIRS = (".git", ".venv")
_HERE = pathlib.Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parents[1]
_SUPERSEDED_RUN_PATHS = tuple(os.path.realpath(_REPO_ROOT / rel) for rel in SUPERSEDED_STAGE2_RUNS)
_COHORT_USERS = frozenset((str(_HERE / name), function) for name, function in COHORT_FILE_USERS)
_STAGE2_BUILDER_CODES = frozenset((str(_HERE / name), function) for name, function in STAGE2_BUILDERS)
_L2M_READER = (_HERE / "foul_crowd.py", "read_attendance")
_TARGET_OWNER = _HERE / "foul_lock.py"
# Real paths the current context may open despite the rules above (set only inside the
# narrowly scoped allowances below, never by callers).
_allowed_paths: contextvars.ContextVar[frozenset] = contextvars.ContextVar("foul_guard_allowed", default=frozenset())
_PANDAS_READERS = ("read_csv", "read_table", "read_json", "read_parquet", "read_excel", "read_pickle")
_SEASON = re.compile(r"^\d{4}-\d{2}$")


# Never model features (Stage 1, 2026-12-11). `crew_known` and `crew_source` may only mark the
# crew feature missing; `crew_pbp`/`n_pbp_officials` are whole-game sets of officials who made a
# recorded call and are kept out of the committed metadata altogether.
FORBIDDEN_PREDICTORS = frozenset({
    "outcome", "foul_drawn_ids", "crew_pbp", "n_pbp_officials", "crew_pbp_everywhere",
    "crew_known", "crew_source",
})
# Any column named with a ``pbp`` word is a play-by-play (call-derived) crew quantity: refused unless
# the caller opts into the crew sensitivity analysis (Stage 2 review, 2026-12-11).
_PBP_WORD = re.compile(r"(^|_)pbp(_|$)")


class ForbiddenPredictor(ValueError):
    """A feature set contains a target or a quantity not available at possession start."""


class LegacyOutcomeAccess(PermissionError):
    """A foul-study module tried to open a legacy outcome artifact."""


class ProtectedOutcomeSummary(PermissionError):
    """An outcome summary was requested for a season under the outcome lock."""


class TargetFileAccess(LegacyOutcomeAccess):
    """Code other than ``foul_lock`` tried to open a per-season target file."""


class CohortFileAccess(TargetFileAccess):
    """Code outside ``foul_lock`` and the registered Stage 1 functions tried to open a Stage 1 cohort outcome file."""


class Stage2CopyAccess(TargetFileAccess):
    """Something tried to open a Stage 2 output under the repository outside the bound runs and allowed places."""


_state: dict = {"originals": None, "violations": []}


def is_forbidden(path) -> bool:
    """True if ``path`` names a legacy outcome artifact (or resolves to one)."""
    if isinstance(path, int):
        return False
    try:
        text = os.fsdecode(os.fspath(path))
    except TypeError:
        return False
    candidates = {text, os.path.realpath(text)}
    for candidate in candidates:
        parts = [p.lower() for p in pathlib.PurePath(candidate).parts]
        if FORBIDDEN_DIR in parts:
            return True
        if parts and any(fnmatch.fnmatchcase(parts[-1], pat) for pat in FORBIDDEN_NAME_PATTERNS):
            return True
    return False


def is_target_file(path) -> bool:
    """True if ``path`` names (or resolves to) a locked outcome-bearing file.

    That is a ``targets/<season>.pkl`` target file or a ``locked/<table>/<season>[.<part>].pkl|.npz``
    table file (``foul_lock``'s stores; their ``manifest.json`` holds hashes and row counts only).
    """
    if isinstance(path, int):
        return False
    try:
        text = os.fsdecode(os.fspath(path))
    except TypeError:
        return False
    for candidate in {text, os.path.realpath(text)}:
        pure = pathlib.PurePath(candidate)
        if pure.parent.name.lower() == TARGET_DIR_NAME and _TARGET_FILE.match(pure.name):
            return True
        if pure.parent.parent.name.lower() == LOCKED_DIR_NAME and _LOCKED_FILE.match(pure.name):
            return True
    return False


is_locked_file = is_target_file


def is_superseded_outcome_file(path) -> bool:
    """True if ``path`` names (or resolves to) a pre-review Stage 2 outcome-bearing table (all seasons in one file)."""
    if isinstance(path, int):
        return False
    try:
        text = os.fsdecode(os.fspath(path))
    except TypeError:
        return False
    for candidate in {text, os.path.realpath(text)}:
        name = pathlib.PurePath(candidate).name.lower()
        if any(fnmatch.fnmatchcase(name, pat) for pat in SUPERSEDED_STAGE2_PATTERNS):
            return True
    return False


def is_cohort_outcome_file(path) -> bool:
    """True if ``path`` names (or resolves to) a Stage 1 cohort table holding targets or foul counts."""
    if isinstance(path, int):
        return False
    try:
        text = os.fsdecode(os.fspath(path))
    except TypeError:
        return False
    for candidate in {text, os.path.realpath(text)}:
        name = pathlib.PurePath(candidate).name.lower()
        if any(fnmatch.fnmatchcase(name, pat) for pat in COHORT_OUTCOME_PATTERNS):
            return True
    return False


def is_superseded_run_file(path) -> bool:
    """True if ``path`` (resolved) lies in, or is, a superseded Stage 2 run (``SUPERSEDED_STAGE2_RUNS``)."""
    if isinstance(path, int):
        return False
    try:
        real = os.path.realpath(os.fsdecode(os.fspath(path)))
    except TypeError:
        return False
    return any(real == run or real.startswith(run + os.sep) for run in _SUPERSEDED_RUN_PATHS)


@functools.lru_cache(maxsize=512)
def _real_code_file(filename: str) -> str:
    try:
        return os.path.realpath(filename)
    except (OSError, ValueError):
        return ""


def _cohort_user_on_stack() -> bool:
    """True if a ``COHORT_FILE_USERS`` function is on the current call stack."""
    frame = sys._getframe(1)
    while frame is not None:
        code = frame.f_code
        if (_real_code_file(code.co_filename), code.co_name) in _COHORT_USERS:
            return True
        frame = frame.f_back
    return False


def _real(path) -> str:
    return os.path.realpath(os.fsdecode(os.fspath(path)))


def _is_allowed(path) -> bool:
    allowed = _allowed_paths.get()
    return bool(allowed) and _real(path) in allowed


# --- Copies of Stage 2 outputs (foul-predictor-v1.1, 2026-12-12) ----------------------------------------------

def _path_text(path) -> str | None:
    if isinstance(path, int):
        return None
    try:
        return os.fsdecode(os.fspath(path))
    except TypeError:
        return None


def _repo_rel(candidate: str) -> str | None:
    """``candidate`` (absolute) relative to the repository root as a POSIX path; None outside it."""
    root = os.path.realpath(_REPO_ROOT)
    if not candidate.startswith(root + os.sep):
        return None
    return candidate[len(root) + 1:].replace(os.sep, "/")


def _under(rel: str, prefix: str) -> bool:
    return rel == prefix or rel.startswith(prefix + "/")


def _is_stage2_run_dir(directory: str) -> bool:
    """True if ``directory`` holds a Stage 2 run marker (``STAGE2_RUN_MARKERS``; ``lstat`` only, nothing opened)."""
    return any(os.path.lexists(os.path.join(directory, marker)) for marker in STAGE2_RUN_MARKERS)


def _stage2_log_run(name: str) -> re.Match | None:
    """The Stage 2 run a build-log file ``name`` (lower case) names, as a ``_STAGE2_LOG_RUN`` match, else None."""
    match = _STAGE2_LOG.match(name)
    return _STAGE2_LOG_RUN.match(match.group("step") or match.group("run") or match.group("bare")) if match else None


def _beside_stage2_run(directory: str) -> bool:
    """True if ``directory`` holds a Stage 2 run directory or an unambiguous (non-report) Stage 2 build log."""
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return False
    for entry in entries:
        name = entry.name.lower()
        run = _stage2_log_run(name)
        if run is not None and run.group("builder") != "report":
            return True
        try:
            if entry.is_dir(follow_symlinks=False) and _is_stage2_run_dir(entry.path):
                return True
        except OSError:
            continue
    return False


def _stage2_kind_at(candidate: str) -> str | None:
    directory, name = os.path.split(candidate)
    name = name.lower()
    if any(fnmatch.fnmatchcase(name, pat) for pat in STAGE2_ARTIFACT_PATTERNS):
        return f"Stage 2 output {name}"
    if name == STAGE2_RECEIPT_NAME and _is_stage2_run_dir(directory):
        return "Stage 2 receipt (receipt.json in a Stage 2 run directory)"
    if name == STAGE2_SANITY_RESULT and _STAGE2_SANITY_DIR.match(os.path.basename(directory).lower()):
        return "Stage 2 sanity result (result.json in a dev_sanity directory)"
    run = _stage2_log_run(name)
    if run is not None:
        if run.group("builder") != "report":
            return "Stage 2 build log"
        own = os.path.join(directory, run.group(0))
        if _is_stage2_run_dir(own) or _beside_stage2_run(directory):
            return "Stage 2 build log (report, beside a Stage 2 run)"
    return None


def _in_scope(candidate: str) -> bool:
    rel = _repo_rel(candidate)
    return rel is not None and not any(_under(rel, d) for d in STAGE2_COPY_EXEMPT_DIRS)


def stage2_artifact_kind(path) -> str | None:
    """The kind of outcome-bearing Stage 2 output ``path`` names under the repository (or resolves to), else None.

    By name and context only (``lstat``/``scandir`` of its directory; nothing is opened): ``STAGE2_ARTIFACT_PATTERNS``;
    ``receipt.json`` in a Stage 2 run directory (``STAGE2_RUN_MARKERS``); ``result.json`` in a ``dev_sanity``
    directory; Stage 2 build logs. Paths outside the repository and in ``STAGE2_COPY_EXEMPT_DIRS`` are not inspected.
    Whether the place is allowed is ``stage2_location_allowed``.
    """
    text = _path_text(path)
    if text is None:
        return None
    for candidate in dict.fromkeys((os.path.abspath(text), os.path.realpath(text))):
        if _in_scope(candidate):
            kind = _stage2_kind_at(candidate)
            if kind is not None:
                return kind
    return None


def _prospective_build_record(path: str) -> bool:
    """True if ``path`` is a regular prospective build record (schema, season, registry directory); fails closed."""
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return False
        with open(path, "rb") as stream:
            record = json.loads(stream.read(1 << 20))
    except (OSError, ValueError):
        return False
    return (isinstance(record, dict) and record.get("schema") == PROSPECTIVE_BUILD_SCHEMA
            and record.get("season") == PROSPECTIVE_SEASON and record.get("registry_dir") == PROSPECTIVE_REGISTRY_DIR)


def _in_prospective_build(candidate: str) -> bool:
    """True if ``candidate`` lies in a Stage 2 directory of a prospective build (``PROSPECTIVE_BUILD_FILE``)."""
    root = os.path.realpath(_REPO_ROOT)
    parent = os.path.dirname(candidate)
    while parent.startswith(root + os.sep):
        record = os.path.join(parent, PROSPECTIVE_BUILD_FILE)
        if os.path.lexists(record):
            first = os.path.relpath(candidate, parent).split(os.sep)[0]
            return first in PROSPECTIVE_STAGE2_DIRS and _prospective_build_record(record)
        parent = os.path.dirname(parent)
    return False


def stage2_location_allowed(path) -> bool:
    """True if ``path`` (as given or resolved) is in a place where Stage 2 outputs are allowed (path only).

    The bound runs (``CURRENT_STAGE2_RUNS``) and their six console logs, the committed Stage 2 report, the bound Stage 1
    outputs (``STAGE2_ALLOWED_DIRS``, ``STAGE2_ALLOWED_FILES``) and the Stage 2 directories of a prospective build.
    """
    text = _path_text(path)
    if text is None:
        return False
    for candidate in dict.fromkeys((os.path.abspath(text), os.path.realpath(text))):
        rel = _repo_rel(candidate)
        if rel is None:
            continue
        if rel in STAGE2_ALLOWED_FILES or any(_under(rel, d) for d in STAGE2_ALLOWED_DIRS):
            return True
        if _in_prospective_build(candidate):
            return True
    return False


def _builder_outputs_on_stack() -> list[str]:
    """Real paths of the ``output`` directories of the registered builders (``STAGE2_BUILDERS``) on the call stack."""
    outputs = []
    frame = sys._getframe(1)
    while frame is not None:
        code = frame.f_code
        if (_real_code_file(code.co_filename), code.co_name) in _STAGE2_BUILDER_CODES:
            target = _path_text(frame.f_locals.get(STAGE2_BUILDER_OUTPUT_ARG))
            if target:
                outputs.append(os.path.realpath(target))
        frame = frame.f_back
    return outputs


def _builder_writes(path) -> bool:
    """True if a registered builder on the call stack is writing the run that holds ``path`` (resolved)."""
    outputs = _builder_outputs_on_stack()
    if not outputs:
        return False
    real = _real(path)
    return any(real == out or real.startswith(out + os.sep) for out in outputs)


def is_unbound_stage2_artifact(path) -> bool:
    """True if ``path`` names a Stage 2 output under the repository outside the allowed places (path only)."""
    return stage2_artifact_kind(path) is not None and not stage2_location_allowed(path)


def check_path(path) -> None:
    if is_superseded_outcome_file(path):
        _state["violations"].append(os.fsdecode(os.fspath(path)))
        raise TargetFileAccess(f"pre-review Stage 2 outcome table (every season in one file); use foul_lock's "
                               f"loaders on the current runs {CURRENT_STAGE2_RUNS}: {path}")
    if is_superseded_run_file(path):
        _state["violations"].append(os.fsdecode(os.fspath(path)))
        raise TargetFileAccess(f"superseded Stage 2 run (refused until the owner deletes it); use the current runs "
                               f"{CURRENT_STAGE2_RUNS}: {path}")
    legacy, target = is_forbidden(path), is_target_file(path)
    if not (legacy or target) and is_cohort_outcome_file(path):
        if _is_allowed(path) or _cohort_user_on_stack():
            return
        _state["violations"].append(os.fsdecode(os.fspath(path)))
        raise CohortFileAccess(f"Stage 1 cohort files hold every season's targets and foul counts; read them only "
                               f"through foul_lock (cohort_file_sha256, cohort_identity_rows): {path}")
    if (legacy or target) and not _is_allowed(path):
        _state["violations"].append(os.fsdecode(os.fspath(path)))
        if target and not legacy:
            raise TargetFileAccess(f"locked outcome files are read only through foul_lock's loaders: {path}")
        raise LegacyOutcomeAccess(f"foul-study code may not open legacy outcome artifact: {path}")
    kind = stage2_artifact_kind(path)
    if kind is not None and not stage2_location_allowed(path) and not _builder_writes(path):
        _state["violations"].append(os.fsdecode(os.fspath(path)))
        raise Stage2CopyAccess(f"{kind} outside the bound Stage 2 runs {CURRENT_STAGE2_RUNS} (a copy holds every "
                               f"season's outcomes; read the bound runs through foul_lock's loaders): {path}")


def _caller_is(frame, filename: pathlib.Path, function: str | None) -> bool:
    try:
        same_file = pathlib.Path(frame.f_code.co_filename).resolve() == filename
    except (OSError, ValueError):
        return False
    return same_file and (function is None or frame.f_code.co_name == function)


class allow_l2m_attendance:
    """The one sanctioned read of the L2M ``box.csv``/``attendance.csv`` (Stage 2 crowd subset).

    ``with allow_l2m_attendance(path, usecols) as read: frame = read()``. Refuses
    unless the caller is ``foul_crowd.read_attendance``, the file name is one of
    ``L2M_ATTENDANCE_COLUMNS`` and ``usecols`` is a non-empty subset of that
    file's allowed columns. ``read()`` reads the bytes once, verifies their
    size and sha256 against ``<source dir>/source_manifest.json`` (the file must
    sit in that directory's ``cache/``) and parses only ``usecols`` as strings.
    The file is openable only during that one read, never elsewhere in the
    ``with`` block, and ``read()`` refuses after the block exits.
    """

    def __init__(self, path, usecols):
        caller = sys._getframe(1)
        if not _caller_is(caller, *_L2M_READER):
            _state["violations"].append(f"allow_l2m_attendance from {caller.f_code.co_filename}:{caller.f_code.co_name}")
            raise LegacyOutcomeAccess("allow_l2m_attendance may be used only by foul_crowd.read_attendance")
        self.path = pathlib.Path(path)
        allowed = L2M_ATTENDANCE_COLUMNS.get(self.path.name)
        if allowed is None:
            raise LegacyOutcomeAccess(f"allow_l2m_attendance covers only {sorted(L2M_ATTENDANCE_COLUMNS)}: {path}")
        if isinstance(usecols, (str, bytes)) or usecols is None:
            raise LegacyOutcomeAccess("usecols must be an explicit list of column names")
        self.usecols = [str(c) for c in usecols]
        extra = sorted(set(self.usecols) - set(allowed))
        if not self.usecols or extra or len(set(self.usecols)) != len(self.usecols):
            raise LegacyOutcomeAccess(f"usecols for {self.path.name} must be distinct names from {list(allowed)}; "
                                      f"refused {extra or self.usecols}")
        if self.path.parent.name != "cache":
            raise LegacyOutcomeAccess(f"{path} is not in a manifest-bound cache directory")
        self.manifest = self.path.parent.parent / "source_manifest.json"
        self._state = "new"

    def __enter__(self):
        if self._state != "new":
            raise LegacyOutcomeAccess("allow_l2m_attendance cannot be re-entered")
        self._state = "open"
        return self._read

    def __exit__(self, *exc) -> bool:
        self._state = "closed"
        return False

    def _expected(self) -> tuple[int, str]:
        try:
            entries = json.loads(pathlib.Path(self.manifest).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LegacyOutcomeAccess(f"cannot read source manifest {self.manifest}: {exc}") from exc
        listed = [e for e in entries if isinstance(e, Mapping) and e.get("file") == self.path.name]
        if len(listed) != 1:
            raise LegacyOutcomeAccess(f"{self.manifest} must list {self.path.name} exactly once")
        size, sha = listed[0].get("bytes"), listed[0].get("sha256")
        if not isinstance(size, int) or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise LegacyOutcomeAccess(f"manifest entry for {self.path.name} lacks exact bytes/sha256")
        return size, sha

    def _read(self):
        if self._state != "open":
            raise LegacyOutcomeAccess("allow_l2m_attendance reader used outside its with-block")
        size, sha = self._expected()
        token = _allowed_paths.set(frozenset({_real(self.path)}))
        try:
            data = pathlib.Path(self.path).read_bytes()
        finally:
            _allowed_paths.reset(token)
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            raise LegacyOutcomeAccess(f"{self.path.name} does not match its manifest bytes/sha256; refusing")
        import pandas
        frame = pandas.read_csv(io.BytesIO(data), usecols=self.usecols, dtype=str, keep_default_na=False)
        del data
        if sorted(frame.columns) != sorted(self.usecols):
            raise LegacyOutcomeAccess(f"{self.path.name} returned unexpected columns {list(frame.columns)}")
        return frame[self.usecols]


class allow_cohort_files:
    """Let ``foul_lock`` open exactly ``paths`` (Stage 1 cohort outcome files) inside the block; nobody else."""

    def __init__(self, paths):
        caller = sys._getframe(1)
        if not _caller_is(caller, _TARGET_OWNER, None):
            _state["violations"].append(f"allow_cohort_files from {caller.f_code.co_filename}:{caller.f_code.co_name}")
            raise CohortFileAccess("allow_cohort_files may be used only by foul_lock")
        self.paths = frozenset(_real(p) for p in paths)
        if not self.paths or not all(is_cohort_outcome_file(p) and not is_forbidden(p) and not is_target_file(p)
                                     and not is_superseded_run_file(p) for p in self.paths):
            raise CohortFileAccess("allow_cohort_files covers only Stage 1 cohort outcome files")
        self._token = None

    def __enter__(self):
        self._token = _allowed_paths.set(self.paths)
        return self

    def __exit__(self, *exc) -> bool:
        _allowed_paths.reset(self._token)
        return False


class allow_target_files:
    """Let ``foul_lock`` open exactly ``paths`` (target or locked-table files) inside the block; nobody else."""

    def __init__(self, paths):
        caller = sys._getframe(1)
        if not _caller_is(caller, _TARGET_OWNER, None):
            _state["violations"].append(f"allow_target_files from {caller.f_code.co_filename}:{caller.f_code.co_name}")
            raise TargetFileAccess("allow_target_files may be used only by foul_lock")
        self.paths = frozenset(_real(p) for p in paths)
        if not self.paths or not all(is_target_file(p) and not is_forbidden(p) for p in self.paths):
            raise TargetFileAccess("allow_target_files covers only targets/<season>.pkl and locked/<table>/ files")
        self._token = None

    def __enter__(self):
        self._token = _allowed_paths.set(self.paths)
        return self

    def __exit__(self, *exc) -> bool:
        _allowed_paths.reset(self._token)
        return False


def _wrap_first_arg(func):
    @functools.wraps(func)
    def guarded(path, *args, **kwargs):
        check_path(path)
        return func(path, *args, **kwargs)
    guarded.__foul_guard__ = True
    return guarded


def _wrap_kw(func, name):
    @functools.wraps(func)
    def guarded(*args, **kwargs):
        target = args[0] if args else kwargs.get(name)
        if target is not None:
            check_path(target)
        return func(*args, **kwargs)
    guarded.__foul_guard__ = True
    return guarded


def _guarded_fileio(base):
    class GuardedFileIO(base):
        def __init__(self, file, *args, **kwargs):
            check_path(file)
            super().__init__(file, *args, **kwargs)
    GuardedFileIO.__foul_guard__ = True
    return GuardedFileIO


def install() -> None:
    """Install the legacy-artifact guard for this process. Idempotent."""
    if _state["originals"] is not None:
        return
    originals = {
        (builtins, "open"): builtins.open,
        (io, "open"): io.open,
        (_io, "open"): _io.open,
        (os, "open"): os.open,
        (tarfile, "bltn_open"): tarfile.bltn_open,
        (pathlib.Path, "open"): pathlib.Path.open,
        (pathlib.Path, "read_text"): pathlib.Path.read_text,
        (pathlib.Path, "read_bytes"): pathlib.Path.read_bytes,
        (io, "FileIO"): io.FileIO,
        (_io, "FileIO"): _io.FileIO,
    }
    try:
        import pandas
    except ImportError:  # pandas is optional for the guard itself
        pandas = None
    if pandas is not None:
        for name in _PANDAS_READERS:
            if hasattr(pandas, name):
                originals[(pandas, name)] = getattr(pandas, name)
    _state["originals"] = originals
    guarded_fileio = _guarded_fileio(io.FileIO)  # io.FileIO is _io.FileIO: one subclass for both
    for (owner, name), func in originals.items():
        if name == "FileIO":
            setattr(owner, name, guarded_fileio)
        elif owner in (builtins, io, _io, os, tarfile, pathlib.Path):  # first argument (``self`` for Path) is the path
            setattr(owner, name, _wrap_first_arg(func))
        else:
            setattr(owner, name, _wrap_kw(func, "path" if name == "read_parquet" else "filepath_or_buffer"))


def uninstall() -> None:
    """Restore the original functions (used by tests)."""
    originals = _state["originals"]
    if originals is None:
        return
    for (owner, name), func in originals.items():
        setattr(owner, name, func)
    _state["originals"] = None


def is_installed() -> bool:
    return _state["originals"] is not None


def violations() -> list[str]:
    """Every refused path since the last ``reset_violations()``."""
    return list(_state["violations"])


def reset_violations() -> None:
    _state["violations"].clear()


def call_guarded(func, /, *args, **kwargs):
    """Run one pool task under the guard; fail it on any refusal, even one the task swallowed.

    Pools are built with ``initializer=install``; this also installs the guard (idempotent)
    so a task can never run unguarded, and turns refusals recorded in the worker into a
    ``LegacyOutcomeAccess`` that the parent re-raises from the future.
    """
    install()
    before = len(_state["violations"])
    try:
        result = func(*args, **kwargs)
    except Exception as exc:
        _raise_if_refused(before, exc)
        raise
    _raise_if_refused(before)
    return result


def _raise_if_refused(before: int, cause: BaseException | None = None) -> None:
    refused = _state["violations"][before:]
    if refused:
        raise LegacyOutcomeAccess(f"pool worker refused legacy outcome artifacts: {refused}") from cause


# --- Forbidden predictors ---------------------------------------------------

def assert_no_forbidden_predictors(columns: Iterable[str], *, allow_pbp_sensitivity: bool = False) -> None:
    """Raise ``ForbiddenPredictor`` if a column is in ``FORBIDDEN_PREDICTORS`` or names a ``pbp`` word.

    ``*_pbp`` / ``crew_pbp*`` / ``n_pbp_*`` columns are whole-game, call-derived crew quantities; they pass
    only with ``allow_pbp_sensitivity=True`` (the play-by-play crew sensitivity analysis). The exact names in
    ``FORBIDDEN_PREDICTORS`` are refused either way.
    """
    names = [str(c) for c in columns]
    bad = sorted({c for c in names if c.lower() in FORBIDDEN_PREDICTORS})
    if bad:
        raise ForbiddenPredictor(f"forbidden predictors in feature set: {bad}")
    pbp = sorted({c for c in names if _PBP_WORD.search(c.lower())})
    if pbp and not allow_pbp_sensitivity:
        raise ForbiddenPredictor(f"call-derived play-by-play crew columns outside the sensitivity analysis: {pbp}")


# --- Outcome lock -----------------------------------------------------------

# The prospective season (foul-predictor-v1.1; foul_spec.PROSPECTIVE_SEASON, checked). Phase 3 lifts only after
# phase 2, so it is protected in phases 1 and 2; foul_lock decides phase 3 itself.
PROSPECTIVE_SEASON = "2026-27"


def protected_seasons(phase: int) -> tuple[str, ...]:
    """Seasons whose outcomes may not be summarized in lock ``phase`` (1 or 2), the prospective season included."""
    if phase == 1:
        return (*foul_archives.PROTECTED_PHASE1, PROSPECTIVE_SEASON)
    if phase == 2:
        return (*foul_archives.PROTECTED_PHASE2, PROSPECTIVE_SEASON)
    raise ValueError(f"unknown outcome-lock phase {phase!r}; expected 1 or 2")


def _seasons_in(data) -> set[str] | None:
    """Season labels carried by a DataFrame, column mapping, or iterable of row mappings."""
    if data is None:
        return None
    if hasattr(data, "columns"):  # pandas-like frame
        return {str(s) for s in data["season"].unique()} if "season" in data.columns else None
    if isinstance(data, Mapping):
        if "season" not in data:
            return None
        value = data["season"]
        return {str(value)} if isinstance(value, str) else {str(s) for s in value}
    seasons = set()
    for row in data:
        if not isinstance(row, Mapping) or "season" not in row:
            return None
        seasons.add(str(row["season"]))
    return seasons


def assert_no_protected_summary(frame_or_rows, seasons_present: Iterable[str] | None = None, *, phase: int = 1) -> None:
    """Raise ``ProtectedOutcomeSummary`` before any outcome summary touching a protected season.

    Call this immediately before printing, plotting, modelling or aggregating
    outcomes (targets, foul counts, foul-based rates, WMI, scores). Seasons are
    the union of ``seasons_present`` and any ``season`` column/key found in
    ``frame_or_rows``. Fails closed: if no season can be established, or a label
    is not of the form ``YYYY-YY``, it raises.
    """
    declared = set(seasons_present) if seasons_present is not None else set()
    found = _seasons_in(frame_or_rows)
    if found is None and frame_or_rows is not None and seasons_present is None:
        raise ProtectedOutcomeSummary("cannot establish seasons for an outcome summary; refusing")
    seasons = declared | (found or set())
    if not seasons:
        raise ProtectedOutcomeSummary("no seasons declared for an outcome summary; refusing")
    bad = sorted(s for s in seasons if not _SEASON.match(str(s)))
    if bad:
        raise ProtectedOutcomeSummary(f"unrecognised season labels {bad}; refusing")
    locked = sorted(seasons & set(protected_seasons(phase)))
    if locked:
        raise ProtectedOutcomeSummary(f"outcome lock phase {phase}: no outcome summary for {locked}")
