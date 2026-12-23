"""Compare the browser engine's inputs and probabilities with the study's table and LightGBM (development seasons).

For a sample of dates: rebuild every possession's Situation from the state table, build the ratings as of that date, run
``forecast/engine.js`` in Node, and compare every model input with ``forecast_model.frame`` and the engine's probability
with LightGBM's on the same inputs. The ratings file as ``export_page.py`` writes it is checked too: built for 2023-24, it
must give the matchup that ``forecast_model.page_view`` gives. Exits non-zero on any difference beyond rounding.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import export_page
import forecast_model as fm
import harness as h
import numpy as np
import pandas as pd
import players
import priors
import situations

from whistle_research import foul_features as ff

NODE = """
const fs = require('fs'), E = require('./forecast/engine.js');
const { model, days } = JSON.parse(fs.readFileSync(process.argv[1]));
const out = days.map(d => { const e = E.create(model, d.priors);
  return d.situations.map(s => { const f = e.features(s), y = e.predict(s), why = e.explain(s);
    return [model.heads.any.features.map(n => Number.isNaN(f[n]) ? null : f[n]), y.p, y.shooting_given_foul,
      Object.values(why.groups).reduce((a, b) => a + b, why.average)]; }); });
fs.writeFileSync(process.argv[2], JSON.stringify(out));
"""
RATING_TOLERANCE = 2e-5                             # the table rounds the sum to 6 digits, the ratings each effect


def ratings(dates, seasons) -> list:
    """The page's ratings before each date, straight from the ridge: {players, teams, officials, league}."""
    history = players.load_history(seasons)
    table, blocks = players.effects(history, dates, players._crew_table(seasons))
    usual = players.typical(history, dates, table, blocks)
    tables = [h.load_table(h.STATE_DIR, t, seasons) for t in ("player_game", "team_game", "game")]
    crews, out = export_page.crew_table(), []
    for i, day in enumerate(dates):
        effect = {b: dict(zip(ids.tolist(), table[i, at:at + len(ids)].astype(float).tolist())) for b, (at, ids) in blocks.items()}
        rates = priors.rates(*tables, crews, before=day)
        teams = {str(t): {"def": effect["def_team"][t], "off": effect["off_team"][t],
                          "def_usual": float(usual["def"][i][j]), "off_usual": float(usual["off"][i][j])}
                 for j, t in enumerate(blocks["def_team"][1].tolist())}
        people = {str(p): {"rates": rates["players"][p]["rates"][:2] if p in rates["players"] else None,
                           "effect": [effect["def_player"][p], effect["off_player"][p]]} for p in effect["def_player"]}
        out.append({"league": {k: rates["league"][k] for k in ("commit", "draw")}, "teams": teams, "players": people,
                    "officials": {str(r): {"effect": v} for r, v in effect["official"].items()}})
    return out


def check_ratings_file(table) -> None:
    """The exported ratings of the seasons before 2023-24, looked up as the page does, against ``page_view``."""
    *earlier, season = h.DEV_SEASONS
    rows = table[table["season"] == season]
    file = export_page.ratings(tuple(earlier), fm.season_starts(table)[season], lineups=False)
    team = {tid: file["teams"][code] for code, tid in json.loads((export_page.DIRECTORY / "directory.json").read_text())["team_ids"].items()
            if code in file["teams"]}
    crews, total = export_page.crew_table(), np.zeros(len(rows))
    for i, (side, name, ids) in enumerate(zip(("def", "off"), ("defense", "offense"), fm.shown_fives(rows, (season,)))):
        clubs = rows[f"{name}_team_id"].astype(int).map(team)
        effect = {int(p): r["effect"][i] for p, r in file["players"].items() if "effect" in r}
        known = pd.DataFrame(ids).apply(lambda c: c.map(effect).fillna(0)).sum(axis=1).to_numpy()
        total += np.where((ids > 0).all(1), known, clubs.map(lambda t: t[f"{side}_usual"])) + clubs.map(lambda t: t[side])
    officials = {int(r): v["effect"] for r, v in file["officials"].items()}
    total += rows["game_id"].map(lambda g: sum(officials.get(r, 0) for r in crews.get(g) or ())).to_numpy()
    page = fm.page_view(table[table["season"].isin(h.DEV_SEASONS)], h.DEV_SEASONS).loc[rows.index, fm.MATCHUP].to_numpy()
    gap = np.abs(total - page).max()
    print(f"ratings file against page_view: {len(rows)} possessions of {season}, largest matchup difference {gap:.1e}")
    if gap > 1e-4:
        raise SystemExit("RATINGS FILE MISMATCH")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dates", type=int, default=24)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    seasons, keys = h.DEV_SEASONS, ["game_id", "possession_number"]
    meta = ff.load_metadata(priors.METADATA)
    crews, (rest, setting) = export_page.crew_table(), ff.schedule_features(meta)
    state, table = h.load_table(h.STATE_DIR, "state", seasons), fm.frame(seasons)
    check_ratings_file(table)
    models = fm.fit(table[table["season"].isin(seasons[:2])], threads=args.threads, seeds=2)
    model = export_page.model_json(models, table, {}, "engine check")
    dates = sorted(np.random.default_rng(h.SEED).choice(sorted(table["date"].astype(str).unique())[1:], args.dates, replace=False))
    days, wanted = [], []
    for day, rates in zip(dates, ratings(dates, seasons)):
        rows = state[state["date"].astype(str) == day].drop(columns="prev_end").merge(table[[*keys, "prev_end"]], on=keys,
                                                                                    validate="one_to_one")
        days.append({"priors": rates, "situations": [
            situations.situation(r, crews[r.game_id], setting.loc[r.game_id, "playoff_game_number"], rest)
            for r in rows.itertuples()]})
        wanted.append(rows[keys].merge(table, on=keys, validate="one_to_one"))
    with tempfile.TemporaryDirectory(dir=h.ROOT / "output") as tmp:
        source, result = Path(tmp) / "in.json", Path(tmp) / "out.json"
        source.write_text(json.dumps({"model": model, "days": days}, allow_nan=False))
        subprocess.run(["node", "-e", NODE, str(source), str(result)], check=True, cwd=h.ROOT)
        got = [row for day in json.loads(result.read_text()) for row in day]
    x = h.design(pd.concat(wanted, ignore_index=True), fm.FEATURES)
    names, mine = list(x.columns), np.array([[np.nan if v is None else v for v in r[0]] for r in got], float)
    allowed = np.array([RATING_TOLERANCE if n == fm.MATCHUP else 1e-6 for n in names])
    diff, missing = np.abs(mine - x.to_numpy()), np.isnan(mine) != np.isnan(x.to_numpy())
    worst = pd.DataFrame({"max_abs_difference": np.nanmax(np.where(np.isnan(diff), 0, diff), 0),
                          "missing_mismatch": missing.sum(0)}, index=names)
    print(worst[(worst.max_abs_difference > 1e-9) | (worst.missing_mismatch > 0)].to_string() or "no differences")
    own = pd.DataFrame(mine, columns=names)
    lgb = {k: 1 / (1 + np.exp(-np.mean([b.predict(own, raw_score=True) for b in m.boosters], 0))) for k, m in models.items()}
    p, q, total = (np.array([r[i] for r in got]) for i in (1, 2, 3))
    gap = {"any": np.abs(p - lgb["any"]).max(), "shooting_given_foul": np.abs(q - lgb["shooting_given_foul"]).max(),
           "reasons add up": np.abs(total - p).max()}
    table_gap = np.abs(p - fm.predict(models, pd.concat(wanted, ignore_index=True)))
    print(f"{len(got)} possessions on {len(days)} dates; largest probability differences", {k: f"{v:.1e}" for k, v in gap.items()})
    print(f"against the table's own matchup value: {(table_gap > 1e-6).sum()} rows cross a split by rounding, max {table_gap.max():.1e}")
    if (diff > allowed).any() or missing.any() or max(gap.values()) > 1e-6:
        raise SystemExit("ENGINE MISMATCH")


if __name__ == "__main__":
    main()
