"""`foul-predictor-v2`, the model behind the forecast page: its inputs, its fit, and the ratings it looks up.

Inputs: the 45 possession-start context features of v1, with the previous-possession ending recoded so that it cannot
hint at the coming foul (``event_history.prev_end_v2``), plus one rating of the matchup (``players.matchup_effect``).
The learner is ``learner`` (four bagged LightGBM boosters averaged in log-odds). A more foul-prone matchup can only raise
the forecast. It is trained on ``page_view(frame(...))``: possessions as the page would have seen them, with ratings from
before each season. The specification is ``docs/FOUL_FORECAST.md``.
"""

from __future__ import annotations

import event_history
import harness as h
import learner
import numpy as np
import pandas as pd
import personal_fouls
import players

from whistle_research import foul_features as ff

VERSION = "foul-predictor-v2"
MATCHUP = "matchup_effect"
RATING_GROUPS = ("lineup_player_rates", "lineup_profiles", "referee_crew", "team_prior_rates")
RATINGS = tuple(c for g in RATING_GROUPS for c in ff.FEATURE_GROUPS[g])
CONTEXT = tuple(f for f in h.V1_FEATURES if f not in RATINGS)
FEATURES = (*CONTEXT, MATCHUP)
SHOOTING_ROUNDS = 100                               # possessions with a foul only: was one of them a shooting foul?
PARTS = ("defenders", "attackers", "teams", "officials")


def frame(seasons=h.DEV_SEASONS, *, allow_test=False):
    """Study rows with v1's features, the recoded ending (v1's kept as ``prev_end_v1``) and the matchup columns."""
    table = h.load(seasons, allow_test=allow_test)
    ending = event_history.build(table, seasons, allow_test=allow_test)["prev_end_v2"]
    effects = players.build(table, seasons, allow_test=allow_test)
    return table.assign(prev_end_v1=table["prev_end"], prev_end=ending, **effects, **parts(effects))


def parts(table) -> pd.DataFrame:
    """The matchup effect's four summands, from ratings refreshed daily."""
    lineup = {s: np.where(table[f"{s}_lineup_effect"].isna(), table[f"{s}_typical_effect"], table[f"{s}_lineup_effect"])
              for s in ("def", "off")}
    return pd.DataFrame({"defenders": lineup["def"], "attackers": lineup["off"],
                         "teams": table["def_team_effect"] + table["off_team_effect"],
                         "officials": table["crew_effect"].fillna(0)}, index=table.index)


def fit(table, *, threads=4, seeds=learner.SEEDS) -> dict:
    """{"any": P(a defensive foul is called), "shooting_given_foul": P(one is a shooting foul | any)}, from page rows."""
    fouls = table[table["y_any"] == 1]
    return {"any": learner.fit(table, FEATURES, increasing=(MATCHUP,), threads=threads, seeds=seeds),
            "shooting_given_foul": learner.fit(fouls, FEATURES, target="y_shooting", increasing=(), threads=threads,
                                               rounds=SHOOTING_ROUNDS, seeds=min(seeds, 2))}


def predict(models, table, head="any", *, threads=4) -> np.ndarray:
    return learner.predict(models[head], table, threads=threads)


# --- the table as the page sees it ----------------------------------------------------------------------------------

KEYS = ["game_id", "possession_number"]


def fives(table, seasons, *, allow_test=False):
    """(defenders, attackers): the study's prefix lineups as id arrays, -1 where unknown."""
    known = table[KEYS].merge(h.load_table(h.FEATURES_DIR, "lineups", tuple(seasons), allow_test=allow_test), on=KEYS,
                              how="left", validate="one_to_one")
    return [known[[f"{s}_player_{i}" for i in range(1, 6)]].fillna(-1).to_numpy(np.int64) for s in ("def", "off")]


def shown_fives(table, seasons, *, allow_test=False):
    """The prefix lineups, completed from the reconstructed game where they are unknown, as a live feed shows them."""
    history = players.load_history(tuple(seasons), allow_test=allow_test)[KEYS + players.DEF + players.OFF]
    full = table[KEYS].merge(history, on=KEYS, how="left", validate="one_to_one")
    return [np.where((a > 0).all(1)[:, None], a, full[c].fillna(-1).to_numpy(np.int64))
            for a, c in zip(fives(table, seasons, allow_test=allow_test), (players.DEF, players.OFF))]


def season_starts(table) -> dict:
    return table.groupby("season")["date"].min().astype(str).to_dict()


def frozen_parts(table, effects, five) -> pd.DataFrame:
    """``PARTS`` from one effect table per season; the team's usual lineup where the five is unknown."""
    officials = players._crews(table["game_id"], players._crew_table(tuple(effects)))
    out = pd.DataFrame(np.nan, index=table.index, columns=list(PARTS))
    for season, effect in effects.items():
        rows = (table["season"] == season).to_numpy()

        def look(block, ids):
            return pd.Series(ids.ravel()).map(effect[block]).fillna(0).to_numpy().reshape(ids.shape)
        club = {s: table.loc[rows, f"{name}_team_id"].to_numpy(np.int64) for s, name in (("def", "defense"), ("off", "offense"))}
        lineup = {s: np.where((ids[rows] > 0).all(1), look(f"{s}_player", ids[rows]).sum(1), look(f"{s}_typical", club[s]))
                  for s, ids in zip(("def", "off"), five)}
        out.loc[rows, list(PARTS)] = np.column_stack([lineup["def"], lineup["off"], look("def_team", club["def"]) +
                                                      look("off_team", club["off"]), look("official", officials[rows]).sum(1)])
    return out


def frozen_matchup(table, effects, five) -> np.ndarray:
    return frozen_parts(table, effects, five).sum(axis=1, skipna=False).to_numpy()


def page_view(table, seasons, *, shown=True, allow_test=False):
    """``table`` as the page has it: ratings from before each season, lineups and personal fouls as a live feed shows them.

    The first season has no earlier one, so its daily ratings stay. ``shown=False`` keeps the study's prefix lineups.
    """
    five = (shown_fives if shown else fives)(table, seasons, allow_test=allow_test)
    effects = {s: players.effect_tables(earlier, date=d, allow_test=allow_test)
               for s, d in season_starts(table).items() if (earlier := players._seasons_through((s,))[:-1])}
    frozen = frozen_parts(table, effects, five)
    frozen = frozen.fillna(table[list(PARTS)])
    out = table.assign(**frozen, **{MATCHUP: frozen.sum(axis=1)})
    if shown:
        trouble = personal_fouls.trouble(table, five, allow_test=allow_test)
        out = out.assign(**{c: table[c].fillna(trouble[c]) for c in trouble})
    return out
