"""Crowd-subset attendance table for the foul-predictor study (`foul-crowd-v3`).

Attendance exists only in the two L2M files, which cover games with a Last Two
Minute report (close finishes), so its coverage depends on the score and it
stays out of the main model (plan section 7). This module builds the stated-
selection crowd table, one row per metadata game, stored per season through
``foul_lock.write_locked_frame`` as ``locked/crowd/<season>.pkl`` (the L2M flag
is score-derived, so the table is read only through ``foul_lock``):

- ``game_id`` (10-digit), ``season``, ``game_type``, ``date`` (the metadata's
  actually-played date), ``l2m_subset`` (1 if the game is in either file),
  ``in_box``/``in_bkref``, ``attendance`` (float; NaN outside the L2M subset,
  where the file says ``NA`` and where it records 0, see below), ``source``
  (``box`` = stats.nba.com box file ``box.csv``; ``bkref`` = Basketball-Reference
  box file ``attendance.csv``; empty outside the L2M subset) and
  ``attendance_zero_recorded`` (1 where the chosen source records 0).
- ``source`` is ``box`` when the box file records attendance, else ``bkref``
  when that file does; with neither, it names the file the game was found in
  (box first). Where both record it, their agreement is reported.

Joins. ``box.csv`` carries the stats.nba.com ``GAME_ID`` and joins on it; its
date and home/away tricodes are checked against the metadata. ``attendance.csv``
has Basketball-Reference ids (``YYYYMMDD0`` + team code) and joins on
(``date``, home tricode). Its ``home``/``away`` columns already use NBA
tricodes; the id's team code uses Basketball-Reference codes, mapped by
``BKREF_TO_NBA`` (BRK -> BKN, CHO -> CHA, PHO -> PHX, others identical) and
checked against ``home`` for every row. Unmatched games are counted, never
guessed.

Only the id/date/home/away/attendance columns are read, through
``foul_guard.allow_l2m_attendance``, after the files' sha256 are verified
against ``research/hypotheses_2026_09_12/source_manifest.json``. No score,
crew or box-stat column is ever parsed.

No empty-arena variable (Stage 2 review, 2026-12-11). ``NA`` and 0 say nothing
reliable about whether fans were present, so no empty-arena or restricted-capacity
reading is derived from them:

- ``NA`` covers games with fans. In 2020-21, Utah admitted fans all season, yet
  UTA v MIN on 2021-04-24 is ``NA`` between home games with 5,546 and 6,506; Cleveland
  is ``NA`` on 2021-01-25 and 2021-02-01 between 1,944 and 2,720. It also covers
  games without fans: Toronto played 2022-01-09 and 2022-01-11 with no spectators
  (Ontario's closure from 5 January 2022; Arizona Sports/AP describe 01-11 as
  Toronto's sixth game without a crowd) and both are ``NA``.
- The only recorded 0 (0022100850, TOR v DEN, 2022-02-12) had fans: the CBS Sports/AP
  game report puts the crowd at about 300, the fourth straight such home game. So a
  recorded 0 is treated as missing (``attendance_zero_recorded`` = 1 keeps the trace).

A correct crowd-restriction variable needs a dated, sourced list of fan-admission
rules (2020-21 per-team reopening dates; Toronto 2021-12-31 to 2022-02-28); that is
an owner decision, not something the attendance files can give.

Outcome lock: L2M coverage depends on the score, so every per-season count and
list (L2M games, attendance recorded/missing, zeros, unmatched games, source
agreement) is reported only for the development seasons (2020-21, 2021-22), never
for 2022-23 to 2025-26 and never pooled across them: no figure, count or rate,
includes a protected season. Join checks fail closed instead of reporting
mismatch counts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sys
from pathlib import Path

from whistle_research import foul_archives, foul_guard, foul_lock

CROWD_VERSION = "foul-crowd-v3"
CROWD_TABLE = "crowd"
REPORTED_SEASONS = tuple(foul_archives.DEVELOPMENT)  # per-season L2M counts only for these
BOX_FILE = "box.csv"
BKREF_FILE = "attendance.csv"
USECOLS = {
    BOX_FILE: ["GAME_ID", "date", "home", "away", "ATTENDANCE"],
    BKREF_FILE: ["bkref_id", "date", "home", "away", "attendance"],
}
# Basketball-Reference team codes that differ from NBA tricodes (2020-21 to 2025-26 franchises).
BKREF_TO_NBA = {"BRK": "BKN", "CHO": "CHA", "PHO": "PHX"}
DEFAULT_METADATA = Path("output/foul-study/stage1/metadata_v2/games.csv")
GAME_TYPES = {"1": "preseason", "2": "regular_season", "3": "all_star", "4": "playoffs", "5": "play_in"}
_BKREF_ID = re.compile(r"^(\d{8})0([A-Z]{3})$")
COLUMNS = ["game_id", "season", "game_type", "date", "l2m_subset", "in_box", "in_bkref", "attendance", "source",
           "attendance_zero_recorded"]
NOTES = [
    "Attendance exists only for games with an L2M report (close finishes): a score-dependent subset. The table "
    "has one row per metadata game; l2m_subset marks the subset.",
    "No empty-arena variable: NA covers games with fans (e.g. UTA v MIN 2021-04-24, CLE 2021-01-25 and "
    "2021-02-01) and games without (TOR 2022-01-09 and 2022-01-11, Ontario's no-spectator rule from "
    "2022-01-05); NA stays missing with no empty-arena reading.",
    "A recorded 0 is treated as missing: the only one (0022100850, TOR v DEN, 2022-02-12) was played before "
    "about 300 fans (CBS Sports/AP game report, "
    "https://www.cbssports.com/nba/gametracker/preview/NBA_20220212_DEN@TOR/).",
    "Per-season counts are reported for the development seasons only (outcome-lock phase 1).",
]


class CrowdError(RuntimeError):
    """The crowd table cannot be built as specified."""


def read_attendance(root: Path) -> dict:
    """Read the attendance columns of both L2M files: the only sanctioned read of them.

    Returns ``{"box": frame, "bkref": frame}`` with exactly ``USECOLS`` as strings.
    The guard verifies each file's sha256 against the legacy source manifest first.
    """
    cache = Path(root) / foul_archives.LEGACY_SOURCE_DIR / "cache"
    frames = {}
    for name, source in ((BOX_FILE, "box"), (BKREF_FILE, "bkref")):
        with foul_guard.allow_l2m_attendance(cache / name, USECOLS[name]) as read:
            frames[source] = read()
    return frames


def _attendance(values):
    import pandas
    text = values.str.strip()
    bad = text[~text.str.fullmatch(r"\d+|NA|")]
    if len(bad):
        raise CrowdError(f"unparseable attendance values: {sorted(bad.unique())[:5]}")
    return pandas.to_numeric(text.where(text.str.fullmatch(r"\d+")), errors="raise").astype(float)


def _per_game(frame, key, value_col):
    """One row per game; refuse a game whose rows disagree on date, teams or attendance."""
    cols = [key, "date", "home", "away", value_col]
    unique = frame[cols].drop_duplicates()
    dup = unique[key].duplicated(keep=False)
    if dup.any():
        raise CrowdError(f"{int(unique.loc[dup, key].nunique())} games have conflicting rows in {value_col} source")
    return unique.reset_index(drop=True)


def _season_of_box_id(game_id: str) -> tuple[str, str]:
    return foul_archives.season_label(2000 + int(game_id[3:5])), GAME_TYPES.get(game_id[2], "other")


def build(frames: dict, metadata):
    """Join both files to the metadata; return (crowd frame, report dict)."""
    import numpy

    meta = metadata[["game_id", "season", "game_type", "date", "home_tricode", "away_tricode"]].copy()
    if meta["game_id"].duplicated().any() or not meta["game_id"].str.fullmatch(r"\d{10}").all():
        raise CrowdError("metadata game_id must be unique 10-digit strings")
    if meta.duplicated(["date", "home_tricode"]).any():
        raise CrowdError("metadata has two games with the same date and home team; the bkref join is ambiguous")
    lo, hi = meta["date"].min(), meta["date"].max()

    box = _per_game(frames["box"], "GAME_ID", "ATTENDANCE")
    box["GAME_ID"] = box["GAME_ID"].str.strip()
    if not box["GAME_ID"].str.fullmatch(r"\d{1,10}").all():
        raise CrowdError("box GAME_ID values must be digits")
    box["game_id"] = box["GAME_ID"].str.zfill(10)
    box["box_attendance"] = _attendance(box["ATTENDANCE"])
    box = box.rename(columns={"date": "box_date", "home": "box_home", "away": "box_away"})
    if box["game_id"].duplicated().any():
        raise CrowdError("box GAME_IDs collide after zero-padding")
    box_join = box.merge(meta, on="game_id", how="left", indicator=True)
    box_matched = box_join[box_join["_merge"] == "both"]
    box_unmatched = box_join[(box_join["_merge"] == "left_only") & box_join["box_date"].between(lo, hi)]
    box_checks = {
        "date_mismatch": int((box_matched["box_date"] != box_matched["date"]).sum()),
        "home_mismatch": int((box_matched["box_home"] != box_matched["home_tricode"]).sum()),
        "away_mismatch": int((box_matched["box_away"] != box_matched["away_tricode"]).sum()),
    }
    if any(box_checks.values()):  # fail closed: a count of mismatching L2M games would summarize the subset
        raise CrowdError(f"{BOX_FILE} disagrees with the metadata on date, home or away team")

    bk = _per_game(frames["bkref"], "bkref_id", "attendance")
    parsed = bk["bkref_id"].str.extract(_BKREF_ID)
    if parsed.isna().any(axis=None):
        raise CrowdError("bkref_id values must be YYYYMMDD0 + a three-letter team code")
    id_date = parsed[0].str.slice(0, 4) + "-" + parsed[0].str.slice(4, 6) + "-" + parsed[0].str.slice(6, 8)
    id_home = parsed[1].map(lambda code: BKREF_TO_NBA.get(code, code))
    bkref_id_checks = {"id_date_mismatch": int((id_date != bk["date"]).sum()),
                       "id_home_mismatch": int((id_home != bk["home"]).sum())}
    if any(bkref_id_checks.values()):
        raise CrowdError(f"bkref_id disagrees with its own date/home columns: {bkref_id_checks}")
    bk["bkref_attendance"] = _attendance(bk["attendance"])
    bk = bk.rename(columns={"date": "bk_date", "home": "bk_home", "away": "bk_away"})
    bk_join = bk.merge(meta, left_on=["bk_date", "bk_home"], right_on=["date", "home_tricode"], how="left",
                       indicator=True)
    bk_matched = bk_join[bk_join["_merge"] == "both"]
    bk_unmatched = bk_join[(bk_join["_merge"] == "left_only") & bk_join["bk_date"].between(lo, hi)]
    if bk_matched["game_id"].duplicated().any():
        raise CrowdError("two bkref games matched one metadata game")
    bkref_checks = {"away_mismatch": int((bk_matched["bk_away"] != bk_matched["away_tricode"]).sum()),
                    **bkref_id_checks}
    if any(bkref_checks.values()):
        raise CrowdError(f"{BKREF_FILE} disagrees with the metadata on the away team")

    crowd = meta[["game_id", "season", "game_type", "date"]].merge(
        box_matched[["game_id", "box_attendance"]], on="game_id", how="left").merge(
        bk_matched[["game_id", "bkref_id", "bkref_attendance"]], on="game_id", how="left")
    crowd["in_box"] = crowd["game_id"].isin(set(box_matched["game_id"])).astype(int)
    crowd["in_bkref"] = crowd["game_id"].isin(set(bk_matched["game_id"])).astype(int)
    crowd["l2m_subset"] = ((crowd["in_box"] == 1) | (crowd["in_bkref"] == 1)).astype(int)
    use_box = crowd["box_attendance"].notna() | (crowd["bkref_attendance"].isna() & (crowd["in_box"] == 1))
    crowd["source"] = numpy.where(crowd["l2m_subset"] == 0, "", numpy.where(use_box, "box", "bkref"))
    recorded = numpy.where(use_box, crowd["box_attendance"], crowd["bkref_attendance"]).astype(float)
    crowd["attendance_zero_recorded"] = (recorded == 0).astype(int)
    # A recorded 0 is not credible (the files record closed arenas as NA; the one 0 had about 300 fans).
    crowd["attendance"] = numpy.where(recorded == 0, numpy.nan, recorded)
    # Development seasons only. A rate pooled over every season, printed next to the development numerator
    # and denominator, would give back the number of protected-season games in both L2M files (second
    # review, 2026-12-11), so protected seasons enter no agreement figure at all.
    dev = crowd[crowd["season"].isin(REPORTED_SEASONS)]
    both = dev[dev["box_attendance"].notna() & dev["bkref_attendance"].notna()]
    agree = both["box_attendance"] == both["bkref_attendance"]
    agreement = {"development_seasons": list(REPORTED_SEASONS),
                 "development_games_with_both": int(len(both)),
                 "development_exact_agreement": int(agree.sum()),
                 "development_exact_agreement_rate": round(float(agree.mean()), 6) if len(both) else None}
    crowd = crowd[COLUMNS].sort_values("game_id").reset_index(drop=True)

    per_cohort = []
    for (season, game_type), group in meta.groupby(["season", "game_type"], sort=True):
        entry = {"season": season, "game_type": game_type, "metadata_games": int(len(group))}
        if season not in REPORTED_SEASONS:
            per_cohort.append({**entry, "l2m_counts": "withheld: outcome-lock phase 1 (L2M coverage depends on "
                                                      "the score)"})
            continue
        rows = crowd[(crowd["season"] == season) & (crowd["game_type"] == game_type) & (crowd["l2m_subset"] == 1)]
        per_cohort.append({
            **entry, "l2m_games": int(len(rows)), "in_box": int(rows["in_box"].sum()),
            "in_bkref": int(rows["in_bkref"].sum()),
            "attendance_recorded": int(rows["attendance"].notna().sum()),
            "attendance_missing": int(rows["attendance"].isna().sum()),
            "source_box": int(((rows["source"] == "box") & rows["attendance"].notna()).sum()),
            "source_bkref": int(((rows["source"] == "bkref") & rows["attendance"].notna()).sum()),
            "zero_recorded_set_missing": int(rows["attendance_zero_recorded"].sum()),
            "zero_recorded_game_ids": sorted(rows.loc[rows["attendance_zero_recorded"] == 1, "game_id"].tolist()),
        })
    bk_unmatched = bk_unmatched.assign(season=bk_unmatched["bk_date"].map(_season_of_date))
    unmatched = {
        "development_seasons": list(REPORTED_SEASONS),
        "box_in_metadata_date_range": _unmatched_box(box_unmatched),
        "bkref_in_metadata_date_range": {
            "games": int(bk_unmatched["season"].isin(REPORTED_SEASONS).sum()),
            "bkref_ids": sorted(bk_unmatched.loc[bk_unmatched["season"].isin(REPORTED_SEASONS), "bkref_id"].tolist())},
        # Games before the study's first date (pre-study seasons; not protected).
        "box_before_metadata_date_range": int((box["box_date"] < lo).sum()),
        "bkref_before_metadata_date_range": int((bk["bk_date"] < lo).sum()),
    }
    report = {"per_season_game_type": per_cohort, "unmatched": unmatched,
              "checks": "passed: every matched game agrees with the metadata on date, home and away team",
              "box_bkref_attendance_agreement": agreement, "metadata_date_range": [lo, hi]}
    return crowd, report


def _season_of_date(day: str) -> str:
    year, month = int(day[:4]), int(day[5:7])
    return foul_archives.season_label(year if month >= 7 else year - 1)


def _unmatched_box(frame) -> dict:
    """Development-season unmatched box games (by season and game type), never the protected seasons."""
    by_kind: dict = {}
    ids = []
    for gid in frame["game_id"]:
        season, kind = _season_of_box_id(gid)
        if season not in REPORTED_SEASONS:
            continue
        key = f"{season}|{kind}"
        by_kind[key] = by_kind.get(key, 0) + 1
        ids.append(gid)
    return {"games": len(ids), "by_season_and_type": dict(sorted(by_kind.items())), "game_ids": sorted(ids)}


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _manifest_entries(root: Path) -> dict:
    manifest = Path(root) / foul_archives.LEGACY_SOURCE_DIR / "source_manifest.json"
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    return {"manifest_sha256": _sha256(manifest),
            "files": {e["file"]: {"bytes": e["bytes"], "sha256": e["sha256"]}
                      for e in entries if e.get("file") in USECOLS}}


def run(root: Path, metadata_path: Path, output: Path) -> dict:
    import pandas

    output = Path(output)
    if output.exists():
        raise CrowdError(f"output directory already exists; choose a new one: {output}")
    metadata = pandas.read_csv(metadata_path, dtype=str, keep_default_na=False)
    frames = read_attendance(root)
    crowd, report = build(frames, metadata)
    output.mkdir(parents=True, exist_ok=False)
    manifest = foul_lock.write_locked_frame(crowd, output, CROWD_TABLE)
    here = Path(__file__).resolve()
    receipt = {
        "version": CROWD_VERSION, "study": foul_archives.STUDY,
        "inputs": {"l2m": _manifest_entries(root), "metadata_sha256": _sha256(metadata_path),
                   "metadata_rows": int(len(metadata)), "usecols": USECOLS},
        "bkref_to_nba_tricode": BKREF_TO_NBA,
        "module_sha256": {name: _sha256(here.with_name(name))
                          for name in ("foul_crowd.py", "foul_guard.py", "foul_lock.py")},
        "environment": {"python": platform.python_version(), "pandas": pandas.__version__},
        # Locked per-season table (one row per metadata game); the manifest binds every file's sha256.
        "outputs": {CROWD_TABLE: {"manifest_sha256": foul_lock.locked_manifest_sha256(output, CROWD_TABLE),
                                  "files": {n: {k: e[k] for k in ("season", "sha256", "rows")}
                                            for n, e in sorted(manifest["files"].items())},
                                  "columns": COLUMNS}},
        "notes": NOTES, **report,
    }
    (output / "crowd_report.json").write_text(json.dumps(receipt, indent=2, sort_keys=True, allow_nan=False) + "\n",
                                              encoding="utf-8")
    return receipt


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True, help="new directory under output/foul-study/stage2/")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (legacy source manifest)")
    parser.add_argument("--metadata", type=Path, default=DEFAULT_METADATA, help="Stage 1 games.csv")
    args = parser.parse_args(argv)
    receipt = run(args.root, args.root / args.metadata if not args.metadata.is_absolute() else args.metadata,
                  args.output)
    # Development-season counts only (outcome-lock phase 1: L2M coverage depends on the score).
    summary = {"ok": True, "version": CROWD_VERSION,
               "per_season_game_type": [e for e in receipt["per_season_game_type"] if e["season"] in REPORTED_SEASONS],
               "unmatched_in_range_development": {
                   "box": receipt["unmatched"]["box_in_metadata_date_range"]["games"],
                   "bkref": receipt["unmatched"]["bkref_in_metadata_date_range"]["games"]},
               "checks": receipt["checks"], "agreement": receipt["box_bkref_attendance_agreement"]}
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
