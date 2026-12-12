"""Prospective-season registry and registry-driven build path (`foul-prospective-v1`, foul-predictor-v1.1).

The 2026-27 season enters the foul-predictor study only through a data-only registry in
``research/foul_prospective_2026_27/`` (``REGISTRY_DIR``), never through ``foul_archives.ARCHIVES``
(which lists the training and test archives only). The registry lies outside the specification's
binding and the freeze binding: adding it changes neither hash. Three files, all regular files read with
strict JSON (no duplicate keys, NaN or Infinity) and exact schemas:

* ``registry.json`` (``REGISTRY_SCHEMA``): the season; the two 2026-27 archives (``EXPECTED_ARCHIVES``:
  regular season and playoffs, i.e. the complete season) with their upstream, commit, URL, bytes and
  sha256; the sha256 of ``source_manifest.json``; the 2026-27 NBA Cup final (``cup_final``: date and the
  two teams, an outcome-free schedule fact like ``foul_features.CUP_FINALS``, or null) with its source;
  and ``stage1``: ``null`` in a draft, then the Stage 1 hashes built for 2026-27 by the frozen Stage 1
  code (``STAGE1_KEYS``).
* ``source_manifest.json``: the same archives in the list format every Stage 1 manifest uses (the frozen
  builders verify each archive's bytes and sha256 against it); its sha256 is in the registry.
* ``receipt.json`` (``RECEIPT_SCHEMA``): the sha256 of ``registry.json``. It exists only once ``stage1`` is
  recorded (``record_stage1``).

The archives themselves sit in ``REGISTRY_DIR/cache/``, which the root ``.gitignore`` ignores (never
committed, like every other archive cache).

``read_registry(root)`` returns ``None`` when the directory holds none of these files (no prospective
season) and raises ``ProspectiveError`` on anything else that is not exactly a draft or a complete
registry.

The frozen builders are never edited for 2026-27 (their bytes are recorded in the bound Stage 1 and Stage 2
receipts, and ``foul_stage1.check_cohort_parser`` refuses a cohort built by other bytes). They look archives
up in ``foul_archives.ARCHIVES`` and Cup finals in ``foul_features.CUP_FINALS`` (their source in
``foul_features.CUP_FINALS_SOURCE``); ``registry_overlay(root)`` supplies the registry's data through exactly those
lookups for the duration of one build, in this process and in every pool worker the builders start (their
``ProcessPoolExecutor`` initializer applies the same overlay first), and restores everything afterwards. Outside
an overlay no builder knows a 2026-27 archive.

Build path (each step refuses an existing output directory):

1. ``declare(root, archives, cup_final=..., cup_final_source=...)`` writes the draft registry and its source
   manifest (data only).
2. ``build_stage1(root, output)`` runs the frozen ``foul_metadata.build`` and ``foul_cohort.run`` over every
   declared archive (``foul_archives.ARCHIVES`` plus the registry's), because history features and rest days
   need every earlier season, then the Stage 1 gates for the registry archives (``CHECKS_FILE``): the label
   census and normalization agreement of ``foul_stage1``, an outcome-free completeness check of the season
   (``season_completeness``), the home/away check, and that the bound archives reproduce the published
   Stage 1 exactly: its archive sha256s, metadata, ledger and exclusion rows, and the bound cohort's
   selected-row and team-foul-state sha256s (``bound_reproduction_problems``). It returns the ``stage1`` block
   (hashes only).
3. ``record_stage1(root, block)`` completes the registry and writes the receipt (data only).
4. ``build_stage2(root, stage1_dir, output)`` verifies the Stage 1 outputs against the registry
   (``verify_stage1``) and the bound feature manifests against the committed ``alignment.json``
   (``bound_feature_manifests``), runs the frozen ``foul_state.run``, ``foul_sequences.run`` and
   ``foul_features.run``, requires the bound seasons of its feature table and targets to have the bound feature
   run's files, row counts and content (``bound_features_problems``), and only then writes
   ``prospective_build.json`` (hashes and the build's location in its checkout only).
   ``verify_stage2`` checks a build against the verified registry and the running code; ``foul_lock`` reads
   2026-27 only from such a build.

Nothing here reads, prints or summarizes an outcome: Stage 1 cohort files are hashed through
``foul_lock.cohort_file_sha256`` and every table is written through ``foul_lock``. Before outcome-lock phase 3
lifts, no person or agent opens the Stage 2 receipts of a prospective build (``state/receipt.json`` carries
lineup-audit rates whose denominators count fouls, as the local receipts of the protected seasons do);
``foul_guard`` refuses them to everything but ``verify_stage2``, ``foul_sequences.SequenceStore.load_index`` and the
builders writing the build (``foul_guard.PROSPECTIVE_RECEIPT_READERS``), and refuses a build whose record does not
bind its place (location and receipt sha256s).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import datetime as _dt
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from whistle_research import foul_archives, foul_guard

VERSION = "foul-prospective-v1"
SEASON = "2026-27"
START_YEAR = int(SEASON[:4])
REGISTRY_DIR = "research/foul_prospective_2026_27"
REGISTRY_FILE = "registry.json"
MANIFEST_FILE = "source_manifest.json"
RECEIPT_FILE = "receipt.json"
CACHE_DIR = "cache"
REGISTRY_SCHEMA = "foul-prospective-registry-v1"
RECEIPT_SCHEMA = "foul-prospective-receipt-v1"
CHECKS_FILE = "checks.json"
CHECKS_SCHEMA = "foul-prospective-checks-v1"
BUILD_FILE = "prospective_build.json"
BUILD_SCHEMA = "foul-prospective-build-v1"
# The complete season: the regular-season and playoff archives, named as upstream names them.
EXPECTED_ARCHIVES = {f"cdnnba_{START_YEAR}.tar.xz": "regular_season",
                     f"cdnnba_po_{START_YEAR}.tar.xz": "playoffs"}
REGISTRY_KEYS = ("schema", "study", "season", "archives", "source_manifest_sha256", "cup_final",
                 "cup_final_source", "stage1")
ARCHIVE_KEYS = ("file", "season", "game_type", "upstream", "commit", "url", "bytes", "sha256")
MANIFEST_KEYS = ("file", "url", "commit", "bytes", "sha256")
RECEIPT_KEYS = ("schema", "season", "registry_sha256")
CUP_FINAL_KEYS = ("date", "teams")
# The window a 2026-27 NBA Cup final date must fall in (the regular season; it is played in December).
CUP_FINAL_WINDOW = (f"{START_YEAR}-10-01", f"{START_YEAR + 1}-04-30")
# Stage 1 outputs built for 2026-27 by the frozen code (hashes only), recorded in registry.json. Content hashes
# must reproduce exactly; the two receipt hashes embed the environment (Python version, platform) and are
# provenance of the recorded build only (a faithful rebuild elsewhere reproduces the content, not the receipts).
STAGE1_CONTENT_KEYS = ("metadata_sha256", "pbp_officials_sha256", "ledger_sha256", "exclusion_table_sha256",
                       "selected_rows_sha256", "selected_rows_file_sha256", "team_foul_states_file_sha256",
                       "checks_sha256")
STAGE1_PROVENANCE_KEYS = ("metadata_receipt_sha256", "cohort_receipt_sha256")
STAGE1_HASH_KEYS = (*STAGE1_CONTENT_KEYS, *STAGE1_PROVENANCE_KEYS)
STAGE1_KEYS = ("parser_version", *STAGE1_HASH_KEYS, "builder_sha256")
STAGE1_REPRODUCED_KEYS = ("parser_version", *STAGE1_CONTENT_KEYS, "builder_sha256")
# Modules whose bytes decide how the registry archives are found, read and checked in Stage 1 (recorded in
# checks.json at build time and re-checked against the running code).
BUILDER_MODULES = ("foul_prospective", "foul_archives", "foul_metadata", "foul_cohort", "foul_stage1")
# Frozen builder modules that start pool workers (each imports ProcessPoolExecutor at module level).
POOL_MODULES = ("foul_metadata", "foul_cohort", "foul_stage1", "foul_state", "foul_sequences")
METADATA_DIR, COHORT_DIR = "metadata", "cohort"
STAGE2_DIRS = ("state", "sequences", "features")
CHECKS_KEYS = ("schema", "version", "season", "source_manifest_sha256", "archives", "builder_sha256",
               "label_census", "normalization_agreement", "completeness", "home_away", "bound_reproduction", "ok")
BUILD_KEYS = ("schema", "version", "season", "registry_dir", "location", "registry_sha256", "receipt_sha256",
              "stage1", "builder_sha256", "stage1_receipts", "receipts", "manifests", "seasons")
# The bound Stage 2 feature run (``foul_guard.CURRENT_STAGE2_RUNS``) and the committed report that binds its
# feature and target manifests by sha256 (``inputs`` of alignment.json, named in ``BOUND_FEATURE_MANIFESTS``). A
# prospective Stage 2 build must reproduce their bound seasons: files, row counts and content
# (``bound_features_problems``).
BOUND_FEATURES_RUN = "output/foul-study/stage2/features_v5"
BOUND_ALIGNMENT = "research/foul_predictors_2026_12_11/stage2/alignment.json"
BOUND_FEATURE_MANIFESTS = {"locked/features/manifest.json": "features_manifest_sha256",
                           "targets/manifest.json": "features_targets_manifest_sha256"}
# Outcome-free completeness of the season (team schedules and the playoff bracket from game ids and teams).
REGULAR_SEASON_TEAMS = 30
REGULAR_SEASON_GAMES_PER_TEAM = 82
PLAYOFF_SERIES_PER_ROUND = (8, 4, 2, 1)
SERIES_GAME_RANGE = (4, 7)
_SHA = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SEASON_LABEL = re.compile(r"(\d{4})-(\d{2})")


class ProspectiveError(ValueError):
    """The prospective registry or a prospective build input is missing, malformed or inconsistent."""


# --- reading --------------------------------------------------------------------------------------

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    return _sha256(Path(path).read_bytes())


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _strict_json(data: bytes, name: str):
    def pairs(items):
        keys = [key for key, _ in items]
        if len(keys) != len(set(keys)):
            raise ProspectiveError(f"{name} repeats a key")
        return dict(items)

    def constant(value):
        raise ProspectiveError(f"{name} holds {value}, which is not JSON")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProspectiveError(f"{name} is not valid JSON: {exc}") from None


def _read_strict(path: Path, name: str):
    if not _regular(Path(path)):
        raise ProspectiveError(f"{name} is missing or not a regular file")
    return _strict_json(Path(path).read_bytes(), name)


def _exact_keys(value, keys, name: str) -> dict:
    if not isinstance(value, dict) or tuple(sorted(value)) != tuple(sorted(keys)):
        found = sorted(value) if isinstance(value, dict) else type(value).__name__
        raise ProspectiveError(f"{name} must hold exactly {sorted(keys)}, found {found}")
    return value


def _sha_value(value, name: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ProspectiveError(f"{name} must be 64 lowercase hex characters")
    return value


def _check_archives(archives) -> dict:
    """{file: archive record} of the registry's archive list (exactly ``EXPECTED_ARCHIVES``)."""
    if not isinstance(archives, list):
        raise ProspectiveError("registry archives must be a list")
    found = {}
    for record in archives:
        _exact_keys(record, ARCHIVE_KEYS, "a registry archive")
        name = record["file"]
        if name not in EXPECTED_ARCHIVES or name in found:
            raise ProspectiveError(f"registry archive {name!r} is not one of {sorted(EXPECTED_ARCHIVES)} "
                                   "or is listed twice")
        if name in foul_archives.ARCHIVES and foul_archives.ARCHIVES[name].get("season") != SEASON:
            raise ProspectiveError(f"{name} is a bound archive, not a prospective one")
        if (record["season"], record["game_type"]) != (SEASON, EXPECTED_ARCHIVES[name]):
            raise ProspectiveError(f"{name} must be {SEASON} {EXPECTED_ARCHIVES[name]}")
        if record["upstream"] != foul_archives.UPSTREAM:
            raise ProspectiveError(f"{name} must come from {foul_archives.UPSTREAM}")
        if not isinstance(record["commit"], str) or not _COMMIT.fullmatch(record["commit"]):
            raise ProspectiveError(f"{name} needs a 40-character lowercase upstream commit")
        if record["url"] != foul_archives.archive_url(name, record["commit"]):
            raise ProspectiveError(f"{name} url must be the pinned-commit url of {foul_archives.UPSTREAM}")
        if type(record["bytes"]) is not int or record["bytes"] <= 0:
            raise ProspectiveError(f"{name} needs a positive integer byte count")
        _sha_value(record["sha256"], f"{name} sha256")
        found[name] = record
    if set(found) != set(EXPECTED_ARCHIVES):
        raise ProspectiveError(f"the registry must list exactly {sorted(EXPECTED_ARCHIVES)} (the complete season)")
    return found


def _check_cup_final(cup_final, source) -> tuple | None:
    """The registry's Cup final as a ``foul_features.CUP_FINALS`` entry (date, team, team), or None."""
    if not isinstance(source, str) or not source.strip():
        raise ProspectiveError("cup_final_source must name the source of the Cup final (or why there is none)")
    if cup_final is None:
        return None
    _exact_keys(cup_final, CUP_FINAL_KEYS, "registry cup_final")
    day, teams = cup_final["date"], cup_final["teams"]
    try:
        valid = isinstance(day, str) and bool(_DATE.fullmatch(day)) and _dt.date.fromisoformat(day).isoformat() == day
    except ValueError:
        valid = False
    if not valid or not CUP_FINAL_WINDOW[0] <= day <= CUP_FINAL_WINDOW[1]:
        raise ProspectiveError(f"cup_final date must be a {SEASON} date in {list(CUP_FINAL_WINDOW)}")
    if (not isinstance(teams, list) or len(teams) != 2 or any(type(t) is not int or t <= 0 for t in teams)
            or teams[0] == teams[1]):
        raise ProspectiveError("cup_final teams must be two different positive integer team ids")
    return (day, teams[0], teams[1])


def _check_stage1(stage1) -> dict:
    _exact_keys(stage1, STAGE1_KEYS, "registry stage1")
    if not isinstance(stage1["parser_version"], str) or not stage1["parser_version"]:
        raise ProspectiveError("registry stage1 needs the parser version")
    for key in STAGE1_HASH_KEYS:
        _sha_value(stage1[key], f"registry stage1.{key}")
    builders = _exact_keys(stage1["builder_sha256"], BUILDER_MODULES, "registry stage1.builder_sha256")
    for name, value in builders.items():
        _sha_value(value, f"registry stage1.builder_sha256.{name}")
    return stage1


def registry_paths() -> dict:
    """Repository-relative paths of the three registry files."""
    return {name: f"{REGISTRY_DIR}/{name}" for name in (REGISTRY_FILE, MANIFEST_FILE, RECEIPT_FILE)}


def read_registry(root, *, require_stage1: bool = False) -> dict | None:
    """The verified registry under ``root``, ``None`` when absent; ``ProspectiveError`` otherwise.

    A draft holds ``registry.json`` (``stage1`` null) and ``source_manifest.json`` and no receipt; a complete
    registry holds the Stage 1 hashes and ``receipt.json`` whose ``registry_sha256`` is the registry file's.
    ``require_stage1`` refuses a draft.
    """
    directory = Path(root) / REGISTRY_DIR
    paths = {name: directory / name for name in (REGISTRY_FILE, MANIFEST_FILE, RECEIPT_FILE)}
    if directory.is_symlink():
        raise ProspectiveError(f"{REGISTRY_DIR} must not be a symlink")
    present = {name for name, path in paths.items() if path.exists() or path.is_symlink()}
    if not present:
        return None
    if REGISTRY_FILE not in present or MANIFEST_FILE not in present:
        raise ProspectiveError(f"{REGISTRY_DIR} holds {sorted(present)} without both {REGISTRY_FILE} and "
                               f"{MANIFEST_FILE}")
    for name in present:
        if not _regular(paths[name]):
            raise ProspectiveError(f"{REGISTRY_DIR}/{name} is not a regular file")
    raw = paths[REGISTRY_FILE].read_bytes()
    registry = _exact_keys(_strict_json(raw, REGISTRY_FILE), REGISTRY_KEYS, REGISTRY_FILE)
    if (registry["schema"], registry["study"], registry["season"]) != (REGISTRY_SCHEMA, foul_archives.STUDY, SEASON):
        raise ProspectiveError(f"{REGISTRY_FILE} is not a {SEASON} {REGISTRY_SCHEMA} registry of {foul_archives.STUDY}")
    archives = _check_archives(registry["archives"])
    cup_final = _check_cup_final(registry["cup_final"], registry["cup_final_source"])
    manifest_raw = paths[MANIFEST_FILE].read_bytes()
    if _sha_value(registry["source_manifest_sha256"], "source_manifest_sha256") != _sha256(manifest_raw):
        raise ProspectiveError(f"{MANIFEST_FILE} differs from the sha256 recorded in {REGISTRY_FILE}")
    manifest = _strict_json(manifest_raw, MANIFEST_FILE)
    if not isinstance(manifest, list) or len(manifest) != len(archives):
        raise ProspectiveError(f"{MANIFEST_FILE} must list exactly the registry archives")
    for entry in manifest:
        _exact_keys(entry, MANIFEST_KEYS, f"a {MANIFEST_FILE} entry")
        record = archives.get(entry["file"])
        if record is None or any(entry[k] != record[k] for k in MANIFEST_KEYS):
            raise ProspectiveError(f"{MANIFEST_FILE} entry {entry['file']!r} differs from the registry")
    if len({e["file"] for e in manifest}) != len(manifest):
        raise ProspectiveError(f"{MANIFEST_FILE} lists an archive twice")
    stage1, receipt_sha = registry["stage1"], None
    if stage1 is None:
        if RECEIPT_FILE in present:
            raise ProspectiveError(f"{RECEIPT_FILE} exists but the registry records no Stage 1 hashes")
        if require_stage1:
            raise ProspectiveError("the registry is a draft: no Stage 1 hashes and no receipt yet")
    else:
        _check_stage1(stage1)
        if RECEIPT_FILE not in present:
            raise ProspectiveError(f"the registry records Stage 1 hashes but {RECEIPT_FILE} is missing")
        receipt_raw = paths[RECEIPT_FILE].read_bytes()
        receipt = _exact_keys(_strict_json(receipt_raw, RECEIPT_FILE), RECEIPT_KEYS, RECEIPT_FILE)
        if (receipt["schema"], receipt["season"]) != (RECEIPT_SCHEMA, SEASON):
            raise ProspectiveError(f"{RECEIPT_FILE} is not a {SEASON} {RECEIPT_SCHEMA} receipt")
        if _sha_value(receipt["registry_sha256"], "registry_sha256") != _sha256(raw):
            raise ProspectiveError(f"{REGISTRY_FILE} differs from the sha256 recorded in {RECEIPT_FILE}")
        receipt_sha = _sha256(receipt_raw)
    files = [registry_paths()[name] for name in (REGISTRY_FILE, MANIFEST_FILE, RECEIPT_FILE) if name in present]
    return {"version": VERSION, "dir": REGISTRY_DIR, "season": SEASON, "complete": stage1 is not None,
            "registry": registry, "registry_sha256": _sha256(raw), "source_manifest_sha256": _sha256(manifest_raw),
            "receipt_sha256": receipt_sha, "stage1": stage1, "files": files, "cup_final": cup_final,
            "archives": {name: archives[name] for name in sorted(archives)}}


def archive_entries(root) -> dict:
    """``foul_archives``-shaped entries of the registry archives under ``root`` ({} without a registry)."""
    info = read_registry(root)
    if info is None:
        return {}
    directory = Path(REGISTRY_DIR)
    return {name: {"file": name, "season": record["season"], "game_type": record["game_type"],
                   "manifest": directory / MANIFEST_FILE, "cache": directory / CACHE_DIR}
            for name, record in info["archives"].items()}


# --- the overlay: registry data through the frozen builders' own lookups -----------------------------

_OVERLAY = {"active": False}


def _bound_archives() -> dict:
    """``foul_archives.ARCHIVES`` without any registry archive (an overlay may be in place)."""
    return {name: entry for name, entry in foul_archives.ARCHIVES.items() if name not in EXPECTED_ARCHIVES}


def _with_registry_archives(entries: dict) -> dict:
    merged = {**_bound_archives(), **entries}
    return dict(sorted(merged.items(), key=lambda item: (item[1]["season"], item[1]["game_type"], item[0])))


def _overlay_worker_init(root: str, initializer, initargs) -> None:
    """Pool-worker initializer of an overlay: the registry archives, then the builder's own initializer."""
    from whistle_research import foul_lock  # noqa: F401  (its SEASONS come from the bound archives, first)

    entries = archive_entries(root)
    if not entries:
        raise ProspectiveError(f"no prospective registry under {root} in a registry-overlay worker")
    foul_archives.ARCHIVES = _with_registry_archives(entries)
    if initializer is not None:
        initializer(*initargs)


def _pool_factory(original, root: Path):
    def make(*args, initializer=None, initargs=(), **kwargs):
        return original(*args, initializer=_overlay_worker_init,
                        initargs=(str(root), initializer, tuple(initargs)), **kwargs)
    return make


@contextlib.contextmanager
def registry_overlay(root, *, require_stage1: bool = False):
    """Give the frozen builders the registry's archives and Cup final for one build; restore everything after.

    ``foul_archives.ARCHIVES`` gains the registry archives, each builder's ``ProcessPoolExecutor`` gains an
    initializer that applies the same overlay in its workers (spawned workers import the bound modules fresh),
    ``foul_features`` (``CUP_FINALS``, ``check_cup_finals``, ``schedule_features``) gains the registry's Cup
    final, and ``foul_features.CUP_FINALS_SOURCE`` (recorded in the features receipt) gains the registry's
    ``cup_final_source`` (``cup_finals_source``). No module file changes. Refuses without a registry, and refuses
    to nest.
    """
    import importlib

    from whistle_research import foul_features, foul_lock  # noqa: F401  (foul_lock.SEASONS before the overlay)

    info = read_registry(root, require_stage1=require_stage1)
    if info is None:
        raise ProspectiveError(f"no prospective registry in {REGISTRY_DIR}: there is no prospective season")
    if _OVERLAY["active"]:
        raise ProspectiveError("a registry overlay is already active")
    modules = {name: importlib.import_module(f"whistle_research.{name}") for name in POOL_MODULES}
    saved_archives = foul_archives.ARCHIVES
    saved_pools = {name: module.ProcessPoolExecutor for name, module in modules.items()}
    saved_features = {name: getattr(foul_features, name)
                      for name in ("CUP_FINALS", "CUP_FINALS_SOURCE", "check_cup_finals", "schedule_features")}
    _OVERLAY["active"] = True
    try:
        foul_archives.ARCHIVES = _with_registry_archives(archive_entries(root))
        for name, module in modules.items():
            module.ProcessPoolExecutor = _pool_factory(saved_pools[name], Path(root))
        if info["cup_final"] is not None:
            finals = tuple(sorted({*saved_features["CUP_FINALS"], info["cup_final"]}))
            foul_features.CUP_FINALS = finals
            foul_features.check_cup_finals = functools.partial(saved_features["check_cup_finals"], cup_finals=finals)
            foul_features.schedule_features = functools.partial(saved_features["schedule_features"],
                                                                cup_finals=finals)
        foul_features.CUP_FINALS_SOURCE = cup_finals_source(saved_features["CUP_FINALS_SOURCE"], info)
        yield info
    finally:
        foul_archives.ARCHIVES = saved_archives
        for name, module in modules.items():
            module.ProcessPoolExecutor = saved_pools[name]
        for name, value in saved_features.items():
            setattr(foul_features, name, value)
        _OVERLAY["active"] = False


def cup_finals_source(bound_source: str, info: dict) -> str:
    """``foul_features.CUP_FINALS_SOURCE`` inside an overlay: the bound sources, then the registry's source of the
    2026-27 Cup final (or of why there is none)."""
    final = "no Cup final" if info["cup_final"] is None else f"Cup final {list(info['cup_final'])}"
    return (f"{bound_source} {SEASON} ({final}; prospective registry {REGISTRY_DIR}/{REGISTRY_FILE}): "
            f"{info['registry']['cup_final_source']}")


# --- writing the data-only registry ---------------------------------------------------------------

def _json_bytes(value) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _write_new(path: Path, data: bytes) -> None:
    with open(path, "xb") as handle:
        handle.write(data)


def declare(root, archives, *, cup_final, cup_final_source) -> dict:
    """Write the draft registry and its source manifest.

    ``archives`` is [{file, commit, bytes, sha256}] (upstream, URL, season and game type follow from the name and
    commit); ``cup_final`` is {"date": "YYYY-MM-DD", "teams": [id, id]} or None, with ``cup_final_source`` naming
    the source (or why there is none). Refuses an existing registry file.
    """
    directory = Path(root) / REGISTRY_DIR
    if read_registry(root) is not None or any((directory / n).exists() for n in registry_paths()):
        raise ProspectiveError(f"{REGISTRY_DIR} already holds registry files")
    records = []
    for item in archives:
        _exact_keys(item, ("file", "commit", "bytes", "sha256"), "a declared archive")
        name = item["file"]
        records.append({"file": name, "season": SEASON, "game_type": EXPECTED_ARCHIVES.get(name),
                        "upstream": foul_archives.UPSTREAM, "commit": item["commit"],
                        "url": foul_archives.archive_url(name, item["commit"]) if isinstance(item["commit"], str)
                        else None, "bytes": item["bytes"], "sha256": item["sha256"]})
    records.sort(key=lambda r: str(r["file"]))
    _check_archives(records)
    _check_cup_final(cup_final, cup_final_source)
    manifest = _json_bytes([{k: r[k] for k in MANIFEST_KEYS} for r in records])
    registry = {"schema": REGISTRY_SCHEMA, "study": foul_archives.STUDY, "season": SEASON, "archives": records,
                "source_manifest_sha256": _sha256(manifest), "cup_final": cup_final,
                "cup_final_source": cup_final_source, "stage1": None}
    directory.mkdir(parents=True, exist_ok=True)
    _write_new(directory / MANIFEST_FILE, manifest)
    _write_new(directory / REGISTRY_FILE, _json_bytes(registry))
    return read_registry(root)


def record_stage1(root, block: dict) -> dict:
    """Record the Stage 1 hashes in a draft registry and write its receipt (refuses a complete registry)."""
    info = read_registry(root)
    if info is None or info["complete"]:
        raise ProspectiveError("record_stage1 needs a draft registry")
    _check_stage1(block)
    directory = Path(root) / REGISTRY_DIR
    registry = {**info["registry"], "stage1": dict(block)}
    data = _json_bytes(registry)
    receipt = _json_bytes({"schema": RECEIPT_SCHEMA, "season": SEASON, "registry_sha256": _sha256(data)})
    # The receipt is written last: until it exists, read_registry refuses the half-written state.
    (directory / REGISTRY_FILE).write_bytes(data)
    _write_new(directory / RECEIPT_FILE, receipt)
    return read_registry(root, require_stage1=True)


# --- Stage 1 gates (outcome-free) ----------------------------------------------------------------

def _module_file(name: str) -> Path:
    return Path(__file__).with_name(f"{name}.py")


def builder_hashes() -> dict:
    return {name: _sha_file(_module_file(name)) for name in BUILDER_MODULES}


def stage1_archive_names(root) -> list[str]:
    """Every archive a prospective Stage 1 build covers: the bound archives, then the registry's."""
    entries = archive_entries(root)
    if not entries:
        raise ProspectiveError(f"no prospective registry in {REGISTRY_DIR}: there is no prospective season")
    known = _with_registry_archives(entries)
    return list(known)


def _csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    with Path(path).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle, strict=True))
    if not rows:
        raise ProspectiveError(f"{path} is empty")
    return rows[0], rows[1:]


def season_completeness(metadata_rows: list[dict], season: str) -> dict:
    """Outcome-free completeness of ``season`` in the metadata (game ids, dates and teams only).

    Regular season: ``REGULAR_SEASON_TEAMS`` teams, each with ``REGULAR_SEASON_GAMES_PER_TEAM`` games, and
    ``REGULAR_SEASON_TEAMS * REGULAR_SEASON_GAMES_PER_TEAM / 2`` distinct game ids of the season. No home/away
    split is required: since the NBA Cup (2023-24) the knockout games leave two teams with 40 home games and two
    with 42 in a complete season. Playoffs: every series of the bracket (``PLAYOFF_SERIES_PER_ROUND``, ids
    ``004YY00RSG``) between two regular-season teams, with games 1..n (n in ``SERIES_GAME_RANGE``) on increasing
    dates; every team plays one series per round it reaches, and exactly one team of each series of rounds 1-3
    plays in the next round (the series was decided). Whether a decided series or the Finals ended at its last
    archived game needs the results, so it is not checked (a stated limit).
    """
    label = _SEASON_LABEL.fullmatch(season) if isinstance(season, str) else None
    if label is None or (int(label[1]) + 1) % 100 != int(label[2]):
        raise ProspectiveError(f"{season!r} is not a season label like {SEASON}")
    year = int(label[1]) % 100
    regular_id = re.compile(rf"002{year:02d}\d{{5}}")
    playoff_id = re.compile(rf"004{year:02d}00([1-4])([0-7])([1-7])")
    problems = []
    regular = [r for r in metadata_rows if r["season"] == season and r["game_type"] == "regular_season"]
    playoffs = [r for r in metadata_rows if r["season"] == season and r["game_type"] == "playoffs"]
    games = {}
    for row in regular:
        if not regular_id.fullmatch(row["game_id"]):
            problems.append(f"regular-season game id {row['game_id']} is not a {season} regular-season id")
        if row["home_team_id"] == row["away_team_id"]:
            problems.append(f"regular-season game {row['game_id']} has the same home and away team")
        for team in (row["home_team_id"], row["away_team_id"]):
            games[team] = games.get(team, 0) + 1
    if len(games) != REGULAR_SEASON_TEAMS:
        problems.append(f"the regular season has {len(games)} teams, not {REGULAR_SEASON_TEAMS}")
    short = sorted(t for t, n in games.items() if n != REGULAR_SEASON_GAMES_PER_TEAM)
    if short:
        problems.append(f"{len(short)} teams do not have {REGULAR_SEASON_GAMES_PER_TEAM} regular-season games")
    expected_games = REGULAR_SEASON_TEAMS * REGULAR_SEASON_GAMES_PER_TEAM // 2
    if len(regular) != expected_games or len({r["game_id"] for r in regular}) != len(regular):
        problems.append(f"the regular season has {len(regular)} rows, not {expected_games} distinct games")
    series = {}
    for row in playoffs:
        match = playoff_id.fullmatch(row["game_id"])
        if not match:
            problems.append(f"playoff game id {row['game_id']} is not a {season} playoff id")
            continue
        rnd, index, number = (int(g) for g in match.groups())
        series.setdefault((rnd, index), []).append((number, row["date"], row["home_team_id"], row["away_team_id"]))
    teams_by_round = {}
    for rnd, count in enumerate(PLAYOFF_SERIES_PER_ROUND, start=1):
        found = sorted(i for r, i in series if r == rnd)
        if found != list(range(count)):
            problems.append(f"playoff round {rnd} has series {found}, not 0..{count - 1}")
        teams_by_round[rnd] = {}
        for index in found:
            played = sorted(series[(rnd, index)])
            numbers = [g[0] for g in played]
            dates = [g[1] for g in played]
            teams = {t for g in played for t in g[2:]}
            if not SERIES_GAME_RANGE[0] <= len(numbers) <= SERIES_GAME_RANGE[1] or numbers != list(
                    range(1, len(numbers) + 1)):
                problems.append(f"playoff series {rnd}{index} has games {numbers}")
            if any(not d for d in dates) or dates != sorted(dates) or len(set(dates)) != len(dates):
                problems.append(f"playoff series {rnd}{index} games are not on increasing dates")
            if len(teams) != 2 or teams - set(games):
                problems.append(f"playoff series {rnd}{index} is not between two regular-season teams")
            for team in teams:
                if team in teams_by_round[rnd]:
                    problems.append(f"a team plays two series in playoff round {rnd}")
                teams_by_round[rnd][team] = (rnd, index)
    for rnd in range(1, len(PLAYOFF_SERIES_PER_ROUND)):
        later = teams_by_round.get(rnd + 1, {})
        for index in range(PLAYOFF_SERIES_PER_ROUND[rnd - 1]):
            members = {t for t, s in teams_by_round.get(rnd, {}).items() if s == (rnd, index)}
            if len(members & set(later)) != 1:
                problems.append(f"playoff series {rnd}{index}: not exactly one team plays in round {rnd + 1}")
        if set(later) - set(teams_by_round.get(rnd, {})):
            problems.append(f"a playoff round {rnd + 1} team did not play in round {rnd}")
    return {"ok": not problems, "problems": problems,
            "regular_season": {"games": len(regular), "teams": len(games)},
            "playoffs": {"games": len(playoffs), "series": len(series)}}


def _home_away_problems(metadata_dir: Path, metadata_rows: list[dict]) -> list[str]:
    """The metadata's home/away check must resolve every 2026-27 game with no disagreement."""
    report = _read_strict(metadata_dir / "home_away_check.json", "home_away_check.json")
    ours = {r["game_id"] for r in metadata_rows if r["season"] == SEASON}
    problems = []
    for game_type in EXPECTED_ARCHIVES.values():
        cohort = (report.get("by_cohort") or {}).get(f"{SEASON}|{game_type}") or {}
        if not cohort.get("games") or cohort.get("resolved") != cohort.get("games"):
            problems.append(f"home/away not resolved for every {SEASON} {game_type} game")
    if {str(g) for g in report.get("disagreements") or []} & ours:
        problems.append(f"home/away disagreements in {SEASON}")
    if {str(e.get("game_id")) for e in report.get("unresolved") or [] if isinstance(e, dict)} & ours:
        problems.append(f"unresolved home/away in {SEASON}")
    return problems


# The bound cohort's selected-row hashes in the published ``stage1_receipt.json`` (``inputs``), by the name
# ``foul_lock.cohort_selected_subset_sha256`` returns them under.
BOUND_COHORT_HASHES = {"selected_rows_sha256": "cohort_selected_rows_sha256",
                       "rows_selected_file_sha256": "cohort_rows_selected_file_sha256",
                       "team_foul_states_file_sha256": "cohort_team_foul_states_file_sha256"}


def bound_reproduction_problems(root, stage1_dir, cohort_receipt: dict) -> list[str]:
    """The prospective Stage 1 build must reproduce the published Stage 1 exactly for every bound archive.

    Compared with ``foul_archives.STUDY_SOURCE_DIR`` (bound by the specification): each bound archive's sha256
    in ``stage1_receipt.json``; the selected rows and team-foul states of the bound archives, by the three sha256s
    the receipt records for the bound cohort (``BOUND_COHORT_HASHES``; computed on the build's cohort files by
    ``foul_lock.cohort_selected_subset_sha256``, hashes only); the ``game_metadata.csv`` rows (metadata rows of
    the bound archives); the ``cohort_ledger.csv`` rows (ledger rows of the bound archives); the
    ``exclusion_table.csv`` rows (rows of the other seasons). No outcome value is read or returned.
    """
    from whistle_research import foul_lock

    root, stage1_dir = Path(root), Path(stage1_dir)
    published = root / foul_archives.STUDY_SOURCE_DIR
    bound = set(_bound_archives())
    problems = []
    try:
        receipt = _read_strict(published / "stage1_receipt.json", "stage1_receipt.json")
        inputs = receipt.get("inputs") or {}
        recorded = {n: e.get("sha256") for n, e in inputs.get("archives", {}).items()}
        cohort_hashes = {ours: inputs.get(theirs) for ours, theirs in BOUND_COHORT_HASHES.items()}
    except (ProspectiveError, AttributeError) as exc:
        return [f"the published Stage 1 receipt cannot be read: {exc}"]
    if set(recorded) != bound:
        problems.append("the published Stage 1 receipt does not list exactly the bound archives")
    built = cohort_receipt.get("archives") or {}
    differing = sorted(n for n in bound if (built.get(n) or {}).get("sha256") != recorded.get(n))
    if differing:
        problems.append(f"bound archives {differing} differ from the published Stage 1 receipt")
    if any(not isinstance(v, str) or not _SHA.fullmatch(v) for v in cohort_hashes.values()):
        problems.append("the published Stage 1 receipt lacks the bound cohort's selected-row sha256s")
    else:
        cohort = stage1_dir / COHORT_DIR
        try:
            subset = foul_lock.cohort_selected_subset_sha256(cohort / "rows.selected.jsonl",
                                                             cohort / "team_foul_states.jsonl", bound)
        except (OSError, foul_lock.TargetsError) as exc:
            problems.append(f"the bound archives' selected rows cannot be hashed: {exc}")
        else:
            differing = sorted(BOUND_COHORT_HASHES[k] for k, v in cohort_hashes.items() if subset[k] != v)
            if differing:
                problems.append(f"the bound archives' selected rows or team-foul states differ from the published "
                                f"Stage 1 receipt ({', '.join(differing)})")
    pairs = (("game_metadata.csv", stage1_dir / METADATA_DIR / "games.csv", "archive", bound.__contains__),
             ("cohort_ledger.csv", stage1_dir / COHORT_DIR / "cohort_ledger.csv", "archive", bound.__contains__),
             ("exclusion_table.csv", stage1_dir / COHORT_DIR / "exclusion_table.csv", "season",
              lambda season: season != SEASON))
    for name, path, column, keep in pairs:
        try:
            header, rows = _csv_rows(published / name)
            built_header, built_rows = _csv_rows(path)
        except (OSError, csv.Error, ProspectiveError) as exc:
            problems.append(f"{name} cannot be compared: {exc!r}")
            continue
        if header != built_header or column not in header:
            problems.append(f"{name}: the columns differ from the prospective build")
            continue
        at = header.index(column)
        if [r for r in built_rows if len(r) > at and keep(r[at])] != rows:
            problems.append(f"{name}: the prospective build does not reproduce the published rows")
    return problems


def stage1_checks(root, stage1_dir, cohort_receipt: dict, census, normalization_problem, builders: dict) -> dict:
    """The ``CHECKS_FILE`` record of a prospective Stage 1 build (outcome-free; ``ok`` only if every gate holds)."""
    from whistle_research import foul_stage1

    info = read_registry(root)
    metadata_dir = Path(stage1_dir) / METADATA_DIR
    with (metadata_dir / "games.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, strict=True))
    completeness = season_completeness(rows, SEASON)
    home_away = _home_away_problems(metadata_dir, rows)
    reproduction = bound_reproduction_problems(root, stage1_dir, cohort_receipt)
    census = list(census or [])
    foul_stage1.assert_outcome_free(census, "prospective label census")
    covered = sorted(e.get("archive") for e in census)
    if covered != sorted(info["archives"]):
        normalization_problem = normalization_problem or f"the label census covers {covered}, not the registry"
    checks = {"schema": CHECKS_SCHEMA, "version": VERSION, "season": SEASON,
              "source_manifest_sha256": info["source_manifest_sha256"],
              "archives": {n: r["sha256"] for n, r in info["archives"].items()}, "builder_sha256": builders,
              "label_census": census,
              "normalization_agreement": {"ok": normalization_problem is None, "problem": normalization_problem},
              "completeness": completeness, "home_away": {"ok": not home_away, "problems": home_away},
              "bound_reproduction": {"ok": not reproduction, "problems": reproduction}}
    checks["ok"] = all(checks[k]["ok"] for k in ("normalization_agreement", "completeness", "home_away",
                                                  "bound_reproduction"))
    return checks


def _checks_problems(checks: dict) -> list[str]:
    out = []
    for key in ("normalization_agreement", "completeness", "home_away", "bound_reproduction"):
        part = checks[key]
        if not part["ok"]:
            out += [f"{key}: {p}" for p in (part.get("problems") or [part.get("problem")])]
    return out


def stage1_block(stage1_dir) -> dict:
    """The ``stage1`` hashes of a prospective Stage 1 build directory (no value but hashes and the parser)."""
    from whistle_research import foul_lock, foul_metadata

    stage1_dir = Path(stage1_dir)
    metadata, cohort = stage1_dir / METADATA_DIR, stage1_dir / COHORT_DIR
    receipt_path = cohort / "receipt.json"
    checks = _exact_keys(_read_strict(stage1_dir / CHECKS_FILE, CHECKS_FILE), CHECKS_KEYS, CHECKS_FILE)
    if (checks["schema"], checks["season"]) != (CHECKS_SCHEMA, SEASON) or checks["ok"] is not True:
        raise ProspectiveError(f"{CHECKS_FILE} is not an ok {SEASON} {CHECKS_SCHEMA} record: "
                               + "; ".join(_checks_problems(checks))[:500])
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        block = {
            "parser_version": receipt["parser_version"],
            "metadata_sha256": _sha_file(metadata / "games.csv"),
            "pbp_officials_sha256": _sha_file(metadata / foul_metadata.PBP_DIAGNOSTICS_FILE),
            "ledger_sha256": _sha_file(cohort / "cohort_ledger.csv"),
            "exclusion_table_sha256": _sha_file(cohort / "exclusion_table.csv"),
            "selected_rows_sha256": receipt["selected_rows_sha256"],
            "selected_rows_file_sha256": foul_lock.cohort_file_sha256(cohort / "rows.selected.jsonl"),
            "team_foul_states_file_sha256": foul_lock.cohort_file_sha256(cohort / "team_foul_states.jsonl"),
            "checks_sha256": _sha_file(stage1_dir / CHECKS_FILE),
            "metadata_receipt_sha256": _sha_file(metadata / "build_receipt.json"),
            "cohort_receipt_sha256": _sha_file(receipt_path),
            "builder_sha256": checks["builder_sha256"],
        }
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ProspectiveError(f"incomplete prospective Stage 1 build in {stage1_dir}: {exc!r}") from None
    if receipt.get("ok") is not True:
        raise ProspectiveError("the prospective cohort receipt is not ok")
    for key, field in (("ledger_sha256", "ledger_file_sha256"), ("metadata_sha256", "metadata_sha256"),
                       ("exclusion_table_sha256", "exclusion_table_file_sha256"),
                       ("selected_rows_file_sha256", "rows_selected_file_sha256"),
                       ("team_foul_states_file_sha256", "team_foul_states_file_sha256")):
        if block[key] != receipt.get(field):
            raise ProspectiveError(f"the prospective cohort receipt's {field} differs from the file")
    return _check_stage1(block)


def build_stage1(root, output, *, workers: int = 12) -> dict:
    """Frozen Stage 1 (``foul_metadata.build``, ``foul_cohort.run``) over the bound and registry archives, then
    the Stage 1 gates (``CHECKS_FILE``).

    Returns the ``stage1`` block; if the registry is already complete, its content hashes must equal the recorded
    ones (a reproduction; the receipt hashes embed the environment). Refuses an existing output directory and
    raises ``ProspectiveError`` when a gate fails (after writing ``CHECKS_FILE``).
    """
    from whistle_research import foul_cohort, foul_metadata, foul_parser, foul_stage1

    root, output = Path(root), Path(output)
    info = read_registry(root)
    if info is None:
        raise ProspectiveError(f"no prospective registry in {REGISTRY_DIR}: there is no prospective season")
    names = stage1_archive_names(root)
    if output.exists():
        raise FileExistsError(f"output directory already exists: {output}")
    builders = builder_hashes()
    output.mkdir(parents=True)
    with registry_overlay(root):
        foul_metadata.build(root, output / METADATA_DIR, names, workers)
        receipt = foul_cohort.run(output / METADATA_DIR / "games.csv", output / COHORT_DIR, root, workers,
                                  parser=foul_parser.DEFAULT_PARSER)
        if not receipt.get("ok"):
            raise ProspectiveError("the prospective cohort run is not ok (see its receipt)")
        census, problem = [], None
        try:
            census = foul_stage1.label_census(root, sorted(info["archives"]), workers, foul_parser.DEFAULT_PARSER)
            foul_stage1.check_normalization_agreement(census, receipt)
        except foul_stage1.Stage1Error as exc:
            problem = str(exc)
    if not set(info["archives"]) <= set(receipt.get("archives") or {}):
        raise ProspectiveError("the prospective cohort does not cover every registry archive")
    checks = stage1_checks(root, output, receipt, census, problem, builders)
    _write_new(output / CHECKS_FILE, _json_bytes(checks))
    if builder_hashes() != builders:
        raise ProspectiveError("a builder module changed during the prospective Stage 1 build")
    if not checks["ok"]:
        raise ProspectiveError(f"the prospective Stage 1 gates fail ({output / CHECKS_FILE}): "
                               + "; ".join(_checks_problems(checks))[:1000])
    block = stage1_block(output)
    if info["complete"]:
        differing = sorted(k for k in STAGE1_REPRODUCED_KEYS if block[k] != info["stage1"][k])
        if differing:
            raise ProspectiveError(f"this Stage 1 build does not reproduce the registry's content hashes: {differing}")
    return block


def verify_stage1(root, stage1_dir) -> dict:
    """Check a prospective Stage 1 build against the complete registry under ``root``; fail closed.

    The content hashes (``STAGE1_REPRODUCED_KEYS``) must equal the recorded ones (the receipt hashes may differ
    only for a faithful rebuild in another environment: ``same_build`` says which); the builder bytes recorded at
    build time must be the registry's and the running code's; the cohort must have been built by the module bytes
    on disk (``foul_stage1.check_cohort_parser``) and cover each registry archive with its registry sha256; the
    metadata must have been built by the bytes on disk; and the outcome-free gates (completeness, home/away, bound
    reproduction) must hold again on the files.
    """
    from whistle_research import foul_metadata, foul_stage1

    info = read_registry(root, require_stage1=True)
    if info is None:
        raise ProspectiveError(f"no prospective registry in {REGISTRY_DIR}: there is no prospective season")
    stage1_dir = Path(stage1_dir)
    block = stage1_block(stage1_dir)
    differing = sorted(k for k in STAGE1_REPRODUCED_KEYS if block[k] != info["stage1"][k])
    if differing:
        raise ProspectiveError(f"the Stage 1 build differs from the registry: {differing}")
    if info["stage1"]["builder_sha256"] != builder_hashes():
        raise ProspectiveError("the registry's Stage 1 builder bytes are not the running code's")
    receipt = json.loads((stage1_dir / COHORT_DIR / "receipt.json").read_text(encoding="utf-8"))
    try:
        foul_stage1.check_cohort_parser(receipt)
    except foul_stage1.Stage1Error as exc:
        raise ProspectiveError(f"the prospective cohort was not built by these bytes: {exc}") from None
    for name, record in info["archives"].items():
        if (receipt.get("archives") or {}).get(name, {}).get("sha256") != record["sha256"]:
            raise ProspectiveError(f"the prospective cohort's {name} differs from the registry sha256")
    built = json.loads((stage1_dir / METADATA_DIR / "build_receipt.json").read_text(encoding="utf-8"))
    code, here = built.get("code"), Path(foul_metadata.__file__).parent
    if (not isinstance(code, dict) or not code or any(
            not _regular(here / f) or _sha_file(here / f) != h for f, h in code.items())):
        raise ProspectiveError("the prospective metadata was not built by these bytes")
    with (stage1_dir / METADATA_DIR / "games.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, strict=True))
    problems = [*season_completeness(rows, SEASON)["problems"], *_home_away_problems(stage1_dir / METADATA_DIR, rows),
                *bound_reproduction_problems(root, stage1_dir, receipt)]
    if problems:
        raise ProspectiveError("the prospective Stage 1 gates fail: " + "; ".join(problems)[:1000])
    same = all(block[k] == info["stage1"][k] for k in STAGE1_PROVENANCE_KEYS)
    return {"registry": info, "stage1": block, "same_build": same, "cohort": stage1_dir / COHORT_DIR,
            "metadata": stage1_dir / METADATA_DIR / "games.csv",
            "pbp_officials": stage1_dir / METADATA_DIR / foul_metadata.PBP_DIAGNOSTICS_FILE}


# --- Stage 2 --------------------------------------------------------------------------------------

def _stage2_manifests(build_dir: Path) -> dict:
    """{relative path: sha256} of every foul_lock manifest of the build's Stage 2 directories."""
    out = {}
    for stage in STAGE2_DIRS:
        for path in sorted((build_dir / stage).rglob("manifest.json")):
            if not _regular(path):
                raise ProspectiveError(f"{path} is not a regular file")
            out[path.relative_to(build_dir).as_posix()] = _sha_file(path)
    return out


def bound_feature_manifests(root) -> dict:
    """{relative path: manifest} of the bound feature run's ``BOUND_FEATURE_MANIFESTS`` under ``root``.

    Each must be a regular file whose sha256 is the one the committed ``BOUND_ALIGNMENT`` records
    (``ProspectiveError`` otherwise). Manifests hold file sha256s, seasons, row counts and the padding record only.
    """
    root = Path(root)
    alignment = _read_strict(root / BOUND_ALIGNMENT, BOUND_ALIGNMENT)
    inputs = alignment.get("inputs") if isinstance(alignment, dict) else None
    if not isinstance(inputs, dict) or alignment.get("ok") is not True:
        raise ProspectiveError(f"{BOUND_ALIGNMENT} is not an ok Stage 2 report with inputs")
    manifests = {}
    for rel, key in BOUND_FEATURE_MANIFESTS.items():
        path, expected = root / BOUND_FEATURES_RUN / rel, inputs.get(key)
        if not isinstance(expected, str) or not _SHA.fullmatch(expected):
            raise ProspectiveError(f"{BOUND_ALIGNMENT} records no {key}")
        if not _regular(path) or _sha_file(path) != expected:
            raise ProspectiveError(f"{BOUND_FEATURES_RUN}/{rel} is missing or differs from {key} in {BOUND_ALIGNMENT}")
        manifest = _read_strict(path, f"{BOUND_FEATURES_RUN}/{rel}")
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict) or not manifest["files"]:
            raise ProspectiveError(f"{BOUND_FEATURES_RUN}/{rel} lists no files")
        manifests[rel] = manifest
    return manifests


def _season_rows(files: dict) -> dict:
    """{season: [(row count, file name)...]} of a ``foul_lock`` manifest's files (locked tables: each entry names its
    season; targets: keyed by season)."""
    out = {}
    for name, entry in files.items():
        if not isinstance(entry, dict):
            raise ProspectiveError(f"manifest entry {name} is not an object")
        out.setdefault(str(entry.get("season", name)), []).append((entry.get("rows"), entry.get("file", name)))
    return {season: sorted(rows) for season, rows in out.items()}


def bound_features_problems(root, features_dir) -> list[str]:
    """The bound seasons of a prospective build's feature table and targets must be the bound feature run's.

    For each of ``BOUND_FEATURE_MANIFESTS`` (the feature table and the targets): the bound manifest must have the
    sha256 the committed ``BOUND_ALIGNMENT`` records (``bound_feature_manifests``); the build's manifest must list
    exactly the bound seasons plus 2026-27, with each bound season's files and row counts as in the bound manifest;
    and each bound season's stored rows must have the same content sha256 in both
    (``foul_lock.stored_content_sha256``, the canonical form of ``foul_features.content_digest``; every file is
    checked against its manifest first). Content, not stored bytes: a season's pickle and padding budget depend
    on the other seasons written with it, so identical rows can be stored as different bytes. Hashes, seasons
    and row counts only.
    """
    from whistle_research import foul_features, foul_lock

    try:
        bound = bound_feature_manifests(root)
    except ProspectiveError as exc:
        return [str(exc)]
    tables = {foul_lock_rel(foul_features.FEATURE_TABLE): foul_features.FEATURE_TABLE,
              "targets/manifest.json": foul_lock.TARGET_SUBDIR}
    problems = []
    for rel, reference in bound.items():
        table = tables[rel]
        try:
            built = _read_strict(Path(features_dir) / rel, rel)
            ours = _season_rows(built["files"] if isinstance(built, dict) else None)
            theirs = _season_rows(reference["files"])
        except (ProspectiveError, KeyError, TypeError, AttributeError) as exc:
            problems.append(f"the build's {rel} cannot be read: {exc}")
            continue
        if SEASON in theirs:
            problems.append(f"{BOUND_FEATURES_RUN}/{rel} lists {SEASON}")
            continue
        if not ours.pop(SEASON, None):
            problems.append(f"the build's {rel} lists no {SEASON} file")
        if set(ours) != set(theirs):
            problems.append(f"the build's {rel} lists seasons {sorted(ours)}, not the bound {sorted(theirs)}")
            continue
        differing = sorted(season for season in theirs if ours[season] != theirs[season])
        if differing:
            problems.append(f"the build's {rel}: the files or row counts of {differing} differ from "
                            f"{BOUND_FEATURES_RUN}")
            continue
        try:
            here = foul_lock.stored_content_sha256(features_dir, table, sorted(theirs))
            there = foul_lock.stored_content_sha256(Path(root) / BOUND_FEATURES_RUN, table, sorted(theirs))
        except (foul_lock.TargetsError, foul_lock.OutcomeLocked, OSError, ValueError) as exc:
            problems.append(f"the bound seasons of the build's {rel} cannot be compared: {exc}")
            continue
        differing = sorted(season for season in theirs if here[season] != there[season])
        if differing:
            problems.append(f"the build's {rel}: the content of {differing} differs from {BOUND_FEATURES_RUN}")
    return problems


def _write_build_record(info: dict, output: Path, stage1_receipts: dict, seasons) -> dict:
    """Write ``BUILD_FILE`` for the Stage 2 directories under ``output`` (hashes only) and return it.

    ``location`` is ``output`` relative to the innermost checkout above it (``foul_guard.checkout_location``; None
    outside every checkout): ``verify_stage2`` and ``foul_guard`` accept the build only there, so a copied or moved
    build is refused."""
    record = {
        "schema": BUILD_SCHEMA, "version": VERSION, "season": SEASON, "registry_dir": REGISTRY_DIR,
        "location": foul_guard.checkout_location(output), "registry_sha256": info["registry_sha256"],
        "receipt_sha256": info["receipt_sha256"], "stage1": info["stage1"],
        "builder_sha256": builder_hashes(), "stage1_receipts": dict(stage1_receipts),
        "receipts": {f"{name}/receipt.json": _sha_file(output / name / "receipt.json") for name in STAGE2_DIRS},
        "manifests": _stage2_manifests(output), "seasons": list(seasons),
    }
    _write_new(output / BUILD_FILE, _json_bytes(record))
    return record


def build_stage2(root, stage1_dir, output, *, workers: int = 12) -> dict:
    """Frozen Stage 2 (``foul_state``, ``foul_sequences``, ``foul_features``) on a verified Stage 1 build.

    ``root`` must be the checkout ``foul_lock`` reads (its registry decides whether 2026-27 tables may be
    written). Before anything is written, the Stage 1 build must verify and the bound feature manifests must
    equal the sha256s of the committed ``alignment.json`` (``bound_feature_manifests``). Writes
    ``<output>/{state,sequences,features}``; the frozen ``foul_features.run`` writes every season's feature table
    and targets in one call, so the bound seasons are compared with the bound feature run afterwards (files, row
    counts and content: ``bound_features_problems``) and a difference stops the build before
    ``prospective_build.json`` (hashes only) is written: without that record ``verify_stage2`` accepts nothing and
    ``foul_lock`` reads no 2026-27 table.
    """
    from whistle_research import foul_features, foul_lock, foul_sequences, foul_state

    root, output = Path(root), Path(output)
    if os.path.realpath(root) != os.path.realpath(foul_lock.REPO_ROOT):
        raise ProspectiveError("build_stage2 must run on the checkout foul_lock reads (root = foul_lock.REPO_ROOT)")
    checked = verify_stage1(root, stage1_dir)
    bound_feature_manifests(root)
    if output.exists():
        raise FileExistsError(f"output directory already exists: {output}")
    output.mkdir(parents=True)
    cohort, metadata = checked["cohort"], checked["metadata"]
    with registry_overlay(root, require_stage1=True):
        state = foul_state.run(cohort, metadata, output / "state", root, workers)
        if state.get("ok") is not True:
            raise ProspectiveError("the prospective state build is not ok (see its receipt)")
        sequences = foul_sequences.run(cohort, metadata, output / "sequences", root, workers)
        if sequences.get("ok") is not True:
            raise ProspectiveError("the prospective sequence build is not ok (see its receipt)")
        features = foul_features.run(output / "state", metadata, checked["pbp_officials"], output / "features")
    problems = bound_features_problems(root, output / "features")
    if problems:
        raise ProspectiveError("the prospective Stage 2 build does not reproduce the bound feature tables (no "
                               f"{BUILD_FILE} written): " + "; ".join(problems)[:1000])
    record = _write_build_record(checked["registry"], output,
                                 {k: checked["stage1"][k] for k in STAGE1_PROVENANCE_KEYS},
                                 sorted({entry["season"] for entry in features["features_files"].values()}))
    verify_stage2(root, output)
    return record


def _module_bytes_problems(recorded, here: Path, where: str) -> list[str]:
    if not isinstance(recorded, dict) or not recorded:
        return [f"{where} records no module hashes"]
    return [f"{where}: {name}.py differs from the bytes that built it" for name, sha in sorted(recorded.items())
            if not _regular(here / f"{name}.py") or _sha_file(here / f"{name}.py") != sha]


def verify_stage2(root, build_dir) -> dict:
    """Check a prospective Stage 2 build against the complete registry under ``root`` and the running code.

    ``prospective_build.json`` (strict JSON, exact keys) must record this build's location
    (``foul_guard.checkout_location``) and name the verified registry (registry, receipt and Stage 1 hashes) and the
    running builder bytes; every Stage 2 receipt and every ``foul_lock`` manifest of the
    build must have its recorded sha256 (manifests bind every table file); each receipt must be ok, built by the
    module bytes on disk, and chained to the registry: state and sequences from the registry's ledger, selected
    rows, metadata and archive sha256s, features from that state receipt, metadata and play-by-play officials.
    """
    from whistle_research import foul_features, foul_sequences, foul_state

    info = read_registry(root, require_stage1=True)
    if info is None:
        raise ProspectiveError(f"no prospective registry in {REGISTRY_DIR}: there is no prospective season")
    build_dir = Path(build_dir)
    raw_path = build_dir / BUILD_FILE
    record = _exact_keys(_read_strict(raw_path, BUILD_FILE), BUILD_KEYS, BUILD_FILE)
    if (record["schema"], record["version"], record["season"], record["registry_dir"]) != (
            BUILD_SCHEMA, VERSION, SEASON, REGISTRY_DIR):
        raise ProspectiveError(f"{BUILD_FILE} is not a {SEASON} {BUILD_SCHEMA} record of {REGISTRY_DIR}")
    if record["location"] != foul_guard.checkout_location(build_dir):
        raise ProspectiveError(f"{BUILD_FILE} records the build at {record['location']!r}, not at "
                               f"{foul_guard.checkout_location(build_dir)!r}: a copied or moved build does not verify")
    if (record["registry_sha256"], record["receipt_sha256"], record["stage1"]) != (
            info["registry_sha256"], info["receipt_sha256"], info["stage1"]):
        raise ProspectiveError(f"{BUILD_FILE} was not built from the verified registry")
    if record["builder_sha256"] != builder_hashes():
        raise ProspectiveError(f"{BUILD_FILE} was built by other builder bytes than the running code")
    provenance = _exact_keys(record["stage1_receipts"], STAGE1_PROVENANCE_KEYS, f"{BUILD_FILE} stage1_receipts")
    expected = {f"{name}/receipt.json" for name in STAGE2_DIRS}
    if not isinstance(record["receipts"], dict) or set(record["receipts"]) != expected:
        raise ProspectiveError(f"{BUILD_FILE} must record exactly {sorted(expected)}")
    receipts, problems = {}, []
    for name in STAGE2_DIRS:
        path = build_dir / name / "receipt.json"
        if not _regular(path) or _sha_file(path) != record["receipts"][f"{name}/receipt.json"]:
            raise ProspectiveError(f"{name}/receipt.json differs from {BUILD_FILE}")
        receipts[name] = json.loads(path.read_text(encoding="utf-8"))
        if receipts[name].get("ok") is not True:
            problems.append(f"{name}/receipt.json is not ok")
    manifests = _stage2_manifests(build_dir)
    if manifests != record["manifests"] or not manifests:
        raise ProspectiveError(f"the build's foul_lock manifests differ from {BUILD_FILE}")
    here = Path(foul_state.__file__).parent
    for name in STAGE2_DIRS:
        problems += _module_bytes_problems(receipts[name].get("module_sha256"), here, f"{name}/receipt.json")
    stage1 = info["stage1"]
    for name in ("state", "sequences"):
        inputs = receipts[name].get("inputs") or {}
        for key, value in (("ledger_file_sha256", stage1["ledger_sha256"]),
                           ("rows_selected_file_sha256", stage1["selected_rows_file_sha256"]),
                           ("metadata_sha256", stage1["metadata_sha256"]),
                           ("cohort_receipt_sha256", provenance["cohort_receipt_sha256"])):
            if inputs.get(key) != value:
                problems.append(f"{name}/receipt.json input {key} is not the registry's")
        for archive, entry in info["archives"].items():
            if ((inputs.get("archives") or {}).get(archive) or {}).get("sha256") != entry["sha256"]:
                problems.append(f"{name}/receipt.json input {archive} is not the registry archive")
    if (receipts["state"].get("inputs") or {}).get("team_foul_states_file_sha256") != stage1[
            "team_foul_states_file_sha256"]:
        problems.append("state/receipt.json input team_foul_states_file_sha256 is not the registry's")
    state_outputs = receipts["state"].get("outputs") or {}
    if not state_outputs or any(manifests.get(f"state/{rel}") != sha for rel, sha in state_outputs.items()):
        problems.append("state/receipt.json manifests differ from the build")
    events = f"sequences/{foul_lock_rel(foul_sequences.EVENTS_TABLE)}"
    if manifests.get(events) != receipts["sequences"].get("events_manifest_sha256"):
        problems.append("sequences/receipt.json events manifest differs from the build")
    features = receipts["features"]
    inputs = features.get("inputs") or {}
    if ((inputs.get("state_dir_files_sha256") or {}).get("receipt.json") != record["receipts"]["state/receipt.json"]
            or inputs.get("metadata_sha256") != stage1["metadata_sha256"]
            or inputs.get("pbp_officials_sha256") != stage1["pbp_officials_sha256"]):
        problems.append("features/receipt.json inputs are not this build's state, metadata and officials")
    for key, rel in (("features_manifest_sha256", foul_lock_rel(foul_features.FEATURE_TABLE)),
                     ("lineups_manifest_sha256", foul_lock_rel(foul_features.LINEUP_TABLE)),
                     ("targets_manifest_sha256", "targets/manifest.json")):
        if manifests.get(f"features/{rel}") != features.get(key):
            problems.append(f"features/receipt.json {key} differs from the build")
    if problems:
        raise ProspectiveError("the prospective Stage 2 build does not verify: " + "; ".join(problems)[:1000])
    return {"build_dir": build_dir, "record": record, "build_sha256": _sha_file(raw_path), "manifests": manifests}


def foul_lock_rel(table: str) -> str:
    """Path of a locked table's manifest relative to its Stage 2 directory (``locked/<table>/manifest.json``)."""
    return f"{foul_guard.LOCKED_DIR_NAME}/{table}/manifest.json"


def verify_stage2_manifest(root, manifest_path) -> dict:
    """``verify_stage2`` of the prospective build holding ``manifest_path`` (a manifest the build records)."""
    real = Path(os.path.realpath(manifest_path))
    for parent in real.parents:
        if (parent / BUILD_FILE).exists():
            try:
                rel = real.relative_to(parent)
            except ValueError:
                break
            if rel.parts and rel.parts[0] in STAGE2_DIRS:
                checked = verify_stage2(root, parent)
                if rel.as_posix() not in checked["manifests"]:
                    raise ProspectiveError(f"{rel.as_posix()} is not a manifest of the prospective build")
                return checked
            break
    raise ProspectiveError(f"{manifest_path} is not inside a prospective Stage 2 build ({BUILD_FILE} in the "
                           f"directory above one of {list(STAGE2_DIRS)})")


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--workers", type=int, default=12)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", action="store_true", help="check the registry (exit 0 also when absent)")
    group.add_argument("--declare", type=Path, metavar="DECLARATION_JSON",
                       help="write the draft registry from {archives, cup_final, cup_final_source}")
    group.add_argument("--build-stage1", type=Path, metavar="OUTPUT")
    group.add_argument("--record-stage1", type=Path, metavar="STAGE1_DIR")
    group.add_argument("--build-stage2", nargs=2, type=Path, metavar=("STAGE1_DIR", "OUTPUT"))
    group.add_argument("--verify-stage2", type=Path, metavar="BUILD_DIR")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            info = read_registry(args.root)
            result = {"registry": None} if info is None else {k: info[k] for k in (
                "dir", "season", "complete", "registry_sha256", "source_manifest_sha256", "receipt_sha256")}
        elif args.declare:
            spec = _exact_keys(_read_strict(args.declare, str(args.declare)),
                               ("archives", "cup_final", "cup_final_source"), str(args.declare))
            info = declare(args.root, spec["archives"], cup_final=spec["cup_final"],
                           cup_final_source=spec["cup_final_source"])
            result = {"registry_sha256": info["registry_sha256"], "complete": info["complete"]}
        elif args.build_stage1:
            result = {"stage1": build_stage1(args.root, args.build_stage1, workers=args.workers)}
        elif args.record_stage1:
            info = record_stage1(args.root, stage1_block(args.record_stage1))
            result = {"registry_sha256": info["registry_sha256"], "receipt_sha256": info["receipt_sha256"]}
        elif args.build_stage2:
            result = build_stage2(args.root, *args.build_stage2, workers=args.workers)
        else:
            checked = verify_stage2(args.root, args.verify_stage2)
            result = {"build_sha256": checked["build_sha256"], "seasons": checked["record"]["seasons"]}
    except ProspectiveError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
