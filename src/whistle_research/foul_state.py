"""Stage 2 in-game possession-start snapshot pass ("B1") for `foul-predictor-v1`.

For every game the Stage 1 cohort included (`cohort_ledger.csv` status `included`), this module
streams the verified archive, reconstructs the game with `canonical_candidate_v8` exactly as
`foul_cohort.process_game` does (`foul_parser.reconstruct_game`, then `features.build_rows`),
aligns every selected row (`game_id`, `possession_number`) with its start event, and snapshots the
in-game state STRICTLY BEFORE that start event. The start event itself is never read for its own
possession (it can be the counted foul). Outputs, per possession unless stated:

- ``locked/state/<season>.pkl``: the possession-start feature table (``FEATURE_GROUPS``) plus key/meta
  columns (``META_COLUMNS``). No target, foul identity or current-possession count ever enters it
  (``assert_state_columns``), but its history columns (lags, counts so far, team and personal fouls,
  score) reproduce outcomes, so it is stored through ``foul_lock.write_locked_frame`` like the targets.
- ``targets/<season>.pkl`` + ``targets/manifest.json``: targets (``TARGET_TABLE_COLUMNS``), written
  separately through ``foul_lock.write_targets`` so only ``foul_lock`` can read them back.
- ``locked/player_game|team_game|game/<season>.pkl``: per player-game, team-game and game tallies for
  prior rates (used only for games on strictly earlier dates by later stages) and the lineup audit.

Every table is written only through ``foul_lock`` (``foul_guard`` refuses other opens of those files).
Workers return their frames to the parent process; no per-archive part file is written.

Port of the Stage 0 `game_features` (research/foul_predictors_2026_12_11/build_features.py) with the
known defects fixed (repo map "stage0" bugs #1-#8):

1. The current possession's foul count (`counted_foul_events`) never enters the state table; it is
   only cross-checked against the targets.
2. Player tallies take numerators and denominators from the same possessions: an event counts for a
   player only in a possession where that player is in the known lineup of the matching side.
3. Team-foul states are recomputed from the event stream and must equal `team_foul_states.jsonl`
   for every row; any gap or mismatch fails the game (no NaN propagation).
4. Every selected row must align with exactly one reconstructed possession and start event, and the
   rebuilt row must equal the selected row field for field; otherwise the game fails explicitly.
5. `prev_end` is the last decisive event strictly before the start event (so a defensive-rebound
   start is labelled by the miss before it), and `after_timeout` counts only timeouts after that
   event, i.e. dead-ball timeouts between the previous possession's end and this start.
6. Lineups are re-established within a period: a player's on-court status always follows his most
   recent evidence, so one inconsistency affects only the stretch it leaves ambiguous.
7. (Rest days are not computed here; the schedule stage owns them.)
8. `recent_foul` follows the Stage 5 rule: 1 if either of the two previous possessions had a
   counted foul, 0 only if both are observed and 0, otherwise missing.

Two lineup reconstructions (column notes: `COLUMN_NOTES`, also written to the receipt):

- **Prefix lineups** (features: `def_players`, `off_players`, foul trouble). Built only from events
  before the start event: a player is on court if his latest evidence in the period is a
  substitution in or an on-court action, off if it is a substitution out. A side is known only with
  exactly five such players, none with six personal fouls, none with a team conflict. Early in a
  period, before every player on the floor has been recorded, the lineup is unknown. This is the
  price of strict possession-start availability (later events never decide who was on court).
- **Retrospective lineups** (tallies only). Use every event of the period: a player's status at the
  start is his latest earlier evidence and, independently, his next later evidence (a later
  substitution out or action means he was on, a later substitution in means he was off); if the two
  disagree his status is ambiguous and the side is unknown. Tallies feed only prior rates for games
  on strictly later dates, so using the whole game here leaks nothing into that game's features.

Lineup audit (agreement rates only, never foul counts). Evidence comes from the prefix lineups only:
(a) the fouler and drawer of each counted foul against the start lineups, and (b) a full-lineup window
check: every player with on-court evidence for a side from the start event up to that side's next
substitution (the lineup cannot change before it), and the player that substitution takes out or brings
in, against the side's start lineup. For the retrospective lineups the fouler/drawer agreement holds by
construction (the foul itself is "appear" evidence that the lineup is built from), so it is recorded as
a consistency check only.

Outcome lock: nothing here prints or summarizes targets, foul counts or foul-based rates. The
console and the receipt hold game/possession counts, lineup and feature coverage rates and lineup
audit agreement rates only.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import dataclass
import functools
import io
import json
import math
from pathlib import Path
import platform
import re

import numpy as np
import pandas as pd

from whistle_research import (features, foul_archives, foul_cohort, foul_guard, foul_lock, foul_parser, reconcile,
                               team_fouls)
from whistle_research.sources import file_digest

STATE_VERSION = "foul-state-v3"
PARSER = foul_parser.PARSER_VERSION
# Every module whose bytes determine the output; recorded and rechecked after the run.
MODULES = ("foul_state", "foul_parser", "possessions", "features", "team_fouls", "foul_cohort", "foul_archives",
           "foul_guard", "foul_lock", "reconcile", "sources")

# ----------------------------------------------------------------------------- definitions
REGULATION_PERIODS = 4
REGULATION_SECONDS = 720.0
OVERTIME_SECONDS = 300.0
ENDGAME_SECONDS = 180.0          # last 3 minutes of Q4 and of every overtime
LATE_CLOSE_SECONDS = 120.0
LATE_CLOSE_MARGIN = 10
FOUL_UP_3_SECONDS = 24.0         # one shot clock
SECONDS_PER_POSSESSION = 14.0   # both teams' possessions together (about 200 per 48 minutes)
# One team's own possessions alternate with the opponent's, so a team gets one about every 28 s.
SECONDS_PER_OWN_POSSESSION = 2 * SECONDS_PER_POSSESSION
POINTS_PER_POSSESSION = 3
FOUL_OUT = 6
TROUBLE = {1: 2, 2: 3, 3: 4}     # personal fouls that mean "foul trouble"; 5 in Q4 and overtime
TROUBLE_LATE = 5
N_LAGS = 10
RIM_FEET = 4.0                   # `shotDistance` (feet, CDN field) at or under this is a rim attempt

PREV_END = ("made_fg", "made_ft_last", "missed_fg", "missed_ft_last", "turnover_live", "turnover_dead",
            "offensive_foul", "jump_ball", "period_start", "other")
TECHNICAL_FOULS = frozenset({"technical", "double technical"})
# Actions that never place a player on the court (bench techs, replays, admin markers).
NO_EVIDENCE = frozenset({"substitution", "timeout", "instantreplay", "replay", "game", "period", "stoppage",
                         "memo", "ejection"})
# Counted defensive fouls: shooting iff the CDN subType or descriptor is "shooting". Every other
# counted foul must carry one of these descriptors (non-shooting); any other label fails the game.
# Flagrant and punching fouls do not record whether the fouled player was shooting: non-shooting.
SHOOTING = "shooting"
NONSHOOTING_DESCRIPTORS = frozenset({"", "take", "transition take", "loose ball", "away-from-play", "clear-path",
                                     "flagrant-type-1", "flagrant-type-2", "punching"})

META_COLUMNS = ("game_id", "possession_number", "season", "game_type", "date")
FEATURE_GROUPS = {
    "game_clock_score": ("period", "clock", "game_seconds_left", "is_overtime", "offense_margin", "offense_home"),
    "endgame_pressure": ("endgame_window", "defense_trailing_late", "deficit_possessions", "possessions_left_est",
                         "deficit_vs_time", "foul_up_3", "late_close"),
    "team_fouls_bonus": ("defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty",
                         "fouls_to_give_defense", "defense_last2min_foul"),
    "possession_start": ("prev_end", "after_timeout", "prev_possession_seconds"),
    "player_foul_trouble": ("def_max_pf", "def_sum_pf", "def_in_trouble", "off_max_pf", "off_in_trouble"),
    "game_flow": ("game_possessions_so_far", "game_foul_rate_so_far", "def_committed_so_far",
                  "off_committed_so_far", "foul_differential", "recent_foul"),
    "history_lags": tuple(f"lag_{k}" for k in range(1, N_LAGS + 1)),
    # Lineup identities: inputs to the prior-rate stage, never model features themselves.
    "lineup": ("def_players", "off_players", "def_lineup_known", "off_lineup_known", "lineup_known"),
    # Logistic baseline only; never a tree feature.
    "team_identity": ("offense_team_id", "defense_team_id"),
}
STATE_COLUMNS = META_COLUMNS + tuple(c for cols in FEATURE_GROUPS.values() for c in cols)
OBJECT_COLUMNS = ("def_players", "off_players")
CATEGORICAL_COLUMNS = ("prev_end",)
INTEGER_COLUMNS = ("possession_number", "offense_team_id", "defense_team_id")
TARGET_COLUMNS = ("y_any", "y_shooting", "y_nonshooting", "n_counted", "fouler_ids", "drawer_ids")
TARGET_TABLE_COLUMNS = META_COLUMNS + TARGET_COLUMNS
# Never allowed in the state table: targets, foul identities, current-possession counts.
STATE_FORBIDDEN = frozenset(TARGET_COLUMNS) | {"outcome", "counted_foul_events", "foul_drawn_ids",
                                                "defense_counted_fouls", "previous_foul_1", "previous_foul_2"}
PLAYER_STATS = ("fouls_committed", "fouls_drawn", "fga", "fga_rim", "fga_distance_known", "fg3a", "fta", "ftm",
                "oreb", "dreb", "tov")
PLAYER_COLUMNS = ("game_id", "season", "game_type", "date", "person_id", "team_id", "def_poss", "off_poss",
                  *PLAYER_STATS)
TEAM_COLUMNS = ("game_id", "season", "game_type", "date", "team_id", "home", "def_poss", "off_poss",
                "fouls_committed", "fouls_drawn")
# Lineup audit tallies per game. A fouler/drawer outside the possession-start lineup is
# `*_subbed_in` when he has a substitution-in event after the start event and before the foul
# (the start lineup was right; he entered during the possession).
AUDIT_COLUMNS = tuple(f"audit_{kind}_{field}" for kind in ("prefix", "retro")
                      for field in ("def_known_fouls", "fouler_in_def", "fouler_subbed_in", "off_known_fouls",
                                    "drawer_in_off", "drawer_subbed_in"))
# Full-lineup window check of the prefix lineups (see ``window_lineup_audit``), per game.
WINDOW_AUDIT_COLUMNS = ("audit_window_sides", "audit_window_sides_consistent", "audit_window_checks",
                        "audit_window_checks_agree", "audit_window_members_confirmed")
GAME_COLUMNS = ("game_id", "season", "game_type", "date", "home_team_id", "away_team_id", "possessions",
                "counted_fouls", "home_counted_fouls", "away_counted_fouls", *AUDIT_COLUMNS, *WINDOW_AUDIT_COLUMNS)

COLUMN_NOTES = {
    "period": "Period of the start event (5+ = overtime).",
    "clock": "Seconds left in the period at the last event before the start event (period length at a period start).",
    "game_seconds_left": "Regulation basis: (4 - period) * 720 + clock in regulation; clock in overtime (5-minute periods).",
    "is_overtime": "1 if period > 4.",
    "offense_margin": "Offense score minus defense score before the start event (= -score_difference).",
    "offense_home": "1 if the offense is the home team.",
    "endgame_window": "1 if period >= 4 and clock <= 180 (last 3 minutes of Q4 and of each overtime).",
    "defense_trailing_late": "1 if in the endgame window and the defense trails (offense_margin > 0); 0 outside it.",
    "deficit_possessions": "Defense deficit in possessions: ceil(max(offense_margin, 0) / 3).",
    "possessions_left_est": "The defense's own possessions left: clock / 28 inside the endgame window (about one "
                            "possession every 14 s for both teams together, alternating); missing outside it.",
    "deficit_vs_time": "deficit_possessions - possessions_left_est inside the endgame window (both in the "
                       "defense's own possessions; > 0: the defense needs more scoring possessions than it can "
                       "expect); missing outside it.",
    "foul_up_3": "1 if period >= 4, clock <= 24 and the defense leads by exactly 3.",
    "late_close": "1 if period >= 4, clock <= 120 and |offense_margin| <= 10.",
    "defense_team_fouls": "Defense team fouls this period before the start (team_fouls rules); missing if uncertain.",
    "offense_team_fouls": "Offense team fouls this period before the start; missing if uncertain.",
    "defense_in_penalty": "1 if the defense's next common foul is penalized (Rule 12 B.V); missing if unknown.",
    "offense_in_penalty": "1 if the offense's next common foul is penalized; missing if unknown.",
    "fouls_to_give_defense": "Defense team fouls left before a common foul is penalized: 0 in the penalty; 1 in the "
                             "last 2 minutes (one free foul, B.V.1.c); else quota - team fouls (quota 4, 3 in OT).",
    "defense_last2min_foul": "1 if the defense already has a team foul in the last 2 minutes of this period.",
    "prev_end": "Category of the last decisive event before the start event in this period; period_start if none. "
                "Decisive: field goals, non-technical free throws (last of a trip: *_ft_last; others: other), "
                "turnovers (live if the turnover names a stealer; 'offensive foul' turnovers: offensive_foul), "
                "offensive fouls, jump balls, steals and defensive rebounds (other). Offensive rebounds, "
                "violations (a possession they end is recorded as a turnover; a defensive goaltending or lane "
                "record leaves the basket or free throw as the end), other fouls, technical free throws and "
                "administrative events are not decisive.",
    "after_timeout": "1 if a timeout was recorded after the last decisive event and before the start event.",
    "prev_possession_seconds": "Previous possession start clock minus this start clock, same period; missing at the "
                               "first possession of a period.",
    "def_max_pf": "Max personal fouls (running foulPersonalTotal) among the 5 prefix-lineup defenders.",
    "def_sum_pf": "Sum of the defenders' personal fouls.",
    "def_in_trouble": "Defenders with personal fouls >= 2/3/4/5 in Q1/Q2/Q3/Q4+OT.",
    "off_max_pf": "Max personal fouls among the 5 prefix-lineup offensive players.",
    "off_in_trouble": "Offensive players at or over the foul-trouble threshold.",
    "game_possessions_so_far": "Possessions before this one in the game.",
    "game_foul_rate_so_far": "Counted defensive fouls (both teams) / possessions so far; missing at the first possession.",
    "def_committed_so_far": "Counted defensive fouls committed by the current defense so far this game.",
    "off_committed_so_far": "Counted defensive fouls committed by the current offense (while defending) so far.",
    "foul_differential": "def_committed_so_far - off_committed_so_far.",
    "recent_foul": "Stage 5 rule on lag_1/lag_2: 1 if either is 1, 0 if both are observed and 0, else missing.",
    "def_players": "Sorted person ids of the 5 prefix-lineup defenders, or None when unknown.",
    "off_players": "Sorted person ids of the 5 prefix-lineup offensive players, or None.",
    "def_lineup_known": "1 if the defense prefix lineup is known (5 players, consistent, nobody fouled out).",
    "off_lineup_known": "1 if the offense prefix lineup is known.",
    "lineup_known": "1 if both prefix lineups are known.",
    "offense_team_id": "Team identity, logistic baseline only.",
    "defense_team_id": "Team identity, logistic baseline only.",
    "y_any": "Target: the cohort row 'outcome' (>= 1 counted defensive foul in the possession).",
    "y_shooting": "Target: >= 1 counted defensive foul labelled shooting (subType or descriptor 'shooting').",
    "y_nonshooting": "Target: >= 1 counted defensive foul not labelled shooting.",
    "n_counted": "Number of counted defensive fouls in the possession.",
    "fouler_ids": "personId of each counted foul, in event order (None if absent).",
    "drawer_ids": "foulDrawnPersonId of each counted foul, in event order (None if absent).",
}
for _k in range(1, N_LAGS + 1):
    COLUMN_NOTES[f"lag_{_k}"] = f"1 if the {_k}-th previous possession of this game had a counted foul; missing if none."


class StateError(ValueError):
    """Fail-closed refusal: inputs or reconstruction disagree; never caught silently."""


@dataclass(frozen=True)
class Anchor:
    """One possession to snapshot: its number, the position of its start event and its sides."""
    possession_number: int
    index: int
    period: int
    offense_team_id: int
    defense_team_id: int


# ----------------------------------------------------------------------------- small helpers

def _person(value) -> int | None:
    """A positive person id, or None (blank, zero or malformed)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number) or number != int(number) or number <= 0:
        return None
    return int(number)


def _count(value) -> int | None:
    if value is None or not str(value).strip():
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    return int(number) if math.isfinite(number) and number == int(number) and number >= 0 else None


def _period_seconds(period: int) -> float:
    return REGULATION_SECONDS if period <= REGULATION_PERIODS else OVERTIME_SECONDS


def _is_technical_ft(event) -> bool:
    """v7 classifies a free throw as administrative exactly when it is technical."""
    return event.kind == "freethrow" and event.classification == "administrative"


def _free_throw_position(subtype: str):
    match = re.fullmatch(r"(\d+) of (\d+)", subtype or "")
    return (int(match[1]), int(match[2])) if match else None


def prev_end_category(event, raw) -> str | None:
    """`PREV_END` category of a decisive event, or None if the event is not decisive."""
    kind = event.kind
    if kind in {"2pt", "3pt"}:
        return {"made": "made_fg", "missed": "missed_fg"}.get(event.shot_result, "other")
    if kind == "freethrow":
        if _is_technical_ft(event):
            return None
        position = _free_throw_position(event.subtype)
        if position is None or position[0] != position[1]:
            return "other"
        return {"made": "made_ft_last", "missed": "missed_ft_last"}.get(event.shot_result, "other")
    if kind == "turnover":
        if event.subtype == "offensive foul":
            return "offensive_foul"
        return "turnover_live" if _person(raw.get("stealPersonId")) else "turnover_dead"
    if kind == "foul":
        return "offensive_foul" if event.subtype == "offensive" else None
    if kind == "jumpball":
        return "jump_ball"
    if kind == "rebound":
        if event.classification == "administrative" or event.subtype == "offensive":
            return None
        return "other"
    if kind == "steal":
        return "other"
    if event.classification == "unsupported":
        return "other"
    return None


def update_personal_fouls(pf: dict, event, raw) -> int | None:
    """Running personal fouls from `foulPersonalTotal` (max seen; +1 if absent). Returns the person."""
    if event.kind != "foul" or event.subtype in TECHNICAL_FOULS:
        return None
    person = _person(raw.get("personId"))
    if person is None:
        return None
    total = _count(raw.get("foulPersonalTotal"))
    pf[person] = max(pf.get(person, 0), total if total is not None else pf.get(person, 0) + 1)
    return person


def evidence(event, raw, teams: frozenset, person_team: dict) -> list[tuple[int, int, str]]:
    """(person, team, kind) facts this event gives about who is on court; kind is in/out/appear.

    Teams come from the event's role (shooter/assister: `teamId`; stealer, blocker, fouled player:
    the other team); jump-ball players only through `person_team` (already known players).
    """
    kind = event.kind
    if kind == "substitution":
        person = _person(raw.get("personId"))
        if person is None or event.team_id not in teams or event.subtype not in ("in", "out"):
            return [(0, event.team_id if event.team_id in teams else 0, "invalid")]
        return [(person, event.team_id, event.subtype)]
    if kind in NO_EVIDENCE or (kind == "foul" and event.subtype in TECHNICAL_FOULS) or _is_technical_ft(event):
        return []
    team = event.team_id
    if team not in teams:
        return []
    other = next(iter(teams - {team}))
    facts = []

    def add(field, side):
        person = _person(raw.get(field))
        if person is not None:
            facts.append((person, side, "appear"))

    add("personId", team)
    if kind in {"2pt", "3pt"}:
        add("assistPersonId", team)
        add("blockPersonId", other)
    elif kind == "turnover":
        add("stealPersonId", other)
    elif kind == "foul":
        add("foulDrawnPersonId", other)
    elif kind == "jumpball":
        for field in ("jumpBallWonPersonId", "jumpBallLostPersonId", "jumpBallRecoverdPersonId"):
            person = _person(raw.get(field))
            if person is not None and person in person_team:
                facts.append((person, person_team[person], "appear"))
    return facts


def subbed_in_between(events, start: int, stop: int, person, raw_of) -> bool:
    """True if ``person`` has a substitution-in event in ``events[start:stop]``.

    ``start`` is the possession's start-event index and ``stop`` the foul's, so this asks whether
    the player entered during the possession, before the foul (an audit explanation only).
    """
    return person is not None and any(
        e.kind == "substitution" and e.subtype == "in" and _person(raw_of(e.action_number).get("personId")) == person
        for e in events[start:stop])


def foul_label(event, raw) -> str:
    """'shooting' or 'nonshooting' for a counted defensive foul; unknown labels refuse."""
    descriptor = str(raw.get("descriptor") or "").strip().lower()
    if event.subtype == SHOOTING or descriptor == SHOOTING:
        return "shooting"
    if descriptor in NONSHOOTING_DESCRIPTORS:
        return "nonshooting"
    raise StateError(f"unclassified counted foul label {event.subtype}/{descriptor} at action {event.action_number}")


# ----------------------------------------------------------------------------- the snapshot pass

class _GameState:
    """Mutable in-game state, updated one parser-ordered event at a time."""

    def __init__(self, counted, home_team_id: int, away_team_id: int):
        self.teams = frozenset({home_team_id, away_team_id})
        self.home = home_team_id
        self.counted = frozenset(counted)
        self.last = None                       # last non-memo event (v7 BeforeState's `prior`)
        self.tf_total, self.tf_late = Counter(), Counter()
        self.tf_uncertain, self.tf_observed = set(), set()
        self.pf = {}
        self.person_team, self.conflicts = {}, set()
        self.status = defaultdict(dict)        # (period, team) -> {person: on?}
        self.broken = set()                    # (period, team) with an unusable substitution record
        self.decisive, self.timeout_after = {}, {}
        self.start_clock = {}                  # period -> clock of the previous possession start
        self.possessions = 0
        self.history = []                      # counted-foul indicator of each finished possession
        self.since_start = 0
        self.fouls_total = 0
        self.committed = Counter()

    def process(self, event) -> None:
        if event.kind == "memo":
            self.tf_uncertain.update((event.period, team) for team in self.teams)
            return
        raw = json.loads(event.raw_json)
        if event.kind == "period" and event.subtype == "start":
            self.tf_observed.add(event.period)
        if event.kind == "foul" and event.classification != "administrative":
            classified = team_fouls.is_team_foul(event)
            if classified is None:
                self.tf_uncertain.update((event.period, team) for team in self.teams)
            elif classified:
                self.tf_total[(event.period, event.team_id)] += 1
                if event.clock <= team_fouls.LATE_SECONDS:
                    self.tf_late[(event.period, event.team_id)] += 1
        if event.action_number in self.counted:
            self.fouls_total += 1
            self.since_start += 1
            self.committed[event.team_id] += 1
        update_personal_fouls(self.pf, event, raw)
        for person, team, kind in evidence(event, raw, self.teams, self.person_team):
            if kind == "invalid":
                self.broken.update((event.period, t) for t in ((team,) if team else self.teams))
                continue
            if self.person_team.setdefault(person, team) != team:
                self.conflicts.add(person)
                continue
            self.status[(event.period, team)][person] = kind != "out"
        category = prev_end_category(event, raw)
        if category is not None:
            self.decisive[event.period] = category
            self.timeout_after[event.period] = False
        elif event.kind == "timeout":
            self.timeout_after[event.period] = True
        self.last = event

    def lineup(self, period: int, team: int) -> tuple[int, ...] | None:
        on = sorted(p for p, is_on in self.status.get((period, team), {}).items() if is_on)
        if ((period, team) in self.broken or len(on) != 5 or any(self.pf.get(p, 0) >= FOUL_OUT for p in on)
                or any(p in self.conflicts for p in on)):
            return None
        return tuple(on)

    def team_fouls(self, period: int, team: int, clock: float):
        known = period in self.tf_observed and (period, team) not in self.tf_uncertain
        count = self.tf_total.get((period, team), 0) if known else None
        late = self.tf_late.get((period, team), 0)
        return count, late, team_fouls.in_penalty(count, late, clock, period)

    def snapshot(self, anchor: Anchor) -> dict:
        # Close the previous possession: its counted-foul indicator joins the history.
        if self.possessions:
            self.history.append(int(self.since_start > 0))
        self.since_start = 0
        period, offense, defense = anchor.period, anchor.offense_team_id, anchor.defense_team_id
        new_period = self.last is None or self.last.period != period
        clock = _period_seconds(period) if new_period else float(self.last.clock)
        home_score = None if self.last is None else self.last.home_score
        away_score = None if self.last is None else self.last.away_score
        offense_home = int(offense == self.home)
        margin = None if home_score is None or away_score is None else (
            (home_score - away_score) * (1 if offense_home else -1))
        window = period >= REGULATION_PERIODS and clock <= ENDGAME_SECONDS
        late = period >= REGULATION_PERIODS and clock <= LATE_CLOSE_SECONDS
        state = {
            "possession_number": anchor.possession_number, "period": period, "clock": clock,
            "game_seconds_left": ((REGULATION_PERIODS - period) * REGULATION_SECONDS + clock
                                  if period <= REGULATION_PERIODS else clock),
            "is_overtime": int(period > REGULATION_PERIODS), "offense_margin": margin, "offense_home": offense_home,
            "offense_team_id": offense, "defense_team_id": defense,
        }
        deficit = None if margin is None else math.ceil(max(margin, 0) / POINTS_PER_POSSESSION)
        left = clock / SECONDS_PER_OWN_POSSESSION if window else None
        state.update(
            endgame_window=int(window),
            defense_trailing_late=(0 if not window else None if margin is None else int(margin > 0)),
            deficit_possessions=deficit, possessions_left_est=left,
            deficit_vs_time=None if left is None or deficit is None else deficit - left,
            foul_up_3=(0 if not (period >= REGULATION_PERIODS and clock <= FOUL_UP_3_SECONDS)
                       else None if margin is None else int(margin == -3)),
            late_close=0 if not late else None if margin is None else int(abs(margin) <= LATE_CLOSE_MARGIN),
        )
        d_count, d_late, d_penalty = self.team_fouls(period, defense, clock)
        o_count, _o_late, o_penalty = self.team_fouls(period, offense, clock)
        if d_count is None or d_penalty is None:
            to_give = None
        elif d_penalty:
            to_give = 0
        elif clock <= team_fouls.LATE_SECONDS:
            to_give = 1
        else:
            to_give = team_fouls.quota(period) - d_count
        state.update(defense_team_fouls=d_count, offense_team_fouls=o_count, defense_in_penalty=d_penalty,
                     offense_in_penalty=o_penalty, fouls_to_give_defense=to_give,
                     defense_last2min_foul=None if d_count is None else int(d_late >= 1))
        previous_clock = self.start_clock.get(period)
        state.update(prev_end=self.decisive.get(period, "period_start"),
                     after_timeout=int(self.timeout_after.get(period, False)),
                     prev_possession_seconds=None if previous_clock is None else previous_clock - clock)
        self.start_clock[period] = clock
        limit = TROUBLE.get(period, TROUBLE_LATE)
        lineups = {}
        for side, team in (("def", defense), ("off", offense)):
            players = self.lineup(period, team)
            lineups[side] = players
            fouls = None if players is None else [self.pf.get(p, 0) for p in players]
            state[f"{side}_players"] = players
            state[f"{side}_lineup_known"] = int(players is not None)
            state[f"{side}_max_pf"] = None if fouls is None else max(fouls)
            state[f"{side}_in_trouble"] = None if fouls is None else sum(f >= limit for f in fouls)
            if side == "def":
                state["def_sum_pf"] = None if fouls is None else sum(fouls)
        state["lineup_known"] = int(lineups["def"] is not None and lineups["off"] is not None)
        so_far = self.possessions
        lags = [self.history[-k] if len(self.history) >= k else None for k in range(1, N_LAGS + 1)]
        state.update({f"lag_{k}": lags[k - 1] for k in range(1, N_LAGS + 1)})
        lag1, lag2 = lags[0], lags[1]
        recent = 1 if 1 in (lag1, lag2) else 0 if (lag1 == 0 and lag2 == 0) else None
        def_so_far, off_so_far = self.committed.get(defense, 0), self.committed.get(offense, 0)
        state.update(game_possessions_so_far=so_far,
                     game_foul_rate_so_far=self.fouls_total / so_far if so_far else None,
                     def_committed_so_far=def_so_far, off_committed_so_far=off_so_far,
                     foul_differential=def_so_far - off_so_far, recent_foul=recent,
                     _home_score=home_score, _away_score=away_score)
        self.possessions += 1
        return state


def _check_anchors(anchors, n_events: int, teams: frozenset) -> None:
    previous = -1
    for anchor in anchors:
        if not (previous < anchor.index <= n_events):
            raise StateError("possession start events must be strictly increasing positions in the event order")
        if anchor.period < 1 or {anchor.offense_team_id, anchor.defense_team_id} != teams:
            raise StateError(f"invalid sides or period for possession {anchor.possession_number}")
        previous = anchor.index


def snapshot_pass(events, anchors, counted, home_team_id: int, away_team_id: int) -> list[dict]:
    """Possession-start state for every anchor, computed from `events[:anchor.index]` only.

    `events` is the parser-ordered event sequence (`ReconstructionResult.events`); `counted` the
    action numbers of counted defensive fouls. An anchor whose index equals `len(events)` (its start
    event deleted) is snapshotted after the last event. Keys starting with `_` are internal checks.
    """
    events, anchors = list(events), list(anchors)
    state = _GameState(counted, home_team_id, away_team_id)
    _check_anchors(anchors, len(events), state.teams)
    out, position = [], 0
    for i in range(len(events) + 1):
        while position < len(anchors) and anchors[position].index == i:
            out.append(state.snapshot(anchors[position]))
            position += 1
        if i < len(events):
            state.process(events[i])
    return out


# ----------------------------------------------------------------------------- retrospective lineups

def retrospective_lineups(events, anchors, home_team_id: int, away_team_id: int) -> list[dict]:
    """{team: sorted player tuple or None} at each anchor, using every event of its period.

    For tallies only (prior rates for later dates). A player's status at the start is taken from
    his latest earlier evidence and from his next later evidence (in at/after start = was off; out
    or an action = was on); disagreement makes his side unknown.
    """
    teams = frozenset({home_team_id, away_team_id})
    events = [e for e in events]
    raws = [None if e.kind == "memo" else json.loads(e.raw_json) for e in events]
    person_team, conflicts = {}, set()
    for event, raw in zip(events, raws):
        if raw is None:
            continue
        for person, team, kind in evidence(event, raw, teams, person_team):
            if kind != "invalid" and person_team.setdefault(person, team) != team:
                conflicts.add(person)
    timelines = defaultdict(lambda: defaultdict(list))   # (period, team) -> person -> [(index, kind)], ordered
    broken = defaultdict(list)                           # (period, team) -> [index]
    foul_out_at, pf = {}, {}
    for index, (event, raw) in enumerate(zip(events, raws)):
        if raw is None:
            continue
        person = update_personal_fouls(pf, event, raw)
        if person is not None and pf[person] >= FOUL_OUT:
            foul_out_at.setdefault(person, index)
        for person, team, kind in evidence(event, raw, teams, person_team):
            if kind == "invalid":
                for t in ((team,) if team else teams):
                    broken[(event.period, t)].append(index)
            elif person not in conflicts and person_team.get(person) == team:
                timelines[(event.period, team)][person].append((index, kind))
    out = []
    for anchor in anchors:
        lineup = {}
        for team in teams:
            key = (anchor.period, team)
            ambiguous, on = bool(broken.get(key)), []
            for person, timeline in timelines.get(key, {}).items():
                cut = bisect_left(timeline, (anchor.index, ""))
                before = timeline[cut - 1][1] if cut else None
                after = timeline[cut][1] if cut < len(timeline) else None
                by_before = None if before is None else before != "out"
                by_after = None if after is None else after != "in"
                if by_before is not None and by_after is not None and by_before != by_after:
                    ambiguous = True
                    break
                if by_before if by_before is not None else by_after:
                    on.append(person)
            fouled_out = any(foul_out_at.get(p, len(events)) < anchor.index for p in on)
            lineup[team] = None if ambiguous or fouled_out or len(on) != 5 else tuple(sorted(on))
        out.append(lineup)
    return out


def window_lineup_audit(events, anchors, prefix_lineups, home_team_id: int, away_team_id: int) -> Counter:
    """Full-lineup check of the prefix lineups (audit only; counts, never outcomes).

    ``prefix_lineups[i]`` is ``{team: sorted player tuple or None}`` for ``anchors[i]``. For each anchor and
    side whose prefix lineup is known, the lineup cannot change before that side's next substitution, so:
    every player with on-court ("appear") evidence for that side in ``events[start : next substitution of
    the side in the period)`` must be in the lineup, the player that substitution takes out must be in it
    and the player it brings in must not. The prefix lineup is built only from events before the start
    event, so this is independent evidence (unlike the retrospective lineups, which use these events).
    Returns ``Counter`` over ``WINDOW_AUDIT_COLUMNS``: sides checked (with at least one check), sides with
    every check passing, checks, passing checks, and lineup members confirmed on court.
    """
    teams = frozenset({home_team_id, away_team_id})
    events = list(events)
    n = len(events)
    raws = [None if e.kind == "memo" else json.loads(e.raw_json) for e in events]
    person_team = {}
    for event, raw in zip(events, raws):
        if raw is not None:
            for person, team, kind in evidence(event, raw, teams, person_team):
                if kind != "invalid":
                    person_team.setdefault(person, team)
    appear, subs = [[] for _ in range(n)], [None] * n
    for i, (event, raw) in enumerate(zip(events, raws)):
        if raw is None:
            continue
        for person, team, kind in evidence(event, raw, teams, person_team):
            if kind == "appear":
                appear[i].append((person, team))
            elif kind in ("in", "out") and event.kind == "substitution":
                subs[i] = (person, team, kind)
    # next_sub[team][i]: first substitution of `team` at or after i in i's period; period_end[i]: its end.
    next_sub = {t: [None] * n for t in teams}
    period_end = [n] * n
    upcoming, end = {t: None for t in teams}, n
    for i in range(n - 1, -1, -1):
        if i + 1 < n and events[i].period != events[i + 1].period:
            upcoming, end = {t: None for t in teams}, i + 1
        period_end[i] = end
        if subs[i] is not None and subs[i][1] in teams:
            upcoming[subs[i][1]] = i
        for t in teams:
            next_sub[t][i] = upcoming[t]
    out = Counter()
    for anchor, lineup in zip(anchors, prefix_lineups):
        start = anchor.index
        if start >= n:
            continue
        for team in teams:
            players = lineup.get(team)
            if players is None:
                continue
            members = set(players)
            stop = next_sub[team][start]
            seen = {person for i in range(start, period_end[start] if stop is None else stop)
                    for person, side in appear[i] if side == team}
            checks = [person in members for person in seen]
            if stop is not None:
                person, _team, kind = subs[stop]
                checks.append((person in members) == (kind == "out"))
                if kind == "out":
                    seen.add(person)
            if not checks:
                continue
            out["audit_window_sides"] += 1
            out["audit_window_sides_consistent"] += all(checks)
            out["audit_window_checks"] += len(checks)
            out["audit_window_checks_agree"] += sum(checks)
            out["audit_window_members_confirmed"] += len(members & seen)
    return out


# ----------------------------------------------------------------------------- one game

ROW_CHECK_KEYS = ("game_id", "date", "season", "game_type", "possession_number", "period", "clock", "score_margin",
                  "score_difference", "defense_team_id", "offense_team_id", "home_defense", "defense_counted_fouls",
                  "previous_foul_1", "previous_foul_2", "start_type", "outcome")
GAME_META_KEYS = ("game_id", "season", "game_type", "date", "home_team_id", "away_team_id", "home_tricode",
                  "away_tricode", "archive_sha256")


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return a == b


def build_game(actions, game_meta, selected_rows, team_states):
    """Snapshot one included game: (state_rows, target_rows, player_tallies, team_tallies, game_tallies).

    `game_meta` is a `foul_cohort.load_metadata` entry; `selected_rows` the game's cohort rows;
    `team_states` its `{possession_number: team_foul_state}`. Every check fails closed (StateError).
    """
    missing = [k for k in GAME_META_KEYS if game_meta.get(k) in (None, "")]
    if missing:
        raise StateError(f"game metadata incomplete: {missing}")
    gid = game_meta["game_id"]
    home, away = game_meta["home_team_id"], game_meta["away_team_id"]
    result = foul_parser.reconstruct_game(PARSER, actions, gid, {"home": game_meta["home_tricode"],
                                                                 "away": game_meta["away_tricode"]},
                                          game_meta["archive_sha256"])
    if (result.home_team_id, result.away_team_id) != (home, away):
        raise StateError("source team ids differ from metadata team ids")
    rows = features.build_rows(result, {k: game_meta[k] for k in ("game_id", "date", "season", "game_type")})
    selected = sorted(selected_rows, key=lambda r: r["possession_number"])
    if [r["possession_number"] for r in selected] != [r["possession_number"] for r in rows]:
        raise StateError("selected rows do not align one-to-one with the reconstructed possessions")
    row_mismatches = sum(not all(_same(row[k], sel.get(k)) for k in ROW_CHECK_KEYS) for row, sel in zip(rows, selected))
    if row_mismatches:
        raise StateError(f"{row_mismatches} rebuilt rows differ from the selected cohort rows")
    if set(team_states) != {r["possession_number"] for r in rows}:
        raise StateError("team-foul states do not cover exactly the selected rows")
    if any(p.foul_indicator is None or p.audit_flags or not p.complete for p in result.possessions):
        raise StateError("included game has an uncertain, flagged or incomplete possession")
    position = {e.action_number: i for i, e in enumerate(result.events)}
    if len(position) != len(result.events):
        raise StateError("duplicate action numbers in the event order")
    anchors = []
    for p in result.possessions:
        if p.start_action_number not in position:
            raise StateError(f"start event of possession {p.possession_number} missing from the event order")
        anchors.append(Anchor(p.possession_number, position[p.start_action_number], p.period,
                              p.offense_team_id, p.defense_team_id))
    counted = {n for p in result.possessions for n in p.counted_foul_action_numbers}
    states = snapshot_pass(result.events, anchors, counted, home, away)

    # Cross-checks against the cohort (counts of mismatches only; never outcomes).
    checks = Counter()
    for state, row in zip(states, rows):
        expected = team_states[row["possession_number"]]
        checks["clock"] += state["clock"] != row["clock"]
        checks["period"] += state["period"] != row["period"]
        checks["score"] += not _same(None if state["offense_margin"] is None else -state["offense_margin"],
                                     row["score_difference"])
        checks["sides"] += (state["offense_team_id"], state["defense_team_id"]) != (
            row["offense_team_id"], row["defense_team_id"])
        for field in ("defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty"):
            checks["team_fouls"] += not _same(state[field], expected[field])
        checks["defense_counted_fouls"] += not _same(state["defense_team_fouls"], row["defense_counted_fouls"])
        checks["lag_1"] += not _same(state["lag_1"], row["previous_foul_1"])
        checks["lag_2"] += not _same(state["lag_2"], row["previous_foul_2"])
    bad = {k: v for k, v in checks.items() if v}
    if bad:
        raise StateError(f"snapshot disagrees with the cohort rows/states: {dict(sorted(bad.items()))}")

    events = {e.action_number: e for e in result.events}
    raws = {}

    def raw_of(n):
        if n not in raws:
            raws[n] = json.loads(events[n].raw_json)
        return raws[n]

    meta = {k: game_meta[k] for k in ("season", "game_type", "date")}
    targets, target_mismatches = [], Counter()
    for p, row in zip(result.possessions, rows):
        labels = [foul_label(events[n], raw_of(n)) for n in p.counted_foul_action_numbers]
        n_counted = len(labels)
        y_any = int(n_counted > 0)
        target_mismatches["y_any"] += y_any != row["outcome"]
        target_mismatches["n_counted"] += n_counted != team_states[p.possession_number]["counted_foul_events"]
        targets.append({"game_id": gid, "possession_number": p.possession_number, **meta, "y_any": y_any,
                        "y_shooting": int("shooting" in labels), "y_nonshooting": int("nonshooting" in labels),
                        "n_counted": n_counted,
                        "fouler_ids": [_person(raw_of(n).get("personId")) for n in p.counted_foul_action_numbers],
                        "drawer_ids": [_person(raw_of(n).get("foulDrawnPersonId"))
                                       for n in p.counted_foul_action_numbers]})
    bad = {k: v for k, v in target_mismatches.items() if v}
    if bad:
        raise StateError(f"targets disagree with the cohort: mismatching rows {dict(sorted(bad.items()))}")

    state_rows = []
    for state in states:
        state_rows.append({"game_id": gid, **meta, **{k: v for k, v in state.items() if not k.startswith("_")}})

    retro = retrospective_lineups(result.events, anchors, home, away)
    window = window_lineup_audit(result.events, anchors,
                                 [{a.defense_team_id: st["def_players"], a.offense_team_id: st["off_players"]}
                                  for a, st in zip(anchors, states)], home, away)
    players = defaultdict(Counter)
    player_team = {}
    team_tally = {t: Counter() for t in (home, away)}
    audit = Counter()
    for p, anchor, state, lineup, target in zip(result.possessions, anchors, states, retro, targets):
        off, de = p.offense_team_id, p.defense_team_id
        team_tally[de]["def_poss"] += 1
        team_tally[off]["off_poss"] += 1
        team_tally[de]["fouls_committed"] += target["n_counted"]
        team_tally[off]["fouls_drawn"] += target["n_counted"]
        for kind, def_set, off_set in (("prefix", state["def_players"], state["off_players"]),
                                       ("retro", lineup[de], lineup[off])):
            for n, fouler, drawer in zip(p.counted_foul_action_numbers, target["fouler_ids"], target["drawer_ids"]):
                if def_set is not None and fouler is not None:
                    audit[f"audit_{kind}_def_known_fouls"] += 1
                    if fouler in def_set:
                        audit[f"audit_{kind}_fouler_in_def"] += 1
                    else:
                        audit[f"audit_{kind}_fouler_subbed_in"] += subbed_in_between(
                            result.events, anchor.index, position[n], fouler, raw_of)
                if off_set is not None and drawer is not None:
                    audit[f"audit_{kind}_off_known_fouls"] += 1
                    if drawer in off_set:
                        audit[f"audit_{kind}_drawer_in_off"] += 1
                    else:
                        audit[f"audit_{kind}_drawer_subbed_in"] += subbed_in_between(
                            result.events, anchor.index, position[n], drawer, raw_of)
        def_set, off_set = lineup[de], lineup[off]
        for person in def_set or ():
            players[person]["def_poss"] += 1
            player_team[person] = de
        for person in off_set or ():
            players[person]["off_poss"] += 1
            player_team[person] = off
        counted_here = set(p.counted_foul_action_numbers)
        for n in p.event_action_numbers:
            event = events[n]
            if event.kind == "memo":
                continue
            raw = raw_of(n)
            actor = _person(raw.get("personId"))
            if n in counted_here:
                if def_set is not None and actor in def_set:
                    players[actor]["fouls_committed"] += 1
                drawer = _person(raw.get("foulDrawnPersonId"))
                if off_set is not None and drawer in off_set:
                    players[drawer]["fouls_drawn"] += 1
                continue
            if off_set is None or actor not in off_set or event.team_id != off:
                continue
            stats = players[actor]
            if event.kind in {"2pt", "3pt"}:
                stats["fga"] += 1
                stats["fg3a"] += event.kind == "3pt"
                distance = raw.get("shotDistance")
                try:
                    distance = None if distance is None else float(distance)
                except ValueError:
                    distance = None
                if distance is not None and math.isfinite(distance):
                    stats["fga_distance_known"] += 1
                    stats["fga_rim"] += distance <= RIM_FEET
            elif event.kind == "freethrow" and not _is_technical_ft(event):
                stats["fta"] += 1
                stats["ftm"] += event.shot_result == "made"
            elif event.kind == "rebound" and event.classification != "administrative":
                stats["oreb"] += event.subtype == "offensive"
                stats["dreb"] += event.subtype == "defensive"
            elif event.kind == "turnover":
                stats["tov"] += 1
    if set(players) != set(player_team):
        raise StateError("player tally without a known-lineup possession")
    player_rows = [{"game_id": gid, **meta, "person_id": person, "team_id": player_team[person],
                    "def_poss": stats.get("def_poss", 0), "off_poss": stats.get("off_poss", 0),
                    **{k: stats.get(k, 0) for k in PLAYER_STATS}}
                   for person, stats in sorted(players.items())]
    team_rows = [{"game_id": gid, **meta, "team_id": team, "home": int(team == home),
                  **{k: team_tally[team].get(k, 0) for k in ("def_poss", "off_poss", "fouls_committed", "fouls_drawn")}}
                 for team in (home, away)]
    game_row = {"game_id": gid, **meta, "home_team_id": home, "away_team_id": away, "possessions": len(rows),
                "counted_fouls": sum(t["n_counted"] for t in targets),
                "home_counted_fouls": team_tally[home]["fouls_committed"],
                "away_counted_fouls": team_tally[away]["fouls_committed"],
                **{k: audit.get(k, 0) for k in AUDIT_COLUMNS}, **{k: window.get(k, 0) for k in WINDOW_AUDIT_COLUMNS}}
    return state_rows, targets, player_rows, team_rows, [game_row]


# ----------------------------------------------------------------------------- frames

def state_frame(rows) -> pd.DataFrame:
    """The state table with fixed columns and dtypes (numeric features float64, NaN = missing)."""
    rows = list(rows)
    if any(set(row) != set(STATE_COLUMNS) for row in rows):
        raise StateError("state row keys differ from STATE_COLUMNS")
    frame = pd.DataFrame(rows, columns=list(STATE_COLUMNS))
    for column in STATE_COLUMNS:
        if column in OBJECT_COLUMNS or column in ("game_id", "season", "game_type", "date"):
            frame[column] = frame[column].astype(object)
        elif column in CATEGORICAL_COLUMNS:
            if not frame[column].isin(PREV_END).all():
                raise StateError("prev_end outside its declared categories")
            frame[column] = pd.Categorical(frame[column], categories=list(PREV_END))
        elif column in INTEGER_COLUMNS:
            frame[column] = frame[column].astype("int64")
        else:
            frame[column] = pd.to_numeric(frame[column].astype(object).where(frame[column].notna(), np.nan),
                                          errors="raise").astype("float64")
    assert_state_columns(frame.columns)
    return frame


def target_frame(rows) -> pd.DataFrame:
    frame = pd.DataFrame(list(rows), columns=list(TARGET_TABLE_COLUMNS))
    for column in ("possession_number", "y_any", "y_shooting", "y_nonshooting", "n_counted"):
        frame[column] = frame[column].astype("int64")
    return frame


def tally_frame(rows, columns) -> pd.DataFrame:
    frame = pd.DataFrame(list(rows), columns=list(columns))
    for column in columns:
        if column not in ("game_id", "season", "game_type", "date"):
            frame[column] = frame[column].astype("int64")
    return frame


def assert_state_columns(columns) -> None:
    """The state table holds exactly `STATE_COLUMNS`: no target, foul identity or current count."""
    columns = [str(c) for c in columns]
    bad = sorted(set(columns) & STATE_FORBIDDEN)
    if bad:
        raise StateError(f"state table carries outcome columns: {bad}")
    foul_guard.assert_no_forbidden_predictors(columns)
    if tuple(columns) != STATE_COLUMNS:
        raise StateError("state table columns differ from STATE_COLUMNS")


# ----------------------------------------------------------------------------- per archive

_GAME_ID = re.compile(r'"game_id": "([0-9]+)"')


def _read_selected(cohort: Path, archive: str, wanted: set) -> dict:
    """Selected rows of the wanted games of one archive, grouped by game."""
    tag = json.dumps({"archive": archive})[1:-1]
    out = defaultdict(list)
    # Full rows (targets included) only through foul_lock's registered-builder reader (foul_guard refuses the file).
    with foul_lock.open_cohort_file_for_build(cohort / "rows.selected.jsonl") as stream:
        for line in stream:
            if tag not in line:
                continue
            row = json.loads(line)
            if row["archive"] == archive and row["game_id"] in wanted:
                out[row["game_id"]].append(row)
    return out


def _read_states(cohort: Path, wanted: set) -> dict:
    out = defaultdict(dict)
    with foul_lock.open_cohort_file_for_build(cohort / "team_foul_states.jsonl") as stream:
        for line in stream:
            match = _GAME_ID.search(line)
            if match is None or match[1] not in wanted:
                continue
            state = json.loads(line)
            if state["possession_number"] in out[state["game_id"]]:
                raise StateError("duplicate team-foul state")
            out[state["game_id"]][state["possession_number"]] = state
    return out


def process_archive(archive, path, size, sha256, games, cohort) -> dict:
    """Snapshot every included game of one verified archive; return its frames and counts (writes nothing).

    The frames (``PART_NAMES``) go back to the parent process, which stores them only through
    ``foul_lock``; no per-archive file holding targets or tallies is ever written.
    """
    cohort = Path(cohort)
    wanted = set(games)
    selected, states = _read_selected(cohort, archive, wanted), _read_states(cohort, wanted)
    outputs = ([], [], [], [], [])
    failures, seen = {}, set()
    with reconcile.verified_snapshot(Path(path), size, sha256) as snapshot:
        for gid, actions, _rows, _member in reconcile.archive_games(snapshot):
            if gid not in wanted:
                continue
            if gid in seen:
                raise StateError(f"duplicate game in archive: {gid}")
            seen.add(gid)
            try:
                built = build_game(actions, games[gid], selected.get(gid, []), states.get(gid, {}))
            except (StateError, ValueError, KeyError, TypeError) as exc:
                failures[gid] = f"{type(exc).__name__}: {exc}"
                continue
            for bucket, rows in zip(outputs, built):
                bucket.extend(rows)
    for gid in sorted(wanted - seen):
        failures[gid] = "included game missing from the archive"
    frames = (state_frame(outputs[0]), target_frame(outputs[1]), tally_frame(outputs[2], PLAYER_COLUMNS),
              tally_frame(outputs[3], TEAM_COLUMNS), tally_frame(outputs[4], GAME_COLUMNS))
    return {"archive": archive, "games": len(seen) - len(set(failures) & seen), "failures": failures,
            "rows": len(outputs[0]), "frames": dict(zip(PART_NAMES, frames))}


# Frames a worker returns (in memory only), and the locked tables the run writes (targets apart).
PART_NAMES = ("state", "targets", "player_game", "team_game", "game")
LOCKED_TABLES = ("state", "player_game", "team_game", "game")
SORT_KEYS = {"state": ["possession_number"], "targets": ["possession_number"], "player_game": ["person_id"],
             "team_game": ["team_id"], "game": []}
TARGETS_MANIFEST = f"{foul_lock.TARGET_SUBDIR}/{foul_lock.MANIFEST}"
TABLE_MANIFESTS = {t: f"{foul_lock.LOCKED_SUBDIR}/{t}/{foul_lock.MANIFEST}" for t in LOCKED_TABLES}


# ----------------------------------------------------------------------------- run

def module_hashes() -> dict:
    here = Path(__file__).parent
    return {name: file_digest(here / f"{name}.py")[1] for name in MODULES}


def _included_games(ledger_path: Path) -> dict:
    raw = ledger_path.read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")), strict=True)
    out = {}
    for row in reader:
        if row["status"] == "included":
            if row["game_id"] in out:
                raise StateError("duplicate game in the cohort ledger")
            out[row["game_id"]] = row
    if not out:
        raise StateError("cohort ledger includes no games")
    return out


def verify_cohort(cohort: Path, metadata: Path) -> dict:
    """Refuse a cohort that is not a complete v8 run on these bytes; return its receipt."""
    from whistle_research import foul_stage1  # receipt/module provenance check of Stage 1
    receipt = json.loads((cohort / "receipt.json").read_text(encoding="utf-8"))
    if receipt.get("ok") is not True:
        raise StateError("cohort receipt is not ok")
    if receipt.get("parser_version") != PARSER:
        raise StateError(f"cohort parser is {receipt.get('parser_version')}, not {PARSER}")
    try:
        foul_stage1.check_cohort_parser(receipt)
    except foul_stage1.Stage1Error as exc:
        raise StateError(str(exc)) from None
    for name, key in (("rows.selected.jsonl", "rows_selected_file_sha256"),
                      ("team_foul_states.jsonl", "team_foul_states_file_sha256")):
        if foul_lock.cohort_file_sha256(cohort / name) != receipt.get(key):  # hash only (foul_guard refuses opens)
            raise StateError(f"{name} differs from the cohort receipt")
    if file_digest(cohort / "cohort_ledger.csv")[1] != receipt.get("ledger_file_sha256"):
        raise StateError("cohort_ledger.csv differs from the cohort receipt")
    if file_digest(metadata)[1] != receipt.get("metadata_sha256"):
        raise StateError("metadata differs from the metadata the cohort was built from")
    return receipt


def _rate(numerator, denominator):
    return None if not denominator else round(numerator / denominator, 6)


# Columns whose missingness is itself a function of a recorded outcome (recent_foul is missing at the
# second possession only when the first had no counted foul); never reported for any season.
MISSINGNESS_NOT_REPORTED = ("recent_foul",)


def coverage(state: pd.DataFrame) -> list[dict]:
    """Per season x game type: games, possessions, lineup coverage and feature missingness (no outcomes)."""
    out = []
    numeric = [c for c in STATE_COLUMNS if c not in META_COLUMNS and c not in OBJECT_COLUMNS
               and c not in MISSINGNESS_NOT_REPORTED]
    for (season, game_type), part in state.groupby(["season", "game_type"], sort=True, observed=True):
        out.append({"season": season, "game_type": game_type, "games": int(part["game_id"].nunique()),
                    "possessions": len(part),
                    "missing_rate": {c: round(float(part[c].isna().mean()), 6) for c in numeric},
                    "def_lineup_known_rate": round(float(part["def_lineup_known"].mean()), 6),
                    "off_lineup_known_rate": round(float(part["off_lineup_known"].mean()), 6),
                    "lineup_known_rate": round(float(part["lineup_known"].mean()), 6)})
    return out


def lineup_audit(games: pd.DataFrame, players: pd.DataFrame, state: pd.DataFrame) -> list[dict]:
    """Agreement rates and possession counts only (never foul counts).

    Evidence (prefix lineups, built from events before the start only): fouler/drawer of counted fouls in
    the start lineups, with misses explained by a substitution-in during the possession; and the full-lineup
    window check (``window_lineup_audit``). The retrospective fouler/drawer rates are a consistency check
    that holds by construction (the foul is evidence the retrospective lineup is built from), recorded under
    ``retro_consistency_*`` and never reported as evidence.
    """
    out = []
    for (season, game_type), part in games.groupby(["season", "game_type"], sort=True):
        entry = {"season": season, "game_type": game_type}
        for kind, label in (("prefix", "prefix"), ("retro", "retro_consistency")):
            entry[f"{label}_fouler_in_def_lineup_rate"] = _rate(int(part[f"audit_{kind}_fouler_in_def"].sum()),
                                                                int(part[f"audit_{kind}_def_known_fouls"].sum()))
            entry[f"{label}_drawer_in_off_lineup_rate"] = _rate(int(part[f"audit_{kind}_drawer_in_off"].sum()),
                                                                int(part[f"audit_{kind}_off_known_fouls"].sum()))
            # Misses explained by a substitution-in during the possession count as consistent here.
            entry[f"{label}_fouler_in_def_lineup_or_subbed_in_rate"] = _rate(
                int(part[f"audit_{kind}_fouler_in_def"].sum() + part[f"audit_{kind}_fouler_subbed_in"].sum()),
                int(part[f"audit_{kind}_def_known_fouls"].sum()))
            entry[f"{label}_drawer_in_off_lineup_or_subbed_in_rate"] = _rate(
                int(part[f"audit_{kind}_drawer_in_off"].sum() + part[f"audit_{kind}_drawer_subbed_in"].sum()),
                int(part[f"audit_{kind}_off_known_fouls"].sum()))
        sides = int(part["audit_window_sides"].sum())
        entry["prefix_window_sides_checked"] = sides
        entry["prefix_window_check_agreement_rate"] = _rate(int(part["audit_window_checks_agree"].sum()),
                                                            int(part["audit_window_checks"].sum()))
        entry["prefix_window_side_consistent_rate"] = _rate(int(part["audit_window_sides_consistent"].sum()), sides)
        entry["prefix_window_members_confirmed_rate"] = _rate(int(part["audit_window_members_confirmed"].sum()),
                                                              5 * sides)
        tallies = players[(players["season"] == season) & (players["game_type"] == game_type)]
        possessions = int(state[(state["season"] == season) & (state["game_type"] == game_type)].shape[0])
        # Retrospective coverage: player-possessions in known lineups per side, over 5 per possession.
        entry["retro_def_lineup_known_rate"] = _rate(int(tallies["def_poss"].sum()), 5 * possessions)
        entry["retro_off_lineup_known_rate"] = _rate(int(tallies["off_poss"].sum()), 5 * possessions)
        out.append(entry)
    return out


def run(cohort: Path, metadata: Path, output: Path, root: Path = Path("."), workers: int = 12) -> dict:
    cohort, metadata, output, root = Path(cohort), Path(metadata), Path(output), Path(root)
    if output.exists():
        raise FileExistsError("output already exists; choose a new directory")
    if type(workers) is not int or workers < 1:
        raise StateError("workers must be a positive integer")
    foul_parser.verify_base()
    receipt_in = verify_cohort(cohort, metadata)
    included = _included_games(cohort / "cohort_ledger.csv")
    meta, metadata_sha = foul_cohort.load_metadata(metadata)
    if not set(included) <= set(meta):
        raise StateError("included games missing from the metadata")
    by_archive = defaultdict(dict)
    for gid, row in included.items():
        if meta[gid]["archive"] != row["archive"] or meta[gid]["season"] != row["season"]:
            raise StateError(f"ledger and metadata disagree for {gid}")
        by_archive[row["archive"]][gid] = meta[gid]
    archives = sorted(by_archive, key=lambda a: (foul_archives.ARCHIVES[a]["season"],
                                                 foul_archives.ARCHIVES[a]["game_type"]))
    verified = {name: foul_cohort.verify_archive(name, root) for name in archives}
    for name, v in verified.items():
        if receipt_in["archives"].get(name, {}).get("sha256") != v["sha256"]:
            raise StateError(f"archive {name} differs from the cohort receipt")
    modules_before = module_hashes()
    output.mkdir(parents=True, exist_ok=False)
    # Largest archives first so the pool finishes evenly.
    order = sorted(archives, key=lambda a: -len(by_archive[a]))
    with ProcessPoolExecutor(max_workers=min(workers, len(order)), initializer=foul_guard.install) as pool:
        jobs = {name: pool.submit(functools.partial(foul_guard.call_guarded, process_archive), name,
                                  str(verified[name]["path"]), verified[name]["bytes"], verified[name]["sha256"],
                                  by_archive[name], str(cohort)) for name in order}
        results = {name: job.result() for name, job in jobs.items()}
    frames = {}
    for name in PART_NAMES:
        frame = pd.concat([results[a]["frames"][name] for a in archives], ignore_index=True)
        frames[name] = frame.sort_values(["date", "game_id", *SORT_KEYS[name]], kind="mergesort").reset_index(
            drop=True)
    results = [{k: v for k, v in results[a].items() if k != "frames"} for a in order]
    state, targets = frames["state"], frames["targets"]
    if "prev_end" in state:
        state["prev_end"] = pd.Categorical(state["prev_end"], categories=list(PREV_END))
    assert_state_columns(state.columns)
    failures = [{"game_id": gid, "error": err} for r in results for gid, err in sorted(r["failures"].items())]
    key_state = list(zip(state["game_id"], state["possession_number"]))
    if key_state != list(zip(targets["game_id"], targets["possession_number"])) or len(set(key_state)) != len(key_state):
        failures.append({"error": "state and target keys differ or repeat"})
    done = set(state["game_id"])
    expected_rows = sum(int(included[g]["n_possessions_reconstructed"]) for g in done)
    if len(state) != expected_rows:
        failures.append({"error": "state rows differ from the ledger possession counts"})
    if not failures and len(state) != receipt_in["rows_selected"]:
        failures.append({"error": "state rows differ from the cohort's selected rows"})
    for name in LOCKED_TABLES:
        foul_lock.write_locked_frame(frames[name], output, name)
    target_manifest = foul_lock.write_targets(targets.loc[:, list(TARGET_TABLE_COLUMNS)], output)
    modules_after = module_hashes()
    if modules_after != modules_before:
        failures.append({"error": "implementation changed during the run"})
    receipt = {
        "schema_version": STATE_VERSION, "study": foul_archives.STUDY, "parser_version": PARSER,
        "module_sha256": modules_before,
        "inputs": {"cohort_receipt_sha256": file_digest(cohort / "receipt.json")[1],
                   "cohort_schema_version": receipt_in["schema_version"],
                   "rows_selected_file_sha256": receipt_in["rows_selected_file_sha256"],
                   "team_foul_states_file_sha256": receipt_in["team_foul_states_file_sha256"],
                   "ledger_file_sha256": receipt_in["ledger_file_sha256"], "metadata_sha256": metadata_sha,
                   "archives": {n: {"sha256": v["sha256"], "bytes": v["bytes"]} for n, v in verified.items()}},
        # Manifests bind every per-season file's sha256 (no file sizes).
        "outputs": {name: file_digest(output / name)[1] for name in (*TABLE_MANIFESTS.values(), TARGETS_MANIFEST)},
        # No file size: pickled foul-identity lists make it grow with the season's foul count.
        "targets": {season: {k: info[k] for k in ("file", "sha256", "rows")}
                    for season, info in sorted(target_manifest["files"].items())},
        "games_included": len(included), "games_built": len(done), "rows": len(state),
        "coverage": coverage(state),
        "lineup_audit": lineup_audit(frames["game"], frames["player_game"], state),
        "feature_groups": {k: list(v) for k, v in FEATURE_GROUPS.items()},
        "meta_columns": list(META_COLUMNS), "target_columns": list(TARGET_COLUMNS),
        "column_notes": COLUMN_NOTES,
        "definitions": {"endgame_seconds": ENDGAME_SECONDS, "late_close_seconds": LATE_CLOSE_SECONDS,
                        "late_close_margin": LATE_CLOSE_MARGIN, "foul_up_3_seconds": FOUL_UP_3_SECONDS,
                        "seconds_per_possession": SECONDS_PER_POSSESSION,
                        "seconds_per_own_possession": SECONDS_PER_OWN_POSSESSION,
                        "points_per_possession": POINTS_PER_POSSESSION, "foul_out": FOUL_OUT,
                        "trouble": {str(k): v for k, v in TROUBLE.items()} | {"4+": TROUBLE_LATE},
                        "rim_feet": RIM_FEET, "n_lags": N_LAGS,
                        "nonshooting_descriptors": sorted(NONSHOOTING_DESCRIPTORS)},
        "environment": {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__},
        "failures": failures, "ok": not failures,
        "limitations": "Recorded calls from final play-by-play. Prefix lineups are unknown until every player "
                       "on the floor has been recorded in the period; team-foul and bonus states are "
                       "reconstructions, not official live flags.",
    }
    with (output / "receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return receipt


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cohort", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root for archive manifests")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args(argv)
    receipt = run(args.cohort, args.metadata, args.output, args.root, args.workers)
    # Counts and coverage only; never outcomes or foul counts.
    print(json.dumps({"ok": receipt["ok"], "games_included": receipt["games_included"],
                      "games_built": receipt["games_built"], "rows": receipt["rows"],
                      "failures": len(receipt["failures"]),
                      "lineup_known_rate": {f"{c['season']}|{c['game_type']}": c["lineup_known_rate"]
                                            for c in receipt["coverage"]}}, sort_keys=True))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
