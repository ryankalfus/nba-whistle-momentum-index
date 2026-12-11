"""Fail-closed guards for the foul-predictor study (`foul-predictor-v1`).

Two guards, both owner rules from 2026-12-11:

1. Legacy outcome artifacts. Foul-study code must never open the old outcome
   files: root ``wmi_*.csv``, anything under ``site-data/``,
   ``research/hypotheses_2026_09_12/cdnnba_*_games.csv``, and the L2M
   ``box.csv`` (never for crews) and ``attendance.csv`` (not before the crowd
   subset stage; lifting it needs an explicit, documented change here).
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
   Stage 2 extends this helper; it does not replace it.

3. Forbidden predictors. ``assert_no_forbidden_predictors`` refuses a feature set
   that contains the target or a whole-game quantity derived from recorded calls
   (play-by-play ``officialId`` appears only on events an official called), or a
   source/missingness flag whose meaning differs by source. Stage 2's leakage
   guard calls it on every design matrix.
"""

from __future__ import annotations

import _io
import builtins
import fnmatch
import functools
import io
import os
import pathlib
import re
import tarfile
from collections.abc import Iterable, Mapping

from whistle_research import foul_archives

# Legacy outcome files; L2M box scores (never a crew source); L2M attendance (Stage 1 forbids it).
FORBIDDEN_NAME_PATTERNS = ("wmi_*.csv*", "cdnnba_*_games.csv*", "box.csv*", "attendance.csv*")
FORBIDDEN_DIR = "site-data"
_PANDAS_READERS = ("read_csv", "read_table", "read_json", "read_parquet", "read_excel", "read_pickle")
_SEASON = re.compile(r"^\d{4}-\d{2}$")


# Never model features (Stage 1, 2026-12-11). `crew_known` and `crew_source` may only mark the
# crew feature missing; `crew_pbp`/`n_pbp_officials` are whole-game sets of officials who made a
# recorded call and are kept out of the committed metadata altogether.
FORBIDDEN_PREDICTORS = frozenset({
    "outcome", "foul_drawn_ids", "crew_pbp", "n_pbp_officials", "crew_pbp_everywhere",
    "crew_known", "crew_source",
})


class ForbiddenPredictor(ValueError):
    """A feature set contains a target or a quantity not available at possession start."""


class LegacyOutcomeAccess(PermissionError):
    """A foul-study module tried to open a legacy outcome artifact."""


class ProtectedOutcomeSummary(PermissionError):
    """An outcome summary was requested for a season under the outcome lock."""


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


def check_path(path) -> None:
    if is_forbidden(path):
        _state["violations"].append(os.fsdecode(os.fspath(path)))
        raise LegacyOutcomeAccess(f"foul-study code may not open legacy outcome artifact: {path}")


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

def assert_no_forbidden_predictors(columns: Iterable[str]) -> None:
    """Raise ``ForbiddenPredictor`` if any column name is in ``FORBIDDEN_PREDICTORS``."""
    bad = sorted({str(c) for c in columns if str(c).lower() in FORBIDDEN_PREDICTORS})
    if bad:
        raise ForbiddenPredictor(f"forbidden predictors in feature set: {bad}")


# --- Outcome lock -----------------------------------------------------------

def protected_seasons(phase: int) -> tuple[str, ...]:
    """Seasons whose outcomes may not be summarized in lock ``phase`` (1 or 2)."""
    if phase == 1:
        return tuple(foul_archives.PROTECTED_PHASE1)
    if phase == 2:
        return tuple(foul_archives.PROTECTED_PHASE2)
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
