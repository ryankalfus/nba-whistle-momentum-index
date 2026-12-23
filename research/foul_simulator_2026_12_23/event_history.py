"""Event-history features for `foul-predictor-v2`: what happened just before the possession's start event.

``build(frame, seasons)`` reads the event store (``foul-sequences-v3``) through ``foul_lock`` and returns one row
per row of ``frame``. Every column uses only this game's events strictly before the possession's start event; the
start event is never read. "Seconds" are game-clock seconds. "Defense" and "offense" are those of the possession
being predicted, and "foul" is a counted defensive foul.

Use in place of v1's ``prev_end`` (never beside it, see below):
- ``prev_end_v2`` (text, the ten v1 categories): v1's ``prev_end``, except that an in-bounds bad-pass or lost-ball
  turnover is always ``turnover_live``.

Optional columns (tested; see the study notes for what they are worth):
- ``trips_since_def_foul``: possession starts since the defense's last foul, this possession included (1: it was in
  the previous possession; 2: on the defense's last trip when possessions alternate); missing before the first.
- ``last_trip_foul_type``: the defense's last foul if it was in the last two possessions: 1 shooting, 2 other,
  3 take, 4 loose ball; 0 if there was none.
- ``secs_since_def_foul``, ``secs_since_off_foul``: seconds since each team's last foul; missing before the first.
- ``def_nonshooting_fouls_60s``: the defense's non-shooting fouls in the last 60 seconds.
- ``secs_since_live``: seconds run off between the last live-ball event (shot, free throw, rebound, turnover, foul,
  steal, block, jump ball, violation) and the last event of any kind (e.g. a timeout called mid-possession).

Why ``prev_end`` changes. v1 calls a turnover live only if the feed names a stealer. When a loose-ball foul follows
an in-bounds bad pass or lost ball at the same instant, the feed usually names none, so "in-bounds bad pass or lost
ball with no stealer" says that a foul is coming (0.79 of 583 development possessions). It is written before the
start event but known only because of it. Any feature that separates those rows from other ``turnover_dead`` rows
(a dead-ball flag, the last event's token, a sequence model) looks about 0.001 better in skill for that reason
alone. Deciding by the turnover's own type removes the look-ahead.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import harness as h
from whistle_research.foul_sequences import AWAY, HOME, SequenceStore

LIVE_TURNOVERS = ("turnover|bad pass", "turnover|lost ball")   # the out-of-bounds versions are "turnover|out-of-..."
SHOTS_AND_BALL = ("2pt|", "3pt|", "freethrow|", "rebound|", "turnover|", "foul|", "steal|", "block|", "jumpball|",
                  "violation|")
OPTIONAL = ("trips_since_def_foul", "last_trip_foul_type", "secs_since_def_foul", "secs_since_off_foul",
            "def_nonshooting_fouls_60s", "secs_since_live")


def _archive(ev, vocabulary, start, first, offense):
    """Columns for the possessions of one archive (``start``: start-event index, ``first``: the game's first)."""
    index = np.arange(len(ev["token"]))
    side, defense = ev["team_side"], 1 - offense
    period, clock = ev["period"].astype(float), ev["clock"].astype(float)
    elapsed = (np.minimum(period - 1, 4) * 720 + np.maximum(period - 5, 0) * 300
               + np.where(period <= 4, 720.0, 300.0) - clock)
    game = np.repeat(np.arange(len(ev["game_offsets"]) - 1), np.diff(ev["game_offsets"])) * 1e5
    time = np.maximum.accumulate(game + elapsed)      # non-decreasing within and across games
    now = time[start - 1]

    def kind(*prefixes):
        return np.array([token.startswith(prefixes) for token in vocabulary])[ev["token"]]

    def last(flag):
        """Index of the last flagged event of this game before ``start``, or -1."""
        found = np.maximum.accumulate(np.where(flag, index, -1))[start - 1]
        return np.where(found >= first, found, -1)

    def of_team(function, flag, team):
        return np.where(team == HOME, function(flag & (side == HOME)), function(flag & (side == AWAY)))

    def ago(position):
        return np.where(position >= 0, now - time[np.maximum(position, 0)], np.nan)

    def last_minute(flag):
        total = np.concatenate([[0], np.cumsum(flag)])
        since = np.maximum(np.searchsorted(time, now - 60), first)
        return total[start] - total[since]

    foul = ev["is_foul_counted"] == 1
    shooting = kind("foul|personal|shooting")
    starts = np.concatenate([[0], np.cumsum(ev["possession_start"] == 1)])
    def_foul = of_team(last, foul, defense)
    trips = np.where(def_foul >= 0, starts[start] - starts[np.maximum(def_foul, 0) + 1] + 1, np.nan)
    foul_type = np.select([shooting, kind("foul|personal|take"), kind("foul|personal|loose")], [1, 3, 4], 2)
    # "<UNK>" (a type too rare for the vocabulary) counts too: a rare turnover must not fall back to an earlier one.
    decisive = last(kind("2pt|", "3pt|", "freethrow|", "turnover|", "foul|", "jumpball|", "period|start", "<UNK>"))
    return {
        "live_turnover": (decisive >= 0) & kind(*LIVE_TURNOVERS)[np.maximum(decisive, 0)],
        "trips_since_def_foul": trips,
        "last_trip_foul_type": np.where(trips <= 2, foul_type[np.maximum(def_foul, 0)], 0),
        "secs_since_def_foul": ago(def_foul),
        "secs_since_off_foul": ago(of_team(last, foul, offense)),
        "def_nonshooting_fouls_60s": of_team(last_minute, foul & ~shooting, defense),
        "secs_since_live": ago(last(kind(*SHOTS_AND_BALL))),
    }


def build(frame: pd.DataFrame, seasons, *, allow_test=False) -> pd.DataFrame:
    """The columns above, aligned row for row with ``frame`` (needs game_id, possession_number, prev_end)."""
    h._check(seasons, allow_test)
    store = SequenceStore.load(h.SEQUENCE_DIR, list(seasons), h.PURPOSE)
    parts = []
    for name, events in store.events.items():
        rows = np.flatnonzero(store.index["archive"] == store.archives.index(name))
        start, first = store.index["start_event_index"][rows], store.index["game_event_start"][rows]
        if (start <= first).any():
            raise ValueError("a possession has no earlier event in its game")
        columns = _archive(events, store.vocabulary, start, first, store.index["offense_side"][rows].astype(int))
        parts.append(pd.DataFrame({"game_id": store.index["game_id"][rows],
                                   "possession_number": store.index["possession_number"][rows], **columns}))
    keys = frame[["game_id", "possession_number"]].astype({"game_id": str, "possession_number": int})
    out = keys.merge(pd.concat(parts), on=["game_id", "possession_number"], how="left", validate="one_to_one",
                     indicator=True)
    if (out["_merge"] != "both").any():
        raise ValueError("frame holds possessions that the event store does not")
    turnover = frame["prev_end"].isin(["turnover_live", "turnover_dead"]).to_numpy()
    live = turnover & out["live_turnover"].to_numpy(bool)
    out.insert(2, "prev_end_v2", np.where(live, "turnover_live", frame["prev_end"]))
    return out[["prev_end_v2", *OPTIONAL]].set_index(frame.index)
