"""Stage 1 cohort for `foul-predictor-v1`: audited reconstruction plus the whole-game filter.

Reconstructs every game of every declared archive (`foul_archives.ARCHIVES`) with a named,
versioned parser (`--parser`, `foul_parser.PARSERS`; default `canonical_candidate_v8`, which is the
audited `canonical_candidate_v7` plus the documented 2025-26 heave normalization) through the same
primitives the Stage 5 chain used (`reconcile.verified_snapshot`/`archive_games`,
`features._reconstruct_game`/`build_rows`/`game_status`, `team_fouls.states`), then applies
`whole_game_quality_filter_v1` by calling `exploratory_cohort._quality` and repeating its
row-level provenance rule. No hash-bound module is edited or patched. The parser name, its module
hash, the v7 hash it wraps and its normalization table are recorded in the receipt.

The only replicated logic is the subset of `reconcile.game_diagnostic` that `_quality`
reads (full-game markers, unassigned control events, issue counts, uncertain
possessions). It is replicated so the outcome-derived WMI is never computed; tests prove
it equals `game_diagnostic` field for field.

Outcome lock: nothing here prints or summarizes targets or foul counts. Console output
and the receipt hold game, possession and exclusion counts only.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import asdict
import functools
from datetime import date
import hashlib
import heapq
import io
import json
from pathlib import Path
import platform
import re
import shutil
import tarfile

from whistle_research import (
    exploratory_cohort, features, foul_archives, foul_guard, foul_parser, reconcile, team_fouls,
)
from whistle_research.sources import canonical_game_id, file_digest, safe_path

# v2 (2026-12-11): `--parser` (default canonical_candidate_v8), the receipt's `parser` block and its
# `normalization_games` / `normalization_game_ids` (from the pure normalization step, so games v7 then
# fails count too); ledger, exclusion table, rows and states keep the v1 format.
COHORT_VERSION = "foul-cohort-v2"
QUALITY_POLICY = "whole_game_quality_filter_v1"
METADATA_COLUMNS = ("game_id", "season", "game_type", "postseason", "date", "home_team_id",
                    "away_team_id", "home_tricode", "away_tricode", "archive", "archive_sha256")
LEDGER_COLUMNS = ("game_id", "season", "game_type", "archive", "status", "reason",
                  "n_possessions_reconstructed", "blocking_issues", "detail")
OPTIONAL_IDENTITY = ("date", "home_team_id", "away_team_id", "home_tricode", "away_tricode")
STATUSES = ("included", "excluded", "failed", "missing_in_archive")
STATE_KEYS = ("game_id", "possession_number", *team_fouls.FIELDS)
ROW_KEYS = ("clock", "date", "defense_counted_fouls", "defense_team_id", "game_id", "game_type",
            "home_defense", "offense_team_id", "outcome", "period", "possession_number",
            "previous_foul_1", "previous_foul_2", "score_difference", "score_margin", "season",
            "start_type", "archive")
# Every module whose bytes determine the output; rechecked after the run.
MODULES = ("possessions", "features", "reconcile", "team_fouls", "exploratory_cohort", "sources",
           "audit", "release", "modeling", "foul_archives", "foul_parser", "foul_cohort")
_TRUE, _FALSE = {"1", "true", "True"}, {"0", "false", "False"}
# Per-game reasons that signal an implementation inconsistency, not a data-quality problem.
# Stage 5 aborts on them (exploratory_cohort raises ArtifactError, team_fouls.attach raises);
# here the game is withheld and the whole run is marked failed (receipt ok=False, exit 1).
CONSISTENCY_FAILURES = ("quality_accounting_error", "team_foul_states_unavailable",
                        "team_foul_states_coverage", "team_foul_count_mismatch")


class CohortError(ValueError):
    """Fail-closed refusal: the run cannot proceed on these inputs."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def module_hashes() -> dict:
    here = Path(__file__).parent
    return {name: file_digest(here / f"{name}.py")[1] for name in MODULES}


def _stem(archive: str) -> str:
    return archive.removesuffix(".tar.xz")


def _team_id(value) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]*", value.strip()):
        raise CohortError(f"invalid team id: {value!r}")
    return int(value)


# ----------------------------------------------------------------------------- inputs

def load_metadata(path: Path) -> tuple[dict, str]:
    """Parse the outcome-free metadata CSV; refuse anything undeclared or inconsistent."""
    raw = Path(path).read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    fields = reader.fieldnames or []
    if len(fields) != len(set(fields)) or not set(METADATA_COLUMNS) <= set(fields):
        missing = sorted(set(METADATA_COLUMNS) - set(fields))
        raise CohortError(f"metadata columns missing or duplicated: {missing}")
    games = {}
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise CohortError("malformed metadata row")
        gid = canonical_game_id(row["game_id"])
        if gid != row["game_id"] or gid in games:
            raise CohortError(f"noncanonical or duplicate metadata game_id: {row['game_id']!r}")
        archive = row["archive"]
        declared = foul_archives.ARCHIVES.get(archive)
        if declared is None:
            raise CohortError(f"unknown archive in metadata: {archive!r}")
        if (row["season"], row["game_type"]) != (declared["season"], declared["game_type"]):
            raise CohortError(f"metadata cohort differs from archive registry for {gid}")
        postseason = row["postseason"].strip()
        if postseason not in _TRUE | _FALSE or (postseason in _TRUE) != (row["game_type"] == "playoffs"):
            raise CohortError(f"postseason flag inconsistent with game_type for {gid}")
        # Blank identity fields are recorded per game (failed: metadata_incomplete), never guessed;
        # malformed nonblank values refuse the run.
        incomplete = [k for k in OPTIONAL_IDENTITY if not row[k].strip()]
        if "date" not in incomplete:
            try:
                if date.fromisoformat(row["date"]).isoformat() != row["date"]:
                    raise ValueError
            except ValueError:
                raise CohortError(f"metadata date must be YYYY-MM-DD for {gid}") from None
        home = None if "home_team_id" in incomplete else _team_id(row["home_team_id"])
        away = None if "away_team_id" in incomplete else _team_id(row["away_team_id"])
        codes = (row["home_tricode"].strip(), row["away_tricode"].strip())
        if (home is not None and home == away) or (all(codes) and codes[0] == codes[1]):
            raise CohortError(f"invalid home/away binding for {gid}")
        if not re.fullmatch(r"[0-9a-f]{64}", row["archive_sha256"]):
            raise CohortError(f"archive_sha256 must be lowercase SHA256 for {gid}")
        games[gid] = {"game_id": gid, "season": row["season"], "game_type": row["game_type"],
                      "date": row["date"], "home_team_id": home, "away_team_id": away,
                      "home_tricode": codes[0], "away_tricode": codes[1], "archive": archive,
                      "archive_sha256": row["archive_sha256"], "incomplete": incomplete}
    if not games:
        raise CohortError("metadata contains no games")
    return games, _sha(raw)


def verify_archive(name: str, root: Path) -> dict:
    """Hash one declared archive against its manifest entry (and approved size); else refuse.

    Only the named archive is hashed: other manifest entries (for example box files)
    are never read.
    """
    entry = foul_archives.ARCHIVES.get(name)
    if entry is None:
        raise CohortError(f"unknown archive: {name!r}")
    manifest = root / entry["manifest"]
    try:
        listed = [e for e in json.loads(manifest.read_text(encoding="utf-8"))
                  if isinstance(e, dict) and e.get("file") == name]
    except (OSError, ValueError) as exc:
        raise CohortError(f"unreadable source manifest for {name}: {exc}") from None
    if len(listed) != 1:
        raise CohortError(f"archive {name} must appear exactly once in its manifest")
    size, sha = listed[0].get("bytes"), listed[0].get("sha256")
    if type(size) is not int or size <= 0 or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise CohortError(f"manifest entry for {name} lacks exact bytes/sha256")
    approved = foul_archives.APPROVED_DOWNLOADS.get(name)
    if approved is not None and approved != size:
        raise CohortError(f"{name} manifest size differs from the approved download size")
    path = safe_path(root / entry["cache"], name)
    if not path.is_file():
        raise CohortError(f"archive missing from cache: {name}")
    if file_digest(path) != (size, sha):
        raise CohortError(f"unverified archive hash: {name}")
    return {"archive": name, "path": path, "bytes": size, "sha256": sha,
            "manifest_sha256": file_digest(manifest)[1]}


def schedule_agreement(path: Path, games: dict) -> dict:
    """Optional date cross-check against an ESPN-derived schedule JSON (counts only)."""
    raw = Path(path).read_bytes()
    packet = json.loads(raw)
    rows = packet["games"] if isinstance(packet, dict) else packet
    dates = {canonical_game_id(r["game_id"]): r.get("date") for r in rows if r.get("game_id")}
    counts = Counter("absent_from_schedule" if gid not in dates
                     else "date_agrees" if dates[gid] == meta["date"] else "date_disagrees"
                     for gid, meta in games.items())
    return {"sha256": _sha(raw), **{k: counts.get(k, 0) for k in
                                    ("date_agrees", "date_disagrees", "absent_from_schedule")}}


# ----------------------------------------------------------------------------- per game

def diagnostic(result) -> dict:
    """The fields of `reconcile.game_diagnostic` read by the quality filter, without WMI."""
    marker_events = tuple(e for e in result.events if e.kind != "memo")
    periods = {e.period for e in marker_events}
    starts = Counter(e.period for e in marker_events if e.kind == "period" and e.subtype == "start")
    ends = Counter(e.period for e in marker_events if e.kind == "period" and e.subtype == "end")
    terminal = marker_events[-1] if marker_events else None
    full_game = bool(
        terminal and terminal.kind == "game" and terminal.subtype == "end"
        and terminal.period >= 4 and terminal.clock == 0
        and periods == set(range(1, terminal.period + 1))
        and all(starts[p] == ends[p] == 1 for p in periods)
        and terminal.home_score is not None and terminal.away_score is not None
        and terminal.home_score != terminal.away_score
    )
    unassigned = any(e.action_number in result.unassigned_action_numbers
                     and e.classification != "administrative" for e in result.events)
    return {
        "candidate_possessions": len(result.possessions),
        "uncertain_possessions": sum(p.foul_indicator is None or not p.complete for p in result.possessions),
        "issues": dict(sorted(Counter(issue.code for issue in result.issues).items())),
        "full_game_markers": full_game,
        "unassigned_control_events": unassigned,
    }


def feature_entry(result, rows) -> dict:
    """The per-game entry `features.export` writes for a reconstructed game."""
    return {"status": "provisional_reconstruction", **features.game_status(result),
            "row_count": len(rows), "unknown_outcomes": sum(row["outcome"] is None for row in rows),
            "issues": [asdict(issue) for issue in result.issues],
            "unassigned_action_numbers": list(result.unassigned_action_numbers)}


def quality_reasons(result, rows) -> list[str]:
    """whole_game_quality_filter_v1: `_quality` plus the row-provenance pass of prepare_cohort.

    One incomplete or flagged possession excludes the whole game. The two accounting
    cross-checks of prepare_cohort are kept: a mismatch raises, `process_game` records
    `quality_accounting_error`, and `run` then fails the whole run (`consistency_failures`).
    """
    entry, diag = feature_entry(result, rows), diagnostic(result)
    reasons = exploratory_cohort._quality(entry, diag)
    incomplete = 0
    for row, possession in zip(rows, result.possessions, strict=True):
        flagged = bool(possession.audit_flags)
        for flag, reason in ((possession.complete is not True, "incomplete_row_provenance"),
                             (flagged, "flagged_row_provenance")):
            if flag and reason not in reasons:
                reasons.append(reason)
        incomplete += possession.complete is not True
    uncertain = sum(row["outcome"] is None or p.complete is not True
                    for row, p in zip(rows, result.possessions, strict=True))
    if diag["uncertain_possessions"] != uncertain:
        raise ValueError("reconciliation/feature uncertain-row accounting mismatch")
    if entry["complete"] != (diag["full_game_markers"] is True and not incomplete):
        raise ValueError("reconciliation/feature completion accounting mismatch")
    return reasons


def team_foul_check(result, rows) -> tuple[dict | None, str | None, int]:
    """Team-foul states, a withholding reason, and the number of defense-count mismatches."""
    try:
        states = team_fouls.states(result)
    except ValueError:
        return None, "team_foul_states_unavailable", 0
    if set(states) != {row["possession_number"] for row in rows}:
        return None, "team_foul_states_coverage", 0
    mismatches = sum(states[row["possession_number"]]["defense_team_fouls"] != row["defense_counted_fouls"]
                     for row in rows)
    if mismatches:
        return None, "team_foul_count_mismatch", mismatches
    return states, None, 0


def blocking_issue_codes(result) -> str:
    """Pipe-joined blocking parser issue codes (the `blocking_issue` reason), labels kept.

    `unsupported_label` carries its source label (`unsupported_label:<actionType>/<subType>`)
    so new feed labels are visible in the ledger. Labels and codes only; never outcomes.
    """
    codes = {issue.code + (f":{issue.detail}" if issue.code == "unsupported_label" else "")
             for issue in result.issues
             if issue.blocking and issue.code != "independent_audit_required"}
    return "|".join(sorted(codes))


def process_game(gid, actions, meta, archive, sha256, parser: str = foul_parser.DEFAULT_PARSER) -> dict:
    """Reconstruct (under `parser`), filter and check one game; returns ledger fields, rows and states."""
    out = {"game_id": gid, "season": meta["season"], "game_type": meta["game_type"], "archive": archive,
           "status": "failed", "reasons": [], "n_possessions_reconstructed": 0, "detail": "",
           "blocking_issues": "", "rows": [], "states": None, "team_foul_checked": False,
           "team_foul_mismatches": 0, "normalizations": []}
    # The parser's normalization is pure: record it for every game in the archive, before and
    # independent of reconstruction, so a game v7 later refuses still counts as a heave game.
    _actions, normalization = foul_parser.prepare(parser, actions)
    out["normalizations"] = sorted({issue.code for issue in normalization})
    if meta.get("incomplete"):
        out.update(reasons=["metadata_incomplete"], detail="blank: " + ",".join(meta["incomplete"]))
        return out
    try:
        result = foul_parser.reconstruct_game(
            parser, actions, gid, {"home": meta["home_tricode"], "away": meta["away_tricode"]}, sha256)
        if (result.home_team_id, result.away_team_id) != (meta["home_team_id"], meta["away_team_id"]):
            raise ValueError("source team ids differ from metadata team ids")
        rows = features.build_rows(result, {k: meta[k] for k in ("game_id", "date", "season", "game_type")})
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        out.update(reasons=["reconstruction_error"], detail=str(exc))
        return out
    rows = [{**row, "archive": archive} for row in rows]
    out.update(rows=rows, n_possessions_reconstructed=len(rows), blocking_issues=blocking_issue_codes(result))
    try:
        reasons = quality_reasons(result, rows)
    except (ValueError, TypeError, KeyError) as exc:
        out.update(reasons=["quality_accounting_error"], detail=str(exc))
        return out
    if not reasons:
        states, reason, mismatches = team_foul_check(result, rows)
        out.update(team_foul_checked=True, team_foul_mismatches=mismatches)
        if reason:
            reasons = [reason]
        else:
            out["states"] = states
    out.update(status="excluded" if reasons else "included", reasons=reasons)
    return out


# ----------------------------------------------------------------------------- per archive

def _jsonline(row) -> str:
    """Byte-identical to `exploratory._jsonline` (Stage 5 rows.selected.jsonl format)."""
    return json.dumps(row, sort_keys=True, allow_nan=False) + "\n"


def _sort_key(row):
    return (row["date"], row["game_id"], row["possession_number"])


def process_archive(archive, path, size, sha256, declared, all_games, output,
                    parser: str = foul_parser.DEFAULT_PARSER) -> dict:
    """Stream one verified archive; write its full rows file and sorted selected parts.

    `declared` holds the metadata games of this archive; `all_games` maps every metadata
    game to its declared archive (to separate misplaced games from unknown ones).
    """
    if foul_parser.parser_spec(parser)["wraps"] is not None:
        foul_parser.verify_base()
    output, stem = Path(output), _stem(archive)
    ledger, seen, absent, misplaced, failure = {}, set(), [], [], None
    lines, selected = [], []
    try:
        with reconcile.verified_snapshot(Path(path), size, sha256) as snapshot:
            for gid, actions, _rows, _member in reconcile.archive_games(snapshot):
                seen.add(gid)
                if gid not in all_games:
                    absent.append(gid)
                    continue
                if gid not in declared:
                    misplaced.append({"game_id": gid, "declared_archive": all_games[gid]})
                    continue
                game = process_game(gid, actions, declared[gid], archive, sha256, parser)
                lines.extend(_jsonline(row) for row in game["rows"])
                if game["status"] == "included":
                    selected.extend((row, game["states"][row["possession_number"]]) for row in game["rows"])
                ledger[gid] = {k: game[k] for k in ("game_id", "season", "game_type", "archive", "status",
                                                    "reasons", "n_possessions_reconstructed",
                                                    "blocking_issues", "detail", "normalizations",
                                                    "team_foul_checked", "team_foul_mismatches")}
    except (ValueError, OSError, EOFError, csv.Error, tarfile.TarError) as exc:
        failure = str(exc)
    if failure is not None:
        # Fail closed: an archive that cannot be read to the end contributes no rows.
        lines, selected = [], []
        for gid, meta in declared.items():
            ledger[gid] = {"game_id": gid, "season": meta["season"], "game_type": meta["game_type"],
                           "archive": archive, "status": "failed", "reasons": ["archive_iteration_failed"],
                           "n_possessions_reconstructed": 0, "blocking_issues": "", "detail": failure,
                           "normalizations": [], "team_foul_checked": False, "team_foul_mismatches": 0}
    for gid, meta in declared.items():
        if gid not in ledger:
            ledger[gid] = {"game_id": gid, "season": meta["season"], "game_type": meta["game_type"],
                           "archive": archive, "status": "missing_in_archive",
                           "reasons": ["missing_in_archive"], "n_possessions_reconstructed": 0,
                           "blocking_issues": "", "detail": "", "normalizations": [], "team_foul_checked": False,
                           "team_foul_mismatches": 0}
    rows_path = output / f"rows_{stem}.jsonl"
    with rows_path.open("x", encoding="utf-8") as stream:
        stream.writelines(lines)
    selected.sort(key=lambda pair: _sort_key(pair[0]))
    parts = output / "parts"
    with (parts / f"{stem}.selected.jsonl").open("x", encoding="utf-8") as rows_out, \
         (parts / f"{stem}.states.jsonl").open("x", encoding="utf-8") as states_out:
        for row, state in selected:
            rows_out.write(_jsonline(row))
            states_out.write(_jsonline({"game_id": row["game_id"],
                                        "possession_number": row["possession_number"], **state}))
    return {"archive": archive, "ledger": ledger, "failure": failure,
            "archive_games_absent_from_metadata": sorted(absent),
            "games_in_other_declared_archive": sorted(misplaced, key=lambda m: m["game_id"]),
            "archive_games": len(seen), "rows_file": rows_path.name,
            "rows_file_sha256": file_digest(rows_path)[1], "rows_written": len(lines)}


# ----------------------------------------------------------------------------- run

def _merge_selected(output: Path, archives: list[str]) -> dict:
    """k-way merge of sorted per-archive parts into the Stage 5-shaped selected files."""
    parts = output / "parts"

    def stream(stem):
        with (parts / f"{stem}.selected.jsonl").open(encoding="utf-8") as rows, \
             (parts / f"{stem}.states.jsonl").open(encoding="utf-8") as states:
            for raw, raw_state in zip(rows, states, strict=True):
                row = json.loads(raw)
                yield _sort_key(row), raw, raw_state, row

    digest, count, keys = hashlib.sha256(b"["), 0, set()
    rows_path, states_path = output / "rows.selected.jsonl", output / "team_foul_states.jsonl"
    with rows_path.open("x", encoding="utf-8") as rows_out, states_path.open("x", encoding="utf-8") as states_out:
        for key, raw, raw_state, row in heapq.merge(*(stream(_stem(a)) for a in archives),
                                                    key=lambda item: item[0]):
            state = json.loads(raw_state)
            if (state["game_id"], state["possession_number"]) != key[1:] or key[1:] in keys:
                raise CohortError("selected row/state identity mismatch or duplicate row")
            if tuple(sorted(row)) != tuple(sorted(ROW_KEYS)) or set(state) != set(STATE_KEYS):
                raise CohortError("selected row or state keys differ from the Stage 5 contract")
            keys.add(key[1:])
            digest.update((b"," if count else b"") + json.dumps(
                row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
            rows_out.write(raw)
            states_out.write(raw_state)
            count += 1
    digest.update(b"]")
    shutil.rmtree(parts)
    return {"rows_selected": count, "selected_rows_sha256": digest.hexdigest(),
            "rows_selected_file_sha256": file_digest(rows_path)[1],
            "team_foul_states_file_sha256": file_digest(states_path)[1]}


def _write_csv(path: Path, columns, rows) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def consistency_failures(ledger: list[dict]) -> list[dict]:
    """One failure per `CONSISTENCY_FAILURES` reason present in the ledger (ids, never outcomes)."""
    failures = []
    for reason in CONSISTENCY_FAILURES:
        games = sorted(g["game_id"] for g in ledger if reason in g["reasons"])
        if games:
            failures.append({"error": f"implementation consistency check failed: {reason}", "game_ids": games})
    return failures


def exclusion_table(ledger: list[dict]) -> list[dict]:
    """Games per reason x season x game_type: as the first (primary) reason and as any reason."""
    primary, anywhere = Counter(), Counter()
    for game in ledger:
        if game["status"] == "included":
            continue
        primary[(game["reasons"][0], game["season"], game["game_type"])] += 1
        anywhere.update((reason, game["season"], game["game_type"]) for reason in game["reasons"])
    return [{"reason": r, "season": s, "game_type": t, "games_primary": primary.get((r, s, t), 0),
             "games_any": anywhere[(r, s, t)]} for r, s, t in sorted(anywhere)]


NORMALIZATION_CODES = (foul_parser.NORMALIZED, foul_parser.NOT_NORMALIZED)


def normalization_games(ledger: list[dict]) -> dict:
    """Per cohort, games with a rewritten heave and games with a heave left unsupported (games, never events).

    Counted from the pure normalization step, so a game that v7 then fails to reconstruct is included.
    """
    counts = Counter((cohort_name(g), code) for g in ledger for code in g["normalizations"])
    return {cohort: {code: counts.get((cohort, code), 0) for code in NORMALIZATION_CODES}
            for cohort in sorted({cohort_name(g) for g in ledger})}


def normalization_game_ids(ledger: list[dict]) -> dict:
    """The game ids behind `normalization_games` (structure only), so v8-dependent games are recoverable."""
    ids = defaultdict(list)
    for game in ledger:
        for code in game["normalizations"]:
            ids[(cohort_name(game), code)].append(game["game_id"])
    return {cohort: {code: sorted(ids[(cohort, code)]) for code in NORMALIZATION_CODES}
            for cohort in sorted({cohort_name(g) for g in ledger})}


def cohort_name(game: dict) -> str:
    return f"{game['season']}|{game['game_type']}"


def run(metadata: Path, output: Path, root: Path = Path("."), workers: int = 12,
        schedule: Path | None = None, parser: str = foul_parser.DEFAULT_PARSER) -> dict:
    output, root = Path(output), Path(root)
    if output.exists():
        raise FileExistsError("output already exists; choose a new directory")
    if type(workers) is not int or workers < 1:
        raise CohortError("workers must be a positive integer")
    try:
        foul_parser.describe(parser, module_hashes())
    except foul_parser.ParserError as exc:
        raise CohortError(str(exc)) from None
    games, metadata_sha = load_metadata(Path(metadata))
    archives = sorted({g["archive"] for g in games.values()},
                      key=lambda a: (foul_archives.ARCHIVES[a]["season"], foul_archives.ARCHIVES[a]["game_type"]))
    verified = {name: verify_archive(name, root) for name in archives}
    for gid, game in games.items():
        if game["archive_sha256"] != verified[game["archive"]]["sha256"]:
            raise CohortError(f"metadata archive_sha256 differs from the verified archive for {gid}")
    schedule_check = schedule_agreement(schedule, games) if schedule else None
    modules_before = module_hashes()
    output.mkdir(parents=True, exist_ok=False)
    (output / "parts").mkdir()
    all_games = {gid: g["archive"] for gid, g in games.items()}
    jobs = []
    with ProcessPoolExecutor(max_workers=min(workers, len(archives)), initializer=foul_guard.install) as pool:
        for name in archives:
            declared = {gid: g for gid, g in games.items() if g["archive"] == name}
            v = verified[name]
            jobs.append(pool.submit(functools.partial(foul_guard.call_guarded, process_archive),
                                    name, str(v["path"]), v["bytes"], v["sha256"],
                                    declared, all_games, str(output), parser))
        results = [job.result() for job in jobs]
    merged = _merge_selected(output, archives)
    ledger = sorted((game for res in results for game in res["ledger"].values()), key=lambda g: g["game_id"])
    if [g["game_id"] for g in ledger] != sorted(games):
        raise CohortError("ledger does not account for every metadata game exactly once")
    _write_csv(output / "cohort_ledger.csv", LEDGER_COLUMNS,
               [{**{k: g[k] for k in LEDGER_COLUMNS if k != "reason"}, "reason": "|".join(g["reasons"])}
                for g in ledger])
    table = exclusion_table(ledger)
    _write_csv(output / "exclusion_table.csv", ("reason", "season", "game_type", "games_primary", "games_any"), table)
    status_counts = Counter((g["season"], g["game_type"], g["status"]) for g in ledger)
    cohorts = sorted({(g["season"], g["game_type"]) for g in ledger})
    failures = [{"archive": r["archive"], "error": r["failure"]} for r in results if r["failure"]]
    failures += consistency_failures(ledger)
    parser_block = foul_parser.describe(parser, modules_before)
    modules_after = module_hashes()
    if modules_after != modules_before:
        failures.append({"error": "implementation changed during the run"})
    receipt = {
        "schema_version": COHORT_VERSION, "study": foul_archives.STUDY, "quality_policy": QUALITY_POLICY,
        "parser_version": parser, "parser_sha256": parser_block["module_sha256"], "parser": parser_block,
        "normalization_games": normalization_games(ledger), "normalization_game_ids": normalization_game_ids(ledger),
        "feature_version": features.FEATURE_VERSION, "module_sha256": modules_before,
        "metadata_sha256": metadata_sha, "schedule_check": schedule_check,
        "archives": {name: {"sha256": v["sha256"], "bytes": v["bytes"], "manifest_sha256": v["manifest_sha256"],
                            "season": foul_archives.ARCHIVES[name]["season"],
                            "game_type": foul_archives.ARCHIVES[name]["game_type"]}
                     for name, v in verified.items()},
        "archives_not_in_metadata": sorted(set(foul_archives.ARCHIVES) - set(archives)),
        "per_archive": [{k: r[k] for k in ("archive", "archive_games", "rows_file", "rows_file_sha256",
                                           "rows_written")} for r in results],
        "counts": [{"season": s, "game_type": t, "metadata_games": sum(status_counts[(s, t, x)] for x in STATUSES),
                    **{x: status_counts[(s, t, x)] for x in STATUSES},
                    "possessions_reconstructed": sum(g["n_possessions_reconstructed"] for g in ledger
                                                     if (g["season"], g["game_type"]) == (s, t)),
                    "possessions_selected": sum(g["n_possessions_reconstructed"] for g in ledger
                                                if (g["season"], g["game_type"]) == (s, t)
                                                and g["status"] == "included")}
                   for s, t in cohorts],
        "team_foul_agreement": {
            "games_checked": sum(g["team_foul_checked"] for g in ledger),
            "games_withheld_count_mismatch": sum(g["reasons"][:1] == ["team_foul_count_mismatch"] for g in ledger),
            "possessions_count_mismatch": sum(g["team_foul_mismatches"] for g in ledger),
            "games_withheld_states_unavailable": sum(g["reasons"][:1] in (["team_foul_states_unavailable"],
                                                                         ["team_foul_states_coverage"])
                                                     for g in ledger)},
        "archive_games_absent_from_metadata": {r["archive"]: r["archive_games_absent_from_metadata"] for r in results},
        "metadata_games_absent_from_archive": sorted(g["game_id"] for g in ledger if g["status"] == "missing_in_archive"),
        "games_in_other_declared_archive": {r["archive"]: r["games_in_other_declared_archive"] for r in results},
        **merged,
        "ledger_file_sha256": file_digest(output / "cohort_ledger.csv")[1],
        "exclusion_table_file_sha256": file_digest(output / "exclusion_table.csv")[1],
        "environment": {"python": platform.python_version()},
        "failures": failures, "ok": not failures,
        "limitations": "Recorded calls from final play-by-play; automated reconstruction checks only. "
                       "Selection is a data-quality filter, not scientific eligibility.",
    }
    with (output / "receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return receipt


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root for archive manifests")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--schedule", type=Path, default=None)
    parser.add_argument("--parser", choices=sorted(foul_parser.PARSERS), default=foul_parser.DEFAULT_PARSER,
                        help="versioned reconstruction (recorded in the receipt)")
    args = parser.parse_args(argv)
    receipt = run(args.metadata, args.output, args.root, args.workers, args.schedule, args.parser)
    # Counts only: games by status, possessions, exclusions. Never outcomes or foul counts.
    print(json.dumps({"ok": receipt["ok"], "parser_version": receipt["parser_version"],
                      "rows_selected": receipt["rows_selected"], "normalization_games": receipt["normalization_games"],
                      "counts": receipt["counts"],
                      "metadata_games_absent_from_archive": len(receipt["metadata_games_absent_from_archive"]),
                      "archive_games_absent_from_metadata": sum(
                          map(len, receipt["archive_games_absent_from_metadata"].values())),
                      "team_foul_games_withheld": receipt["team_foul_agreement"]["games_withheld_count_mismatch"]},
                     sort_keys=True))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
