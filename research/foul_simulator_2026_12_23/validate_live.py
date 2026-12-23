"""Check the live-game reader (``forecast/live.js``) against the study's own possession-start state table.

For a fixed sample of 2023-24 games this fetches ESPN summaries (one request per second, every response cached),
parses them with ``live.js`` in node, aligns the possessions with ``state_v3`` inside each period and reports the
agreement of every field of the `Situation` contract. ESPN and the league keep separate play-by-play records, so
what remains different is the two feeds plus this reader. ``--new N`` does the same for N random games outside that
sample. ``--feed-check`` instead parses a few 2025-26 games and reports only whether the feed format is still
understood (warnings, unknown names), never fouls. ``--fixtures`` rewrites the two trimmed 2023-24 games and the small
directory in ``tests/fixtures/forecast/``.
"""

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.request

from build_directory import norm
import event_history
import harness as h
import numpy as np
import pandas as pd

GAMES = h.ROOT / "output/foul-study/stage1/metadata_v2/games.csv"
DIRECTORY = h.ROOT / "output/foul-study/v2/directory/directory.json"
OUTPUT = h.ROOT / "output/foul-study/v2/live"
CACHE = OUTPUT / "cache"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
FIXTURES = h.ROOT / "tests/fixtures/forecast"
FIXTURE_EVENTS = {"401585278": "double_overtime", "401655122": "playoff"}
FIRST_PROTECTED_DATE = "20261001"   # the pre-registered 2026-27 season: never fetched
SEASON = "2023-24"
SEED = 20261223
FEED_CHECK_DATES = ("20251021", "20251105", "20251128", "20251219", "20260115", "20260204", "20260310", "20260327",
                    "20260419", "20260514", "20260608")
GAP = 12.0   # alignment cost of leaving one possession unmatched, in seconds of clock difference
READER = """
const fs = require('fs'), zlib = require('zlib'), live = require(process.argv[1]);
const read = (f) => JSON.parse(f.endsWith('.gz') ? zlib.gunzipSync(fs.readFileSync(f)) : fs.readFileSync(f));
"""
SCOREBOARDS = READER + "for (const f of process.argv.slice(2)) console.log(JSON.stringify(live.parseScoreboard(read(f))));"
SUMMARIES = READER + """
const directory = read(process.argv[2]);
for (const f of process.argv.slice(3)) {
  const game = live.parseSummary(read(f), directory), tallies = game.possessions.at(-1).situation.history;
  game.possessions.forEach((p, i) => { delete p.situation.history; p.tally = tallies[i] || null; });
  console.log(JSON.stringify(game));
}
"""


def get(kind: str, key: str) -> Path:
    """The cached response for one scoreboard date or one event, fetched at most once."""
    path = CACHE / f"{kind}_{key}.json.gz"
    if not path.exists():
        if kind == "scoreboard" and key >= FIRST_PROTECTED_DATE:
            raise PermissionError("the 2026-27 season is not read here")
        CACHE.mkdir(parents=True, exist_ok=True)
        time.sleep(1.0)
        query = f"dates={key}" if kind == "scoreboard" else f"event={key}"
        with urllib.request.urlopen(f"{ESPN}/{kind}?{query}", timeout=30) as response:
            body = response.read()
        json.loads(body)
        path.write_bytes(gzip.compress(body, mtime=0))
    return path


def node(script: str, *args) -> list:
    out = subprocess.run(["node", "-e", script, str(h.ROOT / "forecast/live.js"), *map(str, args)],
                         check=True, stdout=subprocess.PIPE, text=True).stdout
    return [json.loads(line) for line in out.splitlines()]


def sample(state: pd.DataFrame, regular: int, overtime: int, playoffs: int) -> pd.DataFrame:
    """Evenly spaced games over the season: regulation, overtime and playoff games."""
    games = state.groupby("game_id").agg(date=("date", "first"), game_type=("game_type", "first"),
                                         periods=("period", "max")).reset_index().sort_values(["date", "game_id"])
    is_playoff, is_overtime = games["game_type"].eq("playoffs"), games["periods"].gt(4)
    picks = [group.iloc[np.linspace(0, len(group) - 1, min(n, len(group))).round().astype(int)] for group, n in
             ((games[~is_playoff & ~is_overtime], regular), (games[is_overtime], overtime),
              (games[is_playoff], playoffs))]
    chosen = pd.concat(picks).drop_duplicates("game_id")
    meta = pd.read_csv(GAMES, dtype=str)[["game_id", "home_tricode", "away_tricode", "crew"]]
    return chosen.merge(meta, on="game_id", validate="one_to_one").sort_values(["date", "game_id"], ignore_index=True)


def unused(state: pd.DataFrame, n: int) -> pd.DataFrame:
    """N seeded random games outside the main sample, at least a quarter with overtime and a sixth from the playoffs."""
    state = state[~state["game_id"].isin(pd.read_csv(OUTPUT / "games.csv", dtype=str)["game_id"])]
    games = state.groupby("game_id").agg(game_type=("game_type", "first"), periods=("period", "max"))
    games = games.sample(frac=1, random_state=SEED)
    order = pd.concat([games[games["periods"] > 4].head(n // 4), games[games["game_type"] == "playoffs"].head(n // 6), games])
    picks = order.index.drop_duplicates()[:n]
    return sample(state[state["game_id"].isin(picks)], n, n, n)


def event_ids(games: pd.DataFrame) -> pd.Series:
    """ESPN event id of each game from that date's scoreboard, by home and away team."""
    dates = sorted(games["date"].unique())
    boards = node(SCOREBOARDS, *[get("scoreboard", d.replace("-", "")) for d in dates])
    index = {(d, g["home"]["tricode"], g["away"]["tricode"]): g["event_id"] for d, b in zip(dates, boards) for g in b}
    return pd.Series([index[k] for k in zip(games["date"], games["home_tricode"], games["away_tricode"])], games.index)


def reference(game_ids) -> pd.DataFrame:
    """The study's possession-start state (and what each possession then held), one row per possession."""
    keys = ["game_id", "possession_number"]
    state = h.load_table(h.STATE_DIR, "state", [SEASON])
    lineups = h.load_table(h.FEATURES_DIR, "lineups", [SEASON])
    model = h.load([SEASON])
    model["ending"] = event_history.build(model, [SEASON])["prev_end_v2"]
    frame = state[state["game_id"].isin(game_ids)]
    for table, columns in ((lineups, [c for c in lineups if "_player_" in c]),
                           (model, ["ending", "n_counted", "y_shooting", "y_nonshooting", "off_rest_days", "def_rest_days",
                                    "off_season_opener", "def_season_opener", "playoff", "playoff_game_number"])):
        frame = frame.merge(table[keys + columns], on=keys, how="left", validate="one_to_one")
    rename = {"offense_margin": "margin", "game_possessions_so_far": "so_far", "prev_possession_seconds": "prev_seconds",
              "defense_team_fouls": "def_team_fouls", "offense_team_fouls": "off_team_fouls",
              "defense_in_penalty": "def_penalty", "offense_in_penalty": "off_penalty",
              "def_committed_so_far": "def_counted", "off_committed_so_far": "off_counted"}
    frame = frame.rename(columns=rename).assign(offense=np.where(frame["offense_home"] == 1, "home", "away"),
                                                prev_end=frame["ending"].astype(str))
    for side in ("def", "off"):
        ids = frame[[f"{side}_player_{k}" for k in range(1, 6)]].itertuples(index=False)
        frame[f"{side}_five"] = [frozenset(map(int, r)) if all(pd.notna(v) for v in r) else None for r in ids]
    return frame.sort_values(keys, ignore_index=True)


def live_rows(game_id: str, game: dict) -> pd.DataFrame:
    """The reader's situations in the columns of ``reference``."""
    rows = []
    for p in game["possessions"]:
        s, tally = p["situation"], p["tally"]
        row = {"game_id": game_id, "period": s["period"], "clock": s["clock"], "offense": s["offense"],
               "prev_end": s["prev_end"], "after_timeout": s["after_timeout"], "so_far": s["possessions_so_far"],
               "prev_seconds": s["prev_possession_seconds"], "playoff": s["playoff"],
               "playoff_game_number": s["playoff_game_number"], "n_counted": tally["counted"] if tally else None,
               "y_shooting": int(tally["shooting"] > 0) if tally else None, "text": p["start_text"],
               "y_nonshooting": int(tally["nonshooting"] > 0) if tally else None}
        sides = {"off": s[s["offense"]], "def": s["away" if s["offense"] == "home" else "home"]}
        row["margin"] = sides["off"]["score"] - sides["def"]["score"]
        for name, side in sides.items():
            limit = 4 if s["period"] <= 4 else 3
            in_penalty = side["team_fouls"] >= limit or (s["clock"] <= 120 and side["late_team_fouls"] >= 1)
            pf = [q["pf"] for q in side["players"] or []]
            row |= {f"{name}_team_fouls": side["team_fouls"], f"{name}_penalty": int(in_penalty),
                    f"{name}_counted": side["counted_fouls"], f"{name}_rest_days": side["rest_days"],
                    f"{name}_season_opener": side["season_opener"], f"{name}_max_pf": max(pf, default=None),
                    f"{name}_sum_pf": sum(pf) if pf else None,
                    f"{name}_five": frozenset(q["id"] or q["name"] for q in side["players"]) if pf else None}
        rows.append(row)
    return pd.DataFrame(rows)


def align(a: pd.DataFrame, b: pd.DataFrame) -> list[tuple]:
    """Cheapest order-preserving matching of one period's possessions: same offense, closest clocks."""
    clocks = np.abs(np.subtract.outer(a["clock"].to_numpy(float), b["clock"].to_numpy(float)))
    clocks[np.not_equal.outer(a["offense"].to_numpy(), b["offense"].to_numpy())] = np.inf
    n, m = clocks.shape
    cost = np.add.outer(GAP * np.arange(n + 1), GAP * np.arange(m + 1))
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost[i, j] = min(cost[i - 1, j - 1] + clocks[i - 1, j - 1], cost[i - 1, j] + GAP, cost[i, j - 1] + GAP)
    pairs, i, j = [], n, m
    while i or j:
        if i and j and cost[i, j] == cost[i - 1, j - 1] + clocks[i - 1, j - 1]:
            i, j = i - 1, j - 1
            pairs.append((a.index[i], b.index[j]))
        elif i and cost[i, j] == cost[i - 1, j] + GAP:
            i -= 1
            pairs.append((a.index[i], None))
        else:
            j -= 1
            pairs.append((None, b.index[j]))
    return pairs[::-1]


def match(study: pd.DataFrame, live: pd.DataFrame) -> pd.DataFrame:
    """Both tables side by side (``_x`` study, ``_y`` live), aligned inside every period; unmatched rows keep NaN."""
    pairs = []
    for game, a in study.groupby("game_id"):
        b = live[live["game_id"] == game]
        for period in sorted(set(a["period"]) | set(b["period"])):
            pairs += [(game, period, *pair) for pair in align(a[a["period"] == period], b[b["period"] == period])]
    out = pd.DataFrame(pairs, columns=["game", "in_period", "x", "y"], dtype=object)
    return out.join(study.add_suffix("_x"), on="x").join(live.add_suffix("_y"), on="y")


def agreement(pairs: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(rate per field, every disagreeing possession and field)."""
    matched = pairs["x"].notna() & pairs["y"].notna()
    both, wrong = pairs[matched], []
    rows = [("possessions found in both", matched.mean(), len(pairs), "union of both feeds")]

    def add(field, column, tolerance=0.0, note="", rows_used=None):
        used = both if rows_used is None else both[rows_used]
        used = used[used[f"{column}_x"].notna() & used[f"{column}_y"].notna()]
        x, y = used[f"{column}_x"], used[f"{column}_y"]
        if column == "prev_end" or column.endswith("_five"):
            same = np.array([p == q for p, q in zip(x, y)], bool)
        else:
            same = (x.astype(float) - y.astype(float)).abs().to_numpy() <= tolerance
        rows.append((field, same.mean() if len(used) else np.nan, len(used), note))
        for r in used[~same][["game", "in_period", "clock_x", "clock_y", "text_y", f"{column}_x", f"{column}_y"]].values:
            wrong.append((field, *r))

    last_minute = both["clock_x"].astype(float) < 60
    add("clock exact, 1:00 or more left", "clock", rows_used=~last_minute)
    add("clock exact, last minute of a period", "clock", rows_used=last_minute,
        note="ESPN's 2023-24 feed garbles the tenths under 1:00; its 2025-26 feed does not")
    add("clock within 2 s", "clock", 2)
    add("score margin", "margin")
    for side, role in (("def", "defense"), ("off", "offense")):
        add(f"{role} team fouls", f"{side}_team_fouls")
        add(f"{role} penalty state", f"{side}_penalty")
        add(f"{role} counted fouls so far", f"{side}_counted")
        add(f"{role} on-court five", f"{side}_five", note="when the study knows them")
        add(f"{role} max personal fouls", f"{side}_max_pf", note="when the study knows the five")
        add(f"{role} rest days", f"{side}_rest_days", note="playoff games 2+ only; ESPN gives no others")
        add(f"{role} season opener", f"{side}_season_opener")
    add("defense summed personal fouls", "def_sum_pf", note="when the study knows the five")
    add("prev_end", "prev_end")
    add("after_timeout", "after_timeout")
    add("previous possession seconds within 2", "prev_seconds", 2)
    add("possessions so far exact", "so_far")
    add("possessions so far within 1", "so_far", 1)
    add("playoff", "playoff")
    add("playoff game number", "playoff_game_number")
    add("history: counted fouls in the possession", "n_counted")
    add("history: any shooting foul", "y_shooting")
    add("history: any non-shooting foul", "y_nonshooting")
    columns = ["field", "game", "period", "study_clock", "live_clock", "start_text", "study", "live"]
    return pd.DataFrame(rows, columns=["field", "rate", "n", "note"]), pd.DataFrame(wrong, columns=columns)


def warning_kinds(games) -> dict:
    return dict(Counter(re.sub(r":.*", "", w) for g in games for w in g["warnings"]))


def validate(args) -> None:
    state = h.load_table(h.STATE_DIR, "state", [SEASON])
    games = unused(state, args.new) if args.new else sample(state, args.regular, args.overtime, args.playoffs)
    games["event_id"] = event_ids(games)
    study = reference(set(games["game_id"]))
    parsed = node(SUMMARIES, DIRECTORY, *[get("summary", e) for e in games["event_id"]])
    live = pd.concat([live_rows(g, p) for g, p in zip(games["game_id"], parsed)], ignore_index=True)
    pairs = match(study, live)
    table, wrong = agreement(pairs)
    crews = [set(filter(None, c.split("|"))) == {str(o["id"]) for o in p["officials"]}
             for c, p in zip(games["crew"].fillna(""), parsed)]
    counts = study.groupby("game_id").size() - live.groupby("game_id").size()
    summary = {"games": len(games), "overtime_games": int(games["periods"].gt(4).sum()),
               "playoff_games": int(games["game_type"].eq("playoffs").sum()), "possessions": len(study),
               "games_with_equal_possession_count": int(counts.eq(0).sum()), "crews_equal": sum(crews),
               "dates_equal": sum(d == p["date"] for d, p in zip(games["date"], parsed)),
               "warnings": warning_kinds(parsed),
               "unresolved_players": sorted({n for p in parsed for n in p["unresolved"]["players"]}),
               "unresolved_officials": sorted({n for p in parsed for n in p["unresolved"]["officials"]})}
    end = "_new" if args.new else ""
    games.to_csv(OUTPUT / f"games{end}.csv", index=False)
    wrong.to_csv(OUTPUT / f"disagreements{end}.csv", index=False)
    (OUTPUT / f"validation{end}.json").write_text(json.dumps(
        {**summary, "agreement": table.to_dict("records")}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))
    print(table.to_string(index=False, float_format=lambda v: f"{v:.5f}"))


def feed_check() -> None:
    boards = node(SCOREBOARDS, *[get("scoreboard", d) for d in FEED_CHECK_DATES])
    events = [g["event_id"] for board in boards for g in board[:2] if g["state"] == "post"]
    games = node(SUMMARIES, DIRECTORY, *[get("summary", e) for e in events])
    unknown = sum(s["situation"][side]["players"] is None for g in games for s in g["possessions"]
                  for side in ("home", "away"))
    print(json.dumps({"games": len(games), "warnings": warning_kinds(games), "situations_without_a_lineup": unknown,
                      "unresolved": [g["unresolved"] for g in games if any(g["unresolved"].values())]}, indent=1))


def keep(value, shape):
    """The parts of a JSON value named in ``shape``: a dict of fields, a one-item list for arrays, None for all."""
    if shape is None or value is None:
        return value
    if isinstance(shape, list):
        return [keep(item, shape[0]) for item in value]
    return {k: keep(value[k], inner) for k, inner in shape.items() if k in value}


def write_fixtures() -> None:
    """The fields ``live.js`` reads of two games, with the hash of the response they come from."""
    athlete = {"athlete": {"id": None, "displayName": None}, "starter": None, "active": None, "stats": None}
    competitor = {"homeAway": None, "score": None, "record": [{"type": None, "summary": None}],
                  "team": {"id": None, "abbreviation": None, "displayName": None}}
    shape = {
        "header": {"id": None, "season": {"year": None, "type": None}, "gameNote": None, "competitions": [
            {"id": None, "date": None, "competitors": [competitor], "status": {"type": {"state": None}}}]},
        "gameInfo": {"officials": [{"fullName": None}]},
        "seasonseries": [{"type": None, "events": [{"id": None, "date": None}]}],
        "boxscore": {"players": [{"team": {"id": None}, "statistics": [{"names": None, "athletes": [athlete]}]}]},
        "plays": [{"id": None, "type": {"text": None}, "text": None, "team": {"id": None}, "shootingPlay": None,
                   "wallclock": None, "participants": [{"athlete": {"id": None}}], "period": {"number": None},
                   "clock": {"displayValue": None}, "scoringPlay": None, "scoreValue": None,
                   "homeScore": None, "awayScore": None}]}
    directory, players, officials = json.loads(DIRECTORY.read_text()), set(), set()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for event, name in FIXTURE_EVENTS.items():
        body = gzip.decompress(get("summary", event).read_bytes())
        game = {"source": {"url": f"{ESPN}/summary?event={event}", "sha256": hashlib.sha256(body).hexdigest()},
                **keep(json.loads(body), shape)}
        for team in game["boxscore"]["players"]:
            players |= {norm(a["athlete"]["displayName"]) for a in team["statistics"][0]["athletes"]}
        officials |= {o["fullName"] for o in game["gameInfo"]["officials"]}
        plays = ",\n".join(json.dumps(p, separators=(",", ":")) for p in game.pop("plays"))
        head = json.dumps(game, separators=(",", ":"))
        (FIXTURES / f"{name}_{event}.json").write_text(f'{head[:-1]},"plays":[\n{plays}\n]}}\n')
    small = {"players": {i: {k: p[k] for k in ("name", "team", "last_team", "espn_id") if k in p}
                         for i, p in directory["players"].items() if norm(p["name"]) in players},
             "officials": {i: n for i, n in directory["officials"].items() if n in officials | {"JB DeRosa"}}}
    (FIXTURES / "directory.json").write_text(json.dumps(small, indent=1) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regular", type=int, default=48)
    parser.add_argument("--overtime", type=int, default=20)
    parser.add_argument("--playoffs", type=int, default=14)
    parser.add_argument("--new", type=int, default=0, metavar="N",
                        help="check N random games that games.csv does not hold instead (files *_new.*)")
    parser.add_argument("--feed-check", action="store_true", help="only parse a few 2025-26 games")
    parser.add_argument("--fixtures", action="store_true", help="only rewrite the test fixtures")
    args = parser.parse_args()
    if args.fixtures:
        write_fixtures()
    elif args.feed_check:
        feed_check()
    else:
        validate(args)


if __name__ == "__main__":
    main()
