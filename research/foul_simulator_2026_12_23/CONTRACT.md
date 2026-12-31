# Foul forecast: the `Situation` contract

One JSON object describes the moment a possession starts. The engine (`forecast/engine.js`), the live-game reader
(`forecast/live.js`), the replay export (`replay.cjs`), the engine check (`situations.py`) and the page all use it.
Exported features must be known before the possession's start event. The live reconstruction can change
as plays are corrected, as described below. The definitions are those of `foul_state.COLUMN_NOTES`
(`docs/FOUL_FEATURES.md`), except that `prev_end` uses the corrected rule below.

```
Situation = {
  period: 1..n (5+ = overtime),
  clock: seconds left in the period at the last event before the start event (period length at a period start),
  offense: "home" | "away",
  date: "YYYY-MM-DD",                            // optional; missing = now, after every rule change in the study
  home: Side, away: Side,
  prev_end: "made_fg" | "made_ft_last" | "missed_fg" | "missed_ft_last" | "turnover_live" | "turnover_dead" |
            "offensive_foul" | "jump_ball" | "period_start" | "other",
  after_timeout: 0 | 1,
  prev_possession_seconds: number | null,        // previous possession start clock - this one; null at a period start
  possessions_so_far: integer,                   // possessions before this one in the game
  playoff: 0 | 1, playoff_game_number: 1..7 | null,
  officials: [league official id | null, ...]    // 0 to 3 entries; empty = unknown crew
  history: [Previous, ...]                       // every earlier possession of this game, oldest first; [] if unknown
}
Side = {
  team: tricode ("BOS"), score: integer,
  team_fouls: integer,        // this period, team_fouls rules
  late_team_fouls: integer,   // of those, in the last 2:00 of the period
  counted_fouls: integer,     // counted defensive fouls committed so far this game
  players: [{ id: player key | null, name: string, pf: personal fouls }] x 5 | null (unknown lineup),
  rest_days: 1..7 | null, season_opener: 0 | 1
}
Previous = {
  offense: "home" | "away", period, clock (start, as above), counted: n, shooting: n, nonshooting: n, take: n,
  prev_end (how THAT possession started, same categories)
}
```

A player key is the league's person id, or `e` and the ESPN id for someone with no NBA history. An unknown player or
official counts as an average one, an unknown lineup as the team's usual one.

`prev_end` follows the study except for one rule (`event_history.prev_end_v2`): a bad pass or lost ball that stayed in
bounds is always `turnover_live`. The study called it live only when the feed named a stealer, and the feed often leaves
the stealer out when a foul follows at once, so the old label hinted at the coming foul.

Counted defensive fouls: personal, shooting, loose ball, flagrant, clear path, away-from-play, take and transition
take fouls by the defense. Offensive fouls, technicals and double fouls are not counted.

## Live display, 2026-12-31

The reader reconstructs a start from the plays currently available. Later corrections can change what it
reconstructs. For an open possession whose five is missing, the current box score can supply that side's
players only if no substitution on that side has been reported since the start. Personal fouls still come
from the count saved at the start. A substitution reported late can leave the two feeds out of sync.

A missing scoring play can leave a known score and an unknown start time. `uncertain_start` flags that
possession. `current_uncertain` also covers the gap before the next start is recorded. The page omits flagged
starts, suspends the live forecast during the gap and hides the game's call tally whenever the reader reports
`incomplete`. It can resume from a newly observed start. A viewer's paused selection or edit survives the gap.
If the selected start itself disappears, a notice explains that the timeline has moved to another possession.
The underlying feed rows remain available to the [archive check](LIVE_RECHECK_2026-12-31.md).

Rest days come first from the game, then from the previous six completed schedules. A season opener or a
complete search with no prior game gives seven. A gap that could conceal a more recent game leaves rest
unknown. The page names the affected team, states the model's two-day assumption and retries failed dates
while following the game. A missing crew member contributes the average official's rating.
