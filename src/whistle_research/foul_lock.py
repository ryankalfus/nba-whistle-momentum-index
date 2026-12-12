"""Outcome lock for the foul-predictor study (`foul-outcome-lock-v1`).

Targets (per-possession outcomes) are stored one season per file,
``<outdir>/targets/<season>.pkl``, by ``write_targets`` and read only through
``load_targets``, which raises ``OutcomeLocked`` for any season locked at that
moment. ``foul_guard`` refuses every other open of those files. Three helpers read every
season whatever the lock state because they return no outcome value: ``target_keys``
(identifying columns only, for alignment audits), ``copy_targets`` (re-stores a target
directory row-aligned to a key frame and returns only the new manifest) and
``stored_content_sha256`` (one canonical content sha256 per bound season of a stored table or
of the targets, for ``foul_prospective``'s Stage 2 reproduction gate).

Every other outcome-bearing table is locked the same way (Stage 2 review, 2026-12-11): the
feature table reproduces the targets (``lag_1`` of the next possession is ``y_any``; the
change in the ``*_committed_so_far`` counts is ``n_counted``) and the state, tally, crowd and
event-history tables hold foul counts, foul-based rates and scores. ``write_locked_frame`` /
``write_locked_arrays`` store them as ``<outdir>/locked/<table>/<season>[.<part>].pkl|.npz``
plus ``manifest.json`` (sha256 and row counts only, never file sizes); ``foul_guard`` refuses
every other open of those files. ``load_locked_frame`` / ``load_locked_arrays`` check the lock
for the requested seasons before touching any file; ``locked_keys`` returns key columns only;
``load_locked_frame_for_build`` returns every season but only to the registered feature
builders (``BUILD_READERS``), which write tables, never summaries.

The lock state is derived from git on every check, never from a local flag,
environment variable or argument:

- Phase 1 (2022-23 to 2025-26 locked) lifts only when ``main`` fetched from the
  study repository contains ``docs/FOUL_PREDICTOR_SPEC.md`` with exactly one line
  ``spec_sha256: <64 hex>`` equal to
  ``whistle_research.foul_spec.specification_sha256()`` computed locally, AND every
  repository file the specification binds (``foul_spec.bound_repository_paths()``:
  the document, the bar, the Stage 1 and Stage 2 artifacts, every bound module, both
  lock files) is identical to its blob at that fetched tip (``unpublished_files`` is
  empty; Stage 3, 2026-12-11). A hash line pushed without the code and data it binds
  therefore lifts nothing. The comparison downloads no blob: it compares the object ids
  that ``git ls-tree`` lists in the fetched tree with ``git hash-object --no-filters`` of
  the local files. Gitignored data (archives, output tables) is bound only by the
  hashes inside the specification. A failed fetch, a missing or malformed spec, a
  missing ``foul_spec`` module or any error keeps it locked. Phase 1 also lifts through
  the verified freeze tag (below), so a clean checkout of the tag stays self-sufficient
  after later edits on ``main`` (Stage 3 review, 2026-12-11).
- The freeze tag ``foul-spec-v1-freeze`` is verified here, not by the module it gates
  (``_freeze_tag``): ``ls-remote`` lists it, the commit it names is cloned (bare, depth 1,
  blobs on demand) into a fresh temporary directory and must be the listed commit; its
  spec line must equal the local ``specification_sha256()``, and every bound repository
  file, the gatekeepers ``foul_freeze``, ``foul_lock`` and ``foul_guard``
  (``FREEZE_GATEKEEPER_PATHS``) and the freeze manifest (``FREEZE_MANIFEST``) must be
  regular files identical to their blobs at the tag. A local edit to ``foul_freeze.py``,
  a local manifest or a tag on a commit without a manifest verifies nothing.
- Phase 2 (2024-25 and 2025-26 locked) lifts only after phase 1, when the freeze tag is
  verified and ``whistle_research.foul_freeze.verify()``, imported from this checkout's
  ``src/whistle_research/foul_freeze.py`` (the file compared with the tag), returns
  exactly ``True``.
- Phase 3 (2026-27 locked; foul-predictor-v1.1, 2026-12-11). 2026-27 is not a study season at all
  (refused as unknown everywhere: reads, writes, manifests) unless this checkout holds a complete,
  verified prospective registry (``foul_prospective.read_registry(REPO_ROOT, require_stage1=True)``;
  ``study_seasons``). With one, it is a locked season until phase 3 lifts (``_phase3``): only after
  phase 2 (the verified freeze tag and ``foul_freeze.verify()``), when every file of the registry
  directory on ``main``'s tip (cloned fresh, as for phase 1) is identical to the local file and the
  local registry verifies against its sha256s (receipt -> registry -> source manifest), AND this checkout
  is a clean checkout of the verified freeze tag with only the registry directory added
  (``_tag_checkout_problems``: git is asked about ``REPO_ROOT`` itself (``--work-tree``; its top level must
  be ``REPO_ROOT``), never a work tree this checkout's configuration names; ``HEAD`` is the tag commit;
  every file of the tag's tree, cloned fresh, is identical locally; every index entry is in the tag or the
  registry directory on ``main``; every untracked file not ignored by the per-directory ``.gitignore``
  files is in the registry directory on ``main``; no ignored ``.gitignore`` hides files; no ignored file
  under ``src/`` other than ``__pycache__/``, ``*.egg-info/`` and ``.DS_Store``, and no ignored sourceless module
  (``*.pyc``, ``*.pyo``, ``*.pyd``) outside ``__pycache__/`` and ``.venv/``, could shadow the tag's code).
  The run's own single-scoring records are the one exception (``phase3_record``): the results ledger
  (``RESULTS_LEDGER``) may differ from the tag and attempt markers ``RESULTS_ATTEMPTS/<season>.json`` may
  exist, because the frozen single-scoring rule writes them before ``load_targets``. The run's output
  belongs outside the checkout or under the gitignored ``output/`` (``prospective_output_problems``).
  ``phase_in_force`` keeps describing phases 1 and 2; phase 3 is reported in ``lock_state()['phase3']`` and
  through ``locked_seasons``. Even after it lifts, 2026-27 is read only from a prospective Stage 2 build
  that ``foul_prospective.verify_stage2`` accepts (``load_targets``, ``load_locked_frame``,
  ``load_locked_arrays``).
- 2020-21 and 2021-22 (development seasons) are always readable, without git.

``origin`` must point at the study's GitHub repository (``EXPECTED_ORIGIN``). The fetch
and ``ls-remote`` never run in this checkout (Stage 2 second review, 2026-12-11): ``main``'s
tip is cloned (bare, depth 1, no blobs but the spec's) into a fresh temporary directory, and
``ls-remote`` runs there, against a URL built from ``EXPECTED_ORIGIN``
(``fetch_url``; the configured origin only chooses HTTPS or SSH), so no local
configuration (a URL-scoped ``http.<url>.sslVerify=false``, ``http.curloptResolve``, a
re-pointed or ``file://`` remote, a hand-moved ref) can stand in for a push. git is run by
absolute path from fixed system directories (``TRUSTED_GIT_DIRS``, never the caller's
``PATH``; the path is recorded in ``lock_state``), with a fixed environment (no ``GIT_*``
or other caller variable, ``PATH`` = the trusted directories, ``HOME`` from the user
database, no system or global git configuration) and command-line settings that keep TLS
verification on, drop proxies and disable hooks. User-level ssh configuration still
applies to an SSH origin. Tests replace the module constants ``REPO_ROOT`` and
``EXPECTED_ORIGIN`` (an absolute local path there); production code never does.

Padding (Stage 2 second review, 2026-12-11). A pickled target file grows with its season's foul
count (foul-identity lists) and a compressed event file with its events, so ``stat`` or ``ls -l``
would reveal a protected season's outcomes. Every target and locked file is therefore stored as
``PAD_MAGIC`` + payload length + payload + zero padding, padded to exactly ``base + per_row * rows``
bytes: ``rows`` is the file's row count (possessions or games, never outcome-based; for event files
the archive's selected possessions) and ``per_row`` is fixed per write from the development seasons
only (``PAD_HEADROOM`` times their largest payload per row). A payload over its budget fails the
write. The manifests record ``base`` and ``per_row``; loaders check the exact padded size.

Stage 1 cohort inputs. ``rows.selected.jsonl``, ``rows_<archive>.jsonl`` and ``team_foul_states.jsonl``
hold every season's targets and foul counts; ``foul_guard`` refuses them by name. Stage 2 reads them
only here: ``cohort_file_sha256`` (hash only), ``cohort_selected_subset_sha256`` (hashes of some archives'
selected rows and states only; ``foul_prospective``'s bound reproduction), ``cohort_identity_rows`` (identity
fields only, any caller) and ``open_cohort_file_for_build`` (full rows, only for ``COHORT_BUILD_READERS``).

``lock_state()`` returns the full state for receipts. ``summarize_guard`` is the
check analysis code calls (or uses as a decorator) before printing, plotting,
modelling or aggregating outcomes; it extends
``foul_guard.assert_no_protected_summary`` with the phase now in force.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import functools
import hashlib
import importlib
import io
import json
import math
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from whistle_research import foul_archives, foul_guard, foul_prospective

LOCK_VERSION = "foul-outcome-lock-v1"
# v2 (Stage 2 review): manifests hold sha256 and rows only (no file sizes). v3 (second review): padded files.
TARGETS_VERSION = "foul-targets-v3"
LOCKED_VERSION = "foul-locked-table-v2"
PAD_FORMAT = "foul-pad-v1"
PAD_MAGIC = b"FOULPAD1"
_PAD_HEADER = len(PAD_MAGIC) + 8
PAD_BASE = 1 << 16  # bytes per file on top of the per-row budget (pickle and npz headers)
PAD_HEADROOM = 1.5  # per-row budget = PAD_HEADROOM x the largest development-season payload per row
REPO_ROOT = Path(__file__).resolve().parents[2]
REMOTE = "origin"
BRANCH = "main"
EXPECTED_ORIGIN = "github.com/ryankalfus/nba-whistle-momentum-index"
SPEC_PATH = "docs/FOUL_PREDICTOR_SPEC.md"
SPEC_MODULE = "whistle_research.foul_spec"
FREEZE_TAG = "foul-spec-v1-freeze"
FREEZE_MODULE = "whistle_research.foul_freeze"
# Files the freeze tag must hold identically to this checkout before foul_freeze.verify() is even imported
# (Stage 3 review, 2026-12-11): the gatekeepers (foul_freeze first: the module that runs must be this file) and
# the freeze manifest. foul_spec declares the same paths (freeze_protocol()).
FREEZE_GATEKEEPER_PATHS = tuple(f"src/whistle_research/{name}.py"
                                for name in ("foul_freeze", "foul_lock", "foul_guard"))
FREEZE_MANIFEST = "research/foul_predictors_2026_12_11/freeze/freeze_manifest.json"
FETCH_TIMEOUT = 120
GIT_TIMEOUT = 30
SEASONS = tuple(sorted({entry["season"] for entry in foul_archives.ARCHIVES.values()}))
ALWAYS_READABLE = tuple(foul_archives.DEVELOPMENT)
# Outcome-lock phase 3 (foul-predictor-v1.1): the prospective season exists only through a verified registry.
PROSPECTIVE_SEASON = foul_prospective.SEASON
PROSPECTIVE_DIR = foul_prospective.REGISTRY_DIR
# The single-scoring records (spec Section 12): the runner appends to the ledger and writes its attempt marker
# before load_targets, so a phase-3 checkout may differ from the tag there and nowhere else (``phase3_record``;
# foul_spec.RESULTS_LEDGER and RESULTS_ATTEMPTS, checked).
RESULTS_LEDGER = "research/foul_predictors_2026_12_11/results/scoring_ledger.json"
RESULTS_ATTEMPTS = "research/foul_predictors_2026_12_11/results/attempts"
# The gitignored directory where an in-checkout run writes its output (or anywhere outside the checkout).
OUTPUT_DIR = "output"
# Ignored paths that may exist in a phase-3 checkout without shadowing the tag's code.
_IGNORED_CODE_ALLOWED = ("__pycache__",)
_IGNORED_HARMLESS_NAMES = (".DS_Store",)   # Finder metadata, never importable
_SOURCELESS_SUFFIXES = (".pyc", ".pyo", ".pyd")
TARGET_SUBDIR = foul_guard.TARGET_DIR_NAME
LOCKED_SUBDIR = foul_guard.LOCKED_DIR_NAME
MANIFEST = "manifest.json"
# git is found only here, never on the caller's PATH; the child process gets this PATH too.
TRUSTED_GIT_DIRS = ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin")
# Caller variables passed to git (locale and the ssh agent); everything else is fixed below.
_GIT_ENV_KEEP = ("LANG", "LC_ALL", "LC_CTYPE", "SSH_AUTH_SOCK", "TMPDIR")
# Command-line settings override every configuration file, including the repository's own.
_GIT_SETTINGS = ("http.sslVerify=true", "http.proxy=", f"remote.{REMOTE}.proxy=", "core.hooksPath=" + os.devnull,
                 "core.fsmonitor=false", "core.sshCommand=ssh")
# Functions (file, name) that may read every season of a locked table: feature builders that write
# tables, never summaries (``load_locked_frame_for_build``).
BUILD_READERS = (("foul_features.py", "run"),)
# Functions (file, name) that may read full Stage 1 cohort rows (targets included): the in-game builder's
# per-archive readers, which return rows only to ``foul_state.process_archive`` (``open_cohort_file_for_build``).
COHORT_BUILD_READERS = (("foul_state.py", "_read_selected"), ("foul_state.py", "_read_states"))
# Fields of a Stage 1 cohort row that identify the possession and carry no outcome, foul count or score.
COHORT_IDENTITY_FIELDS = ("game_id", "possession_number", "season", "game_type", "date", "archive", "period",
                          "clock", "offense_team_id", "defense_team_id", "home_defense", "start_type")
_TABLE = re.compile(r"^[a-z][a-z0-9_]*$")
_PART = re.compile(r"^[A-Za-z0-9_-]+$")
# Identifying columns of a stored target row (never outcomes); see ``target_keys``/``copy_targets``.
KEY_COLUMNS = ("game_id", "possession_number", "season", "game_type", "date")
_SHA =re.compile(r"[0-9a-f]{64}")
_SPEC_LINE = re.compile(r"spec_sha256:\s*([0-9a-f]{64})")
_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# foul_spec function listing the repository paths the specification binds (phase 1 compares each with main).
SPEC_BOUND_PATHS = "bound_repository_paths"
# Modes of a regular file in a git tree (a symlink, submodule or tree never counts as a published file).
_FILE_MODES = ("100644", "100755")

assert not set(ALWAYS_READABLE) & set(foul_archives.PROTECTED_PHASE1)
assert set(foul_archives.PROTECTED_PHASE2) <= set(foul_archives.PROTECTED_PHASE1)
assert PROSPECTIVE_SEASON not in SEASONS

_ACCESS_LOG: list[dict] = []


class OutcomeLocked(foul_guard.ProtectedOutcomeSummary):
    """Outcomes were requested for a season the outcome lock protects right now."""


class TargetsError(RuntimeError):
    """A target store is missing, malformed or does not match its manifest."""


# --- git -------------------------------------------------------------------------

def git_executable() -> str | None:
    """Absolute path of the git used for the lock: first of ``TRUSTED_GIT_DIRS``, never the caller's PATH."""
    found = shutil.which("git", path=os.pathsep.join(TRUSTED_GIT_DIRS))
    return os.path.abspath(found) if found else None


def _git_env(contained=None) -> dict:
    """The fixed git environment; ``contained`` (a directory) stops repository discovery at it."""
    env = {k: os.environ[k] for k in _GIT_ENV_KEEP if k in os.environ}
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        home = os.devnull
    env.update(PATH=os.pathsep.join(TRUSTED_GIT_DIRS), HOME=home, GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    if contained is not None:  # never look for a repository (and its configuration) above ``contained``
        env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(os.path.realpath(contained))
    return env


def _git_settings() -> list[str]:
    settings = list(_GIT_SETTINGS)
    if sys.platform == "darwin":  # the system keychain helper ships with git; config files are ignored
        settings.append("credential.helper=osxkeychain")
    return [arg for setting in settings for arg in ("-c", setting)]


def _git(*args: str, timeout: int = GIT_TIMEOUT, cwd=None, stdin_text: str | None = None) -> str | None:
    """Run the trusted git in ``cwd`` (default ``REPO_ROOT``) with a fixed environment; stdout, or None.

    Outside ``REPO_ROOT`` repository discovery stops at ``cwd``, so no enclosing repository's configuration
    is read. ``stdin_text`` (default: no input) feeds ``--stdin-paths`` style commands.
    """
    executable = git_executable()
    if executable is None:
        return None
    where = str(REPO_ROOT if cwd is None else cwd)
    env = _git_env() if cwd is None else _git_env(contained=where)
    stdin = {"stdin": subprocess.DEVNULL} if stdin_text is None else {"input": stdin_text}
    try:
        done = subprocess.run([executable, *_git_settings(), "-C", where, *args], capture_output=True,
                              text=True, timeout=timeout, env=env, check=False, **stdin)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _scp_like(url: str) -> bool:
    """``user@host:path`` (git's scp-like SSH syntax), not a URL with a scheme."""
    head, sep, _ = url.strip().partition(":")
    return bool(sep) and "@" in head and "/" not in head


def fetch_url(configured: str) -> str | None:
    """The URL the lock fetches: built from ``EXPECTED_ORIGIN``, never the configured string itself.

    ``configured`` (the checkout's ``origin``) must name the study repository and only selects the
    transport: SSH (``git@host:owner/repo.git``) for an ``ssh://`` or scp-like origin, HTTPS otherwise.
    A ``file://``, relative-path or other look-alike origin therefore never reaches git. Tests set
    ``EXPECTED_ORIGIN`` to an absolute local path, which is used as is.
    """
    if normalize_remote_url(configured) != normalize_remote_url(EXPECTED_ORIGIN):
        return None
    if os.path.isabs(EXPECTED_ORIGIN):
        return EXPECTED_ORIGIN
    host, _, path = normalize_remote_url(EXPECTED_ORIGIN).partition("/")
    if not host or path.count("/") != 1:
        return None
    if configured.strip().lower().startswith("ssh://") or _scp_like(configured):
        return f"git@{host}:{path}.git"
    return f"https://{host}/{path}.git"


def normalize_remote_url(url: str) -> str:
    """``https://host/owner/repo.git``, ``git@host:owner/repo`` and ``ssh://...`` -> ``host/owner/repo``."""
    text = url.strip()
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^[^@/]+@", "", text)
    head, sep, tail = text.partition(":")
    if sep and "/" not in head and not tail.startswith("//"):
        text = f"{head}/{tail}"
    text = text.rstrip("/")
    if text.endswith(".git"):
        text = text[:-4]
    return text.lower()


def _origin_url() -> tuple[str | None, str]:
    """(the URL to fetch, "") or (None, why): ``origin`` must name the study repository."""
    url = _git("remote", "get-url", REMOTE)
    if url is None:
        return None, f"no '{REMOTE}' remote"
    target = fetch_url(url)
    if target is None:
        return None, f"'{REMOTE}' is not the study repository"
    return target, ""


def _clone_tip(url: str, directory: Path) -> Path | None:
    """Bare, single-branch clone of ``BRANCH``'s tip into ``directory``: commit and trees only.

    ``--depth 1 --filter=blob:none``: the spec blob is fetched on demand by ``git show`` from the same URL.
    The new repository's only configuration is what ``git clone`` writes for that URL; this checkout's
    configuration is never read. Returns the repository path, or None on any failure.
    """
    target = Path(directory) / "tip.git"
    done = _git("clone", "--quiet", "--bare", "--no-tags", "--single-branch", "--branch", BRANCH, "--depth", "1",
                "--filter=blob:none", url, str(target), timeout=FETCH_TIMEOUT, cwd=directory)
    return None if done is None else target


def _import_optional(name: str):
    """(module, reason): the module, or None and why (absent modules keep the lock)."""
    try:
        return importlib.import_module(name), ""
    except ModuleNotFoundError as exc:
        if exc.name == name:
            return None, f"{name} does not exist"
        return None, f"{name} failed to import: {exc!r}"
    except Exception as exc:  # any import error keeps the lock
        return None, f"{name} failed to import: {exc!r}"


def _local_spec_sha256() -> tuple[str | None, str]:
    module, reason = _import_optional(SPEC_MODULE)
    if module is None:
        return None, reason
    func = getattr(module, "specification_sha256", None)
    if not callable(func):
        return None, f"{SPEC_MODULE}.specification_sha256 is missing"
    try:
        value = func()
    except Exception as exc:
        return None, f"{SPEC_MODULE}.specification_sha256() failed: {exc!r}"
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        return None, f"{SPEC_MODULE}.specification_sha256() did not return 64 lowercase hex characters"
    return value, ""


def _bound_paths() -> tuple[list[str] | None, str]:
    """(sorted repository paths the local specification binds, "") or (None, why); fails closed."""
    module, reason = _import_optional(SPEC_MODULE)
    if module is None:
        return None, reason
    func = getattr(module, SPEC_BOUND_PATHS, None)
    if not callable(func):
        return None, f"{SPEC_MODULE}.{SPEC_BOUND_PATHS} is missing"
    try:
        paths = func()
    except Exception as exc:
        return None, f"{SPEC_MODULE}.{SPEC_BOUND_PATHS}() failed: {exc!r}"
    if isinstance(paths, (str, bytes)) or not isinstance(paths, (list, tuple)):
        return None, f"{SPEC_MODULE}.{SPEC_BOUND_PATHS}() did not return a list of paths"
    bad = [p for p in paths if not _plain_relative_path(p)]
    if bad or not paths or len(set(paths)) != len(paths) or SPEC_PATH not in paths:
        return None, (f"{SPEC_MODULE}.{SPEC_BOUND_PATHS}() must return distinct plain relative paths including "
                      f"{SPEC_PATH}; bad: {sorted(map(str, bad))[:5]}")
    return sorted(paths), ""


def _plain_relative_path(path) -> bool:
    """A repository-relative POSIX path: no leading '/', no empty, '.' or '..' part, no backslash or control
    character (``ls-tree`` runs with literal pathspecs)."""
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        return False
    if any(ord(ch) < 32 or ch == "\x7f" for ch in path):
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _tree_entries(repository: Path, commit: str, paths: list[str]) -> dict | None:
    """{path: (mode, type, object id)} of ``paths`` in ``commit``'s tree (trees only; no blob is fetched)."""
    listing = _git("--literal-pathspecs", "ls-tree", "-r", "-z", "--full-tree", commit, "--", *paths,
                   cwd=repository)
    if listing is None:
        return None
    entries = {}
    for record in listing.split("\0"):
        if not record:
            continue
        head, tab, name = record.partition("\t")
        fields = head.split(" ")
        if not tab or len(fields) != 3:
            return None
        entries[name] = tuple(fields)
    return entries


def _local_object_ids(repository: Path, paths: list[str]) -> tuple[dict | None, list[str]]:
    """({path: blob id of the local file}, problems); ids from ``git hash-object --no-filters`` run in
    ``repository`` (so the object format is the fetched repository's). Only regular files inside
    ``REPO_ROOT`` are hashed; symlinks, directories and missing files are listed as problems."""
    root = os.path.realpath(REPO_ROOT)
    problems, files = [], []
    for rel in paths:
        path = os.path.join(root, rel)
        if os.path.islink(path) or not os.path.isfile(path):
            problems.append(f"{rel} (not a regular local file)")
        elif not os.path.realpath(path).startswith(root + os.sep):
            problems.append(f"{rel} (outside the repository)")
        else:
            files.append(rel)
    if not files:
        return {}, problems
    out = _git("hash-object", "--no-filters", "--", *(os.path.join(root, rel) for rel in files), cwd=repository)
    ids = None if out is None else out.split()
    if ids is None or len(ids) != len(files) or not all(_OID.fullmatch(i) for i in ids):
        return None, problems
    return dict(zip(files, ids)), problems


def unpublished_files(repository, commit: str, paths, where: str = f"{REMOTE}/{BRANCH}") -> list[str]:
    """Bound ``paths`` whose local bytes differ from their blob at ``commit`` in ``repository`` (empty = all
    published). Compares object ids only (``git ls-tree`` of the fetched tree with ``git hash-object
    --no-filters`` of the local file), so no blob is downloaded. Any git failure lists every path. ``where``
    names the fetched ref in the messages."""
    paths = sorted(paths)
    entries = _tree_entries(Path(repository), commit, paths)
    local, problems = _local_object_ids(Path(repository), paths)
    if entries is None or local is None:
        return [f"{rel} (git could not compare it)" for rel in paths]
    for rel in paths:
        entry = entries.get(rel)
        if entry is None:
            problems.append(f"{rel} (not on {where})")
        elif entry[0] not in _FILE_MODES or entry[1] != "blob":
            problems.append(f"{rel} (not a regular file on {where})")
        elif rel in local and local[rel] != entry[2]:
            problems.append(f"{rel} (differs from {where})")
    return sorted(set(problems))


def _clone_tag(url: str, directory: Path) -> Path | None:
    """Bare clone of the commit the freeze tag names (depth 1, blobs on demand) into ``directory``; same rules as
    ``_clone_tip``. Returns the repository path, or None on any failure."""
    target = Path(directory) / "tag.git"
    done = _git("clone", "--quiet", "--bare", "--no-tags", "--single-branch", "--branch", FREEZE_TAG, "--depth", "1",
                "--filter=blob:none", url, str(target), timeout=FETCH_TIMEOUT, cwd=directory)
    return None if done is None else target


def _published(fresh: Path, commit: str, where: str, extra=()) -> dict:
    """Does ``commit`` (in the fresh clone ``fresh``) publish this checkout's specification?

    True only when its ``SPEC_PATH`` holds exactly one ``spec_sha256: <64 hex>`` line equal to the local
    ``specification_sha256()`` and every bound repository path (plus ``extra``) is identical to its blob there.
    """
    out = {"ok": False, "reason": "", "spec_blob": None, "spec_sha256_pushed": None, "spec_sha256_local": None,
           "bound_files": None, "unpublished_bound_files": None}
    blob = _git("rev-parse", "--verify", "--quiet", f"{commit}:{SPEC_PATH}", cwd=fresh)
    text = _git("show", f"{commit}:{SPEC_PATH}", cwd=fresh, timeout=FETCH_TIMEOUT)
    if blob is None or text is None:
        return {**out, "reason": f"{SPEC_PATH} is not on {where}"}
    out["spec_blob"] = blob.strip()
    lines = [line.strip() for line in text.splitlines() if line.strip().lower().startswith("spec_sha256")]
    matches = [_SPEC_LINE.fullmatch(line) for line in lines]
    if len(lines) != 1 or matches[0] is None:
        return {**out, "reason": f"{SPEC_PATH} on {where} must hold exactly one 'spec_sha256: <64 hex>' line"}
    out["spec_sha256_pushed"] = matches[0].group(1)
    local, reason = _local_spec_sha256()
    out["spec_sha256_local"] = local
    if local is None:
        return {**out, "reason": reason}
    if local != out["spec_sha256_pushed"]:
        return {**out, "reason": f"spec_sha256 on {where} differs from the local specification_sha256()"}
    # The hash line alone lifts nothing: every bound repository file must be published there too.
    paths, reason = _bound_paths()
    if paths is None:
        return {**out, "reason": reason}
    paths = sorted({*paths, *extra})
    out["bound_files"] = len(paths)
    problems = unpublished_files(fresh, commit, paths, where=where)
    out["unpublished_bound_files"] = problems
    if problems:
        return {**out, "reason": f"{len(problems)} bound file(s) are not identical on {where}: "
                                 + "; ".join(problems[:5]) + (" ..." if len(problems) > 5 else "")}
    return {**out, "ok": True}


def _phase1() -> dict:
    """Phase 1 against ``main``'s tip on the study repository (the verified freeze tag is the other route)."""
    out = {"lifted": False, "via": None, "reason": "", "origin_main": None, "spec_blob": None,
           "spec_sha256_pushed": None, "spec_sha256_local": None, "fetched_from": None,
           "bound_files": None, "unpublished_bound_files": None}
    url, reason = _origin_url()
    if url is None:
        return {**out, "reason": reason}
    out["fetched_from"] = url
    where = f"{REMOTE}/{BRANCH}"
    with tempfile.TemporaryDirectory(prefix="foul-lock-") as scratch:
        fresh = _clone_tip(url, Path(scratch))
        if fresh is None:
            return {**out, "reason": f"git fetch {REMOTE} {BRANCH} failed"}
        commit = _git("rev-parse", "--verify", "--quiet", f"refs/heads/{BRANCH}^{{commit}}", cwd=fresh)
        if commit is None:
            return {**out, "reason": f"{where} does not resolve"}
        out["origin_main"] = commit.strip()
        check = _published(fresh, out["origin_main"], where)
    out.update({k: v for k, v in check.items() if k not in ("ok", "reason")})
    if not check["ok"]:
        return {**out, "reason": check["reason"]}
    return {**out, "lifted": True, "via": where,
            "reason": "pushed specification matches the local specification hash and every bound file is identical "
                      f"on {where}"}


def _freeze_tag() -> dict:
    """The freeze tag on the study repository, verified by this module (Stage 3 review, 2026-12-11).

    ``ls-remote`` finds the tag; the commit it names is cloned (bare, depth 1, blobs on demand) into a fresh
    temporary directory with the hardened git and must be the commit ``ls-remote`` listed. Verified only when
    that commit publishes this checkout's specification (``_published``: its spec line equals the local
    ``specification_sha256()`` and every bound repository path is identical there) AND the gatekeepers
    (``FREEZE_GATEKEEPER_PATHS``: ``foul_freeze``, ``foul_lock``, ``foul_guard``) and the freeze manifest are
    regular files identical to their blobs at the tag. A local manifest, a local edit to a gatekeeper or a tag on
    a commit without a manifest therefore verifies nothing.
    """
    out = {"verified": False, "reason": "", "tag": FREEZE_TAG, "tag_object": None, "tag_commit": None,
           "spec_sha256_pushed": None, "spec_sha256_local": None, "bound_files": None,
           "unpublished_bound_files": None}
    url, reason = _origin_url()
    if url is None:
        return {**out, "reason": reason}
    ref = f"refs/tags/{FREEZE_TAG}"
    where = f"{REMOTE} tag {FREEZE_TAG}"
    with tempfile.TemporaryDirectory(prefix="foul-lock-") as scratch:  # outside this checkout and its config
        listing = _git("ls-remote", "--tags", url, ref, f"{ref}^{{}}", timeout=FETCH_TIMEOUT, cwd=scratch)
        if listing is None:
            return {**out, "reason": f"git ls-remote {REMOTE} failed"}
        refs: dict[str, list[str]] = {}
        for line in listing.splitlines():
            oid, tab, name = line.partition("\t")
            if tab:
                refs.setdefault(name, []).append(oid)
        if len(refs.get(ref, ())) != 1:
            return {**out, "reason": f"tag {FREEZE_TAG} is not on {REMOTE}"}
        out["tag_object"] = refs[ref][0]
        peeled = refs.get(f"{ref}^{{}}", [out["tag_object"]])
        if len(peeled) != 1 or not all(_OID.fullmatch(o) for o in (out["tag_object"], peeled[0])):
            return {**out, "reason": "ls-remote returned a malformed tag listing"}
        fresh = _clone_tag(url, Path(scratch))
        if fresh is None:
            return {**out, "reason": f"git clone of {FREEZE_TAG} from {REMOTE} failed"}
        commit = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", cwd=fresh)
        if commit is None or commit.strip() != peeled[0]:
            return {**out, "reason": f"tag {FREEZE_TAG} on {REMOTE} does not resolve to the commit ls-remote listed"}
        out["tag_commit"] = commit.strip()
        check = _published(fresh, out["tag_commit"], where, extra=(*FREEZE_GATEKEEPER_PATHS, FREEZE_MANIFEST))
    out.update({k: check[k] for k in ("spec_sha256_pushed", "spec_sha256_local", "bound_files",
                                      "unpublished_bound_files")})
    if not check["ok"]:
        return {**out, "reason": check["reason"]}
    return {**out, "verified": True,
            "reason": f"{where} publishes the local specification, every bound file, the gatekeepers and the manifest"}


def _phase2(tag: dict) -> dict:
    out = {"lifted": False, "reason": "", "tag": FREEZE_TAG, "tag_object": tag.get("tag_object"),
           "tag_commit": tag.get("tag_commit"), "verify": None}
    if not tag.get("verified"):
        return {**out, "reason": tag.get("reason") or f"tag {FREEZE_TAG} is not verified"}
    module, reason = _import_optional(FREEZE_MODULE)
    if module is None:
        return {**out, "reason": reason}
    # The module that runs must be the file compared with the tag (never another copy on sys.path).
    expected = os.path.realpath(os.path.join(REPO_ROOT, FREEZE_GATEKEEPER_PATHS[0]))
    loaded = getattr(module, "__file__", None)
    if not isinstance(loaded, str) or os.path.realpath(loaded) != expected:
        return {**out, "reason": f"{FREEZE_MODULE} was not loaded from {FREEZE_GATEKEEPER_PATHS[0]} of this checkout"}
    func = getattr(module, "verify", None)
    if not callable(func):
        return {**out, "reason": f"{FREEZE_MODULE}.verify is missing"}
    try:
        result = func()
    except Exception as exc:
        return {**out, "verify": False, "reason": f"{FREEZE_MODULE}.verify() failed: {exc!r}"}
    out["verify"] = result is True
    if result is not True:
        return {**out, "reason": f"{FREEZE_MODULE}.verify() did not return True"}
    return {**out, "lifted": True, "reason": "verified freeze tag on origin and foul_freeze.verify() is True"}


# --- phase 3: the prospective season (foul-predictor-v1.1) ------------------------------------------

def _local_registry() -> tuple[dict | None, str]:
    """(the complete, verified prospective registry of this checkout, "") or (None, why); fails closed."""
    try:
        info = foul_prospective.read_registry(REPO_ROOT, require_stage1=True)
    except foul_prospective.ProspectiveError as exc:
        return None, f"the prospective registry in {PROSPECTIVE_DIR} is not verified: {exc}"
    except Exception as exc:  # any error keeps 2026-27 out of the study
        return None, f"the prospective registry in {PROSPECTIVE_DIR} could not be read: {exc!r}"
    if info is None:
        return None, f"no prospective registry in {PROSPECTIVE_DIR} (no prospective season)"
    return info, ""


def study_seasons() -> tuple[str, ...]:
    """``SEASONS``, plus 2026-27 only while this checkout holds a complete, verified prospective registry."""
    info, _ = _local_registry()
    return (*SEASONS, PROSPECTIVE_SEASON) if info is not None else tuple(SEASONS)


def _under(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory + "/")


def _full_tree(repository: Path, commit: str) -> dict | None:
    """{path: (mode, type, object id)} of every entry of ``commit``'s tree (trees only; no blob is fetched)."""
    listing = _git("ls-tree", "-r", "-z", "--full-tree", commit, cwd=repository, timeout=FETCH_TIMEOUT)
    if listing is None:
        return None
    entries = {}
    for record in listing.split("\0"):
        if not record:
            continue
        head, tab, name = record.partition("\t")
        fields = head.split(" ")
        if not tab or len(fields) != 3:
            return None
        entries[name] = tuple(fields)
    return entries


def _tree_differences(repository: Path, tree: dict, where: str) -> list[str]:
    """Paths of ``tree`` that are not regular files there or whose local bytes differ (object ids only; local ids
    from ``git hash-object --no-filters --stdin-paths``, so any number of files is compared)."""
    root = os.path.realpath(REPO_ROOT)
    problems, files = [], []
    for rel, (mode, kind, _oid) in sorted(tree.items()):
        path = os.path.join(root, rel)
        if mode not in _FILE_MODES or kind != "blob":
            problems.append(f"{rel} (not a regular file on {where})")
        elif not _plain_relative_path(rel):
            problems.append(f"{rel} (not a plain path)")
        elif os.path.islink(path) or not os.path.isfile(path):
            problems.append(f"{rel} (not a regular local file)")
        elif not os.path.realpath(path).startswith(root + os.sep):
            problems.append(f"{rel} (outside the repository)")
        else:
            files.append(rel)
    if files:
        out = _git("hash-object", "--no-filters", "--stdin-paths", cwd=repository, timeout=FETCH_TIMEOUT,
                   stdin_text="".join(os.path.join(root, rel) + "\n" for rel in files))
        ids = None if out is None else out.split()
        if ids is None or len(ids) != len(files) or not all(_OID.fullmatch(i) for i in ids):
            return sorted({*problems, f"the files of {where} (git could not compare them)"})
        problems += [f"{rel} (differs from {where})" for rel, oid in zip(files, ids) if oid != tree[rel][2]]
    return sorted(set(problems))


def _ls_files(*args: str) -> list[str] | None:
    """Paths ``git ls-files -z <args>`` lists for ``REPO_ROOT`` itself, or None on failure.

    ``--work-tree`` names ``REPO_ROOT``, so a ``core.worktree`` (or ``config.worktree``) setting of this checkout
    can never point git at another directory; the untracked cache is off.
    """
    work_tree = os.path.realpath(REPO_ROOT)
    out = _git(f"--work-tree={work_tree}", "-c", "core.untrackedCache=false", "ls-files", "-z", *args,
               timeout=FETCH_TIMEOUT)
    return None if out is None else [p for p in out.split("\0") if p]


def phase3_record(rel: str) -> bool:
    """True for the run's own single-scoring records, the one allowed difference of a phase-3 checkout from the
    freeze tag: the results ledger (``RESULTS_LEDGER``) and an attempt marker ``RESULTS_ATTEMPTS/<season>.json``
    of a study season. The Stage 5 runner uses this definition (spec ``prospective_protocol()['runner']``)."""
    if rel == RESULTS_LEDGER:
        return True
    folder, _, name = rel.rpartition("/")
    stem, dot, suffix = name.rpartition(".")
    return folder == RESULTS_ATTEMPTS and (dot, suffix) == (".", "json") and stem in (*SEASONS, PROSPECTIVE_SEASON)


def prospective_output_problems(output) -> list[str]:
    """Why ``output`` may not hold a prospective run's output (empty = it may): its real path must lie outside
    the checkout or under the checkout's gitignored ``OUTPUT_DIR``. The runner checks this before its attempt
    marker, because a file written anywhere else in the checkout makes phase 3 lock again after the season
    counts as scored."""
    root = os.path.realpath(REPO_ROOT)
    target = os.path.realpath(output)
    problems = []
    if target == root or target.startswith(root + os.sep):
        rel = os.path.relpath(target, root).replace(os.sep, "/")
        if not _under(rel, OUTPUT_DIR) or rel == OUTPUT_DIR:
            problems.append(f"{output} is inside the checkout but not under its gitignored {OUTPUT_DIR}/ "
                            "(phase 3 refuses any other new file)")
    return problems


def _ignored_code_problems() -> list[str] | None:
    """Ignored files that could replace the tag's code: anything under ``src/`` but ``__pycache__/``,
    ``*.egg-info/`` and ``.DS_Store``, and sourceless modules (``*.pyc``, ``*.pyo``, ``*.pyd``) outside ``__pycache__/`` anywhere
    but ``.venv/`` (Python imports ``pkg/<module>/__init__.pyc`` or ``<module>.pyc`` ahead of a tracked module).
    None if git cannot list them."""
    ignored = ("--others", "--ignored", "--exclude-per-directory=.gitignore", "--")
    under_src = _ls_files(*ignored, "src")
    sourceless = _ls_files(*ignored, *(f":(glob)**/*{s}" for s in _SOURCELESS_SUFFIXES), ":(exclude).venv")
    if under_src is None or sourceless is None:
        return None

    def in_pycache(rel):
        return any(part in _IGNORED_CODE_ALLOWED for part in rel.rstrip("/").split("/")[:-1])

    problems = [f"{rel} (an ignored file under src/)" for rel in under_src
                if not in_pycache(rel) and rel.rsplit("/", 1)[-1] not in _IGNORED_HARMLESS_NAMES
                and not any(p.endswith(".egg-info") for p in rel.split("/")[1:-1])]
    problems += [f"{rel} (an ignored sourceless module)" for rel in sourceless
                 if rel.endswith(_SOURCELESS_SUFFIXES) and not in_pycache(rel)]
    return problems


def _tag_checkout_problems(url: str, tag_commit: str, registry_paths) -> list[str]:
    """Why this checkout is not a clean checkout of the freeze tag with only the registry directory added
    (empty = it is). The tag's tree is listed from a fresh clone; local files are compared by object id; git is
    asked about ``REPO_ROOT`` itself (``--work-tree``) and the checkout's top level must be ``REPO_ROOT``; ignore
    rules are the per-directory ``.gitignore`` files only (never this checkout's info/exclude or configuration),
    and no ignored file may shadow the tag's code (``_ignored_code_problems``). The run's single-scoring records
    are allowed (``phase3_record``: the ledger may differ from the tag, attempt markers may exist; spec Section 12
    writes them before ``load_targets``).
    """
    where = f"{REMOTE} tag {FREEZE_TAG}"
    problems = []
    top = _git("rev-parse", "--show-toplevel")
    if top is None or os.path.realpath(top.strip()) != os.path.realpath(REPO_ROOT):
        problems.append("git's work tree for this checkout is not REPO_ROOT (core.worktree or another "
                        "configuration redirects it)")
    head = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head is None or head.strip() != tag_commit:
        problems.append(f"HEAD is not the commit of {where}")
    with tempfile.TemporaryDirectory(prefix="foul-lock-") as scratch:
        fresh = _clone_tag(url, Path(scratch))
        if fresh is None:
            return [*problems, f"git clone of {FREEZE_TAG} from {REMOTE} failed"]
        commit = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", cwd=fresh)
        if commit is None or commit.strip() != tag_commit:
            return [*problems, f"{where} no longer resolves to the verified commit"]
        tree = _full_tree(fresh, tag_commit)
        if tree is None:
            return [*problems, f"git could not list the tree of {where}"]
        if any(_under(rel, PROSPECTIVE_DIR) for rel in tree):
            problems.append(f"{where} holds {PROSPECTIVE_DIR} (the registry lies outside the freeze)")
        tree = {rel: entry for rel, entry in tree.items() if not _under(rel, PROSPECTIVE_DIR)}
        problems += _tree_differences(fresh, {r: e for r, e in tree.items() if r != RESULTS_LEDGER}, where)
    registry = set(registry_paths)
    allowed = set(tree) | registry
    cached = _ls_files("--cached")
    others = _ls_files("--others", "--exclude-per-directory=.gitignore")
    ignored = _ls_files("--others", "--ignored", "--exclude-per-directory=.gitignore", "--directory")
    code = _ignored_code_problems()
    if cached is None or others is None or ignored is None or code is None:
        return sorted({*problems, "git could not list this checkout's files"})
    problems += [f"{rel} (in the index, not in {where})" for rel in cached
                 if rel not in allowed and not phase3_record(rel)]
    problems += [f"{rel} (untracked, outside the registry directory on {REMOTE}/{BRANCH})"
                 for rel in others if rel not in registry and not phase3_record(rel)]
    problems += [f"{rel} (an ignored .gitignore)" for rel in ignored if rel.rsplit("/", 1)[-1] == ".gitignore"]
    problems += code
    return sorted(set(problems))


def _phase3(tag: dict, phase2: dict) -> dict:
    """Outcome-lock phase 3 (2026-27), exactly ``foul_spec.prospective_protocol()['lock']``; fails closed."""
    out = {"lifted": False, "reason": "", "season": PROSPECTIVE_SEASON, "registry_dir": PROSPECTIVE_DIR,
           "registry_verified_locally": False, "registry_sha256": None, "receipt_sha256": None, "origin_main": None,
           "registry_files_on_main": None, "unpublished_registry_files": None, "tag": FREEZE_TAG,
           "tag_commit": tag.get("tag_commit"), "checkout_problems": None}
    info, reason = _local_registry()
    if info is None:
        return {**out, "reason": reason}
    out.update(registry_verified_locally=True, registry_sha256=info["registry_sha256"],
               receipt_sha256=info["receipt_sha256"])
    if not phase2.get("lifted") or not tag.get("verified") or not tag.get("tag_commit"):
        return {**out, "reason": "needs phase 2 lifted (the verified freeze tag and foul_freeze.verify()): "
                                 + str(phase2.get("reason"))}
    url, reason = _origin_url()
    if url is None:
        return {**out, "reason": reason}
    where = f"{REMOTE}/{BRANCH}"
    with tempfile.TemporaryDirectory(prefix="foul-lock-") as scratch:
        fresh = _clone_tip(url, Path(scratch))
        if fresh is None:
            return {**out, "reason": f"git fetch {REMOTE} {BRANCH} failed"}
        commit = _git("rev-parse", "--verify", "--quiet", f"refs/heads/{BRANCH}^{{commit}}", cwd=fresh)
        if commit is None:
            return {**out, "reason": f"{where} does not resolve"}
        out["origin_main"] = commit.strip()
        listing = _tree_entries(fresh, out["origin_main"], [PROSPECTIVE_DIR])
        if listing is None:
            return {**out, "reason": f"git could not list {PROSPECTIVE_DIR} on {where}"}
        on_main = sorted(listing)
        out["registry_files_on_main"] = on_main
        missing = sorted(set(info["files"]) - set(on_main))
        if missing:
            return {**out, "reason": f"the prospective registry is not on {where}: {missing}"}
        problems = unpublished_files(fresh, out["origin_main"], on_main, where=where)
        out["unpublished_registry_files"] = problems
        if problems:
            return {**out, "reason": f"{len(problems)} registry file(s) are not identical on {where}: "
                                     + "; ".join(problems[:5])}
    problems = _tag_checkout_problems(url, out["tag_commit"], on_main)
    out["checkout_problems"] = problems
    if problems:
        return {**out, "reason": f"not a clean checkout of {REMOTE} tag {FREEZE_TAG} with only {PROSPECTIVE_DIR} "
                                 f"added: " + "; ".join(problems[:5]) + (" ..." if len(problems) > 5 else "")}
    return {**out, "lifted": True,
            "reason": f"the verified prospective registry is on {where} and this is a clean checkout of {REMOTE} tag "
                      f"{FREEZE_TAG} with only {PROSPECTIVE_DIR} added"}


def lock_state() -> dict:
    """The outcome lock now, derived from git (for receipts). Fails closed on any error.

    Phase 1 lifts through ``main``'s tip or through the verified freeze tag (``_freeze_tag``): after the freeze,
    a clean checkout of the tag is self-sufficient, so later edits on ``main`` (including to bound files) do not
    lock it again. Phase 2 needs the verified tag and ``foul_freeze.verify()``. ``phase_in_force`` describes
    phases 1 and 2 (the archived seasons); phase 3 (``_phase3``) is reported under ``phase3``, and 2026-27 is
    listed in ``locked_seasons`` / ``readable_seasons`` only while a verified local registry makes it a study
    season (``study_seasons``).
    """
    main = _phase1()
    tag = _freeze_tag()
    phase1 = dict(main)
    if not main["lifted"] and tag["verified"]:
        phase1.update(lifted=True, via=f"{REMOTE} tag {FREEZE_TAG}",
                      reason=f"the verified freeze tag publishes the local specification and every bound file "
                             f"({REMOTE}/{BRANCH}: {main['reason']})")
    if phase1["lifted"]:
        phase2 = _phase2(tag)
    else:
        phase2 = {"lifted": False, "reason": "not evaluated: phase 1 is in force", "tag": FREEZE_TAG,
                  "tag_object": tag.get("tag_object"), "tag_commit": tag.get("tag_commit"), "verify": None}
    if not phase1["lifted"]:
        phase, locked = 1, tuple(foul_archives.PROTECTED_PHASE1)
    elif not phase2["lifted"]:
        phase, locked = 2, tuple(foul_archives.PROTECTED_PHASE2)
    else:
        phase, locked = None, ()
    phase3 = _phase3(tag, phase2)
    known = (*SEASONS, PROSPECTIVE_SEASON) if phase3["registry_verified_locally"] else tuple(SEASONS)
    if phase3["registry_verified_locally"] and not phase3["lifted"]:
        locked = (*locked, PROSPECTIVE_SEASON)
    head = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    return {
        "lock_version": LOCK_VERSION, "phase_in_force": phase, "locked_seasons": list(locked),
        "readable_seasons": [s for s in known if s not in locked], "always_readable": list(ALWAYS_READABLE),
        "phase1": phase1, "phase2": phase2, "phase3": phase3, "prospective_season": PROSPECTIVE_SEASON,
        "freeze_tag": tag, "repo_head": head.strip() if head else None,
        "git_executable": git_executable(),
        "checked_at_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def locked_seasons() -> tuple[str, ...]:
    return tuple(lock_state()["locked_seasons"])


# --- season checks -----------------------------------------------------------------

def _season_labels(seasons) -> list[str]:
    """Validated, de-duplicated season labels from labels, rows or a frame; fails closed."""
    if isinstance(seasons, str):
        found = {seasons}
    elif seasons is None:
        found = set()
    elif hasattr(seasons, "columns") or isinstance(seasons, Mapping):
        found = foul_guard._seasons_in(seasons)
        if found is None:
            raise OutcomeLocked("cannot establish the seasons of this data; refusing")
    else:
        items = list(seasons)
        if items and all(isinstance(item, Mapping) for item in items):
            found = foul_guard._seasons_in(items)
            if found is None:
                raise OutcomeLocked("cannot establish the seasons of these rows; refusing")
        else:
            found = {str(item) for item in items}
    if not found:
        raise OutcomeLocked("no seasons declared; refusing")
    known = study_seasons()
    unknown = sorted(s for s in found if s not in known)
    if unknown:
        hint = ""
        if PROSPECTIVE_SEASON in unknown:
            hint = f"; {PROSPECTIVE_SEASON} needs a verified prospective registry ({_local_registry()[1]})"
        raise OutcomeLocked(f"unknown seasons {unknown}; the study has {list(known)}{hint}")
    return sorted(found)


def _check(seasons: list[str]) -> dict:
    if set(seasons) <= set(ALWAYS_READABLE):
        foul_guard.assert_no_protected_summary(None, seasons, phase=1)
        return {"lock_version": LOCK_VERSION, "seasons": seasons, "lock_evaluated": False,
                "reason": "development seasons are always readable"}
    state = lock_state()
    locked = sorted(set(seasons) & set(state["locked_seasons"]))
    if PROSPECTIVE_SEASON in seasons and not state["phase3"]["lifted"]:
        locked = sorted({*locked, PROSPECTIVE_SEASON})  # never readable before phase 3 lifts
    if locked:
        if set(locked) == {PROSPECTIVE_SEASON}:
            raise OutcomeLocked(f"outcome lock phase 3: {locked} are locked ({state['phase3']['reason']})")
        reason = state["phase1"]["reason"] if state["phase_in_force"] == 1 else state["phase2"]["reason"]
        raise OutcomeLocked(f"outcome lock phase {state['phase_in_force']}: {locked} are locked ({reason})")
    if state["phase_in_force"] is not None:
        try:
            foul_guard.assert_no_protected_summary(None, seasons, phase=state["phase_in_force"])
        except foul_guard.ProtectedOutcomeSummary as exc:
            raise OutcomeLocked(str(exc)) from exc
    return {**state, "seasons": seasons, "lock_evaluated": True}


class summarize_guard:
    """Refuse an outcome summary for seasons locked now; also a decorator.

    ``summarize_guard(seasons)`` checks immediately and raises ``OutcomeLocked``
    if any season is locked or unknown; ``.state`` holds the lock state for the
    receipt. ``seasons`` may be labels, row mappings or a frame with a
    ``season`` column. Used as ``@summarize_guard(seasons)``, the wrapped
    function re-checks at every call. Development seasons pass without git.
    """

    def __init__(self, seasons):
        self.seasons = _season_labels(seasons)
        self.state = _check(self.seasons)

    def __call__(self, func):
        seasons = self.seasons

        @functools.wraps(func)
        def guarded(*args, **kwargs):
            _check(seasons)
            return func(*args, **kwargs)
        guarded.__foul_lock_seasons__ = tuple(seasons)
        return guarded


# --- padding -----------------------------------------------------------------------

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _per_row_budget(sizes, pad_per_row=None) -> int:
    """Per-row padding budget of one write from ``sizes`` = [(season, payload bytes, rows)].

    An explicit positive ``pad_per_row`` wins (``copy_targets`` keeps its source's budget). Otherwise the
    budget is ``PAD_HEADROOM`` times the largest payload per row among the development seasons, so it
    never depends on a protected season. Without either, nothing is written.
    """
    if pad_per_row is not None:
        if type(pad_per_row) is not int or pad_per_row < 1:
            raise TargetsError("pad_per_row must be a positive integer")
        return pad_per_row
    development = [size / max(rows, 1) for season, size, rows in sizes if season in ALWAYS_READABLE]
    if not development:
        raise TargetsError("the padding budget needs a development-season file (2020-21 or 2021-22) or an "
                           "explicit pad_per_row")
    return max(1, math.ceil(PAD_HEADROOM * max(development)))


def _padded_size(rows: int, per_row: int, base: int = PAD_BASE) -> int:
    return base + per_row * rows


def _check_budget(label: str, size: int, rows: int, per_row: int) -> None:
    if _PAD_HEADER + size > _padded_size(rows, per_row):
        raise TargetsError(f"{label} exceeds its padding budget; nothing was written")


def _write_padded(path: Path, data: bytes, rows: int, per_row: int) -> str:
    """Write ``PAD_MAGIC`` + length + ``data`` + zeros, ``_padded_size(rows, per_row)`` bytes; return the sha256."""
    zeros = _padded_size(rows, per_row) - _PAD_HEADER - len(data)
    header = PAD_MAGIC + len(data).to_bytes(8, "big")
    digest = hashlib.sha256(header)
    digest.update(data)
    padding = bytes(zeros)
    digest.update(padding)
    with open(path, "xb") as handle:
        handle.write(header)
        handle.write(data)
        handle.write(padding)
    return digest.hexdigest()


def _padding(manifest: dict, label: str) -> dict:
    padding = manifest.get("padding")
    if (not isinstance(padding, Mapping) or padding.get("format") != PAD_FORMAT
            or any(type(padding.get(k)) is not int or padding.get(k) < 1 for k in ("base", "per_row"))):
        raise TargetsError(f"{label} manifest lacks a {PAD_FORMAT} padding record")
    return padding


def _unpad(data: bytes, rows, padding: dict, label: str) -> bytes:
    """The payload of a padded file; refuses a file whose size is not exactly the recorded budget."""
    if type(rows) is not int or rows < 0:
        raise TargetsError(f"{label}: the manifest lacks its row count")
    size = _padded_size(rows, padding["per_row"], padding["base"])
    if len(data) != size or data[:len(PAD_MAGIC)] != PAD_MAGIC:
        raise TargetsError(f"{label} is not a padded file of its recorded size")
    length = int.from_bytes(data[len(PAD_MAGIC):_PAD_HEADER], "big")
    end = _PAD_HEADER + length
    if end > size or data.count(b"\0", end) != size - end:
        raise TargetsError(f"{label} has a malformed padding")
    return data[_PAD_HEADER:end]


# --- target store ------------------------------------------------------------------

def write_targets(frame, outdir, *, pad_per_row: int | None = None) -> dict:
    """Write ``frame`` (with a ``season`` column) as ``<outdir>/targets/<season>.pkl`` plus a manifest.

    Refuses an existing ``targets`` directory, unknown or missing seasons. Writing is allowed in
    every phase. Each file is padded to a size fixed by its row count (module docstring); the
    manifest holds file hashes, row counts and the padding record only, never a payload size.
    """
    if not hasattr(frame, "columns") or "season" not in frame.columns:
        raise TargetsError("targets need a 'season' column")
    labels = frame["season"]
    if labels.isna().any():
        raise TargetsError("targets have rows without a season")
    labels = labels.astype(str)
    seasons = sorted(set(labels))
    known = study_seasons()  # 2026-27 only with a verified prospective registry
    unknown = [s for s in seasons if s not in known]
    if not seasons or unknown:
        raise TargetsError(f"unknown or no seasons in targets: {unknown}")
    payloads = {}
    for season in seasons:
        part = frame[(labels == season).to_numpy()].reset_index(drop=True)
        buffer = io.BytesIO()
        part.to_pickle(buffer)
        payloads[season] = (buffer.getvalue(), int(len(part)))
    per_row = _per_row_budget([(s, len(d), r) for s, (d, r) in payloads.items()], pad_per_row)
    for season, (data, rows) in payloads.items():
        _check_budget(f"targets for {season}", len(data), rows, per_row)
    directory = Path(outdir) / TARGET_SUBDIR
    directory.mkdir(parents=True, exist_ok=False)
    paths = {season: directory / f"{season}.pkl" for season in seasons}
    files = {}
    with foul_guard.allow_target_files(paths.values()):
        for season, path in paths.items():
            data, rows = payloads[season]
            files[season] = {"file": path.name, "sha256": _write_padded(path, data, rows, per_row), "rows": rows}
    manifest = {"version": TARGETS_VERSION, "lock_version": LOCK_VERSION,
                "columns": [str(c) for c in frame.columns], "files": files,
                "padding": {"format": PAD_FORMAT, "base": PAD_BASE, "per_row": per_row}}
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def _targets_dir(target_dir) -> Path:
    directory = Path(target_dir)
    if not (directory / MANIFEST).is_file() and (directory / TARGET_SUBDIR / MANIFEST).is_file():
        directory = directory / TARGET_SUBDIR
    if not (directory / MANIFEST).is_file():
        raise TargetsError(f"no target manifest in {target_dir}")
    return directory


def _target_frames(directory: Path, manifest: dict, seasons: list[str]):
    """The verified, unpadded target frames of ``seasons`` (internal)."""
    import pandas

    files = manifest.get("files", {})
    missing = [s for s in seasons if s not in files]
    if missing:
        raise TargetsError(f"no targets stored for {missing}")
    paths = {season: directory / files[season]["file"] for season in seasons}
    if any(path.name != f"{season}.pkl" for season, path in paths.items()):
        raise TargetsError("target manifest names a file that is not <season>.pkl")
    padding = _padding(manifest, "target")
    with foul_guard.allow_target_files(paths.values()):
        blobs = {season: path.read_bytes() for season, path in paths.items()}
    parts = []
    for season in seasons:
        entry, data = files[season], blobs.pop(season)
        if _sha256(data) != entry["sha256"]:
            raise TargetsError(f"targets for {season} do not match the manifest sha256")
        part = pandas.read_pickle(io.BytesIO(_unpad(data, entry.get("rows"), padding, f"targets for {season}")))
        del data
        if set(part["season"].astype(str)) - {season} or len(part) != entry["rows"]:
            raise TargetsError(f"targets file for {season} holds other seasons or a different row count")
        parts.append(part)
    if not parts:
        raise TargetsError("target manifest lists no files")
    return pandas.concat(parts, ignore_index=True)


def _prospective_source(seasons, manifest_path: Path) -> str | None:
    """sha256 of the verified prospective build that holds ``manifest_path`` when ``seasons`` include 2026-27
    (``foul_prospective.verify_stage2``); None otherwise. Any other 2026-27 table is refused before a file is read."""
    if PROSPECTIVE_SEASON not in seasons:
        return None
    try:
        return foul_prospective.verify_stage2_manifest(REPO_ROOT, manifest_path)["build_sha256"]
    except foul_prospective.ProspectiveError as exc:
        raise TargetsError(f"{PROSPECTIVE_SEASON} is read only from the verified prospective Stage 2 build: "
                           f"{exc}") from None
    except Exception as exc:  # any error keeps 2026-27 unread
        raise TargetsError(f"{PROSPECTIVE_SEASON} build could not be verified: {exc!r}") from None


def load_targets(target_dir, seasons, purpose: str):
    """Targets for ``seasons``; ``OutcomeLocked`` before any file is touched if one is locked.

    ``target_dir`` is the ``outdir`` given to ``write_targets`` or its ``targets``
    directory. ``purpose`` (required) is recorded with the lock state in
    ``frame.attrs['foul_lock']`` and in ``access_log()``. Every file is checked
    against the manifest's sha256 and padded size and must hold only its own season.
    """
    if not isinstance(purpose, str) or not purpose.strip():
        raise ValueError("load_targets needs a non-empty purpose")
    requested = _season_labels(seasons)
    state = _check(requested)
    directory = _targets_dir(target_dir)
    build = _prospective_source(requested, directory / MANIFEST)
    manifest = _load_manifest(directory)
    frame = _target_frames(directory, manifest, requested)
    record = {"purpose": purpose.strip(), "seasons": requested, "target_dir": str(directory),
              "files_sha256": {s: manifest["files"][s]["sha256"] for s in requested},
              "prospective_build_sha256": build,
              "lock_version": LOCK_VERSION, "lock_evaluated": state.get("lock_evaluated"),
              "phase_in_force": state.get("phase_in_force"), "locked_seasons": state.get("locked_seasons"),
              "origin_main": state.get("phase1", {}).get("origin_main"), "repo_head": state.get("repo_head"),
              "loaded_at_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    frame.attrs["foul_lock"] = record
    _ACCESS_LOG.append(record)
    return frame


def _read_all_verified(directory: Path, manifest: dict):
    """Every stored season, verified against the manifest (internal; never returned with values)."""
    return _target_frames(directory, manifest, sorted(manifest.get("files", {})))


def _load_manifest(directory: Path) -> dict:
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    if manifest.get("version") != TARGETS_VERSION:
        raise TargetsError(f"target manifest version {manifest.get('version')!r} is not {TARGETS_VERSION}")
    _padding(manifest, "target")
    return manifest


def _iso_dates(series):
    import pandas

    if pandas.api.types.is_datetime64_any_dtype(series):
        return series.dt.strftime("%Y-%m-%d").astype(object)
    return series.astype(str)


def target_keys(target_dir, keys=KEY_COLUMNS):
    """Only the key columns of every stored season (no target value), for alignment audits.

    Reads every season whatever the lock state, because nothing but the identifying
    columns ``keys`` (a subset of ``KEY_COLUMNS``) is returned. Files are checked
    against the manifest sha256 and padded size first.
    """
    keys = tuple(keys)
    if not keys or set(keys) - set(KEY_COLUMNS):
        raise TargetsError(f"target_keys returns only key columns {KEY_COLUMNS}")
    directory = _targets_dir(target_dir)
    frame = _read_all_verified(directory, _load_manifest(directory))
    missing = [k for k in keys if k not in frame.columns]
    if missing:
        raise TargetsError(f"stored targets lack key columns {missing}")
    return frame.loc[:, list(keys)].copy()


def copy_targets(source_dir, outdir, keys) -> dict:
    """Re-store the targets of ``source_dir`` under ``outdir/targets``, row-aligned to ``keys``.

    ``keys`` is a frame of ``KEY_COLUMNS`` (in the order the new files should use). Every
    stored row must match exactly one key row on (game_id, possession_number) and agree on
    season, game type and date, and every key row must have a stored row; otherwise nothing
    is written. All seasons are read whatever the lock state, because no value leaves this
    module: the return value is the new manifest (hashes, row counts and the padding record,
    whose per-row budget is the source's).
    """
    import pandas

    if not hasattr(keys, "columns") or set(KEY_COLUMNS) - set(keys.columns):
        raise TargetsError(f"copy_targets needs key columns {KEY_COLUMNS}")
    directory = _targets_dir(source_dir)
    source_manifest = _load_manifest(directory)
    stored = _read_all_verified(directory, source_manifest)
    if set(KEY_COLUMNS) - set(stored.columns):
        raise TargetsError(f"stored targets lack key columns {KEY_COLUMNS}")
    if not set(stored.columns) - set(KEY_COLUMNS):
        raise TargetsError("stored targets carry no target column")
    want = keys.loc[:, list(KEY_COLUMNS)].copy()
    for frame in (want, stored):
        frame["game_id"] = frame["game_id"].astype(str)
        frame["date"] = _iso_dates(frame["date"])
    join = ["game_id", "possession_number"]
    if want.duplicated(join).any() or stored.duplicated(join).any():
        raise TargetsError("duplicate (game_id, possession_number) keys")
    # An outer merge reorders rows, so check coverage with it and align with a left merge.
    coverage = want[join].merge(stored[join], on=join, how="outer", indicator=True, validate="1:1")
    if (coverage["_merge"] != "both").any():
        raise TargetsError("stored target rows differ from the key rows")
    merged = want.merge(stored, on=join, how="left", indicator=True, suffixes=("", "_stored"), validate="1:1")
    if (merged["_merge"] != "both").any() or len(merged) != len(want):
        raise TargetsError("stored target rows differ from the key rows")
    for column in ("season", "game_type", "date"):
        if (merged[column].astype(str) != merged[f"{column}_stored"].astype(str)).any():
            raise TargetsError(f"stored targets disagree with the key rows on {column}")
    merged = merged.drop(columns=["_merge", *(f"{c}_stored" for c in ("season", "game_type", "date"))])
    order = [*KEY_COLUMNS, *(c for c in stored.columns if c not in KEY_COLUMNS)]
    return write_targets(pandas.DataFrame(merged.loc[:, order]).reset_index(drop=True), outdir,
                         pad_per_row=source_manifest["padding"]["per_row"])


# --- locked outcome-bearing tables --------------------------------------------------

def _table_dir(outdir, table: str) -> Path:
    if not isinstance(table, str) or not _TABLE.fullmatch(table):
        raise TargetsError(f"locked table name must be lowercase snake case: {table!r}")
    return Path(outdir) / LOCKED_SUBDIR / table


def _write_locked(directory: Path, table: str, kind: str, blobs: dict, extra: dict,
                  pad_per_row: int | None) -> dict:
    """Write ``{file name: (season, bytes, rows)}`` padded, plus a manifest (no payload sizes)."""
    per_row = _per_row_budget([(season, len(data), rows) for season, data, rows in blobs.values()], pad_per_row)
    for name, (season, data, rows) in blobs.items():
        _check_budget(f"locked table {table}: {name}", len(data), rows, per_row)
    directory.mkdir(parents=True, exist_ok=False)
    paths = {name: directory / name for name in blobs}
    files = {}
    with foul_guard.allow_target_files(paths.values()):
        for name, (season, data, rows) in sorted(blobs.items()):
            files[name] = {"season": season, "sha256": _write_padded(paths[name], data, rows, per_row),
                           "rows": rows}
    manifest = {"version": LOCKED_VERSION, "lock_version": LOCK_VERSION, "table": table, "kind": kind,
                "files": files, "padding": {"format": PAD_FORMAT, "base": PAD_BASE, "per_row": per_row}, **extra}
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def write_locked_frame(frame, outdir, table: str, *, pad_per_row: int | None = None) -> dict:
    """Store ``frame`` (with a ``season`` column) as ``<outdir>/locked/<table>/<season>.pkl`` + manifest.

    Refuses an existing table directory and unknown or missing seasons. Each file is padded to a
    size fixed by its row count. Returns the manifest (hashes, row counts and the padding record;
    never values or payload sizes).
    """
    if not hasattr(frame, "columns") or "season" not in frame.columns:
        raise TargetsError(f"locked table {table} needs a 'season' column")
    labels = frame["season"]
    if labels.isna().any():
        raise TargetsError(f"locked table {table} has rows without a season")
    labels = labels.astype(str)
    seasons = sorted(set(labels))
    known = study_seasons()  # 2026-27 only with a verified prospective registry
    unknown = [s for s in seasons if s not in known]
    if not seasons or unknown:
        raise TargetsError(f"unknown or no seasons in locked table {table}: {unknown}")
    blobs = {}
    for season in seasons:
        part = frame[(labels == season).to_numpy()].reset_index(drop=True)
        buffer = io.BytesIO()
        part.to_pickle(buffer)
        blobs[f"{season}.pkl"] = (season, buffer.getvalue(), int(len(part)))
    return _write_locked(_table_dir(outdir, table), table, "frame", blobs,
                         {"columns": [str(c) for c in frame.columns]}, pad_per_row)


def write_locked_arrays(outdir, table: str, files: dict, *, pad_per_row: int | None = None) -> dict:
    """Store ``{part: (season, bytes, rows)}`` (``.npz`` payloads) as ``<outdir>/locked/<table>/<season>.<part>.npz``.

    ``rows`` sizes the padding and must not depend on an outcome (the event store passes the archive's
    selected possessions).
    """
    blobs, known = {}, study_seasons()  # 2026-27 only with a verified prospective registry
    for part, entry in files.items():
        if not isinstance(entry, tuple) or len(entry) != 3:
            raise TargetsError(f"locked array part {part!r} needs (season, bytes, rows)")
        season, data, rows = entry
        if season not in known or not isinstance(part, str) or not _PART.fullmatch(part):
            raise TargetsError(f"locked array part {part!r} needs a known season and a plain name")
        if not isinstance(data, (bytes, bytearray)):
            raise TargetsError("locked array payloads must be bytes")
        if type(rows) is not int or rows < 0:
            raise TargetsError(f"locked array part {part!r} needs a non-negative integer row count")
        blobs[f"{season}.{part}.npz"] = (season, bytes(data), rows)
    if not blobs:
        raise TargetsError(f"locked table {table} has no parts")
    return _write_locked(_table_dir(outdir, table), table, "arrays", blobs, {}, pad_per_row)


def locked_manifest(outdir, table: str) -> dict:
    """The table's manifest (hashes, seasons, row counts and the padding record only)."""
    directory = _table_dir(outdir, table)
    try:
        manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TargetsError(f"no readable manifest for locked table {table} in {outdir}: {exc}") from None
    if manifest.get("version") != LOCKED_VERSION or manifest.get("table") != table:
        raise TargetsError(f"{directory / MANIFEST} is not a {LOCKED_VERSION} manifest of {table}")
    _padding(manifest, f"locked table {table}")
    known = study_seasons()  # 2026-27 only with a verified prospective registry
    for name, entry in manifest.get("files", {}).items():
        season = entry.get("season")
        if season not in known or not name.startswith(f"{season}.") or not foul_guard.is_target_file(
                directory / name):
            raise TargetsError(f"locked table {table} lists a file that is not <season>[.<part>]: {name}")
    return manifest


def locked_manifest_sha256(outdir, table: str) -> str:
    """sha256 of the table's manifest file (it binds every file's sha256), for receipts."""
    return _sha256((_table_dir(outdir, table) / MANIFEST).read_bytes())


def _read_locked(outdir, table: str, seasons, kind: str) -> tuple[dict, dict]:
    """(manifest, {file name: verified, unpadded payload}) for ``seasons`` (None: every season). Internal."""
    manifest = locked_manifest(outdir, table)
    if manifest.get("kind") != kind:
        raise TargetsError(f"locked table {table} holds {manifest.get('kind')}, not {kind}")
    directory = _table_dir(outdir, table)
    names = [n for n, e in sorted(manifest["files"].items()) if seasons is None or e["season"] in seasons]
    if seasons is not None:
        missing = sorted(set(seasons) - {manifest["files"][n]["season"] for n in names})
        if missing:
            raise TargetsError(f"locked table {table} stores no rows for {missing}")
    paths = {name: directory / name for name in names}
    if not paths:
        raise TargetsError(f"locked table {table} lists no files")
    with foul_guard.allow_target_files(paths.values()):
        blobs = {name: path.read_bytes() for name, path in paths.items()}
    padding = manifest["padding"]
    for name in names:
        entry = manifest["files"][name]
        if _sha256(blobs[name]) != entry["sha256"]:
            raise TargetsError(f"locked table {table}: {name} does not match the manifest sha256")
        blobs[name] = _unpad(blobs[name], entry.get("rows"), padding, f"locked table {table}: {name}")
    return manifest, blobs


def _frames(manifest: dict, blobs: dict, table: str):
    import pandas

    parts = []
    for name, data in sorted(blobs.items()):
        part = pandas.read_pickle(io.BytesIO(data))
        entry = manifest["files"][name]
        if set(part["season"].astype(str)) - {entry["season"]} or len(part) != entry["rows"]:
            raise TargetsError(f"locked table {table}: {name} holds other seasons or a different row count")
        if [str(c) for c in part.columns] != manifest["columns"]:
            raise TargetsError(f"locked table {table}: {name} columns differ from the manifest")
        parts.append(part)
    return pandas.concat(parts, ignore_index=True)


def _content_sha256(frame) -> str:
    """``foul_features.content_digest`` of ``frame``, restated here so this gatekeeper imports no feature module:
    rows sorted by (game_id, possession_number), columns by name, numbers as little-endian float64 with one NaN,
    everything else as text. Internal; only the digest leaves."""
    import numpy as np
    import pandas

    frame = frame.sort_values(["game_id", "possession_number"], kind="mergesort").reset_index(drop=True)
    digest = hashlib.sha256()
    for col in sorted(frame.columns):
        digest.update(col.encode() + b"\x00")
        series = frame[col]
        if pandas.api.types.is_numeric_dtype(series) and not isinstance(series.dtype, pandas.CategoricalDtype):
            values = series.to_numpy(dtype=float, na_value=np.nan)
            values = np.where(np.isnan(values), np.nan, values)  # canonical NaN
            digest.update(np.ascontiguousarray(values, dtype="<f8").tobytes())
        else:
            digest.update("\x1f".join("\x00" if v is None or v is pandas.NA or (isinstance(v, float) and np.isnan(v))
                                      else str(v) for v in series.tolist()).encode())
        digest.update(b"\x1e")
    return digest.hexdigest()


def stored_content_sha256(outdir, table: str, seasons) -> dict:
    """{season: content sha256} of the stored rows of ``seasons`` of a locked frame table, or of the targets
    (``table`` = ``"targets"``), whatever the lock state; no other value leaves this function.

    Every file is checked against its manifest (sha256, padded size, its own season, row count) before it is used,
    one season at a time. The digest is ``foul_features.content_digest``'s canonical form (``_content_sha256``):
    stored bytes are not comparable across builds, because a season's pickle (numpy dtype objects shared with
    other columns are memoized) and its padding budget (the targets inherit the state build's) depend on the
    other seasons written with it; its content is. 2026-27 is refused: this is for
    ``foul_prospective.bound_features_problems``, which compares the bound seasons of a prospective build with the
    bound feature run.
    """
    requested = _season_labels(seasons)
    if PROSPECTIVE_SEASON in requested:
        raise TargetsError(f"stored_content_sha256 hashes bound seasons only, not {PROSPECTIVE_SEASON}")
    out = {}
    if table == TARGET_SUBDIR:
        directory = _targets_dir(outdir)
        manifest = _load_manifest(directory)
        for season in requested:
            out[season] = _content_sha256(_target_frames(directory, manifest, [season]))
        return out
    for season in requested:
        manifest, blobs = _read_locked(outdir, table, [season], "frame")
        out[season] = _content_sha256(_frames(manifest, blobs, table))
    return out


def _record(table, outdir, seasons, purpose, state, manifest, names, build=None) -> dict:
    record = {"table": table, "purpose": purpose.strip(), "seasons": seasons, "dir": str(Path(outdir)),
              "prospective_build_sha256": build,
              "files_sha256": {n: manifest["files"][n]["sha256"] for n in names}, "lock_version": LOCK_VERSION,
              "lock_evaluated": state.get("lock_evaluated"), "phase_in_force": state.get("phase_in_force"),
              "locked_seasons": state.get("locked_seasons"),
              "origin_main": state.get("phase1", {}).get("origin_main"), "repo_head": state.get("repo_head"),
              "loaded_at_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _ACCESS_LOG.append(record)
    return record


def load_locked_frame(outdir, table: str, seasons, purpose: str):
    """Rows of ``seasons`` of a locked frame table; ``OutcomeLocked`` before any file is touched if one is locked."""
    if not isinstance(purpose, str) or not purpose.strip():
        raise ValueError("load_locked_frame needs a non-empty purpose")
    requested = _season_labels(seasons)
    state = _check(requested)
    build = _prospective_source(requested, _table_dir(outdir, table) / MANIFEST)
    manifest, blobs = _read_locked(outdir, table, set(requested), "frame")
    frame = _frames(manifest, blobs, table)
    frame.attrs["foul_lock"] = _record(table, outdir, requested, purpose, state, manifest, sorted(blobs), build)
    return frame


def load_locked_arrays(outdir, table: str, seasons, purpose: str) -> dict:
    """``{part: npz bytes}`` of ``seasons`` of a locked array table, after the lock check for those seasons."""
    if not isinstance(purpose, str) or not purpose.strip():
        raise ValueError("load_locked_arrays needs a non-empty purpose")
    requested = _season_labels(seasons)
    state = _check(requested)
    build = _prospective_source(requested, _table_dir(outdir, table) / MANIFEST)
    manifest, blobs = _read_locked(outdir, table, set(requested), "arrays")
    _record(table, outdir, requested, purpose, state, manifest, sorted(blobs), build)
    return {name.split(".", 1)[1].removesuffix(".npz"): data for name, data in blobs.items()}


def locked_keys(outdir, table: str, keys):
    """Only the key columns ``keys`` (a subset of ``KEY_COLUMNS``) of every season of a locked frame table.

    Every file is sha256- and size-verified first. Reads every season whatever the lock state, because
    nothing but identifying columns is returned (for alignment audits).
    """
    keys = tuple(keys)
    if not keys or set(keys) - set(KEY_COLUMNS):
        raise TargetsError(f"locked_keys returns only key columns {KEY_COLUMNS}")
    manifest, blobs = _read_locked(outdir, table, None, "frame")
    frame = _frames(manifest, blobs, table)
    missing = [k for k in keys if k not in frame.columns]
    if missing:
        raise TargetsError(f"locked table {table} lacks key columns {missing}")
    return frame.loc[:, list(keys)].copy()


def _registered_caller(caller, registry) -> bool:
    here = Path(__file__).resolve().parent
    return any(foul_guard._caller_is(caller, here / f, fn) for f, fn in registry)


def load_locked_frame_for_build(outdir, table: str):
    """Every season of a locked frame table, for a registered feature builder only (``BUILD_READERS``).

    Builders write tables to disk (allowed in every phase) and never print or summarize outcomes. Any
    other caller is refused and recorded as a guard violation.
    """
    caller = sys._getframe(1)
    if not _registered_caller(caller, BUILD_READERS):
        foul_guard._state["violations"].append(
            f"load_locked_frame_for_build from {caller.f_code.co_filename}:{caller.f_code.co_name}")
        raise foul_guard.TargetFileAccess(f"only {BUILD_READERS} may read every season of a locked table")
    manifest, blobs = _read_locked(outdir, table, None, "frame")
    return _frames(manifest, blobs, table)


# --- Stage 1 cohort inputs ------------------------------------------------------------

def _cohort_path(path) -> Path:
    path = Path(path)
    if not foul_guard.is_cohort_outcome_file(path):
        raise TargetsError(f"{path} is not a Stage 1 cohort outcome file")
    return path


def cohort_file_sha256(path) -> str:
    """sha256 of a Stage 1 cohort outcome file; no other value leaves this function."""
    path = _cohort_path(path)
    with foul_guard.allow_cohort_files([path]):
        stream = open(path, "rb")
    digest = hashlib.sha256()
    with stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _identity(stream, fields: tuple):
    with stream:
        for number, line in enumerate(stream):
            raw = json.loads(line)
            missing = [f for f in fields if f not in raw]
            if missing:
                raise TargetsError(f"cohort row {number} lacks {missing}")
            yield {f: raw[f] for f in fields}


def cohort_identity_rows(path, fields=COHORT_IDENTITY_FIELDS):
    """The rows of a Stage 1 cohort file in file order, keeping only ``fields`` (identity, never outcomes).

    ``fields`` must be a subset of ``COHORT_IDENTITY_FIELDS``. Any caller may use it, whatever the lock state.
    The file is opened now; rows are parsed lazily as the iterator is consumed.
    """
    fields = tuple(fields)
    if not fields or set(fields) - set(COHORT_IDENTITY_FIELDS):
        raise TargetsError(f"cohort_identity_rows returns only identity fields {COHORT_IDENTITY_FIELDS}")
    path = _cohort_path(path)
    with foul_guard.allow_cohort_files([path]):
        stream = open(path, encoding="utf-8")
    return _identity(stream, fields)


def cohort_selected_subset_sha256(rows_path, states_path, archives) -> dict:
    """sha256s of the selected rows of ``archives`` in a Stage 1 cohort; no other value leaves this function.

    ``rows_path`` is a ``rows.selected.jsonl`` and ``states_path`` its ``team_foul_states.jsonl`` (line i of one
    is the state of line i of the other, as ``foul_cohort`` writes them). Keeps the lines whose row ``archive``
    is in ``archives`` and returns, for those lines alone, what ``foul_cohort`` records for a cohort of exactly
    those archives: ``selected_rows_sha256`` (its content digest), ``rows_selected_file_sha256`` and
    ``team_foul_states_file_sha256`` (the bytes the kept lines would have as files of their own). Used by
    ``foul_prospective`` to check that a prospective Stage 1 build reproduces the bound cohort.
    """
    rows_path, states_path = _cohort_path(rows_path), _cohort_path(states_path)
    if (rows_path.name, states_path.name) != ("rows.selected.jsonl", "team_foul_states.jsonl"):
        raise TargetsError("cohort_selected_subset_sha256 needs rows.selected.jsonl and team_foul_states.jsonl")
    keep = set(archives)
    content, rows_file, states_file = hashlib.sha256(b"["), hashlib.sha256(), hashlib.sha256()
    count = 0
    with foul_guard.allow_cohort_files([rows_path, states_path]):
        rows_stream = open(rows_path, "rb")
        states_stream = open(states_path, "rb")
    aligned = True
    with rows_stream, states_stream:
        try:
            for raw, raw_state in zip(rows_stream, states_stream, strict=True):
                row, state = json.loads(raw), json.loads(raw_state)
                if not isinstance(row, dict) or not isinstance(state, dict) or (
                        state.get("game_id"), state.get("possession_number")) != (
                        row.get("game_id"), row.get("possession_number")):
                    aligned = False
                    break
                if row.get("archive") not in keep:
                    continue
                content.update((b"," if count else b"") + json.dumps(
                    row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
                rows_file.update(raw)
                states_file.update(raw_state)
                count += 1
        except ValueError as exc:   # zip(strict=True), malformed JSON or a non-finite number
            raise TargetsError(f"cohort selected rows cannot be hashed: {type(exc).__name__}") from None
    if not aligned:
        raise TargetsError("cohort selected rows and team-foul states are not aligned line by line")
    content.update(b"]")
    return {"selected_rows_sha256": content.hexdigest(), "rows_selected_file_sha256": rows_file.hexdigest(),
            "team_foul_states_file_sha256": states_file.hexdigest()}


def open_cohort_file_for_build(path):
    """A text stream over a Stage 1 cohort file with every field (targets included).

    Only for the registered builders (``COHORT_BUILD_READERS``), which return the rows to a builder that
    stores them through this module and never prints or summarizes them; any other caller is refused and
    recorded as a guard violation.
    """
    caller = sys._getframe(1)
    if not _registered_caller(caller, COHORT_BUILD_READERS):
        foul_guard._state["violations"].append(
            f"open_cohort_file_for_build from {caller.f_code.co_filename}:{caller.f_code.co_name}")
        raise foul_guard.CohortFileAccess(f"only {COHORT_BUILD_READERS} may read full Stage 1 cohort rows")
    path = _cohort_path(path)
    with foul_guard.allow_cohort_files([path]):
        return open(path, encoding="utf-8")


def access_log() -> list[dict]:
    """Every ``load_targets`` / ``load_locked_*`` call in this process (for receipts)."""
    return [dict(r) for r in _ACCESS_LOG]


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seasons", nargs="*", default=None,
                        help="also check these seasons; exit status 3 if any is locked")
    args = parser.parse_args(argv)
    state = lock_state()
    code = 0
    if args.seasons is not None:
        try:
            labels = _season_labels(args.seasons)
        except OutcomeLocked as exc:
            labels, reason = [], str(exc)
        else:
            locked = sorted(set(labels) & set(state["locked_seasons"]))
            reason = f"locked now: {locked}" if locked else ""
        readable = bool(labels) and not reason
        state["requested_seasons"] = {"seasons": args.seasons, "readable": readable, "reason": reason}
        code = 0 if readable else 3
    print(json.dumps(state, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
