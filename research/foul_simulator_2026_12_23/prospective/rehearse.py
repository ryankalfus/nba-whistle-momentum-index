"""Development-only parity check. Never load targets, calculate accuracy or create a scoring record."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

from whistle_research import foul_archives, foul_guard, foul_lock, foul_sequences

from . import handoff, page
from .comparison import require

DEVELOPMENT = ("2020-21", "2021-22", "2022-23", "2023-24")


def engine_check(rows, expected, directory):
    """Independent path through Situation, engine.features and engine.predict, including the real home side."""
    import situations

    node = """
        const engine = require('./forecast/engine.js').create(
          require('./forecast/data/model.json'), require('./forecast/data/priors.json'));
        const situations = JSON.parse(require('fs').readFileSync(0));
        process.stdout.write(JSON.stringify(situations.map(s => engine.predict(s).p)));
    """
    frame = rows.rename(columns={f"{side}_ids": f"{side}_players" for side in page.SIDES})
    largest = 0.
    for i in range(0, len(rows), 4096):
        batch = []
        for r in frame.iloc[i:i + 4096].itertuples():
            rest = {(r.game_id, getattr(r, name + "_team_id")):
                    (getattr(r, s + "_rest_days"), int(getattr(r, s + "_season_opener")))
                    for s, name in (("off", "offense"), ("def", "defense"))}
            situation = situations.situation(r, r.officials, r.playoff_game_number, rest)
            situation[situation["offense"]]["team"] = r.off_team
            situation["away" if r.offense_home else "home"]["team"] = r.def_team
            batch.append(situation)
        direct = subprocess.run(["node", "-e", node], cwd=directory, text=True, check=True,
                                input=json.dumps(batch, allow_nan=False), stdout=subprocess.PIPE)
        difference = np.abs(np.array(json.loads(direct.stdout)) - expected[i:i + len(batch)])
        largest = max(largest, float(difference.max()))
    require(largest == 0, f"engine.predict disagrees, maximum absolute error {largest}")
    print(f"Direct engine.predict parity over {len(rows)} rows, maximum probability difference {largest}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", choices=DEVELOPMENT, default="2021-22")
    season = parser.parse_args().season
    foul_guard.install()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import event_history
    import forecast_model as fm
    import harness as h
    import personal_fouls

    seasons = (season,)
    sources = {}
    for name, spec in foul_archives.ARCHIVES.items():
        if spec["season"] == season:
            manifest = json.loads((page.ROOT / spec["manifest"]).read_bytes())
            sources[name] = (page.ROOT / spec["cache"] / name, next(r for r in manifest if r["file"] == name))
    metadata = pd.read_csv(page.ROOT / "output/foul-study/stage1/metadata_v2/games.csv", dtype=str, keep_default_na=False)
    features, lineups = (h.load_table(h.FEATURES_DIR, t, seasons) for t in ("features", "lineups"))
    store = foul_sequences.SequenceStore.load(h.SEQUENCE_DIR, seasons, "development-only v2 input parity")
    rows, counts = page.prepare(features, lineups, store, metadata, sources)
    expected = event_history.build(features, seasons).prev_end_v2
    require((rows.prev_end == expected).all(), "turnover recode differs from event_history")
    fives = fm.shown_fives(features, seasons)
    for side, ids in zip(page.SIDES, fives, strict=True):
        actual = np.asarray([v if v is not None else [-1] * 5 for v in rows[f"{side}_ids"]])
        require(np.array_equal(actual, ids), f"lineups differ on {side}")
    trouble = personal_fouls.trouble(features, fives)
    for col in trouble:
        require(np.array_equal(rows[col], features[col].fillna(trouble[col]), equal_nan=True),
                f"personal fouls differ on {col}")
    print(json.dumps({"season": season, "games": rows.game_id.nunique(), "possessions": len(rows),
                      "inputs": counts, "prior_implementations_agree": True}, indent=2), flush=True)
    with handoff.shipped_files() as directory:
        p = page.predict(rows, directory)
        require(len(p) == len(features), "missing engine output")
        engine_check(rows, p, directory)
    require(all(r["seasons"] == [season] and "target_dir" not in r for r in foul_lock.access_log()),
            "unexpected locked read")
    require(not foul_guard.violations(), "guard violations")
    print(f"Validated {len(p)} engine outputs. No targets read or accuracy estimated.")


if __name__ == "__main__":
    main()
