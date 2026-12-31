# Foul forecast: `foul-predictor-v2` and the page that runs it

Version `foul-predictor-v2`, 2026-12-23. Page: `forecast/`, served at https://foulforecast.vercel.app. Code: `research/foul_simulator_2026_12_23/`.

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
to the forecast minus the average (averaged in log-odds: 16.3%, while 16.7% of training possessions had a foul). The matchup's
contribution is split between attackers, defenders, teams and officials by how far each part is from its average. These are
descriptions of the model, not causes of fouls. The effect of any single official is small and uncertain, so the page shows
only one number for all three.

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
- **Timing.** The primary comparison includes the entire scored season. The additional comparison includes only games
  with an official metadata date strictly later than 2026-12-23, the date the page model was fixed. This does not
  assume a tip-off time for games on the cutoff date.
- **Code.** The [prospective scorer](../research/foul_simulator_2026_12_23/prospective/README.md) runs from a separate
  checkout. It imports `foul_lock` and the other study modules from the verified v1 tag. The five scoring files and the
  hash below must already be on `main` before the prospective registry first arrives. It restores the model,
  ratings, engine and tree reader from `34b404b` and verifies all four hashes. A roster update on the website
  does not change the files used for this test.

### Scoring details recorded 2026-12-31

Prospective scorer SHA-256 is `066725cd795c3520387d9ae6c18aa37b8ab0a9473f84c3846d8bafe36eee836d`.
The [file list and digest procedure](../research/foul_simulator_2026_12_23/prospective/README.md#what-is-fixed)
cover the entry point, v1 verification, input preparation, Node evaluation and comparison.

The scorer checks v1's published attempt, primary result, registered archives, feature build and saved predictions.
A withheld or failed primary result, aborted run or integrity failure prevents this comparison. If only a secondary
analysis failed, v1's verified primary result still supplies the comparison. Every scored possession must have one
prediction from each model and one target. It keeps the prefix lineup on each known side and uses the same
reconstruction as the page evaluation to fill only missing sides. This use of later lineup evidence estimates
performance with reconstructed lineups. It does not establish what a live feed showed at the time.

We use the page study's log loss for both models, clipping probabilities to [10⁻⁹, 1 − 10⁻⁹]. A separate arithmetic
check replays v1's own loss and skill with its frozen clipping rule. Order by game date, game ID and possession number.
Within each comparison start a fresh NumPy generator with seed 20261223. Draw as many games as observed, with
replacement, 2,000 times. Divide each draw's sum of paired loss differences by its possession count. The interval
uses the 2.5th and 97.5th percentiles with linear interpolation. Only an upper endpoint strictly below zero favors
v2 under the declared rule. The timing subset is descriptive. Both intervals hold the fitted models and histories fixed.

## 7. Limits

- A foul on a single possession is mostly unpredictable. Skill of about 2% is real and small.
- The matchup's gain over v1's inputs is clear in both regular seasons used for choosing. In the playoffs it is not: better in one
  season, worse in the other. The players carry it. Team and official effects are too small to tell from zero.
- The page's ratings stop at the end of the archive (May 2026). Players who changed, rookies and new
  officials count as they were then, or as average.
- The archive of the 2025-26 playoffs is incomplete, and about 40% of games are left out of training by the
  study's quality filter.
- The reasons describe how the model reached its number. They do not show what causes fouls. The page
  itself no longer carries this note (owner's decision, 2026-12-25).
- Live lineups, fouls and possessions come from ESPN's feed. The original reader matched the study's possession count
  in 128 of 130 games from 2023–24. The [December 31 recheck](../research/foul_simulator_2026_12_23/LIVE_RECHECK_2026-12-31.md)
  found 129 matches after correcting a rebound listed out of order. Score margins and team fouls matched on all 26,081
  aligned starts. The two feeds agreed on more than 99.9% of lineups when both provided a five. Officials differed in
  ten games. In nine playoff games ESPN listed four officials without marking the alternate. In one game it listed none.
  These checks use final archives. A live feed can lag or change, and the page withholds starts with missing times
  and call tallies for incomplete games.
- **The published study.** Its sequence networks also saw the turnover event behind the recoded ending. `feed_artifact.py` re-reads v1's
  stored forecasts with and without the affected possessions. Most of the fused GRU's published gain rests on them; the study's
  decision does not (Section 8).

## 8. Records

**The scoring.** Run once on 2026-12-23 from the pushed commit `a48368f`. The run was marked as started at 20:34:21 UTC, and its
result was committed as `c8cb241` (`research/foul_simulator_2026_12_23/scoring/results.json`, sha256
`ba387a6dfad54bfd8c4f04c3ce6ea7d94c75e4dd0c1cfea9dfa07ed6a3c1df03`). 838 games and 166,332 possessions of 2024-25; 746 games and
149,122 possessions of 2025-26, whose playoffs are archived only up to 2026-05-09.

| `study`, any foul | Skill [95%] | AUC | Forecast / called | Log loss minus v1 [95%] |
| --- | --- | --- | --- | --- |
| 2024-25 | 0.0196 [0.0182, 0.0211] | 0.585 | 15.5% / 16.3% | −0.00028 [−0.00050, −0.00006] |
| 2025-26 | 0.0163 [0.0147, 0.0177] | 0.577 | 15.8% / 17.2% | −0.00043 [−0.00065, −0.00018] | 

| `page`, any foul | Skill [95%] | AUC | Forecast / called | Log loss minus v1 [95%] |
| --- | --- | --- | --- | --- |
| 2024-25 | 0.0193 [0.0179, 0.0207] | 0.582 | 15.8% / 16.3% | −0.00013 [−0.00034, 0.00010] |
| 2025-26 | 0.0170 [0.0154, 0.0185] | 0.577 | 16.1% / 17.2% | −0.00073 [−0.00097, −0.00047] | 

| `study`, shooting foul | Skill [95%] | AUC | Forecast / called | Log loss minus v1 [95%] |
| --- | --- | --- | --- | --- |
| 2024-25 | 0.0094 [0.0084, 0.0105] | 0.572 | 9.3% / 9.9% | −0.00015 [−0.00032, 0.00002] |
| 2025-26 | 0.0084 [0.0072, 0.0095] | 0.566 | 9.5% / 10.3% | −0.00015 [−0.00034, 0.00004] | 

| `page`, shooting foul | Skill [95%] | AUC | Forecast / called | Log loss minus v1 [95%] |
| --- | --- | --- | --- | --- |
| 2024-25 | 0.0095 [0.0085, 0.0105] | 0.570 | 9.5% / 9.9% | −0.00018 [−0.00035, −0.00001] |
| 2025-26 | 0.0088 [0.0077, 0.0098] | 0.565 | 9.8% / 10.3% | −0.00029 [−0.00049, −0.00010] |

- On equal data (`study`), v2's log loss is lower than v1's in both seasons. v1's skill on the same possessions is 0.0190 and
  0.0153. The gain is small, and smaller than on the seasons used for choosing.
- As the page runs, the gain over v1 is clear in 2025-26, where v2 also has one more training season, and not in 2024-25.
- For shooting fouls on equal data, neither season's gain is clear.
- v2 forecasts too few fouls: 0.5 points too low in 2024-25 and 1.0 in 2025-26 as the page runs. For 2024-25 the model's only
  rows under the current rules are from February to June 2024, when 15.7% of possessions had a foul; v1 has only those for
  both seasons (paper, Section 7.4, item 8). For 2025-26 the `page` model had also learned from 2024-25 (16.3%), but 2025-26
  had more fouls than either (17.2%). No cause is claimed.
- v2's skill is still below 0.02 in both seasons.

**The page's files.** `forecast/data/model.json`, sha256
`9b50d1a44d6c8d2d8723d4c835d477b746f8fe8daa173dc0061b3c555f1b83ed`: 943,418 possessions, 2020-21 to 2025-26.
`forecast/data/priors.json`, sha256
`755e478e33be85019a44b2be2327de563caadcac6f6ade8be17c756b1f835f99`: games through 2026-05-09, solved as of 2026-10-20;
rosters read on 2026-12-23.

**The published study** (`research/foul_simulator_2026_12_23/feed_artifact.json`; after the fact, nothing refitted). The recoded
ending differs from v1's on 172 possessions of 2024-25 (85% had a foul) and 173 of 2025-26 (83%), about 0.1% of each season. The intervals use this
script's own 2,000 whole-game draws, so they can differ from the paper's in the fifth decimal; the means are the same.

| Log-loss difference | Season | All possessions | Without them |
| --- | --- | --- | --- |
| Fused GRU − features-only network | 2024-25 | −0.00184 [−0.00217, −0.00148] | −0.00058 [−0.00084, −0.00030] |
| Fused GRU − features-only network | 2025-26 | −0.00175 [−0.00210, −0.00140] | −0.00040 [−0.00067, −0.00012] |
| Fused transformer − features-only network | 2024-25 | −0.00069 [−0.00102, −0.00034] | −0.00060 [−0.00093, −0.00026] |
| Fused transformer − features-only network | 2025-26 | −0.00207 [−0.00244, −0.00170] | −0.00199 [−0.00236, −0.00162] |
| Fused GRU − main model | 2024-25 | 0.00081 [0.00036, 0.00128] | 0.00206 [0.00167, 0.00244] |
| Fused GRU − main model | 2025-26 | 0.00179 [0.00129, 0.00229] | 0.00314 [0.00269, 0.00358] |
| Fused transformer − main model | 2024-25 | 0.00196 [0.00166, 0.00228] | 0.00203 [0.00172, 0.00235] |
| Fused transformer − main model | 2025-26 | 0.00147 [0.00113, 0.00179] | 0.00155 [0.00120, 0.00187] |
| GRU on events only − reference | 2024-25 | −0.00140 [−0.00183, −0.00095] | −0.00123 [−0.00166, −0.00078] |
| GRU on events only − reference | 2025-26 | −0.00200 [−0.00247, −0.00153] | −0.00182 [−0.00228, −0.00134] |
| Transformer on events only − reference | 2024-25 | −0.00150 [−0.00199, −0.00103] | −0.00137 [−0.00187, −0.00090] |
| Transformer on events only − reference | 2025-26 | −0.00124 [−0.00170, −0.00074] | −0.00111 [−0.00157, −0.00061] |
| Main model − reference | 2024-25 | −0.00566 [−0.00618, −0.00514] | −0.00575 [−0.00627, −0.00523] |
| Main model − reference | 2025-26 | −0.00505 [−0.00561, −0.00447] | −0.00515 [−0.00570, −0.00458] |
| Main model without the start of the possession − main model | 2024-25 | 0.00048 [0.00033, 0.00062] | 0.00050 [0.00034, 0.00064] |
| Main model without the start of the possession − main model | 2025-26 | 0.00027 [0.00010, 0.00044] | 0.00028 [0.00011, 0.00044] |

- **The fused GRU.** 69% and 77% of its gain over the features-only network comes from these possessions. Without them the gain
  is still above zero but small, and the GRU no longer has the higher ROC AUC in 2024-25 (0.5804 against the main model's 0.5814) or
  the higher PR AUC in either season (0.2170 against 0.2218; 0.2222 against 0.2278).
- **The fused transformer** barely changes.
- **The main model and the decision** do not rest on them: its gain over the reference is slightly larger without them, and so is
  the contribution of how the possession started.
- The paper (`docs/paper/FOUL_PAPER.md`, Section 6.6) and the results file now say this.
