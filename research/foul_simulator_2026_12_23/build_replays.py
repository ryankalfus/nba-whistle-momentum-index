"""Build the page's replays: every possession of a fixed list of 2025-26 games, forecast as the page would have then.

The model is fitted on seasons before 2025-26 and the ratings stop before that season's first day, as in the ``page``
scoring, so no forecast has seen its season. The list follows a rule, not the results: the five Christmas Day games and the last archived game of each
second-round series. ESPN's public summaries give the plays; ``replay.cjs`` runs the page's own reader and engine.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
from pathlib import Path
import subprocess
import time

import export_page
import forecast_model as fm
import harness as h
import pandas as pd
import priors
import requests
import shares

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
SEASON = "2025-26"
CHRISTMAS = "2025-12-25"
CACHE = h.ROOT / "output/foul-study/v2/replays/cache"


def games() -> pd.DataFrame:
    """The listed games with a title and each team's days of rest (``foul_features`` counts, capped at 7)."""
    meta = pd.read_csv(priors.METADATA, dtype=str)
    meta = meta[meta["season"] == SEASON].sort_values(["date", "game_id"])
    christmas = meta[meta["date"] == CHRISTMAS].assign(title="Christmas Day 2025")
    late = meta[meta["game_id"].str.startswith("004250020") | meta["game_id"].str.match(r"00425002[0-3]\d")]
    late = late[~late["game_id"].isin(christmas["game_id"])].groupby(late["game_id"].str[:9]).tail(1)
    late = late.assign(title=[f"Second round, game {g[-1]}, {dt.date.fromisoformat(d):%B} {int(d[-2:])}"
                              for g, d in zip(late["game_id"], late["date"])])
    chosen = pd.concat([christmas, late], ignore_index=True)
    for side in ("home", "away"):
        chosen[f"{side}_rest"] = [rest(meta, g, g[f"{side}_team_id"]) for _, g in chosen.iterrows()]
    return chosen


def rest(meta, game, team) -> int:
    played = meta[(meta["home_team_id"] == team) | (meta["away_team_id"] == team)]["date"]
    before = [d for d in played if d < game["date"]]
    return min(7, (dt.date.fromisoformat(game["date"]) - dt.date.fromisoformat(max(before))).days) if before else 7


def espn(path: str, name: str) -> dict:
    """An ESPN answer, saved on first use."""
    file = CACHE / f"{name}.json.gz"
    if not file.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        time.sleep(1)
        answer = requests.get(f"{ESPN}/{path}", timeout=30)
        answer.raise_for_status()
        file.write_bytes(gzip.compress(answer.content, mtime=0))
    return json.loads(gzip.decompress(file.read_bytes()))


def event_id(game) -> str:
    from build_directory import ESPN_TRICODE
    day = espn(f"scoreboard?dates={game['date'].replace('-', '')}", f"scoreboard_{game['date']}")
    for event in day["events"]:
        teams = {c["homeAway"]: c["team"]["abbreviation"] for c in event["competitions"][0]["competitors"]}
        codes = {k: ESPN_TRICODE.get(v, v) for k, v in teams.items()}
        if (codes["home"], codes["away"]) == (game["home_tricode"], game["away_tricode"]):
            return event["id"]
    raise LookupError(f"{game['game_id']} is not on ESPN's scoreboard of {game['date']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True, help="new folder for the model and the ratings")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=False)
    earlier = (*h.DEV_SEASONS, h.TEST_SEASONS[0])
    rates = args.work / "priors.json"
    priors.dump(rates, export_page.ratings(earlier, export_page.opener(SEASON), lineups=False, allow_test=True))
    table = fm.page_view(fm.frame(earlier, allow_test=True), earlier, allow_test=True)
    note = f"{earlier[0]} to {earlier[-1]}, for the {SEASON} replays"
    model = export_page.model_json(fm.fit(table, threads=args.threads), table, shares.weights(), note)
    priors.dump(args.work / "model.json", model)
    directory = json.loads((export_page.DIRECTORY / "directory.json").read_text())
    priors.dump(args.work / "directory.json", directory)
    jobs = []
    for _, game in games().iterrows():
        event = event_id(game)
        summary = args.work / f"summary_{event}.json"
        summary.write_text(json.dumps(espn(f"summary?event={event}", f"summary_{event}")))
        jobs.append({"id": event, "summary": str(summary), "priors": str(rates), "model": str(args.work / "model.json"),
                     "rest": {"home": game["home_rest"], "away": game["away_rest"]},
                     "officials": [int(x) for x in game["crew"].split("|")], "title": game["title"],
                     "note": "Forecast by a model, and with player ratings, that stopped before the 2025–26 season."})
    (args.work / "jobs.json").write_text(json.dumps({"directory": str(args.work / "directory.json"), "games": jobs}))
    subprocess.run(["node", str(Path(__file__).with_name("replay.cjs")), str(args.work / "jobs.json"), str(args.output)],
                   check=True)


if __name__ == "__main__":
    main()
