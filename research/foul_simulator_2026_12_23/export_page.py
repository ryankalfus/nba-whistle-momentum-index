"""Write the forecast page's model and ratings: ``forecast/data/model.json`` and ``forecast/data/priors.json``.

    export_page.py --output DIR                       development draft: seasons through 2023-24
    export_page.py --output DIR --final               every archived season, through 2025-26

Only seasons ``harness`` knows can be read, so a 2026-27 game can never enter a file. Player names, teams and jerseys
come from ``build_directory.py`` (2026-27 rosters, no statistics). Ratings are solved as of the first day of the season
after the last one used, as ``forecast_model.page_view`` does for every season the model is trained and scored on.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import forecast_model as fm
import harness as h
import learner
import players
import priors
import shares
import tree_export

from whistle_research import foul_features as ff

DIRECTORY = h.ROOT / "output/foul-study/v2/directory"
OPENER_2026 = "2026-10-20"      # the third Tuesday of October: the last five openers fell on October 18 to 24. No schedule was read.
POSITION = {"PG": 0, "G": 1, "SG": 1, "SF": 2, "F": 3, "PF": 3, "C": 4}


def crew_table() -> dict:
    return {g: [int(x) for x in c] if c else None for g, c in ff.metadata_crews(ff.load_metadata(priors.METADATA)).items()}


def opener(season: str) -> str:
    """The first day of an archived season."""
    with open(priors.METADATA, encoding="utf-8-sig") as stream:
        return min(row["date"] for row in csv.DictReader(stream) if row["season"] == season)


def ratings(seasons, date, *, lineups=True, allow_test=False) -> dict:
    """What the page looks up on ``date``, from the games of ``seasons`` before it."""
    directory = json.loads((DIRECTORY / "directory.json").read_text())
    rosters = json.loads((DIRECTORY / "rosters.json").read_text())
    pg, tg, gm = (h.load_table(h.STATE_DIR, t, seasons, allow_test=allow_test) for t in ("player_game", "team_game", "game"))
    rates = priors.rates(pg, tg, gm, crew_table(), before=date)
    effect = players.effect_tables(seasons, date=date, allow_test=allow_test)
    people = {}
    for pid, info in directory["players"].items():
        row = {k: info[k] for k in ("name", "team", "last_team", "espn_id", "position", "jersey") if info.get(k)}
        if int(pid) in rates["players"]:
            row["rates"] = rates["players"][int(pid)]["rates"][:2]          # commit, draw
        if int(pid) in effect["def_player"]:
            row["effect"] = [effect["def_player"][int(pid)], effect["off_player"][int(pid)]]
        people[pid] = row
    for info in directory["new_players"]:
        people[f"e{info['espn_id']}"] = {k: info[k] for k in ("name", "team", "espn_id", "position", "jersey") if info[k]}
    last = pg[(pg["season"].astype(str) == seasons[-1]) & (pg["date"].astype(str) < date)]
    games = last.groupby("person_id")["game_id"].nunique()
    floor_time = (last.groupby("person_id")["def_poss"].sum() / games)[games >= 15].to_dict()
    teams = {}
    for team in rosters["teams"]:
        code, tid = team["tricode"], directory["team_ids"][team["tricode"]]
        roster = [p for p, row in people.items() if row.get("team") == code]
        teams[code] = {"city": team["city"], "name": team["nickname"], "color": f"#{team['color']}",
                       "alternate": f"#{team['alternate']}", "lineup": usual_five(roster, people, floor_time) if lineups else [],
                       **{side: effect[f"{side}_team"].get(tid, 0.0) for side in ("def", "off")},
                       **{f"{side}_usual": effect[f"{side}_typical"].get(tid, 0.0) for side in ("def", "off")}}
    officials = {str(k): {"name": directory["officials"][str(k)], "effect": v} for k, v in effect["official"].items()
                 if str(k) in directory["officials"]}
    return priors.rounded({"league": {k: rates["league"][k] for k in ("commit", "draw")}, "games": rates["games"],
                           "last_game_date": rates["last_game_date"], "rosters_fetched_at_utc": rosters["fetched_at_utc"],
                           "teams": teams, "officials": officials, "players": people}, 5)


def usual_five(roster, people, floor_time) -> list:
    """The five regulars of the current roster with the most time on court per game last season, one center among them."""
    ranked = sorted((p for p in roster if p.isdigit() and int(p) in floor_time), key=lambda p: -floor_time[int(p)])
    five = ranked[:5]
    centers = [p for p in ranked if people[p].get("position") == "C"]
    if centers and not any(people[p].get("position") == "C" for p in five):
        five = [*five[:4], centers[0]]
    if len(five) < 5:
        raise RuntimeError(f"fewer than five regulars on a roster: {five}")
    return sorted(five, key=lambda p: (POSITION.get(people[p].get("position"), 2), ranked.index(p)))


def model_json(models, table, weights, note) -> dict:
    """The boosters, the average matchup parts for explanations, and the who-commits and who-draws weights."""
    names = list(h.design(table[:1], fm.FEATURES).columns)
    return {"version": fm.VERSION, "trained_on": note, "possessions": int(len(table)),
            "base_rate": float(f"{table['y_any'].mean():.6g}"),
            "heads": {k: tree_export.export_head(m.boosters, names) for k, m in models.items()},
            "average_parts": {k: float(f"{table[k].mean():.5g}") for k in fm.PARTS}, "shares": weights}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--seeds", type=int, default=learner.SEEDS)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    seasons = (*h.DEV_SEASONS, *h.TEST_SEASONS) if args.final else h.DEV_SEASONS
    looked_up = ratings(seasons, OPENER_2026 if args.final else opener(h.TEST_SEASONS[0]), allow_test=args.final)
    table = fm.page_view(fm.frame(seasons, allow_test=args.final), seasons, allow_test=args.final)
    models = fm.fit(table, threads=args.threads, seeds=args.seeds)
    note = f"{seasons[0]} to {seasons[-1]}" + ("" if args.final else ", development draft")
    model = model_json(models, table, shares.weights(), note)
    for name, value in (("model.json", model), ("priors.json", looked_up)):
        size = priors.dump(args.output / name, value)
        print(name, f"{size / 1e6:.2f} MB, sha256", hashlib.sha256((args.output / name).read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
