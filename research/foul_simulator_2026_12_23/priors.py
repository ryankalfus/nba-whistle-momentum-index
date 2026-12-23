"""Player, team and official rates as of a date, in the browser engine's format.

The definitions and the shrinkage are ``foul_features.prior_rates``: only games played strictly before ``before``
count. ``check_engine.py`` compares the engine's features built from this file with the study's own feature table.
"""

from __future__ import annotations

import json
from pathlib import Path

import harness  # noqa: F401  (installs foul_guard)
import numpy as np

from whistle_research import foul_features as ff

ROOT = Path(__file__).resolve().parents[2]
METADATA = ROOT / "output/foul-study/stage1/metadata_v2/games.csv"
RATES = ("commit", "draw", "rim", "ft", "fta", "reb", "usage", "star")


def rates(player_game, team_game, game, crews, before="9999-12-31") -> dict:
    """Shrunk rates of every player, team and official from games dated strictly before ``before``."""
    pg, tg, gm = (t[t["date"].astype(str) < before] for t in (player_game, team_game, game))
    pg = pg.assign(reb=pg["oreb"] + pg["dreb"], usage_num=pg["fga"] + ff.USAGE_FTA_WEIGHT * pg["fta"] + pg["tov"])
    p = pg.groupby("person_id")[list(ff._PLAYER_STATS)].sum().astype(float)
    tot = p.sum()
    both = p["def_poss"] + p["off_poss"]
    parts = {"commit": (p.fouls_committed, p.def_poss, ff.K_PLAYER, tot.fouls_committed / tot.def_poss),
             "draw": (p.fouls_drawn, p.off_poss, ff.K_PLAYER, tot.fouls_drawn / tot.off_poss),
             "rim": (p.fga_rim, p.fga_distance_known, ff.K_RIM_FGA, tot.fga_rim / tot.fga_distance_known),
             "ft": (p.ftm, p.fta, ff.K_FTA, tot.ftm / tot.fta),
             "fta": (p.fta, p.off_poss, ff.K_PLAYER, tot.fta / tot.off_poss),
             "reb": (p.reb, both, ff.K_PLAYER, tot.reb / both.sum()),
             "usage": (p.usage_num, p.off_poss, ff.K_PLAYER, tot.usage_num / tot.off_poss)}
    league = {k: float(v[3]) for k, v in parts.items()}
    table = {k: ff.shrunk(n.to_numpy(), d.to_numpy(), league[k], prior) for k, (n, d, prior, _) in parts.items()}
    eligible = (p["off_poss"] >= ff.STAR_MIN_OFF_POSS).to_numpy()
    cut = np.sort(table["usage"][eligible])[-ff.STAR_TOP_N] if eligible.sum() >= ff.STAR_TOP_N else np.inf
    table["star"] = (eligible & (table["usage"] >= cut)).astype(float)
    players = {int(i): {"rates": [float(table[k][j]) for k in RATES]} for j, i in enumerate(p.index)}

    t = tg.groupby("team_id")[list(ff._TEAM_STATS)].sum().astype(float)
    team_commit, team_draw = t.fouls_committed.sum() / t.def_poss.sum(), t.fouls_drawn.sum() / t.off_poss.sum()
    commit = ff.shrunk(t.fouls_committed.to_numpy(), t.def_poss.to_numpy(), team_commit, ff.K_TEAM)
    draw = ff.shrunk(t.fouls_drawn.to_numpy(), t.off_poss.to_numpy(), team_draw, ff.K_TEAM)
    teams = {int(i): {"commit": float(commit[j]), "draw": float(draw[j])} for j, i in enumerate(t.index)}

    rate = gm["counted_fouls"].sum() / gm["possessions"].sum()
    bias = (gm["home_counted_fouls"].sum() - gm["away_counted_fouls"].sum()) / gm["possessions"].sum()
    totals = {}
    for gid, fouls, poss, home, away in zip(gm.game_id, gm.counted_fouls, gm.possessions, gm.home_counted_fouls,
                                            gm.away_counted_fouls):
        for ref in crews.get(str(gid)) or ():
            row = totals.setdefault(int(ref), np.zeros(3))
            row += (fouls, poss, home - away)
    officials = {r: {"rate": float(ff.shrunk(np.array([v[0]]), np.array([v[1]]), rate, ff.K_REFEREE)[0]),
                     "bias": float(ff.shrunk(np.array([v[2]]), np.array([v[1]]), bias, ff.K_REFEREE)[0])}
                 for r, v in totals.items()}
    return {"league": {**league, "star": 0.0}, "players": players, "teams": teams,
            "league_team": {"commit": float(team_commit), "draw": float(team_draw)}, "officials": officials,
            "crew": {"rate": float(rate), "bias": float(bias)}, "games": int(len(gm)),
            "last_game_date": str(gm["date"].max())}


def rounded(value, digits=6):
    """The same JSON tree with floats at six significant digits (enough for any split threshold here)."""
    if isinstance(value, float):
        return float(f"{value:.{digits}g}")
    if isinstance(value, dict):
        return {k: rounded(v, digits) for k, v in value.items()}
    if isinstance(value, list):
        return [rounded(v, digits) for v in value]
    return value


def dump(path: Path, value) -> int:
    path.write_text(json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n")
    return path.stat().st_size
