"""Recheck the two original 2023–24 samples from their pinned local bytes. No ESPN requests."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import platform
import subprocess

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SITE = ROOT / "forecast"
LIVE = ROOT / "output/foul-study/v2/live"
DIRECTORY = LIVE.parent / "directory/directory.json"
SAMPLES = {
    "games.csv": "6e529bdfc5e4564205970418b550391f26d971287649d781e66743494893a33c",
    "games_new.csv": "9f2cece8aa7b10b71c03853d9c10f45914fbfccdba555a2f72798e29941a062f",
}
DIRECTORY_SHA = "151d1a3ee428419b93186b627ebc72a575c74987075373786a32f695fc943a55"
# SHA256 of a sorted JSON map from ESPN event id to the hash of the original, compressed summary.
CACHE_SHA = "5124e8bab2134c99862272c339fd8128b5d4cc94d0238f4276c5181a2fe426ed"
STUDY_SHA = "da5e3dc8c5b2d928b83f88219b8e948ded5cbd507c084d2b2a6a4cea84e6d281"
SEASON = "2023-24"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def inputs():
    frames = []
    for name, expected in SAMPLES.items():
        data = (LIVE / name).read_bytes()
        require(sha256(data).hexdigest() == expected, f"changed game list: {name}")
        frames.append(pd.read_csv(BytesIO(data), dtype=str, keep_default_na=False))
    games = pd.concat(frames, ignore_index=True)
    require(len(games) == games.event_id.nunique() == games.game_id.nunique() == 130, "wrong sample")
    require(games.date.between("2023-10-01", "2024-07-01").all()
            and games.event_id.str.fullmatch(r"[0-9]{9}").all(), "unexpected date or event")
    require(digest(DIRECTORY) == DIRECTORY_SHA, "changed player directory")
    files = {e: LIVE / "cache" / f"summary_{e}.json.gz" for e in games.event_id}
    hashes = {e: digest(path) for e, path in files.items()}
    require(sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest() == CACHE_SHA, "changed ESPN summaries")
    return games, files, hashes


def verify_identity(games, parsed):
    for row, game in zip(games.itertuples(), parsed, strict=True):
        require(game["event_id"] == row.event_id and game["date"] == row.date and game["state"] == "post"
                and game["home"]["tricode"] == row.home_tricode and game["away"]["tricode"] == row.away_tricode,
                f"wrong game, date or teams: {row.game_id}")
        require(game["possessions"], f"no plays: {row.game_id}")


def coverage(pairs, table):
    """Make missing lineups visible alongside the agreement conditional on knowing both fives."""
    matched = pairs.x.notna() & pairs.y.notna()
    counts = {"study_only": int(pairs.y.isna().sum()), "reader_only": int(pairs.x.isna().sum()),
              "aligned": int(matched.sum())}
    fields = {}
    for row in table.itertuples():
        if row.n:
            require(np.isfinite(row.rate) and 0 <= row.rate <= 1, f"invalid agreement: {row.field}")
        fields[row.field] = {"agree": round(row.rate * row.n) if row.n else None, "compared": int(row.n)}
    for side in ("off", "def"):
        known = pairs[f"{side}_five_x"].notna()
        counts[f"{side}_known_in_study"] = int(known.sum())
        counts[f"{side}_known_in_study_but_unavailable_in_reader"] = int((known & pairs[f"{side}_five_y"].isna()).sum())
    return {**counts, "agreement": fields}


def snapshot(v, games, parsed, study):
    verify_identity(games, parsed)
    require(set(study.game_id) == set(games.game_id) and not study.duplicated(["game_id", "possession_number"]).any(),
            "missing or duplicate study rows")
    reader = pd.concat([v.live_rows(g, p) for g, p in zip(games.game_id, parsed, strict=True)], ignore_index=True)
    pairs = v.match(study, reader)
    require(pairs.x.count() == len(study) and pairs.y.count() == len(reader), "alignment dropped rows")
    table, _ = v.agreement(pairs)
    delta = study.groupby("game_id").size() - reader.groupby("game_id").size()
    crews = sum(set(filter(None, c.split("|"))) == {str(o["id"]) for o in p["officials"]}
                for c, p in zip(games.crew, parsed, strict=True))
    return {"games": len(games), "study_possessions": len(study), "reader_possessions": len(reader),
            "equal_count": int(delta.eq(0).sum()), "study_minus_reader": {k: int(n) for k, n in delta.items() if n},
            "equal_crews": crews, "incomplete_games": sum(p["incomplete"] for p in parsed),
            "uncertain_starts": sum(bool(s.get("uncertain_start")) for p in parsed for s in p["possessions"]),
            **coverage(pairs, table)}


def source_hashes():
    files = [Path(__file__), HERE / "recheck_prefixes.cjs", HERE / "validate_live.py", HERE / "event_history.py",
             HERE / "harness.py", SITE / "live.js", SITE / "engine.js", SITE / "trees.js", SITE / "data/priors.json",
             SITE / "data/model.json", ROOT / "src/whistle_research/possessions.py"]
    return {path.resolve().relative_to(ROOT).as_posix(): digest(path) for path in files}


def study_files(reads):
    require([r.get("table", "targets") for r in reads] == ["state", "lineups", "features", "targets", "events"]
            and all(r["seasons"] == [SEASON] for r in reads), "unexpected study reads")
    hashes = {r.get("table", "targets"): r["files_sha256"] for r in reads}
    require(sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest() == STUDY_SHA, "changed study tables")
    return hashes


def recheck():
    import validate_live as v
    from whistle_research import foul_guard, foul_lock

    require(v.SEASON == SEASON and v.DIRECTORY == DIRECTORY and v.CACHE == LIVE / "cache", "different validation setup")
    games, files, hashes = inputs()
    sources = source_hashes()
    parsed = v.node(v.SUMMARIES, DIRECTORY, *files.values())
    first = len(foul_lock.access_log())
    study = v.reference(set(games.game_id))
    checked = study_files(foul_lock.access_log()[first:])
    require(not foul_guard.violations(), "outcome guard violation")
    result = snapshot(v, games, parsed, study)
    prefixes = subprocess.run(["node", str(HERE / "recheck_prefixes.cjs")], check=True, text=True,
                              input=json.dumps({"directory": DIRECTORY_SHA, "summaries": hashes}),
                              stdout=subprocess.PIPE)
    require(sources == source_hashes() and hashes == inputs()[2], "source changed during check")
    return {"season": SEASON, "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
            "source_sha256": sources, "directory_sha256": DIRECTORY_SHA, "sample_sha256": SAMPLES,
            "summary_map_sha256": CACHE_SHA, "study_sha256": checked,
            "reconstruction": result, "prefixes": json.loads(prefixes.stdout)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="A new local directory for the recheck receipt")
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    data = json.dumps(recheck(), allow_nan=False, indent=2, sort_keys=True) + "\n"
    with (out / "recheck.json").open("x") as stream:
        stream.write(data)
    print(data, end="")


if __name__ == "__main__":
    main()
