"""Exploratory possession-start feature builder for the foul-predictor study.

EXPLORATORY_ONLY_NOT_VALIDATED. Development seasons only (default 2020-21 and
2021-22); the 2022-23..2024-25 test seasons are deliberately not read.

Pass 1 re-reads the hash-verified play-by-play archives, reconstructs each
cohort game with the canonical parser and, walking events in parser order,
snapshots in-game state immediately BEFORE each possession's start event:
on-court lineups, players' personal fouls, game foul pace, how the previous
possession ended, and timeouts. Pass 2 walks games in date order and attaches
shrunken player, team and referee rates computed only from games on strictly
earlier dates. No feature uses the current possession or any later event.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from whistle_research.features import _reconstruct_game, load_schedule  # noqa: E402
from whistle_research.reconcile import archive_games, metadata_rows, verified_snapshot  # noqa: E402
from whistle_research.sources import OFFICIAL_ARCHIVES, safe_path, verify_sources  # noqa: E402

SCHEMA = "foul-predictors-explore-features-v2"
SKIP_APPEARANCE = {"timeout", "instantreplay", "game", "period", "stoppage", "memo", "ejection"}
PERSON_FIELDS = ("personId", "assistPersonId", "stealPersonId", "blockPersonId", "foulDrawnPersonId",
                 "jumpBallWonPersonId", "jumpBallLostPersonId", "jumpBallRecoverdPersonId")
OWN_TEAM_FIELDS = ("personId", "assistPersonId")
TROUBLE = {1: 2, 2: 3, 3: 4}  # personal fouls that count as "foul trouble" by period; 5 in Q4/OT


def _pid(value):
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _player_teams(actions):
    teams = {}
    for a in actions:
        pid, team = _pid(a.get("personId")), _pid(a.get("teamId"))
        if pid and team:
            teams.setdefault(pid, team)
    return teams


def _appearances(raw, player_team):
    """Players evidenced on court by this action (excluding bench-only actions)."""
    kind = (raw.get("actionType") or "").lower()
    if kind in SKIP_APPEARANCE or kind == "substitution":
        return []
    if kind == "foul" and (raw.get("subType") or "").lower() in {"technical", "double technical"}:
        return []
    out = []
    for field in PERSON_FIELDS:
        pid = _pid(raw.get(field))
        if pid and pid in player_team:
            out.append(pid)
    return out


def _period_starters(events_raw, player_team):
    """{period: {team: set(players)}} from first-evidence-before-sub-in inference."""
    first = {}
    for period, raw in events_raw:
        kind = (raw.get("actionType") or "").lower()
        if kind == "substitution":
            pid = _pid(raw.get("personId"))
            if pid and (period, pid) not in first:
                first[(period, pid)] = (raw.get("subType") or "").lower()
            continue
        for pid in _appearances(raw, player_team):
            first.setdefault((period, pid), "appear")
    starters = defaultdict(lambda: defaultdict(set))
    for (period, pid), how in first.items():
        if how in {"appear", "out"}:
            starters[period][player_team[pid]].add(pid)
    return starters


def _prev_end(raw):
    kind = (raw.get("actionType") or "").lower()
    sub = (raw.get("subType") or "").lower()
    if kind in {"period", "jumpball"}:
        return "period_start"
    if kind == "rebound":
        return "def_rebound"
    if kind == "steal":
        return "steal"
    if kind == "turnover":
        return "steal" if _pid(raw.get("stealPersonId")) else "dead_turnover"
    if kind in {"2pt", "3pt"}:
        return "made_fg" if (raw.get("shotResult") or "") == "Made" else "missed_fg"
    if kind == "freethrow":
        return "made_ft" if (raw.get("shotResult") or "") == "Made" else "missed_ft"
    if kind == "foul":
        return "offensive_foul" if sub == "offensive" else "foul"
    if kind == "violation":
        return "violation"
    return "other"


DECISIVE = {"period", "jumpball", "rebound", "steal", "turnover", "2pt", "3pt", "freethrow", "foul", "violation"}


def game_features(result, raw_actions, meta):
    """Per-possession in-game features and per-game counting records for one game."""
    player_team = _player_teams(raw_actions)
    events = list(result.events)
    raws = [json.loads(e.raw_json) for e in events]
    starters = _period_starters([(e.period, r) for e, r in zip(events, raws)], player_team)
    starts = {p.start_action_number: p for p in result.possessions}
    counted = {}
    for p in result.possessions:
        for n in p.counted_foul_action_numbers:
            counted[n] = p.possession_number
    by_action = {e.action_number: r for e, r in zip(events, raws)}

    on_court, current_period, period_known = {}, None, {}
    pf = defaultdict(int)
    game_fouls, poss_seen = 0, 0
    drawn_by_team, committed_by_team = defaultdict(int), defaultdict(int)
    last_decisive, timeout_since, last_start_clock = None, False, None
    rows = []
    for e, raw in zip(events, raws):
        if e.period != current_period:
            current_period = e.period
            on_court = {t: set(s) for t, s in starters[e.period].items()}
            period_known = {t: len(s) == 5 for t, s in on_court.items()}
            last_start_clock = None
        p = starts.get(e.action_number)
        if p is not None:
            off = sorted(on_court.get(p.offense_team_id, ()))
            de = sorted(on_court.get(p.defense_team_id, ()))
            off_ok = len(off) == 5 and period_known.get(p.offense_team_id) and all(pf[x] < 6 for x in off)
            def_ok = len(de) == 5 and period_known.get(p.defense_team_id) and all(pf[x] < 6 for x in de)
            period = p.start_state.period
            limit = TROUBLE.get(period, 5)
            def_pf = [pf[x] for x in de]
            off_pf = [pf[x] for x in off]
            clock = p.start_state.clock
            rows.append({
                "game_id": result.game_id, "possession_number": p.possession_number,
                "off_players": off if off_ok else None,
                "def_players": de if def_ok else None,
                "def_max_pf": max(def_pf) if def_ok else None,
                "def_sum_pf": sum(def_pf) if def_ok else None,
                "def_in_trouble": sum(v >= limit for v in def_pf) if def_ok else None,
                "off_max_pf": max(off_pf) if off_ok else None,
                "game_foul_rate_so_far": game_fouls / poss_seen if poss_seen else None,
                "game_possessions_so_far": poss_seen,
                "def_committed_so_far": committed_by_team[p.defense_team_id],
                "off_committed_so_far": committed_by_team[p.offense_team_id],
                "prev_end": _prev_end(last_decisive) if last_decisive is not None else "game_start",
                "after_timeout": int(timeout_since),
                "prev_possession_seconds": (last_start_clock - clock) if (
                    last_start_clock is not None and clock is not None) else None,
            })
            poss_seen += 1
            last_start_clock = clock
            timeout_since = False
        kind = (raw.get("actionType") or "").lower()
        for actor in _appearances(raw, player_team):
            team = player_team[actor]
            if actor not in on_court.get(team, set()):
                period_known[team] = False
        if kind == "substitution":
            pid, team = _pid(raw.get("personId")), player_team.get(_pid(raw.get("personId")))
            if pid and team:
                s = on_court.setdefault(team, set())
                (s.add if (raw.get("subType") or "").lower() == "in" else s.discard)(pid)
        elif kind == "timeout":
            timeout_since = True
        if kind == "foul":
            pid = _pid(raw.get("personId"))
            total = _pid(raw.get("foulPersonalTotal"))
            if pid and total is not None:
                pf[pid] = max(pf[pid], total)
            if e.action_number in counted:
                game_fouls += 1
                if e.team_id:
                    committed_by_team[e.team_id] += 1
                drawer = _pid(raw.get("foulDrawnPersonId"))
                if drawer and drawer in player_team:
                    drawn_by_team[player_team[drawer]] += 1
        if kind in DECISIVE and not (kind == "rebound" and (raw.get("subType") or "").lower() == "offensive"):
            technical_ft = kind == "freethrow" and "technical" in " ".join(
                str(raw.get(k) or "") for k in ("subType", "description", "descriptor", "qualifiers")).lower()
            if not technical_ft and not (
                    kind == "foul" and (raw.get("subType") or "").lower() in {"technical", "double technical"}):
                last_decisive = raw
    # Counting records for prior-rate features.
    commits, draws = defaultdict(int), defaultdict(int)
    for n in counted:
        raw = by_action[n]
        fouler, drawer = _pid(raw.get("personId")), _pid(raw.get("foulDrawnPersonId"))
        if fouler:
            commits[fouler] += 1
        if drawer:
            draws[drawer] += 1
    return rows, {"commits": dict(commits), "draws": dict(draws)}


def process_archive(task):
    name, path, sha, wanted, meta_paths, size = task
    historical, _ = metadata_rows([Path(m) for m in meta_paths])
    out_rows, records, failures = [], {}, []
    with verified_snapshot(Path(path), size, sha) as snapshot:
        for game_id, actions, _, _ in archive_games(snapshot):
            if game_id not in wanted:
                continue
            try:
                result = _reconstruct_game(actions, game_id, historical[game_id], sha)
                rows, rec = game_features(result, actions, historical[game_id])
            except Exception as exc:  # recorded explicitly, never silently dropped
                failures.append({"game_id": game_id, "error": f"{type(exc).__name__}: {exc}"})
                continue
            out_rows.extend(rows)
            records[game_id] = rec
    return name, out_rows, records, failures


def _shrunk(num, den, prior_rate, strength):
    return (num + prior_rate * strength) / (den + strength)


def attach_prior_rates(df, records, meta):
    """Expanding, strictly-earlier-date shrunken rates for players, teams and referee crews."""
    df = df.sort_values(["date", "game_id", "possession_number"]).reset_index(drop=True)
    games = df.groupby("game_id", sort=False)
    order = sorted(games.groups, key=lambda g: (meta[g]["date"], g))
    p_commit, p_def_poss, p_draw, p_off_poss = (defaultdict(float) for _ in range(4))
    t_commit, t_def_poss, t_draw, t_off_poss = (defaultdict(float) for _ in range(4))
    r_fouls, r_poss = defaultdict(float), defaultdict(float)
    league_fouls = league_poss = 0.0
    pending, pending_date = [], None
    out = {k: np.full(len(df), np.nan) for k in (
        "def_lineup_commit_rate", "def_lineup_commit_max", "off_lineup_draw_rate", "off_lineup_draw_max",
        "def_team_commit_rate", "off_team_draw_rate", "crew_foul_rate", "crew_known")}

    def flush():
        nonlocal league_fouls, league_poss
        for upd in pending:
            for k, v in upd["pc"].items():
                p_commit[k] += v
            for k, v in upd["pd"].items():
                p_draw[k] += v
            for k, v in upd["pdp"].items():
                p_def_poss[k] += v
            for k, v in upd["pop"].items():
                p_off_poss[k] += v
            for k, v in upd["tc"].items():
                t_commit[k] += v
            for k, v in upd["td"].items():
                t_draw[k] += v
            for k, v in upd["tdp"].items():
                t_def_poss[k] += v
            for k, v in upd["top"].items():
                t_off_poss[k] += v
            for ref in upd["crew"]:
                r_fouls[ref] += upd["fouls"]
                r_poss[ref] += upd["poss"]
            league_fouls += upd["fouls"]
            league_poss += upd["poss"]
        pending.clear()

    for gid in order:
        gdate = meta[gid]["date"]
        if gdate != pending_date:
            flush()
            pending_date = gdate
        idx = games.groups[gid]
        g = df.loc[idx]
        rate = league_fouls / league_poss if league_poss else 0.18
        per_player = rate / 5
        crew = [c.strip() for c in (meta[gid].get("crew") or "").split("|") if c.strip()]
        for i, row in zip(idx, g.itertuples()):
            if row.def_players is not None:
                vals = [_shrunk(p_commit[x], p_def_poss[x], per_player, 300) for x in row.def_players]
                out["def_lineup_commit_rate"][i] = sum(vals)
                out["def_lineup_commit_max"][i] = max(vals)
            if row.off_players is not None:
                vals = [_shrunk(p_draw[x], p_off_poss[x], per_player, 300) for x in row.off_players]
                out["off_lineup_draw_rate"][i] = sum(vals)
                out["off_lineup_draw_max"][i] = max(vals)
            out["def_team_commit_rate"][i] = _shrunk(t_commit[row.defense_team_id], t_def_poss[row.defense_team_id], rate, 1000)
            out["off_team_draw_rate"][i] = _shrunk(t_draw[row.offense_team_id], t_off_poss[row.offense_team_id], rate, 1000)
            if crew:
                out["crew_foul_rate"][i] = float(np.mean([_shrunk(r_fouls[c], r_poss[c], rate, 2000) for c in crew]))
                out["crew_known"][i] = float(np.mean([r_poss[c] > 0 for c in crew]))
        # Queue this game's counts; they become visible only to strictly later dates.
        upd = {"pc": records[gid]["commits"], "pd": records[gid]["draws"], "pdp": defaultdict(float),
               "pop": defaultdict(float), "tc": defaultdict(float), "td": defaultdict(float),
               "tdp": defaultdict(float), "top": defaultdict(float), "crew": crew,
               "fouls": float(g["counted_events"].sum()), "poss": float(len(g))}
        for row in g.itertuples():
            for x in row.def_players or ():
                upd["pdp"][x] += 1
            for x in row.off_players or ():
                upd["pop"][x] += 1
            upd["tdp"][row.defense_team_id] += 1
            upd["top"][row.offense_team_id] += 1
            upd["tc"][row.defense_team_id] += row.counted_events
            upd["td"][row.offense_team_id] += row.counted_events
        pending.append(upd)
    for k, v in out.items():
        df[k] = v
    return df


def schedule_features(meta_all):
    """Days of rest per (team, game) from every scheduled game in the metadata."""
    games = defaultdict(list)
    for gid, m in meta_all.items():
        d = date.fromisoformat(m["date"])
        games[m["home"]].append((d, gid))
        games[m["away"]].append((d, gid))
    rest = {}
    for team, lst in games.items():
        lst.sort()
        prev = None
        for d, gid in lst:
            rest[(gid, team)] = (d - prev).days if prev else None
            prev = d
    return rest


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--team-fouls", required=True)
    ap.add_argument("--source-manifest", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--metadata", action="append", required=True)
    ap.add_argument("--schedule", required=True, help="bound schedule packet with corrected game dates")
    ap.add_argument("--seasons", nargs="+", default=["2020-21", "2021-22"])
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=False)

    base = []
    with open(args.rows) as f:
        for line in f:
            r = json.loads(line)
            if r["season"] in args.seasons:
                base.append(r)
    base = pd.DataFrame(base)
    wanted = set(base["game_id"])
    tf = []
    with open(args.team_fouls) as f:
        for line in f:
            r = json.loads(line)
            if r["game_id"] in wanted:
                tf.append(r)
    base = base.merge(pd.DataFrame(tf), on=["game_id", "possession_number"], how="left", validate="1:1")
    base = base.rename(columns={"counted_foul_events": "counted_events"})

    verification = verify_sources(Path(args.source_manifest), Path(args.cache))
    tasks = []
    for src in verification["sources"]:
        name = src.get("source_file")
        if name not in OFFICIAL_ARCHIVES or OFFICIAL_ARCHIVES[name][0] not in args.seasons:
            continue
        if src["status"] != "verified":
            raise ValueError(f"source not verified: {name}")
        tasks.append((name, str(safe_path(Path(args.cache), name)), src["expected_sha256"], wanted,
                      args.metadata, src["expected_bytes"]))
    rows, records, failures = [], {}, []
    with ProcessPoolExecutor(max_workers=len(tasks)) as pool:
        for name, r, rec, fail in pool.map(process_archive, tasks):
            rows.extend(r)
            records.update(rec)
            failures.extend(fail)
    feats = pd.DataFrame(rows)
    df = base.merge(feats, on=["game_id", "possession_number"], how="left", validate="1:1", indicator=True)
    missing = int((df["_merge"] != "both").sum())
    df = df.drop(columns="_merge")
    df = df[df["game_id"].isin(records)]

    historical, _ = metadata_rows([Path(m) for m in args.metadata])
    schedule, schedule_info = load_schedule(Path(args.schedule), historical)
    # Order and rest days use the corrected (actually played) date, never the historical one.
    meta_all = {gid: {**row, "date": schedule[gid]["date"]} for gid, row in historical.items()}
    played = df.groupby("game_id")["date"].first()
    bad = [g for g, d in played.items() if d != meta_all[g]["date"]]
    if bad:
        raise ValueError(f"cohort row dates disagree with corrected schedule for {len(bad)} games")
    df = attach_prior_rates(df, records, meta_all)
    rest = schedule_features(meta_all)
    df["off_rest_days"] = [rest.get((g, meta_all[g]["home"] if h == 0 else meta_all[g]["away"]))
                           for g, h in zip(df["game_id"], df["home_defense"])]
    df["def_rest_days"] = [rest.get((g, meta_all[g]["away"] if h == 0 else meta_all[g]["home"]))
                           for g, h in zip(df["game_id"], df["home_defense"])]
    df["lineups_known"] = df["off_players"].notna() & df["def_players"].notna()
    df = df.drop(columns=["off_players", "def_players"])
    df.to_pickle(out / "features.pkl")
    summary = {"schema": SCHEMA, "label": "EXPLORATORY_ONLY_NOT_VALIDATED", "seasons": args.seasons,
               "rows": int(len(df)), "games": int(df["game_id"].nunique()),
               "unmatched_feature_rows": missing, "failed_games": failures,
               "lineups_known_share": float(df["lineups_known"].mean()),
               "manifest_sha256": verification["manifest_sha256"],
               "schedule_sha256": schedule_info["sha256"], "corrected_dates": schedule_info["corrected_dates"]}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "failed_games"}, indent=2),
          "failed:", len(failures))


if __name__ == "__main__":
    main()
