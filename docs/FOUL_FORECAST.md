# Foul forecast: `foul-predictor-v2` and the page that runs it

Version `foul-predictor-v2`, 2026-12-23. Page: `forecast/`. Code: `research/foul_simulator_2026_12_23/`.

The page gives the chance that a counted defensive foul is called on the possession about to start, for a game being
played now, a moment the visitor builds, or a past game. It runs entirely in the browser.

This document fixes the model, the way it was chosen, the one scoring on the two seasons that v1 was scored on, and what
will be done with 2026-27. It was committed and pushed before that scoring. `foul-predictor-v1`, its bar, its decision
(`real_but_below_bar`) and its frozen files are unchanged. v2 is a separate model with a separate purpose: to be the best
forecast a web page can run.

## 1. What is forecast

- **Target:** at least one counted defensive foul on the possession, exactly as in v1 (`docs/FOUL_PREDICTOR_SPEC.md`).
  Offensive fouls, technicals and double fouls do not count.
- **Second number:** given a foul, the chance that one is a shooting foul. The page shows the product.
- **Shares:** given a foul, how likely each defender is to commit it and each attacker to draw it.
- It forecasts recorded calls. It makes no statement about whether a call was right, about intent, or about cause.

## 2. Inputs

46 inputs, all known when the possession starts:

- **45 context inputs of v1**, unchanged in definition except one: clock, score, team fouls and bonus, how the last
  possession ended, foul trouble, fouls so far, rest, playoffs and rule era.
- **One matchup input**, `matchup_effect`, in place of v1's 20 player, lineup, team and referee-crew inputs.

**The recoded ending.** v1 called a turnover live only when the feed named a stealer. When a foul follows a bad pass or a
lost ball at once, the feed often names none, so the label "dead-ball turnover" hinted at a foul that had not happened
yet. In v2 a bad pass or lost ball that stays in bounds is always a live turnover. This changes 583 of 627,964
development possessions, 79% of which had a foul. They stay in training, because they are real possessions with real fouls. v1
holds the hint only in diluted form; Section 7 gives the check of the published study.

**The matchup effect.** One ridge regression explains whether a possession had a foul from its context, its five
defenders, five attackers, two teams and three officials. It uses every reconstructable game, including those the
study's quality filter leaves out, with older possessions counting less (half-life 365 days). Penalties are 3,000
possessions for players and teams and 10,000 for officials. An attacker is pulled toward half of their own rate of drawing
fouls, everyone else toward zero. The input is the sum of the effects that apply. Someone with no history counts as
average. An unknown lineup counts as the team's usual one.

**Ratings are frozen before each season.** The study refreshes ratings every day. The page cannot, because no 2026-27 game
may be read (Section 6), so its ratings stop at the last archived game. The trees are therefore trained on possessions as
the page would have seen them (`forecast_model.page_view`), which teaches them how far to trust an old rating:

- Ratings are solved as of each season's first day, from earlier seasons only. The first season has no earlier one and keeps
  daily ratings. The page's own ratings are solved the same way, as of 2026-10-20 (the third Tuesday of October; the last five
  openers fell on October 18 to 24, and no 2026-27 schedule was read).
- The study leaves a lineup unknown until the plays prove it (25% of possessions). A live feed shows who is on the floor, so those
  lineups, and the personal fouls of the players in them, are filled in from the reconstructed game. 0.07% stay unknown.

## 3. Model

- Four LightGBM boosters averaged in log-odds: 250 rounds, learning rate 0.03, 31 leaves, at least 100 possessions per
  leaf, half the columns and 70% of the rows per tree (`learner.py`).
- The forecast can only rise with the matchup effect (a monotone constraint).
- The shooting-foul head uses the same inputs, 100 rounds and two boosters, on possessions with a foul.
- The shares are two conditional logits on each player's shrunk foul rate and personal fouls so far, fitted on
  2021-22 to 2023-24 (`shares.py`).
- `export_page.py` writes the trees exactly; `check_engine.py` compares the browser engine with LightGBM and with the
  study's own table, input by input.

**Reasons shown on the page.** Contributions are exact tree Shapley values, scaled from log-odds to percentage points so that they add up
to the forecast minus the average. The matchup's contribution is split between attackers, defenders, teams and officials
by how far each part is from its average. These are descriptions of the model, not causes of fouls. The effect of any single
official is small and uncertain, so the page names the crew but shows only one number for all three.

## 4. How it was chosen

Everything was chosen on 2020-21 to 2023-24, training on earlier seasons and scoring the next one. Selection used
2022-23 and 2023-24. Gains measured on the seasons used for choosing are somewhat optimistic.

Skill on the next season, with the final learner (four seeds):

| Model and training | Used with | 2022-23 | 2023-24 |
| --- | --- | --- | --- |
| v1 as published (own settings, one seed) | daily ratings | 0.0169 | 0.0204 |
| v1 inputs (recoded ending), trained on daily ratings | as the page runs | 0.0177 | 0.0195 |
| v2 inputs, trained on daily ratings | as the page runs | 0.0189 | 0.0206 |
| v2 inputs, trained on frozen ratings only | as the page runs | 0.0193 | 0.0211 |
| **v2: trained on the page's view** | **as the page runs** | **0.0193** | **0.0213** |
| v2: trained on the page's view | daily ratings, the study's rows | 0.0196 | 0.0219 |

As the page runs, v2's log loss is lower than that of v1's inputs with the same learner by 0.00072 [0.00046, 0.00096] and
0.00079 [0.00059, 0.00099]. Part of this comes from training on the page's view, which v1's inputs did not get. With both trained
on daily ratings the gain is 0.00057 [0.00032, 0.00081] and 0.00047 [0.00027, 0.00067].

About 320 variants were tried across five lines of work, each of the first four by one agent; a second agent then tried
to break it:

| Line of work | Variants | Kept | Dropped |
| --- | --- | --- | --- |
| Players, teams, crews (`players.py`) | about 175 | the matchup effect, as one sum | recency versions of v1's rates, interactions, styles, separate shooting effects |
| Event history (`event_history.py`) | 28 | the recoded ending | 84 features on whistles, stoppages, last trips, runs and in-game rates: no gain once the missing-stealer hint is removed |
| League level and drift (`level_drift.py`) | 34 | nothing | an online correction for the level, teams and officials gains 0.0010 in skill on v1, but only if refreshed about weekly; frozen for a season it can hurt |
| Learner (`learner.py`) | 68 | bagging, 250 rounds, four seeds | other sizes, season weights, blends, separate late-game models |
| Page view (`regime.py`) | about 15 | training on the page's view, half-life 365 days | half-life 1,000 days: skill higher by less than 0.0002, too little to matter; not tried with the final training |

## 5. The one scoring on 2024-25 and 2025-26

`score_test.py` runs once, from a pushed commit that holds this document and the code, and refuses to run again. Both
seasons were scored by v1 and have earlier exposure (`docs/EXPOSURE_INVENTORY.md`), so this is a retrospective,
descriptive check. **No choice depends on it:** the page ships v2 whatever the result. The skill and the ten groups go on the
page; everything else, including the comparison with v1 and the shooting fouls, goes in Section 8, whatever it shows.

- **As the study runs** (`study`): fitted once on the page's view of 2020-21 to 2023-24 (Section 2), then scored on the
  study's own rows, with ratings refreshed daily and lineups unknown where the study leaves them unknown. Compared with v1's
  stored `p_main` for the same possessions.
- **As the page runs** (`page`): fitted on the page's view of every earlier season, then scored on the page's view of the
  season: ratings frozen before it, lineups and personal fouls as a live feed shows them. This is the record shown on the page.
- **Only `study` compares the two models on equal data.** v1's stored forecasts for both seasons come from models trained on
  2020-21 to 2023-24. In `page`, v2 also has filled-in lineups and, for 2025-26, one more training season, and v1's skill
  there is computed with v2's training foul rate. When v1's skill is quoted, it is the value from `study`.
- **Reported for each season:** skill (one minus the ratio of log loss to that of always forecasting the training foul rate), AUC, observed
  and forecast foul rate, ten equal groups of forecasts against what happened, the paired log-loss difference from v1, and
  the same for shooting fouls. Intervals are 95%, from 2,000 whole-game bootstrap draws.

v1's bar and decision are not applied to v2. The tables are built and the models fitted before the run is marked as started;
from that mark on it cannot be repeated.

After the scoring, the page's model is fitted on all six archived seasons with the same settings, and its ratings run through
the last archived game. The replays on the page use the `page` model for 2025-26 and its ratings. The final model cannot be scored on any archived season; the `page` numbers are the estimate of how it does.

## 6. 2026-27

2026-27 is the only season that neither model has seen.

- **Live games on the page are display only.** A visitor's browser reads the game from ESPN when the visitor opens it.
  Nothing is collected, sent or stored. For games from 2026-10-01 on, the page shows the foul counts that the forecast
  uses as inputs. It never marks which possession had a foul and never adds up forecasts against calls. No one working on this project uses the page to compare forecasts with calls in 2026-27 games.
- **The model is fixed.** The sha256 of `forecast/data/model.json` and `forecast/data/priors.json` is recorded in Section 8.
  Neither file may be refitted or refreshed with 2026-27 games before the prospective test below. A roster refresh may change
  only names, teams, positions, jerseys and usual lineups; its new sha256 is added to Section 8 with a check that every
  rating is identical.
- **Declared test.** When 2026-27 is complete and v1's prospective scoring under its own specification has been
  recorded, the page's fixed files are scored once: no refit, no new ratings, and lineups and personal fouls filled in as in
  `page`. Rows: every possession v1 scores, regular season and playoffs together. The question is whether v2 as shipped has a
  lower log loss than v1's `p_main` (mean paired difference, 95% interval below zero, 2,000 whole-game draws, seed 20261223).
  Both skills are reported with the 2020-21 to 2023-24 foul rate as the base, without a pass mark. If v1's scoring is withheld, so
  is this one. A win would not say why: v2 trains on two more seasons and is given lineups that v1 leaves unknown. This adds
  to v1's prospective test and changes nothing in it.
- **Timing.** Games from October to 2026-12-23 were played before v2 was fixed. No one here had read them. The same numbers
  are also reported for the games after that date alone.
- **Code.** The scoring code for this test is not written yet. It will be committed, with its sha256 recorded here, before
  2026-27 is archived and before v1's prospective result is read. It runs outside the checkout of v1's freeze tag and
  imports `foul_lock` from it.

## 7. Limits

- A foul on a single possession is mostly unpredictable. Skill of about 2% is real and small.
- The matchup's gain over v1's inputs is clear in both regular seasons used for choosing. In the playoffs it is not: better in one
  season, worse in the other. The players carry it. Team and official effects are too small to tell from zero.
- The page's ratings stop at the end of the archive (May 2026). Players who changed, rookies and new
  officials count as they were then, or as average.
- The archive of the 2025-26 playoffs is incomplete, and about 40% of games are left out of training by the
  study's quality filter.
- The reasons describe how the model reached its number. They do not show what causes fouls, and the page says so.
- Live lineups, fouls and possessions come from ESPN's feed. The reader matched the study's reconstruction on past games,
  but a live feed can lag or correct itself.
- **The published study.** Its sequence networks also saw the turnover event behind the recoded ending. `feed_artifact.py` re-reads v1's
  stored forecasts with and without the affected possessions. Its result is recorded here after the scoring.

## 8. Records

To be added after the scoring: its commit and results, the sha256 of the page's model and rating files, and the check of the
published study.
