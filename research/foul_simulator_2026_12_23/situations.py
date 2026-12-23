"""Rebuild browser `Situation` objects from the study's possession-start state rows."""

from __future__ import annotations

import itertools

import numpy as np

from whistle_research import foul_state


def _pf_lookup():
    """Five personal-foul counts for each (max, sum, in-trouble) seen in the table; the features need no more."""
    exact, loose = {}, {}
    for limit in (2, 3, 4, 5):
        for combo in itertools.combinations_with_replacement(range(6), 5):
            trouble = sum(c >= limit for c in combo)
            exact.setdefault((limit, max(combo), sum(combo), trouble), combo)
            loose.setdefault((limit, max(combo), trouble), combo)
    return exact, loose


EXACT, LOOSE = _pf_lookup()


def _none(value):
    return None if value is None or (isinstance(value, float) and np.isnan(value)) else value


def situation(row, crew=None, playoff_game_number=None, rest=None) -> dict:
    """One Situation. Personal fouls are any five counts consistent with the row's max, sum and trouble features."""
    limit = foul_state.TROUBLE.get(row.period, foul_state.TROUBLE_LATE)
    sides = {}
    for side, other in (("off", "def"), ("def", "off")):
        name = "offense" if side == "off" else "defense"
        ids = getattr(row, f"{side}_players")
        players = None
        if ids is not None and not isinstance(ids, float):
            key = (int(getattr(row, f"{side}_max_pf")), int(getattr(row, f"{side}_in_trouble")))
            pf = EXACT[(limit, key[0], int(row.def_sum_pf), key[1])] if side == "def" else LOOSE[(limit, *key)]
            players = [{"id": int(p), "name": str(p), "pf": f} for p, f in zip(ids, pf)]
        fouls = int(getattr(row, f"{name}_team_fouls"))
        late = int(row.defense_last2min_foul) if side == "def" else int(
            row.offense_in_penalty == 1 and fouls < (4 if row.period <= 4 else 3))
        days, opener = rest[(row.game_id, int(getattr(row, f"{name}_team_id")))] if rest else (None, 0)
        sides[side] = {"team": int(getattr(row, f"{name}_team_id")),
                       "score": int(max(row.offense_margin, 0) if side == "off" else max(-row.offense_margin, 0)),
                       "team_fouls": fouls, "late_team_fouls": late,
                       "counted_fouls": int(getattr(row, f"{side}_committed_so_far")), "players": players,
                       "rest_days": _none(days), "season_opener": opener}
    home = row.offense_home == 1
    return {"period": int(row.period), "clock": float(row.clock), "offense": "home" if home else "away",
            "home": sides["off" if home else "def"], "away": sides["def" if home else "off"],
            "prev_end": str(row.prev_end), "after_timeout": int(row.after_timeout),
            "prev_possession_seconds": _none(float(row.prev_possession_seconds)),
            "possessions_so_far": int(row.game_possessions_so_far), "playoff": int(row.game_type == "playoffs"),
            "playoff_game_number": _none(playoff_game_number), "officials": [int(c) for c in crew or ()],
            "date": str(row.date), "history": []}
