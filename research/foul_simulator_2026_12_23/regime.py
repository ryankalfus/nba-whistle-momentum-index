"""Compare the candidate inputs as the page will use them: ratings frozen before the season, lineups from a live feed.

The study refreshes every rating daily. The page cannot: no 2026-27 game may be read, so its ratings stop at the last
archived game. Two more differences are checked here on the development folds:

* ``frozen``: ratings as of the first day of the scored season, for every possession of that season.
* ``filled``: where the study's prefix lineup is unknown (mostly the first possessions of a period), the five from the
  reconstructed game, which a live feed shows.

Trees are fitted on earlier seasons with the study's prefix lineups and daily ratings, or with ratings that were frozen
before each training season (``trained frozen``), or on rows as the page would have seen them (frozen and filled).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import forecast_model
import harness as h
import learner
import numpy as np
import pandas as pd
import personal_fouls
import players
import priors

from whistle_research import foul_features as ff

CONTEXT, MATCHUP, RATINGS = list(forecast_model.CONTEXT), forecast_model.MATCHUP, list(forecast_model.RATINGS)


def v1_ratings(frame, starts, five):
    """The study's own rating columns, recomputed with rates as of each season's first day."""
    pg, tg, gm = (h.load_table(h.STATE_DIR, t) for t in ("player_game", "team_game", "game"))
    meta = ff.load_metadata(priors.METADATA)
    crews = {g: [int(x) for x in c] if c else None for g, c in ff.metadata_crews(meta).items()}
    out = frame[RATINGS].astype(float).copy()
    for season, start in starts.items():
        rows = np.flatnonzero(frame["season"] == season)
        r = priors.rates(pg, tg, gm, crews, before=start)
        names = priors.RATES
        wide = pd.DataFrame({k: v["rates"] for k, v in r["players"].items()}, index=names).T
        get = lambda ids, name: pd.Series(ids.ravel()).map(wide[name]).fillna(r["league"][name]).to_numpy().reshape(ids.shape)  # noqa: E731
        d, o = five[0][rows], five[1][rows]
        kd, ko = (d > 0).all(1), (o > 0).all(1)
        mask = lambda known, v: np.where(known, v, np.nan)  # noqa: E731
        new = {
            "def_lineup_commit_sum": mask(kd, get(d, "commit").sum(1)), "def_lineup_commit_max": mask(kd, get(d, "commit").max(1)),
            "off_lineup_draw_sum": mask(ko, get(o, "draw").sum(1)), "off_lineup_draw_max": mask(ko, get(o, "draw").max(1)),
            "off_lineup_rim_share_mean": mask(ko, get(o, "rim").mean(1)), "off_lineup_rim_share_max": mask(ko, get(o, "rim").max(1)),
            "off_lineup_ft_pct_mean": mask(ko, get(o, "ft").mean(1)), "off_lineup_ft_pct_min": mask(ko, get(o, "ft").min(1)),
            "off_lineup_fta_rate_sum": mask(ko, get(o, "fta").sum(1)), "off_lineup_usage_max": mask(ko, get(o, "usage").max(1)),
            "def_lineup_reb_share_max": mask(kd, get(d, "reb").max(1)), "off_lineup_reb_share_max": mask(ko, get(o, "reb").max(1)),
            "off_star": mask(ko, get(o, "star").max(1)), "def_star": mask(kd, get(d, "star").max(1)),
        }
        teams = pd.DataFrame(r["teams"]).T
        new["def_team_commit_rate"] = frame["defense_team_id"].iloc[rows].map(teams["commit"]).fillna(r["league_team"]["commit"])
        new["off_team_draw_rate"] = frame["offense_team_id"].iloc[rows].map(teams["draw"]).fillna(r["league_team"]["draw"])
        rate = {k: v["rate"] for k, v in r["officials"].items()}
        bias = {k: v["bias"] for k, v in r["officials"].items()}
        crew = [crews.get(str(g)) for g in frame["game_id"].iloc[rows]]
        rates = np.array([[rate.get(x, r["crew"]["rate"]) for x in c] if c else [np.nan] * 3 for c in crew])
        lean = np.array([np.mean([bias.get(x, r["crew"]["bias"]) for x in c]) if c else np.nan for c in crew])
        new |= {"crew_rate_mean": rates.mean(1), "crew_rate_max": rates.max(1), "crew_rate_min": rates.min(1),
                "crew_defense_bias": lean * np.where(frame["offense_home"].iloc[rows] == 1, -1, 1)}
        if set(new) != set(RATINGS):
            raise RuntimeError(f"rating columns differ: {set(new) ^ set(RATINGS)}")
        for name, values in new.items():
            out.iloc[rows, out.columns.get_loc(name)] = np.asarray(values, float)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--half-life", type=float, nargs="*", default=[], help="more ridge half-lives, days")
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    frame = forecast_model.frame()
    prefix, filled = forecast_model.fives(frame, h.DEV_SEASONS), forecast_model.shown_fives(frame, h.DEV_SEASONS)
    starts = {s: str(frame.loc[frame["season"] == s, "date"].min()) for s in h.FOLDS}
    tables = {s: players.effect_tables([t for t in h.DEV_SEASONS if t < s], date=d) for s, d in starts.items()}
    pf = personal_fouls.trouble(frame, filled)
    same = {c: float((pf[c][frame[c].notna()] == frame.loc[frame[c].notna(), c]).mean()) for c in pf}
    print("rebuilt foul trouble equals the study's where known:", same, flush=True)

    versions = {"daily": frame}
    for name, five in (("frozen", prefix), ("frozen, filled", filled)):
        version = frame.copy()
        version[MATCHUP] = forecast_model.frozen_matchup(frame, tables, five)
        version[RATINGS] = v1_ratings(frame, starts, five)
        if "filled" in name:
            for c in pf:
                version[c] = frame[c].fillna(pf[c])
        versions[name] = version
    for days in args.half_life:
        players.HALF_LIFE = days
        slow = {s: players.effect_tables([t for t in h.DEV_SEASONS if t < s], date=d) for s, d in starts.items()}
        versions["daily"][f"{MATCHUP}_{days:g}"] = players.build(frame)[MATCHUP]
        for name, five in (("frozen", prefix), ("frozen, filled", filled)):
            versions[name][f"{MATCHUP}_{days:g}"] = forecast_model.frozen_matchup(frame, slow, five)

    setups = {"v1": (list(h.V1_FEATURES), None, "daily")}
    for name in (MATCHUP, *(f"{MATCHUP}_{d:g}" for d in args.half_life)):
        setups[name] = (CONTEXT + [name], name, "daily")
        setups[f"{name}, trained frozen"] = (CONTEXT + [name], name, "frozen")
        setups[f"{name}, trained on the page's view"] = (CONTEXT + [name], name, "frozen, filled")
    rows, unknown = [], ~((prefix[0] > 0).all(1) & (prefix[1] > 0).all(1))
    for season, train in h.FOLDS.items():
        if len(train) < 2:                          # no earlier season, so no frozen rating to train on
            continue
        tr, va = frame["season"].isin(train).to_numpy(), (frame["season"] == season).to_numpy()
        y, games = frame.loc[va, "y_any"].to_numpy(), frame.loc[va, "game_id"]
        base, p = frame.loc[tr, "y_any"].mean(), {}
        for setup, (features, up, source) in setups.items():
            # The first season has no earlier season: its daily ratings stand in.
            mix = versions[source].copy()
            first = (frame["season"] == h.DEV_SEASONS[0]).to_numpy()
            columns = [c for c in features if c in RATINGS or c.startswith(MATCHUP)]
            mix.loc[first, columns] = frame.loc[first, columns]
            model = learner.fit(mix[tr], features, increasing=(up,), threads=args.threads, seeds=args.seeds)
            for name, version in versions.items():
                p[setup, name] = learner.predict(model, version[va], threads=args.threads)
        for (setup, name), q in p.items():
            delta = h.paired(y, q, p["v1", name], games) if setup != "v1" else (0.0, 0.0, 0.0)
            gap = unknown[va]
            rows.append({"season": season, "setup": setup, "ratings": name, "skill": h.skill(y, q, base),
                         "vs_v1_same_ratings": delta[0], "lo": delta[1], "hi": delta[2], "observed/predicted": y.mean() / q.mean(),
                         "log loss, study lineup unknown": h.logloss(y, q)[gap].mean(), "o/p, unknown": y[gap].mean() / q[gap].mean()})
        pd.DataFrame(rows).to_csv(args.output / "regime.csv", index=False)
        print(pd.DataFrame(rows[-len(p):]).to_string(index=False, float_format=lambda v: f"{v:+.5f}"), flush=True)


if __name__ == "__main__":
    main()
