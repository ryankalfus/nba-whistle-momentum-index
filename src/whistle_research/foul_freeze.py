"""Freeze manifest and verification for the foul-predictor study (`foul-freeze-v1`).

Stage 4 ends with a freeze (spec ``foul-predictor-v1`` section 12): one manifest,
``research/foul_predictors_2026_12_11/freeze/freeze_manifest.json`` (``foul_lock.FREEZE_MANIFEST``), binds by
sha256 everything the Stage 5 runner and the replay may use to score a test season:

- the ``whistle_research`` import closure (``foul_spec.module_closure``) of ``foul_spec.FREEZE_MODULES``, of the
  gatekeepers ``foul_spec.FREEZE_GATEKEEPERS`` and of the replay script, plus the Stage 2 modules
  (``bound_modules``), as files under ``src/whistle_research/``;
- the replay script ``foul_spec.REPLAY_SCRIPT`` and its README (``FREEZE_FILES``);
- every file in the frozen model directory (final model, reference model,
  every variant model and their sidecars), walked recursively;
- the Stage 2 feature table (``features_v5``): the bytes of ``data_dictionary.json``, ``receipt.json``,
  ``targets/manifest.json``, ``locked/features/manifest.json`` and
  ``locked/lineups/manifest.json``. The feature and lineup tables are outcome-bearing
  and stored per season through ``foul_lock`` (``locked/<table>/<season>.pkl``); each
  manifest binds every season file's sha256 (and must equal the receipt's
  ``features_manifest_sha256`` / ``lineups_manifest_sha256``), and
  ``foul_lock.load_locked_frame`` re-checks each file against it when it is read.
  The receipt's content digest is recorded; it cannot be recomputed here because
  that would read locked seasons;
- optional further inputs (for example the sequence store, the crowd table or
  the Stage 1 game metadata): a single file, or every file of a directory. Locked
  files inside an input (``locked/<table>/<season>...``) are never opened: each must
  be listed in its table's ``manifest.json``, whose bytes are bound;
- the target-store entries (file, bytes, sha256, rows) of the TRAINING seasons
  only, read from ``targets/manifest.json``. No target file is ever opened
  here: ``foul_guard`` refuses that outside ``foul_lock``, and locked seasons
  must never be read or hashed;
- the specification: the bytes of ``docs/FOUL_PREDICTOR_SPEC.md``, whose single
  ``spec_sha256:`` line must equal ``foul_spec.specification_sha256()``;
- the season roles, the frozen secondary-analysis list
  (``foul_runner.SECONDARY_ANALYSES``) and the scoring hooks;
- library versions (``LIBRARIES``, from installed package metadata, without
  importing them) and the Python version.

``build_manifest`` writes the manifest once (an existing manifest is refused)
and fails closed on any missing or inconsistent input, on inputs not bound to the
committed Stage 1/Stage 2 hashes or models not fitted under split ``real`` on the
training seasons (``foul_runner.freeze_binding_problems``), and on model files the
commit policy (``model_commit_block``: every file up to 50 MB in total, otherwise the
run metadata, the main and reference models and the sequence networks) requires but git ignores, or, under
the "required" policy, on model files bound by sha256 only that git does not ignore (``sha_only_not_ignored``: they
are restored into the clean tag checkout before scoring, which must stay clean; staged files are committed). ``verify()`` recomputes
every hash from disk, re-runs those binding checks, and returns ``True`` only if all of
them pass AND the tag
``foul-spec-v1-freeze`` on ``origin``, fetched into a fresh temporary repository,
holds these exact manifest bytes and, for every bound path (modules, replay files,
specification, committed model files, and at least every model file the commit policy
requires), a blob whose sha256 equals the manifest's,
and every local bound file is identical to its blob at the tag (object ids,
``foul_lock.unpublished_files``). Any error, missing file or git failure makes it
return ``False``; it never raises. ``foul_lock`` verifies the tag and the
gatekeepers itself before it imports this module, then calls ``verify()`` (no
arguments) to lift outcome-lock phase 2. ``verify_report`` returns the per-check
detail for receipts. There is one tag and no re-freeze.

Git is ``foul_lock``'s hardened git: the executable from ``foul_lock.TRUSTED_GIT_DIRS`` (never the caller's
PATH), ``foul_lock``'s fixed environment (no global or system configuration) and settings, the URL from
``foul_lock.fetch_url`` (built from ``foul_lock.EXPECTED_ORIGIN``, never the configured string), and
``foul_lock._clone_tag`` / ``_clone_tip`` into a fresh temporary directory, so this checkout's configuration,
refs and object store are never consulted for anything read from origin. Tests replace ``REPO_ROOT`` (here and in
``foul_lock``) and ``foul_lock.EXPECTED_ORIGIN``; production code never does.

``spec_block`` refuses a specification whose declared constants differ from what the Stage 4 modules apply
(``spec_consistency_problems``).

Paths in the manifest are relative to ``REPO_ROOT`` (portable, no home
directories); every bound directory must lie inside the repository.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import importlib
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from whistle_research import foul_archives, foul_guard, foul_lock, foul_spec

FREEZE_VERSION = "foul-freeze-v1"
STUDY = "foul-predictor-v1"
FREEZE_TAG = foul_lock.FREEZE_TAG
REPO_ROOT = Path(__file__).resolve().parents[2]
REMOTE = "origin"
GIT_TIMEOUT = 30
FETCH_TIMEOUT = 120
MODULE_RELDIR = "src/whistle_research"
MANIFEST_RELPATH = foul_lock.FREEZE_MANIFEST
SPEC_RELPATH = foul_lock.SPEC_PATH
SPEC_MODULE = foul_lock.SPEC_MODULE
RUNNER_MODULE = "whistle_research.foul_runner"

# Modules bound by the freeze (spec section 12): the whistle_research import closure of these roots
# (``bound_modules``). The Stage 2 modules are added explicitly (foul_spec imports foul_stage2 dynamically).
FREEZE_MODULES = (*foul_spec.FREEZE_MODULES, *foul_spec.FREEZE_GATEKEEPERS)
EXTRA_BOUND_MODULES = ("foul_stage2", "foul_crowd")
# Non-module files bound byte for byte (foul_spec.REPLAY_SCRIPT and its README; spec section 12).
REPLAY_SCRIPT = foul_spec.REPLAY_SCRIPT
REPLAY_README = str(Path(REPLAY_SCRIPT).parent / "README.md")
FREEZE_FILES = (REPLAY_SCRIPT, REPLAY_README)
# Recorded and compared exactly (installed distribution versions, read without importing).
LIBRARIES = ("numpy", "pandas", "scikit-learn", "scipy", "statsmodels", "lightgbm", "shap", "torch")
# Stage 2 feature directory: these files are bound byte for byte.
FEATURE_TABLE = "features"
LINEUP_TABLE = "lineups"
FEATURES_MANIFEST = f"{foul_lock.LOCKED_SUBDIR}/{FEATURE_TABLE}/{foul_lock.MANIFEST}"
LINEUPS_MANIFEST = f"{foul_lock.LOCKED_SUBDIR}/{LINEUP_TABLE}/{foul_lock.MANIFEST}"
FEATURE_FILES = ("data_dictionary.json", "receipt.json", FEATURES_MANIFEST, LINEUPS_MANIFEST)
TARGETS_MANIFEST = f"{foul_lock.TARGET_SUBDIR}/{foul_lock.MANIFEST}"
TRAINING_SEASONS = tuple(foul_archives.TRAINING)
# Finder metadata only; never read by any study code.
IGNORED_NAMES = frozenset({".DS_Store"})
# Spec section 12: the freeze commit holds the final model files and every variant file, or, when the model directory
# exceeds MODEL_COMMIT_LIMIT_BYTES (50 MB, decimal), the files that are not rebuilt bit for bit or that the scoring
# reads first: the fit-all run metadata (manifest, receipt, iterations, tuning curve, threshold; the receipt records
# run timings and lock-access times, so it is never rebuilt byte for byte), the main and reference models with their
# sidecars, and every sequence-network file (MPS weights are not bit-reproducible, spec 10F). The rest (the other
# registry models and sidecars, and the out-of-fold and tuning-fold prediction frames) are bound by sha256: fit-all
# writes them without wall-clock values and with ``foul_model.canonical_pickle``, so rerunning fit-all rebuilds the
# same bytes (Stage 4 review P1; shown before the freeze by two complete fit-all runs with every file identical).
MODEL_COMMIT_LIMIT_BYTES = 50_000_000
MODEL_ALWAYS_COMMITTED = ("manifest.json", "receipt.json", "iterations.json", "tuning_curve.json",
                          "threshold.json")
MODEL_COMMITTED_NAMES = ("main", "reference")
MODEL_SEQUENCE_PREFIX = "seqmodel/"
HASH_CHUNK = 1 << 20

assert FREEZE_TAG == foul_spec.FREEZE_TAG == "foul-spec-v1-freeze"
assert MANIFEST_RELPATH == foul_spec.FREEZE_MANIFEST
assert tuple(foul_lock.FREEZE_GATEKEEPER_PATHS) == tuple(foul_spec.FREEZE_GATEKEEPER_PATHS)
assert not set(TRAINING_SEASONS) & set(foul_archives.PROTECTED_PHASE2)

_SHA = re.compile(r"[0-9a-f]{64}")
_SPEC_LINE = re.compile(r"spec_sha256:\s*([0-9a-f]{64})")


def _plain_name(name: str) -> bool:
    """A lowercase identifier: a-z first, then a-z, 0-9 or underscore."""
    return bool(name) and name[0] in _LOWER and all(c in _LOWER or c.isdigit() or c == "_" for c in name)


_LOWER = frozenset("abcdefghijklmnopqrstuvwxyz")


class FreezeError(RuntimeError):
    """A freeze input is missing, inconsistent, or outside the repository."""


# --- hashing ---------------------------------------------------------------------

def sha256_file(path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(HASH_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_entry(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise FreezeError(f"{path} is not a regular file")
    if foul_guard.is_target_file(path) or foul_guard.is_forbidden(path):
        raise FreezeError(f"{path} is a target or legacy outcome file; it is never hashed or read here")
    return {"bytes": path.stat().st_size, "sha256": sha256_file(path)}


def _locked_entry(path: Path) -> dict:
    """A locked/target file is never opened: it must be listed in its directory's ``manifest.json``."""
    manifest_file = path.parent / foul_lock.MANIFEST
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise FreezeError(f"{path} is a locked file without a readable manifest") from None
    files = manifest.get("files", {}) if isinstance(manifest, Mapping) else {}
    entry = files.get(path.name) or next((e for e in files.values()
                                          if isinstance(e, Mapping) and e.get("file") == path.name), None)
    if not isinstance(entry, Mapping) or not _SHA.fullmatch(str(entry.get("sha256"))):
        raise FreezeError(f"{path} is a locked file its manifest does not list")
    return {"locked": True, "manifest_sha256": str(entry["sha256"])}


def hash_tree(directory) -> dict:
    """``{relative posix path: {bytes, sha256}}`` for every regular file below ``directory``.

    Locked outcome files (``foul_guard.is_target_file``) are never opened: they are recorded with the sha256
    their table manifest lists (the manifest's own bytes are bound as a regular file). Fails closed on
    symlinks, unlisted locked files, legacy outcome files and empty directories.
    """
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise FreezeError(f"{directory} is not a directory")
    files = {}
    for current, dirs, names in os.walk(root, followlinks=False):
        here = Path(current)
        for name in dirs:
            if (here / name).is_symlink():
                raise FreezeError(f"symlinked directory {here / name} cannot be frozen")
        dirs.sort()
        for name in sorted(names):
            if name in IGNORED_NAMES:
                continue
            path = here / name
            if foul_guard.is_target_file(path) and not path.is_symlink() and path.is_file():
                files[path.relative_to(root).as_posix()] = _locked_entry(path)
                continue
            files[path.relative_to(root).as_posix()] = _file_entry(path)
    if not files:
        raise FreezeError(f"{directory} holds no files")
    return dict(sorted(files.items()))


def input_files(path) -> tuple[str, dict]:
    """(``"file"`` or ``"dir"``, file entries) for an input that is one file or a directory tree."""
    candidate = Path(path)
    if candidate.is_file() and not candidate.is_symlink():
        return "file", {candidate.name: _file_entry(candidate)}
    return "dir", hash_tree(candidate)


def _repo_root() -> Path:
    return Path(REPO_ROOT).resolve()


def repo_relative(path) -> str:
    """``path`` relative to ``REPO_ROOT`` as posix text; fails closed outside the repository."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(_repo_root()).as_posix()
    except ValueError:
        raise FreezeError(f"{path} is outside the repository {_repo_root()}; frozen paths must be portable") from None


def repo_path(relative: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise FreezeError(f"manifest path {relative!r} is not a plain repository-relative path")
    return _repo_root() / relative


def module_path(name: str) -> Path:
    return _repo_root() / MODULE_RELDIR / f"{name}.py"


def bound_modules(root=None) -> tuple[str, ...]:
    """The modules the freeze binds: the whistle_research import closure (``foul_spec.module_closure``, top-level and
    function-level imports) of ``FREEZE_MODULES`` and of the replay script's imports, plus ``EXTRA_BOUND_MODULES``."""
    base = Path(root or _repo_root())
    replay = foul_spec._imports(base / REPLAY_SCRIPT) if (base / REPLAY_SCRIPT).is_file() else set()
    closure = foul_spec.module_closure(base, (*FREEZE_MODULES, *EXTRA_BOUND_MODULES, *sorted(replay)))
    return tuple(closure)


def module_hashes(names=None) -> dict:
    """``{module: {path, bytes, sha256}}`` from ``REPO_ROOT/src/whistle_research``; every one must exist."""
    names = bound_modules() if names is None else names
    out = {}
    for name in names:
        path = module_path(name)
        if not path.is_file():
            raise FreezeError(f"bound module {name} is missing ({MODULE_RELDIR}/{name}.py)")
        out[name] = {"path": f"{MODULE_RELDIR}/{name}.py", **_file_entry(path)}
    return out


def bound_files(names=FREEZE_FILES) -> dict:
    """``{relative path: {bytes, sha256}}`` of the non-module files the freeze binds; every one must exist."""
    out = {}
    for rel in names:
        path = repo_path(rel)
        if not path.is_file():
            raise FreezeError(f"bound file {rel} is missing")
        out[rel] = _file_entry(path)
    return out


def library_versions() -> dict:
    out = {"python": platform.python_version()}
    for name in LIBRARIES:
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            out[name] = None
    return out


# --- inputs ------------------------------------------------------------------------

def feature_files(features_dir) -> dict:
    """``{name: {bytes, sha256}}`` for ``FEATURE_FILES`` and the target manifest (no target file is opened)."""
    root = Path(features_dir)
    files = {}
    for name in (*FEATURE_FILES, TARGETS_MANIFEST):
        path = root / name
        if not path.is_file():
            raise FreezeError(f"feature directory lacks {name}")
        files[name] = _file_entry(path)
    return files


def feature_block(features_dir, *, content_digest: bool = True) -> dict:
    """Bind the Stage 2 feature directory (no target or locked feature file is opened).

    ``content_digest`` (deep) also checks that every season file the locked feature manifest lists exists
    as a regular file; its bytes are checked against the manifest by ``foul_lock`` when it is read.
    """
    root = Path(features_dir)
    files = feature_files(root)
    receipt = json.loads((root / "receipt.json").read_text(encoding="utf-8"))
    recorded = receipt.get("features_content_sha256")
    if not isinstance(recorded, str) or not _SHA.fullmatch(recorded):
        raise FreezeError("Stage 2 receipt lacks features_content_sha256")
    if receipt.get("targets_manifest_sha256") not in (None, files[TARGETS_MANIFEST]["sha256"]):
        raise FreezeError("Stage 2 receipt targets_manifest_sha256 differs from targets/manifest.json")
    if receipt.get("features_manifest_sha256") != files[FEATURES_MANIFEST]["sha256"]:
        raise FreezeError("Stage 2 receipt features_manifest_sha256 differs from the locked feature manifest")
    if receipt.get("lineups_manifest_sha256") != files[LINEUPS_MANIFEST]["sha256"]:
        raise FreezeError("Stage 2 receipt lineups_manifest_sha256 differs from the locked lineup manifest")
    block = {"dir": repo_relative(root), "files": files, "features_content_sha256": recorded,
             "features_manifest_sha256": files[FEATURES_MANIFEST]["sha256"],
             "lineups_manifest_sha256": files[LINEUPS_MANIFEST]["sha256"],
             "stage2_schema": receipt.get("schema"), "feature_list_sha256": receipt.get("feature_list_sha256")}
    if content_digest:
        for table, relpath in ((FEATURE_TABLE, FEATURES_MANIFEST), (LINEUP_TABLE, LINEUPS_MANIFEST)):
            manifest = json.loads((root / relpath).read_text(encoding="utf-8"))
            seasons = set()
            for name, entry in sorted(manifest.get("files", {}).items()):
                path = root / foul_lock.LOCKED_SUBDIR / table / name
                if path.is_symlink() or not path.is_file() or not _SHA.fullmatch(str(entry.get("sha256"))):
                    raise FreezeError(f"locked {table} file {name} is missing or its manifest entry is malformed")
                seasons.add(entry.get("season"))
            missing = sorted((set(foul_archives.TRAINING) | set(foul_archives.TEST)) - seasons)
            if missing:
                raise FreezeError(f"the locked {table} table stores no rows for {missing}")
    return block


def training_targets(features_dir) -> dict:
    """Training-season entries of ``targets/manifest.json`` (never the files themselves)."""
    root = Path(features_dir)
    manifest = json.loads((root / TARGETS_MANIFEST).read_text(encoding="utf-8"))
    if manifest.get("version") != foul_lock.TARGETS_VERSION:
        raise FreezeError(f"target manifest version {manifest.get('version')!r} is not {foul_lock.TARGETS_VERSION}")
    entries = manifest.get("files", {})
    out = {}
    for season in TRAINING_SEASONS:
        entry = entries.get(season)
        if not isinstance(entry, Mapping):
            raise FreezeError(f"no stored targets for training season {season}")
        record = {k: entry.get(k) for k in ("file", "sha256", "rows")}
        if record["file"] != f"{season}.pkl" or not isinstance(record["rows"], int) \
                or not _SHA.fullmatch(str(record["sha256"])):
            raise FreezeError(f"malformed target manifest entry for {season}")
        path = root / foul_lock.TARGET_SUBDIR / record["file"]
        if path.is_symlink() or not path.is_file():
            raise FreezeError(f"target file for {season} is missing")
        out[season] = record
    return {"version": manifest.get("version"), "columns": manifest.get("columns"), "seasons": out}


def spec_block(spec_path=None) -> dict:
    """The specification document and ``foul_spec.specification_sha256()``; they must agree."""
    path = Path(spec_path) if spec_path is not None else _repo_root() / SPEC_RELPATH
    if not path.is_file():
        raise FreezeError(f"specification {path} does not exist")
    text = path.read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if line.strip().lower().startswith("spec_sha256")]
    match = _SPEC_LINE.fullmatch(lines[0]) if len(lines) == 1 else None
    if match is None:
        raise FreezeError(f"{path} must hold exactly one 'spec_sha256: <64 hex>' line")
    module = importlib.import_module(SPEC_MODULE)
    local = module.specification_sha256()
    if not isinstance(local, str) or not _SHA.fullmatch(local):
        raise FreezeError("foul_spec.specification_sha256() did not return 64 lowercase hex characters")
    if local != match.group(1):
        raise FreezeError("the specification document's spec_sha256 differs from foul_spec.specification_sha256()")
    declared = getattr(module, "secondary_analyses", None)
    if not callable(declared):
        raise FreezeError("foul_spec declares no secondary_analyses()")
    runner = importlib.import_module(RUNNER_MODULE)
    if sorted(declared()) != sorted(runner.SECONDARY_IDS):
        raise FreezeError("foul_spec.secondary_analyses() and foul_runner.SECONDARY_ANALYSES list different ids")
    problems = spec_consistency_problems(module)
    if problems:
        raise FreezeError("foul_spec and the Stage 4 constants differ: " + "; ".join(problems))
    return {"path": repo_relative(path), **_file_entry(path), "spec_sha256": local}


def _same(problems: list, name: str, spec_value, code_value) -> None:
    def norm(v):
        if isinstance(v, Mapping):
            return {str(k): norm(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [norm(x) for x in v]
        if isinstance(v, bool) or v is None or isinstance(v, str):
            return v
        try:
            return float(v)
        except (TypeError, ValueError):
            return v
    if norm(spec_value) != norm(code_value):
        problems.append(f"{name}: spec {spec_value!r} != code {code_value!r}")


def _replay_module():
    """The replay script loaded as a module (its constants only; ``main`` is never run here)."""
    import importlib.util

    path = _repo_root() / REPLAY_SCRIPT
    spec = importlib.util.spec_from_file_location("foul_freeze_replay_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def spec_consistency_problems(spec_module=None) -> list[str]:
    """Every constant and random-stream rule the specification declares, compared with what the Stage 4 modules and
    the replay script apply (fail closed: a missing declaration or an exception is a problem, never a pass). The
    streams are checked by behaviour: each module's sampler is compared with the rule recomputed here from
    ``foul_spec.stream``. The freeze refuses while this list is not empty."""
    import numpy as np

    problems: list[str] = []
    try:
        spec = spec_module or importlib.import_module(SPEC_MODULE)
        model = importlib.import_module("whistle_research.foul_model")
        evaluation = importlib.import_module("whistle_research.foul_eval")
        analysis = importlib.import_module("whistle_research.foul_analysis")
        runner = importlib.import_module(RUNNER_MODULE)
        sequence = importlib.import_module("whistle_research.foul_seqmodel")
        replay = _replay_module()
    except Exception as exc:
        return [f"{type(exc).__name__}: {exc}"]

    games = np.array([f"00{20000 + i:08d}" for i in range(57)])

    def holdout_rule(g):
        unique, inverse = np.unique(g, return_inverse=True)
        held = np.zeros(len(unique), bool)
        held[np.random.default_rng(spec.stream("early_stopping_holdout")).permutation(len(unique))[
            :spec.holdout_size(len(unique))]] = True
        return held[inverse]

    def folds_rule(g):
        unique, inverse = np.unique(g, return_inverse=True)
        perm = np.random.default_rng(spec.stream("oof_folds")).permutation(len(unique))
        fold = np.empty(len(unique), int)
        fold[perm] = np.arange(len(unique)) % spec.OOF_FOLDS
        return fold[inverse]

    def lc_rule(g, f, s):
        unique, inverse = np.unique(g, return_inverse=True)
        n = len(unique)
        chosen = np.zeros(n, bool)
        chosen[np.random.default_rng(spec.stream("learning_curve_subsets", s)).permutation(n)[
            :min(n, max(2, int(np.floor(f * n + 0.5))))]] = True
        return np.flatnonzero(chosen[inverse])

    def sample_rule(n, k, name, size):
        return np.sort(np.random.default_rng(spec.stream(name, k)).choice(n, min(size, n), replace=False))

    frame = __import__("pandas").DataFrame({"game_id": np.repeat(games, 3), "possession_number": np.tile([1, 2, 3], 57)})
    # Code-side values use only the modules' own declarations (a spec attribute is read inside the lambdas, so a
    # missing declaration is reported as a problem); building the list fails closed as a whole.
    try:
        checks = _consistency_checks(spec, model, evaluation, analysis, runner, sequence, replay, games, frame,
                                     holdout_rule, folds_rule, lc_rule, sample_rule)
    except Exception as exc:
        return [f"code declarations not computable ({type(exc).__name__}: {exc})"]
    for name, spec_value, code_values in checks:
        try:
            value = spec_value()
        except Exception as exc:  # a missing or renamed declaration is a difference, never a pass
            problems.append(f"{name}: not computable from foul_spec ({type(exc).__name__}: {exc})")
            continue
        for code in code_values:
            _same(problems, name, value, code)
    return problems


def _consistency_checks(spec, model, evaluation, analysis, runner, sequence, replay, games, frame, holdout_rule,
                        folds_rule, lc_rule, sample_rule) -> list:
    import numpy as np

    return [
        ("SEED", lambda: spec.SEED, [model.SEED, evaluation.SEED, analysis.SEED, sequence.SEED,
                                     replay.BOOTSTRAP_SEED]),
        ("RESAMPLES", lambda: spec.RESAMPLES, [evaluation.RESAMPLES, analysis.RESAMPLES, replay.RESAMPLES]),
        ("CLIP", lambda: spec.CLIP, [evaluation.CLIP, model.CLIP, sequence.PROB_CLIP, replay.CLIP]),
        ("SKILL_THRESHOLD", lambda: spec.SKILL_THRESHOLD, [evaluation.PRACTICAL_SKILL, replay.BAR_SKILL]),
        ("CONFIDENCE", lambda: spec.CONFIDENCE, [evaluation.PRIMARY_LEVEL, replay.CONFIDENCE]),
        ("INTERVAL_LEVELS", lambda: list(spec.INTERVAL_LEVELS), [list(evaluation.LEVELS), list(analysis.LEVELS)]),
        ("SEASON_INDEX", lambda: spec.SEASON_INDEX, [evaluation.SEASON_INDEX, replay.SEASON_INDEX]),
        ("CALIBRATION_BAND", lambda: list(spec.CALIBRATION_BAND), [list(model.CALIBRATION_BAND),
                                                                    list(replay.CALIBRATION_BAND)]),
        ("ENDGAME_SECONDS", lambda: spec.ENDGAME_SECONDS, [evaluation.ENDGAME_CLOCK_SECONDS]),
        ("ERA_SHIFT_DATE", lambda: spec.ERA_SHIFT_DATE, [analysis.ERA_SHIFT_DATE, replay.ERA_2024B_DATE]),
        ("REFERENCE_C", lambda: spec.REFERENCE_C, [model.REFERENCE_C, replay.REFERENCE_C]),
        ("REFERENCE_MAX_ITER", lambda: spec.REFERENCE_MAX_ITER, [replay.REFERENCE_MAX_ITER]),
        ("THREADS", lambda: spec.THREADS, [model.THREADS, replay.THREADS]),
        ("MAX_ITER_TREES", lambda: spec.MAX_ITER_TREES, [model.MAX_ITER_TREES]),
        ("HGB_GRID", lambda: spec.HGB_GRID, [model.HGB_GRID]),
        ("LIGHTGBM_GRID", lambda: spec.LIGHTGBM_GRID, [model.LIGHTGBM_GRID]),
        ("HGB_FIXED", lambda: spec.HGB_FIXED, [model.HGB_FIXED, replay.HGB_FIXED]),
        ("LIGHTGBM_FIXED", lambda: spec.LIGHTGBM_FIXED, [model.LIGHTGBM_FIXED, replay.LGBM_FIXED]),
        ("LIGHTGBM_EARLY_STOPPING", lambda: spec.LIGHTGBM_EARLY_STOPPING, [model.LIGHTGBM_EARLY_STOPPING]),
        ("LOGISTIC_C_GRID", lambda: list(spec.LOGISTIC_C_GRID), [list(model.LOGISTIC_C_GRID)]),
        ("LOGISTIC_MAX_ITER", lambda: spec.LOGISTIC_MAX_ITER, [model.LOGISTIC_MAX_ITER]),
        ("OOF_FOLDS", lambda: spec.OOF_FOLDS, [model.OOF_FOLDS]),
        ("early-stopping holdout (stream early_stopping_holdout)", lambda: holdout_rule(games).tolist(),
         [model.holdout_mask(games).tolist()]),
        ("out-of-fold folds (stream oof_folds)", lambda: folds_rule(games).tolist(), [model.game_folds(games).tolist()]),
        ("learning-curve subsets (stream learning_curve_subsets)",
         lambda: [lc_rule(games, f, s).tolist() for f in spec.LC_FRACTIONS for s in range(spec.LC_SEEDS)],
         [[model.learning_curve_rows(games, f, s).tolist() for f in model.LC_FRACTIONS for s in model.LC_SEEDS]]),
        ("primary bootstrap streams", lambda: [list(spec.stream("primary_bootstrap", k)) for k in (1, 2, 3)],
         [[[evaluation.SEED, *evaluation.primary_stream(s)] for s in ("2024-25", "2025-26", "2026-27")]]),
        ("subset streams", lambda: [spec.stream("subset_bootstrap", 2, j) for j in range(len(spec.SUBSETS))],
         [[[evaluation.SEED, *evaluation.subset_stream(2, s)] for s in evaluation.SUBSETS]]),
        ("tuning stream", lambda: spec.stream("tuning_bootstrap"), [[evaluation.SEED, *evaluation.tuning_stream()]]),
        ("D/E sample streams", lambda: [sample_rule(len(frame), 1, n, z).tolist() for n, z in
                                        (("shap_sample", 100), ("shap_interaction_sample", 40), ("pd_sample", 60))],
         [[analysis.sample_positions(frame, 1, n, z).tolist() for n, z in
           (("shap_sample", 100), ("shap_interaction_sample", 40), ("pd_sample", 60))]]),
        ("sequence batch stream", lambda: np.random.default_rng(spec.stream("sequence_batches", 3)).permutation(50).tolist(),
         [sequence.batch_rng(3).permutation(50).tolist()]),
        ("SUBSETS", lambda: list(spec.SUBSETS), [list(evaluation.SUBSETS), list(analysis.SUBSETS)]),
        ("BOOTSTRAP_P_VALUE", lambda: spec.BOOTSTRAP_P_VALUE, [evaluation.BOOTSTRAP_P_VALUE]),
        ("DECISION_CATEGORIES", lambda: list(spec.DECISION_CATEGORIES), [list(evaluation.CATEGORIES),
                                                                          list(replay.CATEGORIES)]),
        ("MAIN_GROUPS", lambda: list(spec.MAIN_GROUPS), [list(model.MAIN_GROUPS), list(analysis.ABLATION_GROUPS),
                                                          [g for g, _ in replay.MAIN_GROUPS]]),
        ("MAIN_TREE_FEATURES", lambda: list(importlib.import_module("whistle_research.foul_features")
                                            .MAIN_TREE_FEATURES), [list(model.MAIN_FEATURES),
                                                                   list(replay.MAIN_FEATURES)]),
        ("CONTEXT_GROUPS", lambda: list(spec.CONTEXT_GROUPS), [list(model.CONTEXT_GROUPS),
                                                                list(analysis.CONTEXT_GROUPS)]),
        ("FREEZE_TAG", lambda: spec.FREEZE_TAG, [FREEZE_TAG]),
        ("FREEZE_MANIFEST", lambda: spec.FREEZE_MANIFEST, [MANIFEST_RELPATH, replay.FREEZE_MANIFEST_RELPATH]),
        ("REPLAY_SCRIPT", lambda: spec.REPLAY_SCRIPT, [REPLAY_SCRIPT, replay.SCRIPT_RELPATH]),
        ("RESULTS_LEDGER", lambda: spec.RESULTS_LEDGER, [runner.LEDGER_RELPATH]),
        ("PROSPECTIVE_DIR", lambda: spec.PROSPECTIVE_DIR, [runner.PROSPECTIVE_RELDIR]),
        ("PROSPECTIVE_SEASON", lambda: spec.PROSPECTIVE_SEASON, [runner.PROSPECTIVE_SEASON]),
        ("TEST_SEASONS", lambda: list(spec.TEST_SEASONS), [list(runner.TEST_SEASONS), list(model.SPLITS["real"].tests),
                                                            list(replay.FINAL_SPLIT.evaluate)]),
        ("TRAINING_SEASONS", lambda: list(spec.TRAINING_SEASONS), [list(model.SPLITS["real"].train),
                                                                    list(runner.FINAL_TRAIN_SEASONS),
                                                                    list(replay.FINAL_SPLIT.train)]),
        ("TUNING_TRAIN_SEASONS", lambda: list(spec.TUNING_TRAIN_SEASONS), [list(model.SPLITS["real"].tune_train)]),
        ("TUNING_EVAL_SEASON", lambda: [spec.TUNING_EVAL_SEASON], [list(model.SPLITS["real"].tune_eval)]),
        ("secondary analyses", lambda: sorted(spec.secondary_analyses()), [sorted(runner.SECONDARY_IDS)]),
        ("PERMUTATION_REPEATS", lambda: spec.PERMUTATION_REPEATS, [analysis.PERMUTATION_REPEATS]),
        ("SHAP rows", lambda: [spec.SHAP_SAMPLE_ROWS, spec.SHAP_INTERACTION_ROWS, spec.SHAP_TOP_PAIRS,
                               spec.SHAP_ADDITIVITY_TOL],
         [[analysis.SHAP_SAMPLE, analysis.SHAP_INTERACTION_SAMPLE, analysis.SHAP_TOP_PAIRS,
           analysis.SHAP_ADDITIVITY_TOL]]),
        ("SHAP named pairs", lambda: [list(p) for p in spec.SHAP_INTERACTION_PAIRS],
         [[list(p) for p in analysis.NAMED_PAIRS[:4]]]),
        ("PD constants", lambda: [spec.PD_TOP_FEATURES, spec.PD_SAMPLE_ROWS, spec.PD_GRID_RESOLUTION,
                                  list(spec.ICE_QUANTILES)],
         [[analysis.PD_TOP_FEATURES, analysis.PD_SAMPLE, analysis.PD_GRID_RESOLUTION, list(analysis.ICE_QUANTILES)]]),
        ("player constants", lambda: [spec.PLAYER_MIN_POSSESSIONS, list(spec.PLAYER_LAMBDA_GRID), spec.PLAYER_CV_FOLDS,
                                      spec.PLAYER_BOOTSTRAP, spec.PLAYER_TOP],
         [[analysis.PLAYER_MIN_POSSESSIONS, list(analysis.PLAYER_LAMBDA_GRID), analysis.PLAYER_CV_FOLDS,
           analysis.PLAYER_BOOTSTRAP, analysis.PLAYER_TOP]]),
        ("referee constants", lambda: [list(spec.REF_LOG_SD_BOUNDS), spec.REF_PROFILE_CHI2, spec.REF_VB_PRIORS],
         [[list(analysis.REF_LOG_SD_BOUNDS), analysis.REF_PROFILE_CHI2, analysis.REF_VB_PRIORS]]),
        ("crowd minority games", lambda: spec.CROWD_MIN_MINORITY_GAMES, [analysis.MIN_BINARY_GAMES]),
        ("L models", lambda: spec.secondary_analyses()["L"]["constants"]["models"],
         [{k: list(v) for k, v in analysis.HISTORY_MODELS.items()}]),
        ("L bootstrap", lambda: spec.HISTORY_BOOTSTRAP, [analysis.HISTORY_BOOTSTRAP]),
        ("M constants", lambda: [list(spec.LC_FRACTIONS), spec.LC_SEEDS, list(spec.LC_C_BOUNDS),
                                 list(spec.LC_EXTRAPOLATE), spec.LC_BOOTSTRAP],
         [[list(model.LC_FRACTIONS), len(model.LC_SEEDS), list(analysis.LC_C_BOUNDS), list(analysis.LC_EXTRAPOLATE),
           analysis.LC_BOOTSTRAP]]),
        ("N reliability bins", lambda: spec.RELIABILITY_BINS, [evaluation.EQUAL_COUNT_BINS]),
        ("sequence grid", lambda: spec.SEQUENCE_GRID, [{"k": list(sequence.K_GRID), "layers": list(sequence.LAYERS_GRID),
                                                       "hidden": list(sequence.HIDDEN_GRID)}]),
        ("sequence search", lambda: dict(spec.SEQUENCE_SEARCH),
         [{"step_a_game_fraction": sequence.STEP_A_GAME_FRACTION, "step_a_max_epochs": sequence.STEP_A_MAX_EPOCHS,
           "step_b_top": sequence.STEP_B_TOP, "step_b_max_epochs": sequence.STEP_B_MAX_EPOCHS,
           "features_only_max_epochs": sequence.FEATURES_ONLY_MAX_EPOCHS, "patience": sequence.PATIENCE}]),
        ("sequence optimizer", lambda: [spec.SEQUENCE_OPTIMIZER[k] for k in ("learning_rate", "weight_decay",
                                                                             "batch_size", "grad_clip_norm")],
         [[sequence.LEARNING_RATE, sequence.WEIGHT_DECAY, sequence.BATCH_SIZE, sequence.GRAD_CLIP_NORM]]),
        ("final networks", lambda: list(spec.FINAL_NETWORKS), [list(sequence.NETWORKS),
                                                                list(model.SEQUENCE_VARIANTS)]),
        ("replay tolerances", lambda: [spec.REPLAY_SKILL_TOLERANCE, spec.REPLAY_INTERVAL_TOLERANCE,
                                       spec.REPLAY_FLOAT_SLACK],
         [[replay.SKILL_TOLERANCE, replay.INTERVAL_TOLERANCE, replay.FLOAT_SLACK]]),
        ("replay prev_end categories", lambda: list(importlib.import_module("whistle_research.foul_state").PREV_END),
         [list(replay.PREV_END)]),
    ]


def _runner_declarations() -> dict:
    runner = importlib.import_module(RUNNER_MODULE)
    return {"secondary_analyses": [dict(item) for item in runner.secondary_analysis_list()],
            "hooks": runner.hook_table(), "required_predictions": list(runner.REQUIRED_PREDICTIONS)}


def snapshot(model_dir, features_dir, inputs: Mapping | None = None, *, content_digest: bool = True) -> dict:
    """Hashes of models, features, extra inputs, training-target entries, modules and libraries (no git)."""
    extra = {}
    for name, path in sorted((inputs or {}).items()):
        if name in ("features", "models") or not _plain_name(str(name)):
            raise FreezeError(f"input name {name!r} is reserved or not a plain identifier")
        kind, files = input_files(path)
        extra[name] = {"path": repo_relative(path), "kind": kind, "files": files}
    return {
        "modules": module_hashes(),
        "files": bound_files(),
        "models": {"dir": repo_relative(model_dir), "files": hash_tree(model_dir)},
        "features": feature_block(features_dir, content_digest=content_digest),
        "inputs": extra,
        "training_targets": training_targets(features_dir),
        "libraries": library_versions(),
    }


def manifest_path() -> Path:
    return _repo_root() / MANIFEST_RELPATH


def main_model_block(model_dir) -> dict:
    """The frozen main model's configuration, from its ``foul_model`` sidecar (bytes checked against the fit-all
    manifest): family, hyperparameters, n*, the Platt map (or none), the calibration decision, the design columns
    (prev_end encoding), thread settings and fixed learner settings. The replay reads it from the manifest."""
    directory = Path(model_dir)
    fit = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    entry = (fit.get("models") or {}).get("main")
    if not isinstance(entry, Mapping):
        raise FreezeError("the fit-all manifest has no main model")
    sidecar_path = directory / "models" / entry["sidecar"]
    if sha256_file(sidecar_path) != entry.get("sidecar_sha256"):
        raise FreezeError("the main model sidecar does not match the fit-all manifest")
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    family = sidecar.get("family")
    if family not in ("hgb", "lightgbm"):
        raise FreezeError(f"the main model family {family!r} is not a tree family")
    threads = sidecar.get("threads") or {}
    return {"family": family, "params": sidecar["params"], "n_iter": sidecar["n_iter"],
            "calibration": sidecar.get("calibration"), "calibration_decision": fit.get("calibration"),
            "features": sidecar["features"], "design": sidecar["design"],
            "threads": {k: threads.get(k) for k in ("threadpool_limits", "lightgbm_num_threads")},
            "fixed": dict(foul_spec.HGB_FIXED if family == "hgb" else foul_spec.LIGHTGBM_FIXED),
            "model_file": f"models/{entry['file']}", "model_sha256": entry["sha256"],
            "sidecar_file": f"models/{entry['sidecar']}", "sidecar_sha256": entry["sidecar_sha256"]}


def model_commit_block(model_dir, files: Mapping) -> dict:
    """The model-file commit policy of spec section 12 for ``files`` (``hash_tree`` of the model directory):
    ``policy`` "all" (every file is committed) when the total is at most ``MODEL_COMMIT_LIMIT_BYTES``, else
    "required" (only ``required`` is committed; the rest are bound by sha256 and rebuilt byte for byte by
    rerunning fit-all, see ``MODEL_ALWAYS_COMMITTED``)."""
    fit = json.loads((Path(model_dir) / "manifest.json").read_text(encoding="utf-8"))
    required = {name for name in MODEL_ALWAYS_COMMITTED if name in files}
    for name in MODEL_COMMITTED_NAMES:
        entry = (fit.get("models") or {}).get(name)
        if isinstance(entry, Mapping):
            required.update(f"models/{entry[k]}" for k in ("file", "sidecar") if entry.get(k))
    required.update(p for p in files if p.startswith(MODEL_SEQUENCE_PREFIX))
    total = sum(int(entry.get("bytes") or 0) for entry in files.values())
    policy = "all" if total <= MODEL_COMMIT_LIMIT_BYTES else "required"
    return {"total_bytes": total, "limit_bytes": MODEL_COMMIT_LIMIT_BYTES, "policy": policy,
            "committed": sorted(files) if policy == "all" else sorted(required),
            "rule": "spec section 12: every model file when the total is at most 50 MB; otherwise the fit-all "
                    "manifest, receipt (run timings and lock-access times: never rebuilt byte for byte), iterations, "
                    "tuning curve and threshold, the main and reference models with sidecars and every "
                    "sequence-network file (not bit-reproducible on MPS); the rest (other registry models and "
                    "sidecars, out-of-fold and tuning-fold prediction frames) bound by sha256 and rebuilt byte for "
                    "byte by rerunning fit-all (no wall-clock values; foul_model.canonical_pickle)"}


def _ignored_paths(relpaths) -> list[str]:
    """Repository paths git would ignore (they could not be committed in the freeze commit)."""
    paths = list(relpaths)
    if not paths:
        return []
    listed = _git("check-ignore", "--no-index", "--", *paths)
    return sorted(filter(None, (listed or "").splitlines()))


def sha_only_not_ignored(model_dir_rel: str, files: Mapping, commit: Mapping) -> list[str]:
    """Policy "required": model files bound by sha256 only that git would neither ignore nor commit (not in the
    index). Fail closed: a git failure lists them all. Such files are restored byte for byte into the clean checkout
    of the tag before scoring, where the runner's ``clean_tag_checkout_problems`` refuses any untracked file git does
    not ignore; so the freeze commit must make git ignore them, or hold them (staged before the build) (freeze-prep
    dry run, 2026-12-12)."""
    rest = sorted(set(files) - set(commit.get("committed") or ()))
    if not rest:
        return []
    paths = [f"{model_dir_rel}/{rel}" for rel in rest]
    ignored = set(_ignored_paths(paths))
    listed = _git("ls-files", "-z", "--", model_dir_rel)
    indexed = set(filter(None, (listed or "").split("\0")))
    return [path for path in paths if path not in ignored and path not in indexed]


def build_manifest(model_dir, features_dir, spec=None, *, inputs: Mapping | None = None) -> dict:
    """Write the freeze manifest once; refuse an existing one. Returns the manifest.

    ``spec`` is the specification document (default ``docs/FOUL_PREDICTOR_SPEC.md``);
    ``inputs`` names further files or directories to bind (for example ``{"sequences": ...}``). Before anything is
    written it refuses incomplete inputs (``foul_runner.frozen_inputs_problems``), unbound inputs or models not
    fitted under split ``real`` on the training seasons (``foul_runner.freeze_binding_problems``), and model files
    the commit policy (``model_commit_block``) requires but git would ignore, or that it binds by sha256 only but
    git would neither ignore nor commit (``sha_only_not_ignored``).
    """
    foul_guard.install()
    target = manifest_path()
    if target.exists():
        raise FreezeError(f"{MANIFEST_RELPATH} already exists; a freeze is written once")
    runner = importlib.import_module(RUNNER_MODULE)
    missing = runner.frozen_inputs_problems(model_dir, dict(inputs or {}))
    if missing:
        raise FreezeError(f"the frozen inputs are incomplete: {missing}")
    unbound = runner.freeze_binding_problems(model_dir, features_dir, dict(inputs or {}))
    if unbound:
        raise FreezeError(f"the frozen inputs or models are not the bound ones: {unbound}")
    bound = snapshot(model_dir, features_dir, inputs)
    commit = model_commit_block(model_dir, bound["models"]["files"])
    ignored = _ignored_paths(f"{bound['models']['dir']}/{rel}" for rel in commit["committed"])
    if ignored:
        raise FreezeError(f"model files the freeze commit must hold are ignored by git: {ignored[:5]}")
    unignored = sha_only_not_ignored(bound["models"]["dir"], bound["models"]["files"], commit)
    if unignored:
        raise FreezeError(f"model files bound by sha256 only must be ignored by git or staged for the freeze commit "
                          f"(they are restored into the tag checkout, which must stay clean): {unignored[:5]}")
    manifest = {
        "freeze_version": FREEZE_VERSION, "study": STUDY, "freeze_tag": FREEZE_TAG,
        "created_at_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seasons": {"training": list(foul_archives.TRAINING), "tuning": foul_archives.TUNING,
                    "test": list(foul_archives.TEST), "development": list(foul_archives.DEVELOPMENT)},
        **bound,
        "model_commit": commit,
        "main_model": main_model_block(model_dir),
        "spec": spec_block(spec),
        **_runner_declarations(),
        "platform": {"system": platform.system(), "machine": platform.machine()},
    }
    payload = json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(payload)
    return manifest


# --- git ---------------------------------------------------------------------------

def _git(*args: str, timeout: int = GIT_TIMEOUT, binary: bool = False, stdin: bytes | None = None, cwd=None):
    """Run ``foul_lock``'s hardened git (trusted executable, fixed environment and settings) in ``cwd`` (default
    ``REPO_ROOT``; elsewhere repository discovery stops at ``cwd``); stdout, or None on any failure."""
    executable = foul_lock.git_executable()
    if executable is None:
        return None
    where = str(_repo_root() if cwd is None else cwd)
    env = foul_lock._git_env() if cwd is None else foul_lock._git_env(contained=where)
    try:
        done = subprocess.run([executable, *foul_lock._git_settings(), "-C", where, *args], capture_output=True,
                              text=not binary and stdin is None, timeout=timeout, env=env, check=False,
                              **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}))
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout


def fetch_url() -> tuple[str | None, str]:
    """(URL to fetch, "") from ``foul_lock.fetch_url`` once this checkout's ``origin`` names the study repository,
    else (None, why). The configured string only selects SSH or HTTPS; it is never fetched itself."""
    configured = _git("remote", "get-url", REMOTE)
    if configured is None:
        return None, f"no '{REMOTE}' remote"
    url = foul_lock.fetch_url(configured)
    if url is None:
        return None, f"'{REMOTE}' is not the study repository"
    return url, ""


def origin_ok() -> tuple[bool, str]:
    url, reason = fetch_url()
    return url is not None, reason


def remote_tag_commit(scratch=None) -> tuple[str | None, str] | tuple[str | None, str, Path | None]:
    """(commit the freeze tag on origin points to, reason[, clone]). The tag is listed with ``ls-remote`` and its
    commit cloned by ``foul_lock._clone_tag`` into a fresh temporary directory (``scratch`` when given; the clone is
    then returned for reading its tree); the clone must resolve to the listed commit. Neither step uses this
    checkout's configuration or object store."""
    url, reason = fetch_url()
    if url is None:
        return (None, reason) if scratch is None else (None, reason, None)
    owned = None
    if scratch is None:
        owned = tempfile.TemporaryDirectory(prefix="foul-freeze-")
        where = Path(owned.name)
    else:
        where = Path(scratch)
    try:
        ref = f"refs/tags/{FREEZE_TAG}"
        listing = _git("ls-remote", "--tags", url, ref, f"{ref}^{{}}", timeout=FETCH_TIMEOUT, cwd=where)
        if listing is None:
            return _tag_result(scratch, None, f"git ls-remote {REMOTE} failed")
        refs: dict[str, list[str]] = {}
        for line in listing.splitlines():
            sha, tab, name = line.partition("\t")
            if tab:
                refs.setdefault(name.strip(), []).append(sha.strip())
        direct = refs.get(ref, [])
        if len(direct) != 1:
            return _tag_result(scratch, None, f"tag {FREEZE_TAG} is not on {REMOTE}")
        peeled = refs.get(f"{ref}^{{}}", direct)
        if len(peeled) != 1 or not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", o) for o in (direct[0], peeled[0])):
            return _tag_result(scratch, None, "ls-remote returned a malformed tag listing")
        clone = foul_lock._clone_tag(url, where)
        if clone is None:
            return _tag_result(scratch, None, f"git clone of {FREEZE_TAG} from {REMOTE} failed")
        commit = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", cwd=clone)
        if commit is None or commit.strip() != peeled[0]:
            return _tag_result(scratch, None, f"tag {FREEZE_TAG} on {REMOTE} does not resolve to the listed commit")
        commit = commit.strip()
        return (commit, "") if scratch is None else (commit, "", clone)
    finally:
        if owned is not None:
            owned.cleanup()


def _tag_result(scratch, commit, reason):
    return (commit, reason) if scratch is None else (commit, reason, None)


def remote_branch_blob(branch: str, relpath: str) -> tuple[bool, bytes | None]:
    """(present, bytes) of ``relpath`` at the tip of origin's ``branch`` (``foul_lock.BRANCH`` only), read from a
    fresh hardened clone (``foul_lock._clone_tip``)."""
    if branch != foul_lock.BRANCH:
        raise FreezeError(f"only {REMOTE}/{foul_lock.BRANCH} is read")
    url, reason = fetch_url()
    if url is None:
        raise FreezeError(reason)
    with tempfile.TemporaryDirectory(prefix="foul-freeze-") as scratch:
        clone = foul_lock._clone_tip(url, Path(scratch))
        if clone is None:
            raise FreezeError(f"git clone of {REMOTE}/{branch} failed")
        if _git("cat-file", "-e", f"HEAD:{relpath}", cwd=clone, timeout=FETCH_TIMEOUT) is None:
            return False, None
        data = _git("cat-file", "blob", f"HEAD:{relpath}", binary=True, cwd=clone, timeout=FETCH_TIMEOUT)
        if data is None:
            raise FreezeError(f"git cannot read {relpath} on {REMOTE}/{branch}")
        return True, data


# Record refs the Stage 5 runner writes (foul_runner.PROSPECTIVE_RECORD_REF); the only non-branch refs read on origin.
RECORD_REF = re.compile(r"refs/foul-runner/[a-z0-9][a-z0-9-]*")


def remote_ref_blob(ref: str, relpath: str) -> tuple[str | None, bytes | None]:
    """(commit, bytes) of ``relpath`` at origin's record ref ``ref`` (``RECORD_REF``): (None, None) when origin has
    no such ref, (commit, None) when the file is absent there. The ref is listed with ``ls-remote`` and fetched
    (depth 1, blobs on demand) into a fresh hardened clone (``foul_lock._clone_tip``); the fetched commit must be
    the listed one. Neither step uses this checkout's refs, configuration or object store."""
    if not RECORD_REF.fullmatch(ref):
        raise FreezeError(f"{ref} is not a runner record ref")
    url, reason = fetch_url()
    if url is None:
        raise FreezeError(reason)
    with tempfile.TemporaryDirectory(prefix="foul-freeze-") as scratch:
        listing = _git("ls-remote", url, ref, timeout=FETCH_TIMEOUT, cwd=scratch)
        if listing is None:
            raise FreezeError(f"git ls-remote {REMOTE} failed")
        listed = [sha.strip() for sha, tab, name in (line.partition("\t") for line in listing.splitlines())
                  if tab and name.strip() == ref]
        if not listed:
            return None, None
        if len(listed) != 1 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", listed[0]):
            raise FreezeError(f"ls-remote returned a malformed listing of {ref}")
        clone = foul_lock._clone_tip(url, Path(scratch))
        if clone is None:
            raise FreezeError(f"git clone from {REMOTE} failed")
        if _git("fetch", "--quiet", "--no-tags", "--depth", "1", "--filter=blob:none", "origin",
                f"+{ref}:refs/foul-freeze/record", cwd=clone, timeout=FETCH_TIMEOUT) is None:
            raise FreezeError(f"git fetch of {ref} from {REMOTE} failed")
        commit = _git("rev-parse", "--verify", "--quiet", "refs/foul-freeze/record^{commit}", cwd=clone)
        if commit is None or commit.strip() != listed[0]:
            raise FreezeError(f"{ref} on {REMOTE} moved while it was read")
        commit = commit.strip()
        if _git("cat-file", "-e", f"{commit}:{relpath}", cwd=clone, timeout=FETCH_TIMEOUT) is None:
            return commit, None
        data = _git("cat-file", "blob", f"{commit}:{relpath}", binary=True, cwd=clone, timeout=FETCH_TIMEOUT)
        if data is None:
            raise FreezeError(f"git cannot read {relpath} at {ref} on {REMOTE}")
        return commit, data


def clean_tag_checkout_problems(extra_allowed=()) -> list[str]:
    """Problems unless this checkout is a clean checkout of the freeze tag's commit on origin.

    HEAD must be the tag's commit or a descendant of it whose committed changes since the tag touch only
    ``extra_allowed`` paths (the results ledger is committed between seasons: spec section 11, single scoring), and
    the working tree may differ from HEAD only under those paths (the ledger, the attempt markers, the run's output
    and, for the prospective run, the registry). Code, specification and data therefore equal the tag's bytes."""
    commit, reason = remote_tag_commit()
    if commit is None:
        return [reason]
    prefixes = tuple(str(p).rstrip("/") for p in extra_allowed)

    def allowed(path: str) -> bool:
        return any(path == pre or path.startswith(pre + "/") for pre in prefixes)

    problems = []
    head = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head is None:
        problems.append("no HEAD commit")
    elif head.strip() != commit:
        if _git("merge-base", "--is-ancestor", commit, "HEAD") is None:
            problems.append("HEAD is neither the freeze tag's commit nor a descendant of it")
        else:
            changed = _git("diff", "--name-only", "-z", "--no-renames", commit, "HEAD")
            if changed is None:
                problems.append("git diff against the tag failed")
            else:
                problems += [f"committed after the tag outside the ledger, attempt and output paths: {path}"
                             for path in filter(None, changed.split("\0")) if not allowed(path)]
    status = _git("status", "--porcelain=v1", "--untracked-files=all", "--no-renames", "-z")
    if status is None:
        return [*problems, "git status failed"]
    for item in filter(None, status.split("\0")):
        path = item[3:]
        if not allowed(path):
            problems.append(f"working tree differs from the tag: {path}")
    return problems


def _blob(commit: str, relpath: str, cwd=None) -> bytes | None:
    return _git("cat-file", "blob", f"{commit}:{relpath}", binary=True, cwd=cwd)


def blobs(commit: str, relpaths, cwd=None) -> dict:
    """``{path: bytes or None}`` for files in ``commit``'s tree, read in one ``git cat-file --batch``."""
    paths = list(dict.fromkeys(relpaths))
    if not paths:
        return {}
    if any("\n" in p for p in paths):
        raise FreezeError("paths with newlines cannot be read")
    request = "".join(f"{commit}:{p}\n" for p in paths).encode()
    data = _git("cat-file", "--batch", stdin=request, timeout=FETCH_TIMEOUT, cwd=cwd)
    if data is None:
        raise FreezeError("git cat-file --batch failed")
    out, pos = {}, 0
    for path in paths:
        end = data.index(b"\n", pos)
        header = data[pos:end].split()
        pos = end + 1
        if len(header) == 3 and header[1] == b"blob":
            size = int(header[2])
            out[path] = data[pos:pos + size]
            pos += size + 1
        elif len(header) == 3:  # a tree or other object: never a file
            pos += int(header[2]) + 1
            out[path] = None
        else:  # "<request> missing" / "ambiguous"
            out[path] = None
    return out


# --- verification --------------------------------------------------------------------

def _compare(expected: Mapping, actual: Mapping) -> list[str]:
    problems = []
    for key in sorted(set(expected) | set(actual)):
        if key not in actual:
            problems.append(f"missing {key}")
        elif key not in expected:
            problems.append(f"unexpected {key}")
        elif expected[key] != actual[key]:
            problems.append(f"changed {key}")
    return problems


def _check(checks: dict, name: str, func) -> None:
    try:
        problems = func()
    except Exception as exc:  # every failure is a failed check, never an exception
        problems = [f"{type(exc).__name__}: {exc}"]
    checks[name] = {"ok": not problems, "problems": problems}


def verify_report(manifest=None, *, deep: bool = False, check_git: bool = True) -> dict:
    """Recompute every bound hash from disk and check the tag on origin; per-check detail.

    ``deep`` also checks that every locked feature and lineup file the bound manifests list exists (its bytes are
    checked against the manifest by ``foul_lock`` when it is read). ``check_git=False`` is for diagnostics only;
    ``verify`` always checks git.
    """
    checks: dict = {}
    report = {"freeze_version": FREEZE_VERSION, "ok": False, "manifest": MANIFEST_RELPATH, "manifest_sha256": None,
              "tag": FREEZE_TAG, "tag_commit": None, "checks": checks,
              "checked_at_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        canonical = manifest_path()
        given = canonical if manifest is None else Path(manifest)
        if given.resolve() != canonical.resolve():
            raise FreezeError(f"the freeze manifest must be {MANIFEST_RELPATH} in the repository")
        data = canonical.read_bytes()
        frozen = json.loads(data.decode("utf-8"))
        if frozen.get("freeze_version") != FREEZE_VERSION or frozen.get("freeze_tag") != FREEZE_TAG:
            raise FreezeError("manifest version or tag differs from this module")
    except Exception as exc:
        checks["manifest"] = {"ok": False, "problems": [f"{type(exc).__name__}: {exc}"]}
        return report
    report["manifest_sha256"] = sha256_bytes(data)
    checks["manifest"] = {"ok": True, "problems": []}

    def modules():
        return _compare(frozen["modules"], module_hashes(tuple(frozen["modules"]))) + \
            _compare({m: None for m in bound_modules()}, {m: None for m in frozen["modules"]})

    def files():
        return _compare(frozen["files"], bound_files(tuple(frozen["files"]))) + \
            _compare({f: None for f in FREEZE_FILES}, {f: None for f in frozen["files"]})

    def models():
        if frozen["models"]["dir"] != repo_relative(repo_path(frozen["models"]["dir"])):
            return ["model directory path is not canonical"]
        return _compare(frozen["models"]["files"], hash_tree(repo_path(frozen["models"]["dir"])))

    def features():
        block = frozen["features"]
        now = feature_block(repo_path(block["dir"]), content_digest=deep)
        return _compare(block, now)

    def inputs():
        problems = []
        for name, block in frozen["inputs"].items():
            kind, files = input_files(repo_path(block["path"]))
            problems += [f"{name}: {p}" for p in _compare({"kind": block["kind"], **block["files"]},
                                                          {"kind": kind, **files})]
        return problems

    def targets():
        now = training_targets(repo_path(frozen["features"]["dir"]))
        return _compare(frozen["training_targets"], now)

    def spec():
        return _compare(frozen["spec"], spec_block(repo_path(frozen["spec"]["path"])))

    def libraries():
        return _compare(frozen["libraries"], library_versions())

    def main_model():
        return _compare(frozen["main_model"], main_model_block(repo_path(frozen["models"]["dir"])))

    def seasons():
        expected = {"training": list(foul_archives.TRAINING), "tuning": foul_archives.TUNING,
                    "test": list(foul_archives.TEST), "development": list(foul_archives.DEVELOPMENT)}
        return _compare(frozen["seasons"], expected)

    def model_commit():
        if not isinstance(frozen.get("model_commit"), Mapping):
            return ["the manifest records no model commit policy"]
        return _compare(frozen["model_commit"], model_commit_block(repo_path(frozen["models"]["dir"]),
                                                                   frozen["models"]["files"]))

    def bindings():
        runner = importlib.import_module(RUNNER_MODULE)
        return runner.freeze_binding_problems(repo_path(frozen["models"]["dir"]), repo_path(frozen["features"]["dir"]),
                                              {name: repo_path(block["path"]) for name, block in
                                               frozen["inputs"].items()})

    for name, func in (("modules", modules), ("files", files), ("models", models), ("features", features),
                       ("inputs", inputs), ("main_model", main_model),
                       ("training_targets", targets), ("spec", spec), ("libraries", libraries),
                       ("seasons", seasons), ("model_commit", model_commit), ("bindings", bindings)):
        _check(checks, name, func)

    if check_git:
        with tempfile.TemporaryDirectory(prefix="foul-freeze-") as scratch:
            state = {}

            def tag():
                commit, reason, clone = remote_tag_commit(scratch)
                state.update(commit=commit, clone=clone)
                report["tag_commit"] = commit
                return [] if commit else [reason]

            def tagged_tree():
                commit, clone = state.get("commit"), state.get("clone")
                if not commit or clone is None:
                    return ["no tagged commit"]
                problems = []
                listed = _git("ls-tree", "-r", "--name-only", commit, "--", frozen["models"]["dir"], cwd=clone,
                              timeout=FETCH_TIMEOUT)
                if listed is None:
                    problems.append("cannot list model files in the tagged commit")
                    listed = ""
                prefix = frozen["models"]["dir"].rstrip("/") + "/"
                committed_models = [p for p in listed.splitlines() if p]
                module_paths = [e["path"] for e in frozen["modules"].values()]
                tree = blobs(commit, [MANIFEST_RELPATH, frozen["spec"]["path"], *frozen["files"], *module_paths,
                                      *committed_models], cwd=clone)
                if tree[MANIFEST_RELPATH] != data:
                    problems.append("the tagged commit does not hold these exact manifest bytes")
                local = [MANIFEST_RELPATH, frozen["spec"]["path"], *frozen["files"], *module_paths,
                         *foul_lock.FREEZE_GATEKEEPER_PATHS]
                problems += [f"local file differs from the tag: {p}" for p in
                             foul_lock.unpublished_files(clone, commit, sorted(set(local)), where=f"tag {FREEZE_TAG}")]
                for name, entry in frozen["modules"].items():
                    blob = tree[entry["path"]]
                    if blob is None or sha256_bytes(blob) != entry["sha256"]:
                        problems.append(f"module {name} in the tagged commit differs")
                for rel, entry in frozen["files"].items():
                    blob = tree[rel]
                    if blob is None or sha256_bytes(blob) != entry["sha256"]:
                        problems.append(f"bound file {rel} in the tagged commit differs")
                blob = tree[frozen["spec"]["path"]]
                if blob is None or sha256_bytes(blob) != frozen["spec"]["sha256"]:
                    problems.append("specification in the tagged commit differs")
                for path in committed_models:
                    rel = path[len(prefix):] if path.startswith(prefix) else None
                    entry = frozen["models"]["files"].get(rel) if rel else None
                    blob = tree[path]
                    if entry is None or blob is None or sha256_bytes(blob) != entry["sha256"]:
                        problems.append(f"model file {path} in the tagged commit differs from the manifest")
                # Spec section 12: the commit holds the model files its policy requires (review finding R4).
                required = (frozen.get("model_commit") or {}).get("committed") or []
                absent = sorted(set(prefix + rel for rel in required) - set(committed_models))
                if not required:
                    problems.append("the manifest names no model files the freeze commit must hold")
                problems += [f"the tagged commit lacks model file {path}" for path in absent]
                return problems

            _check(checks, "tag_on_origin", tag)
            _check(checks, "tagged_tree", tagged_tree)
    else:
        checks["git_not_checked"] = {"ok": False, "problems": ["check_git=False (diagnostic only)"]}
    report["ok"] = all(c["ok"] for c in checks.values())
    return report


def verify(manifest=None, *, deep: bool = False) -> bool:
    """True only if every bound hash matches and the freeze tag on origin holds this manifest."""
    try:
        return verify_report(manifest, deep=deep)["ok"] is True
    except Exception:
        return False


def loaded_module_problems(manifest: Mapping) -> list[str]:
    """Bound modules already imported in this process whose files differ from the manifest."""
    problems = []
    for name, entry in manifest["modules"].items():
        module = sys.modules.get(f"whistle_research.{name}")
        if module is None:
            continue
        origin = getattr(module, "__file__", None)
        try:
            ok = origin is not None and sha256_file(origin) == entry["sha256"]
        except OSError:
            ok = False
        if not ok:
            problems.append(name)
    return problems


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="write the freeze manifest (once)")
    build.add_argument("--models", type=Path, required=True)
    build.add_argument("--features", type=Path, required=True)
    build.add_argument("--spec", type=Path, default=None)
    build.add_argument("--input", action="append", default=[], metavar="NAME=PATH",
                       help="further input file or directory to bind, e.g. "
                            "sequences=output/foul-study/stage2/sequences")
    check = sub.add_parser("verify", help="recompute every hash and check the tag on origin")
    check.add_argument("--deep", action="store_true", help="also recompute the features.pkl content digest")
    args = parser.parse_args(argv)
    if args.command == "build":
        inputs = {}
        for item in args.input:
            name, sep, value = item.partition("=")
            if not sep:
                parser.error(f"--input needs NAME=PATH, got {item!r}")
            inputs[name] = Path(value)
        manifest = build_manifest(args.models, args.features, args.spec, inputs=inputs)
        print(json.dumps({"manifest": MANIFEST_RELPATH, "modules": len(manifest["modules"]),
                          "model_files": len(manifest["models"]["files"]),
                          "spec_sha256": manifest["spec"]["spec_sha256"]}, indent=2))
        return 0
    report = verify_report(deep=args.deep)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 3


if __name__ == "__main__":
    sys.exit(main())
