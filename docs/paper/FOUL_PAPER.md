# What Predicts a Called Foul? Possession-Start Prediction of NBA Defensive Fouls from Play-by-Play Data

Ryan Kalfus

**Draft, revised 2026-12-14 UTC (2026-12-13 US Eastern); correction in Section 6.6 added 2026-12-23.** Study `foul-predictor-v1` (plan: `docs/FOUL_PREDICTOR_PLAN.pdf`). The binding text is
the pre-registration `docs/FOUL_PREDICTOR_SPEC.md` as amended by `foul-predictor-v1.1` (`spec_sha256` `520b5efd…726cd`;
first pushed as `foul-predictor-v1` on 2026-12-11 with `cf3a680e…7819`) and the feature contract
`docs/FOUL_FEATURES.md`. The Data and Methods sections follow them and the frozen Stage 4 code (`foul_model`,
`foul_seqmodel`, `foul_eval`, `foul_analysis`, `foul_runner`, `foul_freeze`, the replay script); wherever they differ,
the specification governs.

**Status: frozen, scored once, decided.**
- **Freeze.** The freeze commit `2fd449d` (freeze manifest
  `research/foul_predictors_2026_12_11/freeze/freeze_manifest.json`, sha256 `2eb17af6…0e27`) was tagged
  `foul-spec-v1-freeze` and pushed on 2026-12-14 at 00:13 UTC (2026-12-13 US Eastern). Nothing the freeze binds has
  changed since. Freeze and Stage 5 times in this paper are UTC, as in the results ledger.
- **Scoring.** The frozen runner scored each test season once, from a clean checkout of the tag: 2024-25 (receipt
  `c46ac659…`) and 2025-26 (receipt `6cd94b4f…`). Every step completed; none failed or was withheld. The results ledger
  on `main` (`dda8322`) holds one started and one completed scoring per season and one decision.
- **Decision: real but below the bar** (decision record `9caf8b44…`). The main model's log loss is below the
  reference's in both test seasons, so the statistical condition holds, but its McFadden skill is below the
  pre-registered 0.02 in both (0.0190 in 2024-25, 0.0153 in 2025-26).
- **Replay.** The independent replay (analysis P) reproduced both seasons exactly and the same decision.
- **Source of the numbers.** Every test-season number in Section 6 is inserted mechanically from the hash-verified
  results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b…4bb14`)
  by `ingest_results.py render-paper` (Section 4.13). The text quotes those numbers. A number outside the generated
  tables comes from a runner result file whose sha256 the bundle lists (named where it is used), or is arithmetic on
  bundle values and labelled as such. The one exception is the labelled post hoc completion of analysis O in Section
  6.14, quoted from `research/foul_predictors_2026_12_11/stage5/posthoc_O.json` (sha256 pinned in that directory's
  `records.json`). Table 9 (Section 5.4) comes from the existing local report of the completed `plan-stage5-v1` run,
  read after the freeze and after Stage 5 scoring, with each file's sha256 equal to that run's committed execution
  receipt; the run was not repeated.
- **Figures.** Figures 1-10 are drawn by `research/foul_predictors_2026_12_11/stage6/figures.py` from committed files
  only: the same bundle, the Stage 4 tuning preview and, for Figure 1, the Stage 1 cohort ledger and game metadata. It
  refits and rescores nothing. Where a planned element has no committed numbers, it is not drawn and the caption says
  so.
- **Release.** This draft, the results bundle and the Stage 5 records are committed to the public repository and
  released on the project site (GitHub Pages) by the owner's decision of 2026-12-14 UTC (2026-12-14 US Eastern); the
  foul-probability explorer is released with PR #34 (`docs/DECISIONS.md`, "Release on the project site").

These are retrospective held-out evaluations of **recorded** calls in two seasons with declared earlier exposure
(Section 3.7). They say nothing about whether any call was correct, about referees' intent, or about causes. The
2026-27 season is the pre-registered prospective test.

The test-season blocks (`<!-- BEGIN GENERATED: … -->`) are written by `render-paper`, never by hand.

Outcome lock: phase 2 lifted at the freeze tag. The test seasons' targets were read through `foul_lock.load_targets`
by the frozen runner and the replay, afterwards by the read-only verification review, and once more by the labelled
post hoc completion of analysis O (`stage5/posthoc_O.py`: the 2025-26 features and the training and 2025-26 targets;
Section 6.14). After that, the existing `plan-stage5-v1` report was read for Table 9 (aggregate metrics of a November
2026 run whose last fold is 2024-25; no target was read and nothing was refit; Section 5.4). This draft holds no
possession-level outcome. Development-season results (2020-21, 2021-22) and the Stage 4 tuning-fold results on 2023-24
(Section 6.2) are labelled as such; 2023-24 is a training season of the final model, so tuning-fold results are not
held-out evidence.

---

## Abstract

**Question.** Which information available when an NBA possession starts best predicts whether a defensive foul will be
called during it, and how much predictive skill can public play-by-play reach?

**Data and methods.** Play-by-play for 2020-21 to 2025-26, regular seasons and playoffs (the 2025-26 playoffs only
through 2026-05-09): 4,758 whole games and 943,418 possessions that pass a whole-game quality filter. Possession-start
features in 11 groups feed gradient-boosted trees (LightGBM), compared with a frozen context-only logistic reference.
The models were trained on 2020-21 to 2023-24. The bar was committed before any multi-feature model was fitted, and
the specification was hash-bound and frozen before the test seasons were scored. Both test seasons had earlier,
declared exposure, including season-level foul rates seen during this study's own feature-stage review. The bar
requires McFadden log-loss skill of at least 0.02 and a paired whole-game bootstrap interval of the log-loss difference
entirely below zero, in each test season.

**Results.** In one retrospective held-out scoring, the main model's log loss was below the reference's in 2024-25
(Δ −0.00566 per possession, 95% interval [−0.00617, −0.00513]) and in 2025-26 (−0.00505 [−0.00558, −0.00448]). Its
McFadden skill, 0.0190 and 0.0153, was below 0.02 in both seasons. The pre-registered decision is therefore *real but
below the bar*: a reliable gain over the reference, smaller than the practical threshold. An independent replay
reproduced both seasons exactly. Removing the game clock and score, the team-foul and bonus state, how the possession
started, or the prior foul rates of the players on the floor worsened held-out log loss in both seasons. Skill was
about 0.10 in the last three minutes of the fourth quarter and overtime and about 0.01 elsewhere. Non-shooting fouls
were more predictable than shooting fouls. Referee-crew features and the schedule and rule-era group added no unique
information, and in 2025-26 they made predictions worse.

**Limits.** Recorded calls only, information at possession start only, two previously exposed test seasons, and
associations rather than causes.

---

## 1. Introduction

### 1.1 Motivation

Defensive fouls decide free throws, foul trouble and the bonus, and so they shape how basketball games are played and
won. They are also decided by people. A referee watches the play and judges whether contact was illegal. That makes
the foul whistle one of the most studied outcomes in sports economics.

That literature mostly tests one factor at a time:
- referee race and height;
- home crowds;
- star players;
- the tendency to "even out" calls between teams;
- end-game strategy.

Each study uses its own data, outcome and unit (Section 2). We found no published study that compares these factors
inside one possession-level prediction model, with honest held-out testing.

A good possession-level model is useful for three reasons.
1. **Coaches and players.** Knowing when and against whom fouls are likely informs substitutions, defensive matchups
   and end-game strategy.
2. **Officiating research.** A calibrated baseline of expected calls comes first. Only then can one ask whether a
   referee, crew or game departs from it.
3. **Methods.** Foul calls are a noisy, human-decided outcome. It is worth knowing how far public play-by-play data can
   predict them, and where that limit lies.

This paper continues a completed study (Section 5, `plan-stage5-v1`). That study asked a narrow question: does a
called foul in either of the previous two possessions help predict a foul in the current one? It used a pre-declared
logistic comparison on whole held-out seasons. Its context-only model is the frozen reference model here.

### 1.2 Research question

**Main question.** Which information available at the start of an NBA possession best predicts whether at least one
defensive foul is called during it? And how much predictive skill can play-by-play data achieve?

**Sub-questions.**
- **(a)** Does a flexible model beat logistic regression? The flexible models are gradient-boosted trees and a
  sequence model over raw event history.
- **(b)** Which feature groups carry unique information, so that removing them hurts, and which only duplicate others?
- **(c)** How much of the predictability comes from deliberate end-game fouling rather than ordinary play?

**Outcome.** The outcome is the **recorded** call in the final play-by-play. It is not a judgment of whether the call
was correct, and it says nothing about a referee's intent. Every association reported here is predictive, not causal.

### 1.3 Contributions

1. **A possession-level foul-prediction model from play-by-play alone.** It is evaluated once, on whole-season splits
   of quality-filtered games, against a bar fixed before this study read any test-season outcome (both test seasons had earlier,
   declared exposure; Section 3.7). The closest published benchmark (Guan & Zhou, 2026)
   uses tracking data and a different unit. Its context-only model is weak; adding player positions during the play
   makes it strong. We measure what is achievable before the play starts.
2. **One model, many hypotheses.** Feature groups for referees, lineups, foul trouble, end-game state, game flow and
   schedule are compared side by side, each with an interval for its unique held-out contribution. Crowd, evening-out,
   player and referee questions get their own pre-declared secondary analyses.
3. **Leakage-safe player, team and referee rates.** They are built only from games on strictly earlier played dates,
   shrunk toward the league mean, and checked by deletion-invariance tests.
4. **An auditable pipeline.**
   - Hash-verified sources.
   - An outcome-free metadata builder.
   - A versioned, audited possession parser.
   - A git-enforced outcome lock.
   - A hash-bound, pre-registered specification with a freeze tag.
   - An independent replay.

### 1.4 Scope

- **Retrospective held-out evaluation.** The two test seasons are 2024-25 and 2025-26. Both are retrospective, and
  both had earlier, declared exposure in this project (Section 3.7).
- **Prospective test.** The 2026-27 season is pre-registered as the prospective test and will be run once it is
  complete and archived upstream.
- **Reconstruction quality.** It rests on automated checks: parser and cross-feed agreement, the v7/v8 equivalence,
  the team-foul cross-check, lineup audits and leakage tests. The independent replay (analysis P) checks the analysis
  code, not the reconstruction.

### 1.5 Outline

- Section 2 reviews the literature.
- Section 3 describes the data, reconstruction, quality filter and target.
- Section 4 describes the features, leakage controls, models, evaluation and pre-declared analyses.
- Section 5 reports the completed recent-foul-history study.
- Sections 6 and 7 hold the results and discussion.

---

## 2. Related work

Citations follow a source check completed on 2026-12-11. Each citation was checked against a primary source or
publisher metadata. Items that check could not confirm are not cited. Where only part of a source was read, the text
says which part.

### 2.1 Referee bias and call accuracy

**Race.** Price & Wolfers (2010) found that NBA players receive more fouls when the refereeing crew is of the
opposite race. In their working-paper sample (1991-92 to 2003-04) the gap was about 0.18 fouls per 48 minutes between
an all-opposite-race and an all-own-race crew. Pope, Price & Wolfers (2018) found that this gap disappeared after the
May 2007 media coverage. The change itself is significant only at p < 0.1.

**Discretionary calls.** Price, Remer & Stone (2012) identify bias from discretionary versus less discretionary
*turnover* calls. Those calls favour home teams, teams losing during a game and teams losing a playoff series. We cite
the direction only; the magnitudes could not be checked.

**Call correctness in Last Two Minute (L2M) reports.** These are the league's own reviews of late, close games (NBA,
2017).
- Deutscher (2015) matched calls to L2M reviews and found no referee bias in foul calling (113 games, 1,229 calls).
- Mocan & Osborne-Christenson (2024) found in-group bias in *missed* calls. A player was about 27% more likely to get
  away with a foul under a same-race referee. They found no in-group bias in called fouls.
- Pelechrinis (2023), using L2M reports since 2015, found a home "net whistle gain" in 2015-19 and about none in
  2020-22.
- Belasen, Belasen & Olbrecht (2025) relate L2M accuracy to the betting line.

**Implication for this study.** Play-by-play records calls made, not calls missed. Most correctness evidence comes
from close late-game situations. A model of recorded calls therefore says nothing about call correctness.

**Crews.** Gift & Rodenberg (2014) study referee *height*, not crew identity: relatively shorter crews call slightly
more personal fouls. Duma & Benaharon (2026, preprint) build per-referee, per-game win-probability metrics from
play-by-play for 2021-22 to 2024-25. They describe their results as observational screening signals. No checked
source establishes that crew identity predicts possession-level foul calls. Our referee group tests that directly.

### 2.2 Home advantage and crowds

- Harris & Roebber (2019): home teams attempt about 1.3 more free throws per game (NBA, 1983-84 to 2017-18). This is a
  team-season association, not evidence of referee bias.
- The 2020-21 season, when many arenas were empty or partly filled, gives a natural comparison, but the NBA evidence
  is split.
  - Leota et al. (2022) report a lower home win percentage without crowds. A secondary report adds that crowds were
    not associated with foul differential.
  - Gong (2022) and Ehrlich & Potter (2023) find no measurable crowd effect on officiating.
  - Pelechrinis (2023) and Liao, Zheng & Jane (2023) find a smaller home whistle edge without fans.
- Outside the NBA, Paulauskas et al. (2022) report that the Euroleague home free-throw advantage fell sharply without
  crowds, while the home–away foul gap did not change significantly.
- McHill & Chinoy (2020) note a travel and circadian confound in the 2020 "bubble".

**Design consequence.** Crowd and home effects are kept separate from season and rule-era effects. No direction is
claimed in advance. Attendance is analysed only on the subset of games where it is recorded (Section 3.8).

### 2.3 Evening out, makeup calls and recent history

**Evening out.** Anderson & Pierce (2009) found in NCAA basketball (2004-05) that the next foul tends to go to the team
with fewer fouls, more so as the gap grows. Noecker & Roback (2012) re-analysed those data with a mixed model:
- the odds that a foul is on the home team rise about 19.9% per unit of foul differential;
- the effect weakens as the game goes on;
- in 2009-10, offensive fouls were more sensitive than personal or shooting fouls.

Shu et al. (2026) report the same tendency in the Chinese Basketball Association.

**Makeup calls.** Gift (2015) uses offensive-foul and violation calls. After a possibly questionable call against one
team, the opposing team draws more scrutiny. Defensive fouls were not studied.

**This project.** The completed `plan-stage5-v1` study (Section 5) tested the simplest history signal: a counted
defensive foul in either of the two previous possessions. Here the question is asked again against the full model
(analysis L): foul differential with the recent-foul flag, foul differential with ten lags, and the history group
added to the main model.

### 2.4 Players, foul trouble and stars

- **Players.** Chu & Swartz (2020) model playing time between fouls. Big men reach their next foul fastest, then
  forwards, then guards. Between-player differences are large, and time to the next foul shrinks as fouls accumulate.
  Stability across seasons was not tested.
- **Foul trouble.** Maymin, Maymin & Shen (2012) show that coaches usually bench a player who reaches "Q+1" foul
  trouble (one more foul than the quarter number), which changes who is on the floor.
- **Stars.** Evidence for star treatment is narrow. Caudill, Mixon & Wallace (2014) report that All-Stars drew more
  free-throw attempts per minute in fourth quarters of playoff games.

**Design consequence.** These findings motivate the lineup foul-rate, lineup-profile and foul-trouble groups.

### 2.5 End-game fouling and rule eras

**End-game fouling.**
- Annis (2006) shows that a team leading by three in the final seconds does better by fouling intentionally than by
  defending.
- McFarlane (2019) evaluates NBA end-game decisions, including intentional fouls, with a win-probability model.
- Guan & Zhou (2026) report higher call odds late in close games. After a post-hoc filter removed deliberate end-game
  fouling situations, the odds were about even (exploratory). The authors note that this does not separate foul frequency from
  calling propensity.

**Rule eras.**
- 2021-22: a points-of-emphasis change on non-basketball moves. Long (2022, thesis abstract) finds the effect
  concentrated in fouls on three-point shots.
- 2022-23: the transition take-foul rule added one free throw plus possession, except in the last two minutes of the
  fourth quarter and overtime (NBA, 2022). Kram (2022) reports on the rule's early effect on take fouls; its
  2022-23 figures are not repeated here under the study's outcome lock.
- League free-throw and foul rates per team-game are published by Basketball-Reference; values for 2022-23 onward are
  not reported here under the outcome lock.

**Design consequence.** Deliberate end-game fouling gets its own feature group and its own stratum. Rule eras are
indicator features.

### 2.6 Schedule

Yang et al. (2021) report a little more team personal fouls on back-to-backs in 2016-17 (20.4 versus 19.7-19.8 per
game). The reported test is internally inconsistent, so this is weak descriptive evidence. Rest and back-to-back
indicators are included as a low-prior group.

### 2.7 Benchmarks

**Guan & Zhou (2026)** is the closest published foul-prediction benchmark.
- **Data and unit.** One season (2015-16) of tracking data. The unit is a pair-level offense-defense proximity
  segment, about 2.0% of which are called. Features come from the second before closest approach or the whistle.
- **Results (out of fold).** A context-only logistic model (game and shot clock, margin, team-foul state, home)
  reaches AUC 0.543. Adding player geometry raises AUC to 0.84 (logistic) and 0.87 (gradient boosting).

**Other in-play models.**
- DeepHoops (Sicilia, Pelechrinis & Goldsberry, 2019) predicts possession outcomes, including shooting and non-shooting
  fouls, from tracking data within the possession.
- Expected-goals models in soccer reach AUC of about 0.78-0.82 (Anzer & Bauer, 2021; Mead, O'Hare & McMenemy, 2023;
  Iapteff et al., 2025).

All of these models condition on information from inside the play. This study stops at possession start, so their
numbers are not targets here. That is why the bar (Section 4.7) is defined relative to a context-only reference and
the training base rate.

**AUC guidance.** By widely used guidance, AUC below 0.7 is poor discrimination (Hosmer, Lemeshow & Sturdivant, 2013;
page reported through a secondary source). A possession-start foul model is expected to fall in that range.

### 2.8 Methods

- **Scoring.** Log loss and the Brier score are strictly proper scoring rules. Skill scores built on them generally
  are not, so models are selected on raw log loss (Gneiting & Raftery, 2007). On one fixed test set, McFadden skill is
  a decreasing affine transform of the model's log loss (the base's log loss is fixed), so it ranks models exactly as
  log loss does; it is this study's primary metric, and the bar's practical condition uses it (Section 4.7).
- **Calibration** is reported as slope, intercept and reliability (Van Calster et al., 2019).
- **McFadden's ρ².** The often-quoted "0.2-0.4 is excellent" refers to travel-choice models (McFadden, 1979). It is not
  used to grade this study.
- **Importance.** Permutation importance on correlated features forces extrapolation (Hooker, Mentch & Zhou, 2021).
  Drop-group refits are therefore the primary importance test, and permutation importance is descriptive.
- **Attributions.** TreeSHAP gives per-feature attributions and pairwise interaction values (Lundberg et al., 2020).
  These describe the model, not the world.
- **Model families.** On tabular data, tree ensembles usually match or beat deep networks (Grinsztajn, Oyallon &
  Varoquaux, 2022; Shwartz-Ziv & Armon, 2022). Event-stream transformers have precedent in soccer (Simpson et al.,
  2022). We found no citable head-to-head of trees against sequence models on play-by-play data.

### 2.9 Gap

These literatures use different units and outcomes:
- game-level foul totals;
- call shares;
- L2M correctness;
- tracking segments.

They also rarely test out of sample. No study we found predicts possession-level called fouls from information
available at possession start, compares all candidate factor families in one model, and evaluates once on held-out
seasons against a pre-declared bar.

---

## 3. Data

### 3.1 Sources

The study uses one play-by-play feed, one official referee-assignment file and an independent schedule. Every file is
pinned by commit or snapshot and verified by size and SHA-256 on every read (`reconcile.verified_snapshot`). Full
hashes are in Appendix A.

**Table 1. Sources.**

| Source | Identity | Use |
|---|---|---|
| NBA CDN play-by-play, `shufinskiy/nba_data` (GitHub): 12 archives | `cdnnba_2020`-`cdnnba_2024` and `cdnnba_po_2024` at commit `e829d46` (`research/hypotheses_2026_09_12/source_manifest.json`); `cdnnba_2025`, `cdnnba_po_2020`-`cdnnba_po_2023` and `cdnnba_po_2025` at commit `46488f0` (`research/foul_sources_2026_12_11/source_manifest.json`) | events, lineups, in-game state, played dates, home/away, targets; crews where `assignments.csv` has no row |
| Official NBA referee assignments, `assignments.csv` (`atlhawksfanatic/L2M` at `330ab64`) | sha256 `1c09dbb3…7c72` | pre-game crews; a second game list for 2020-21 to 2024-25 |
| ESPN team schedules, legacy cohorts | snapshot of 2026-11-02, manifest sha256 `7911aff9…9086` | independent schedule cross-check |
| ESPN team schedules, new cohorts (2025-26; 2020-21 to 2023-24 playoffs) | snapshot of 2026-12-11, manifest sha256 `8e1cf4b1…50c1` | independent schedule cross-check |
| L2M box files `box.csv` (stats.nba.com) and `attendance.csv` (Basketball-Reference), same L2M commit | sha256 `36a46aec…4c165` and `577de12b…5099` | attendance for the crowd analysis only (Section 3.8); `box.csv` is never used for crews |

**Archive coverage.** The archives cover:
- the 2020-21 to 2025-26 regular seasons;
- the 2020-21 to 2024-25 playoffs in full;
- 60 of the 85 2025-26 playoff games that ESPN lists.

**2025-26 playoff coverage.** `cdnnba_po_2025` at the pinned commit is cut by date, not by outcome. It ends on
2026-05-09, and the 25 missing games are those played from 2026-05-10 to 2026-06-13.
- Round 1 is complete.
- Round 2 is partial: CLE–DET is missing 4 games, MIN–SAS 3, LAL–OKC 1 and NYK–PHI 1.
- The conference finals (OKC–SAS, CLE–NYK) and the Finals (NYK–SAS) are missing.

The owner accepted this gap on 2026-12-11 ("accept for now"), and no other source was sought. 31 of the 60 archived
games pass the quality filter (Section 3.5). Test 2 therefore covers the 2025-26 regular season plus these 31
early-round playoff games. Source: `research/foul_sources_2026_12_11/completeness_report.md`; specification
Section 5.

### 3.2 Outcome-free game metadata

**The builder.** Game metadata come from a new builder (`foul_metadata`, `foul-metadata-v2`). It reads the archives
and `assignments.csv` directly and never opens the legacy outcome-bearing game files. It writes one row per archive
game: 7,712 rows. There are no score, foul, event-count or WMI columns, and a forbidden-column guard runs on every
write and read.

**Date rule.** The date is the America/New_York date of the period-1 start marker. The rule fails closed: if the marker
is missing or contradicted by the median timestamp of the period's events, the date is unknown. All 7,712 games are
dated.

The earliest event timestamp is not used, because three games carry an event stamped 13-18 hours before tip-off.

**Home/away rule.** The archive has no home/visitor column. The home team is the team whose own scoring events move the
home score column. Only the identity of the column is used; no score value is kept. All 7,712 games resolve, and all
6,404 games with an assignments row agree with it.

**ESPN cross-check.**
- 7,712 of 7,737 completed ESPN games match a metadata game exactly on season, game type, date and home/away.
- There are no date or home/away disagreements, and no metadata game is missing from ESPN.
- The 25 unmatched ESPN games are the missing 2025-26 playoff games above.
- The comparison is therefore recorded as `unverified` for that one archive. The report builder fails closed on any
  other mismatch.

**Postponements.**
- 55 postponed games are linked to the game actually played.
- 30 historical dates were corrected.
- All features use actually played dates.

### 3.3 Referee crews

The crew features need exactly three officials per game.

**Owner crew rule (2026-12-11).** A game's crew is its Stage 1 metadata crew. The same rule applies to the current
game and to every earlier game in the rate history.
1. Where `assignments.csv` has a row for the game, the crew is the official pre-game assignment (`official1`-`official3`;
   `official4`, the playoff alternate, is not used).
2. Only where it has no row (all of 2025-26 and 18 late 2024-25 playoff games), the crew is the set of distinct
   play-by-play `officialId` values, ignoring instant-replay events, when it has exactly three officials.
3. Otherwise the crew is unknown, never partial or guessed. Fewer than three officials gives an unknown crew by the
   owner's rule. More than three gives an unknown crew by the Stage 1 rule that crews have exactly three officials (a
   fourth is the alternate entering mid-game), applied with it.

`box.csv` is never used for crews.

**The crew as game metadata.** Crew identity is a pre-game fact: assignments are published before tip-off. The
play-by-play set is a measurement of it. The current game's crew is therefore game metadata, like the date and
home/away. The deletion-invariance test (Section 4.4) holds the current game's crew identity fixed and stays strict for
every other feature. In play-by-play games the crew is measured from the whole game's recorded calls. The owner's rule
accepts that measurement of a pre-game fact, and it is the test's only exemption. No feature says which source a game
used: `crew_source` and `crew_known` are forbidden predictors.

**Alias.** One id alias is applied: `26672` → `1630886`. `assignments.csv` itself switches that official from one id to
the other between 2023-12-20 and 2023-12-23. No other id is aliased.

**Agreement.** The play-by-play set was compared with the assignment file on every game that has both (Table 2). Exact
three-person agreement is **99.31%** (6,352 of 6,396 games). When the play-by-play shows at least three officials it is
99.55%. Most playoff disagreements are the alternate stepping in.

**Table 2. Play-by-play crews against `assignments.csv`, exact set equality.**

| Cohort | Compared (RS / PO) | Exact | Rate | Play-by-play < 3 officials | > 3 (alternate) |
|---|---|---|---|---|---|
| 2020-21 | 1,080 / 85 | 1,070 / 84 | 0.991 / 0.988 | 10 / 0 | 0 / 1 |
| 2021-22 | 1,225 / 87 | 1,221 / 83 | 0.997 / 0.954 | 3 / 0 | 0 / 3 |
| 2022-23 | 1,227 / 84 | 1,221 / 81 | 0.995 / 0.964 | 0 / 0 | 0 / 3 |
| 2023-24 | 1,230 / 82 | 1,228 / 78 | 0.998 / 0.951 | 1 / 0 | 0 / 4 |
| 2024-25 | 1,230 / 66 | 1,226 / 60 | 0.997 / 0.909 | 1 / 0 | 0 / 6 |
| **Overall** | **6,396** | **6,352** | **0.9931** | **15** | **17** |

*Source: `research/foul_sources_2026_12_11/crew_agreement.json`; `docs/FOUL_DATA.md`. RS = regular season, PO =
playoffs.*

**Crew sources.**
- `assignments.csv`: every game of 2020-21 to 2024-25, except the 8 games whose row lists fewer than three officials
  and the 18 late 2024-25 playoff games it does not cover.
- Play-by-play: 16 of those 18 games, 55 of the 60 archived 2025-26 playoff games and all 1,230 2025-26
  regular-season games.
- **Unknown: 15 of the 7,712 metadata games.**
  - 8 have an assignments row with fewer than three officials (3 of them included).
  - 7 are play-by-play playoff games in which a fourth official, the alternate entering mid-game, has a recorded call
    (2 included: `0042400305` in 2024-25 and `0042500122` in 2025-26).
  - No play-by-play game has fewer than three officials.
- Main crew coverage is therefore complete except the 5 included games with an unknown crew
  (`research/foul_predictors_2026_12_11/stage2/feature_coverage.csv`).

**Measurement difference between training and test seasons.**
- Training crews are almost all pre-game assignments. 2025-26 crews, and those of 18 late 2024-25 playoff games, are
  play-by-play measurements of them (exact agreement 0.9931 where both exist).
- In play-by-play games a crew is unknown when a fourth official made a recorded call, so its missingness there
  depends on calls. That coverage is published because the committed Stage 1 `game_metadata.csv` already records
  `crew_known` for every game, so it reveals nothing new.
- The pre-registered analysis J(iv) refits the main model with play-by-play crews in every game, current game and
  history, including games with an assignment (`crew_pbp_sensitivity`), and pairs it with the main model.

**New official ids.** An official id never seen before (for example the eight one-for-one play-by-play swaps listed in
`crew_agreement.json`) starts from the league prior: k = 2,000 shrinkage with no history. 22 of the 1,230 2025-26
regular-season games have a crew id never seen in an assignment crew. Rate history comes from included games only.

### 3.4 Possession reconstruction

**Parser.** Possessions are reconstructed by the project's audited parser `canonical_candidate_v7` (`possessions.py`,
pinned sha256 `9ee7d5e8…d991f`).
- It assigns each event to a possession and tracks control, clock, period and score.
- It counts defensive fouls under the NBA's team-foul rules (NBA, Official Rule No. 12).
- It flags ambiguous sequences rather than resolving them silently.

**The 2025-26 `heave` label.**
- From 2025-26 the feed records an unsuccessful end-of-period heave as a team field-goal attempt with the new
  `actionType = heave`. The league's scorekeeping rule, as reported, covers a miss in the last 3 seconds of the first
  three periods, from beyond the center circle extended, on a play that started in the backcourt (ESPN News Services,
  2025; Pereles, 2025). About 5% of the feed's heaves fall in the fourth period or overtime, with the same structure
  (`docs/FOUL_DATA.md`).
- v7 treats that label as unsupported and blocking. It would have excluded 442 regular-season and 16 playoff 2025-26
  games for the heave alone, and so selected 2025-26 toward games without one.
- `heave` is the only label, descriptor, qualifier or column new in 2025-26.
- Every heave has:
  - a blank subType and result;
  - no player;
  - no score change;
  - a linked rebound or block after it.
- In 2024-25 the same plays were recorded as missed three-point jump shots.

**`canonical_candidate_v8`.** The fix is a new, named parser (`foul_parser`).
- It rewrites each heave to the representation v7 already supports: `3pt`, `Jump Shot`, `Missed`.
- It keeps every other field and runs the unmodified v7 reconstruction.
- A heave is rewritten only if it has a team and its scores equal the preceding scored action. Otherwise it stays
  blocking.
- Every v8 entry point refuses to run unless `possessions.py` has the pinned hash.

**Results of the rewrite.**
- All 807 heave games met the conditions: 779 regular season and 28 playoffs. 806 were reconstructed; one then fails on
  an ordinary v7 clock regression.
- For every 2020-21 to 2024-25 cohort, the v8 outputs are byte-identical to v7's:
  - rows;
  - selected rows;
  - team-foul states;
  - ledger;
  - exclusion table.
- In 2025-26, the newly included games are exactly those whose only v7 blocking issue was the heave. No game left the
  cohort, and possession counts are unchanged in every game.
- The mapping was designed from label structure only. No outcome was examined.

**Automated reconstruction checks.**
- Team-foul states recomputed from the event stream must equal the parser's defense counts on every row. All 4,758
  included games were checked, and none was withheld.
- Stage 2 rebuilds the in-game state from the event stream. The team-foul state must equal the Stage 1 states and the
  selected row on every row, and the rebuilt rows must equal the selected rows field for field, or the game fails.
- Every selected possession must have exactly one feature row, one target row in the file of its own season and one
  event-history index entry, and games and possessions per season and game type must equal the cohort ledger, or the
  Stage 2 report fails.
- On 150 sampled 2021-22 games (Stage 0), the player called for a counted foul was in the reconstructed defensive
  lineup 99.3% of the time, and the drawer was in the offensive lineup 99.5%.

**Lineup audit** (`research/foul_predictors_2026_12_11/stage2/lineup_audit.csv`, per season and game type). It checks
the prefix lineups (Section 4.1), which use only events before the start event.
- **Fouler and drawer.** Among counted defensive fouls with a known lineup, the fouler should be in the defensive
  lineup and the drawer, when recorded, in the offensive lineup. A miss is explained when the player has a
  substitution-in event after the start event and before the foul. With that explanation, agreement is 100% in every
  season and game type. This tests only 1-2 of the 10 players, and only in fouled possessions.
- **Full-lineup window check.** A side's lineup cannot change before that side's next substitution. So every player
  with on-court evidence for the side from the start event up to that substitution, and the player it takes out, must
  be in the lineup, and the player it brings in must not. About 70% of lineup members are confirmed this way. Agreement
  is 100% in every season and game type except one feed inconsistency: in game `0022400061` (2024-25 regular season)
  Boston's player `201143` is recorded leaving twice with no re-entry, which affects 6 possession sides. No rule that
  uses only earlier events can detect it.

### 3.5 Whole-game quality filter and cohort

**Filter.** The cohort applies `whole_game_quality_filter_v1` unchanged from `plan-stage5-v1`. One incomplete or
flagged possession excludes the whole game, so no game is partly observed. Primary exclusion reasons:
- unresolved critical parser issue: 2,897 games;
- reconstruction error (all clock or period regressions): 54;
- incomplete game: 3.

The blocking codes most often behind an exclusion are:
- retained ball;
- special descriptors;
- unexplained control transfers;
- fouls whose defending side cannot be resolved;
- jump-ball timing;
- violations;
- double fouls.

**Ledger.** `cohort_ledger.csv` has one row per metadata game: status, reasons, possessions reconstructed and blocking
issue codes. Table 3 is computed from it.

**Table 3. Games and possessions per season and game type.**

| Season | Type | Archive games | Included | Excluded | Failed | Possessions (all reconstructed) | Possessions (included games) |
|---|---|---|---|---|---|---|---|
| 2020-21 | regular season | 1,080 | 703 | 362 | 15 | 212,533 | 140,142 |
| 2020-21 | playoffs | 85 | 48 | 35 | 2 | 16,032 | 9,299 |
| 2021-22 | regular season | 1,230 | 740 | 467 | 23 | 238,382 | 145,799 |
| 2021-22 | playoffs | 87 | 40 | 45 | 2 | 16,216 | 7,591 |
| 2022-23 | regular season | 1,230 | 727 | 501 | 2 | 245,378 | 144,842 |
| 2022-23 | playoffs | 84 | 49 | 35 | 0 | 16,256 | 9,508 |
| 2023-24 | regular season | 1,230 | 821 | 403 | 6 | 242,588 | 162,257 |
| 2023-24 | playoffs | 82 | 46 | 36 | 0 | 15,294 | 8,526 |
| 2024-25 | regular season | 1,230 | 799 | 429 | 2 | 244,463 | 158,810 |
| 2024-25 | playoffs | 84 | 39 | 45 | 0 | 16,192 | 7,522 |
| 2025-26 | regular season | 1,230 | 715 | 513 | 2 | 246,306 | 143,182 |
| 2025-26 | playoffs | 60 | 31 | 29 | 0 | 11,521 | 5,940 |
| **Total** | | **7,712** | **4,758** | **2,900** | **54** | **1,521,161** | **943,418** |

*Source: `research/foul_sources_2026_12_11/cohort_ledger.csv` (sha256 `d4473ee2…9aa0`), recomputed for this draft;
identical to `docs/FOUL_DATA.md`. The 2025-26 playoff row covers the 60 archived games only (Section 3.1).*

**Inclusion rates.**
- 59-67% of regular-season games in 2020-21 to 2024-25; 58% in 2025-26.
- 46-58% of playoff games.

The cohort is a data-quality selection, not a random sample of possessions. Excluded games are recorded with their
reasons and are never imputed. All selected possessions of included games are used: 943,418 possessions in 4,758 games.
The main analysis excludes no further row.

**Equivalence with Stage 5.** For 2020-21 to 2024-25 the cohort is identical to the `plan-stage5-v1` cohort in every
season and game type it covered:
- the same games (703, 740, 727, 821 and 799 regular-season games, and 39 2024-25 playoff games);
- the same possession numbers;
- the same dates.

### 3.6 Target

For possession *t*, **Y_t = 1** if it contains at least one counted defensive foul, and 0 otherwise (`y_any`, primary
target; the Stage 1 cohort row `outcome`).

- **Counted fouls:**
  - personal;
  - shooting;
  - loose ball;
  - flagrant 1 and 2;
  - clear path;
  - away from play;
  - take;
  - transition take.
- **Not counted:**
  - offensive fouls;
  - technical fouls;
  - double fouls.
- **Secondary targets** (analysis H):
  - `y_shooting`: at least one counted foul labelled shooting in its subType or descriptor;
  - `y_nonshooting`: at least one counted foul not labelled shooting.
  - A possession can have both. Every counted foul that is not shooting must carry a known non-shooting descriptor, or
    the game fails. Flagrant and punching fouls count as non-shooting, because the feed does not record whether the
    fouled player was shooting.

The target is the same as in `plan-stage5-v1`, so the two studies are directly comparable. In the development seasons
about 17% of possessions have a counted foul (2021-22: 0.171).

Targets are recorded calls in final, corrected play-by-play. Calls overturned on review that remain in the feed are
counted, and missed fouls cannot be seen. The study makes no claim about call correctness, referee intent or causality.

### 3.7 Seasons, roles and exposure

**Splits.** Splits are by whole season label (actually played dates), so every game stays in one partition. Game types
are regular season and playoffs; play-in games are in no archive. Rows are sorted by (`game_id`,
`possession_number`) before every fit and score.

**Table 4. Study roles, included games and possessions (from Table 3).**

| Role | Seasons | Games | Possessions | Prior exposure (`docs/EXPOSURE_INVENTORY.md`; specification Section 15) |
|---|---|---|---|---|
| Development (Stage 0 only) | 2020-21 train, 2021-22 evaluate (regular seasons) | 1,443 | 285,941 | this study's development seasons; Stage 0 compared variants on 2021-22 |
| Model training (final fit; base rate) | 2020-21 to 2023-24, RS + PO | 3,174 | 627,964 | 2020-21 and 2021-22: development seasons; 2022-23 and 2023-24: outcomes seen in earlier project analyses, including `plan-stage5-v1` |
| Tuning fold: fit | 2020-21 to 2022-23, RS + PO | 2,307 | 457,181 | as above |
| Tuning fold: evaluate | 2023-24, RS + PO | 867 | 170,783 | as above |
| Test 1 (k = 1), scored once | 2024-25, RS + PO | 838 | 166,332 | regular season: expansion study, hypothesis evaluation, matched validation (possession-level log losses), sequence forecasts, the November 2026 exploratory and `meeting-ab-v1` fits and a `plan-stage5-v1` test fold; playoffs: all 84 games in the hypothesis and validation reports and the `plan-stage5-v1` fold. All with context and history features, never this study's. This study: season-level foul rate (guard gap) and an aggregate playoff foul count (lineup audit) |
| Test 2 (k = 2), scored once | 2025-26, RS + 31 early-round PO games (Section 3.1) | 746 | 149,122 | regular season partly exposed: a stored snapshot of 1,034 games (game-level WMI, scores and distribution artifacts). No earlier project analysis of the playoffs. This study: season-level foul rate (guard gap) and an aggregate playoff foul count (lineup audit) |
| Descriptive subset (analysis O) | 2025-26 playoffs alone | 31 | 5,940 | as Test 2; not a bar test |
| Prospective (k = 3) | 2026-27, RS + PO | — | — | the only unseen cohort; scored once when complete and archived upstream (Section 4.11) |

**Exposure from this study.** The Stage 2 `lineup_audit.csv` first committed to `origin/main` (`7724afb`) gave the
prefix fouler/drawer agreement rates to 6 decimals. For each playoff row of 2022-23 to 2025-26, their denominator (the
number of counted defensive fouls in possessions with a known prefix lineup and a recorded fouler or drawer) can be
recovered by integer search, which also gives roughly that playoff foul rate. These are aggregate counts, one per
playoff season and side, with no possession-level outcome. The report now publishes these rates to 3 decimals, and the
earlier file stays public.

**Other exposures recorded during this study.** None is known to carry a possession-level outcome; Section 7.4 lists
them with the earlier ones.
- *Guard gap before the specification (2026-12-11).* The Stage 2 second review found that `foul_guard` still allowed
  the Stage 1 cohort files, which hold every season's possession outcomes. Its demonstration, a one-line group-by on
  `rows.selected.jsonl`, printed per-season foul rates, the protected seasons included, under the guard
  (`docs/DECISIONS.md`, Stage 2 second review fixes). These are season-level rates, one number per season. The gap was
  closed the same day (the files are read only through `foul_lock` since), after the bar was committed (`048e730`) and
  before the specification was written (`bc0f163`).
- *Freeze rehearsals (2026-12-13).* Two all-season Stage 1 cohort files were hard-linked into one scratch clone and
  read only for identity fields or hashed; seven all-season Stage 2 run-level files were hashed; the real Stage 2
  manifests were loaded with their protected entries skipped in code; and the real 2024-25 `assignments.csv` rows were
  parsed only for their season code. No protected outcome was printed, summarized or modelled, and no rehearsal receipt
  shows a guard violation (`docs/DECISIONS.md`, freeze go-ahead).
- *Stage 2 console-log reads (finding LL-1, 2026-12-11).* While phase 1 was in force, a Stage 4 build agent ran
  `head -3` on first-generation Stage 2 console logs (now refused by `foul_guard`). The Stage 4 lock audit reports that
  the output included lines naming a test season with numbers; it did not print them, and they were not re-read. No
  model, selection or reported number used them (`output/foul-study/stage4/needs_amendment.md` item 1;
  `docs/DECISIONS.md`, Stage 4 audit findings).

**Consequence.** Re-running a season through a new parser does not undo earlier exposure. Results on 2024-25 and
2025-26 are therefore retrospective held-out evaluations. The bar was committed before this study read any of their
outcomes, and the specification was frozen (Section 4.11) before the test seasons were scored. Before the freeze,
however, this study had seen their season-level foul rates (the guard gap), aggregate playoff foul counts (the lineup
audit) and Stage 2 log lines (LL-1), and earlier project analyses had exposed both seasons (Table 4). They are not
untouched data. 2026-27 is the only unseen cohort.

### 3.8 Crowd subset

**Coverage.** Attendance exists only in the two L2M files, which cover games with a Last Two Minute report, that is,
close finishes. Coverage therefore depends on the score, and attendance stays out of the main table and model.

**The crowd table** (`foul_crowd`, `foul-crowd-v3`). It has one row per metadata game (game id, season, game type,
played date, `l2m_subset`, attendance and its source) and is stored per season behind the outcome lock, because
`l2m_subset` is score-derived.
- Only id, date, home, away and attendance columns are read, after both files' sha256 match `source_manifest.json`.
- The box file is joined on the NBA game id. The Basketball-Reference file is joined on (date, home team), with the
  team-code map BRK→BKN, CHO→CHA, PHO→PHX checked on every row. Any date, home or away disagreement with the metadata
  fails the build.
- Box attendance is used first. In the development seasons the two files agree in 609 of 610 games where both record
  it.
- The L2M files end on 2025-04-09 (box) and 2023-11-06 (Basketball-Reference), so 2025-26 and the 2024-25 playoffs have
  no attendance.

**No empty-arena variable.** Neither a missing value nor a recorded 0 says whether fans were present:
- `NA` covers games with fans (for example Utah, which admitted fans throughout 2020-21) and games without them (two
  Toronto home games in January 2022 played with no spectators).
- The only recorded 0 (`0022100850`, 2022-02-12) had about 300 fans by the game report.

So a recorded 0 or `NA` is missing, no empty-arena reading is derived, and attendance is never imputed. The
`empty_arena` feature planned earlier was dropped in Stage 2 and is not built.

**Selection.** The crowd analysis (K) states this selection plainly. Its all-games part compares the home effect in
2020-21 (closed or limited attendance for much of the season) with 2021-22 to 2023-24, without attendance.

### 3.9 Known data limits

- **2025-26 playoffs.** 60 of 85 games archived, cut by date at 2026-05-09, not by outcome: round 1 complete; round 2
  partial (CLE–DET missing 4 games, MIN–SAS 3, LAL–OKC 1, NYK–PHI 1); conference finals (OKC–SAS, CLE–NYK) and Finals
  (NYK–SAS) missing. 31 of the 60 pass the filter.
- **Selection.** Whole-game filtering keeps 58-67% of regular-season games and 46-58% of playoff games. Results describe
  the included games.
- **Crews.**
  - 15 of the 7,712 metadata games have an unknown crew (5 of them included).
  - In play-by-play games (all of 2025-26 and 18 late 2024-25 playoff games) the crew is measured from recorded calls,
    while training crews are almost all pre-game assignments (Section 3.3).
  - A new official id starts from the league prior (22 of the 1,230 2025-26 regular-season games).
- **Reconstruction.** Crews and team-foul states are reconstructed from corrected play-by-play and the official
  assignment file, not from live officiating records.
- **Lineups.** About a quarter of possessions lack at least one prefix lineup, mostly early in periods, so every
  lineup feature is missing there (Section 4.1).
- **Play-in games** appear in no archive. Rest after a play-in game is therefore overstated.
- **Crowd data** cover only close games with an L2M report; 2025-26 and the 2024-25 playoffs have none.
- **Recorded calls only**, from final play-by-play (Section 3.6).

---

## 4. Methods

The binding text is the pre-registration `docs/FOUL_PREDICTOR_SPEC.md` (`foul-predictor-v1`, amended by
`foul-predictor-v1.1`) and its canonical declaration `whistle_research.foul_spec.specification()`. Where this section
and the specification differ, the specification governs. The feature contract is `docs/FOUL_FEATURES.md`. "Spec §n"
refers to Section n of the specification.

### 4.1 Possession-start reference point, prior rates and lineups

**Reference point.** Every feature is taken immediately before the possession's start event, the same reference point
as `plan-stage5-v1`. The start event itself (a defensive rebound, steal, made basket, and so on) and everything after
it are never read, because the start event can be the counted foul or carry its information.

**Three sources of information.**
- **In-game state** (`foul_state`, `foul-state-v3`). A pure streaming pass over the parser-ordered events. Each
  possession is snapshotted before its start event is processed. Clock, score, team fouls, personal fouls, lineups and
  the previous possession's ending are all recomputed from the event stream. Targets are written only through the
  outcome lock (Section 4.4).
- **Prior rates** (`foul_features`, `foul-features-v4`). Player, team and referee rates use only games whose actually
  played date is **strictly earlier**. Games are processed one played date at a time; a date's counts are added to the
  history only after all its games are featurized, so same-date games never see each other. Postponed games count on
  the date they were played.
- **Pre-game metadata.** Schedule, rule eras and crews come from the outcome-free Stage 1 metadata. The current game's
  crew identity is game metadata (Section 3.3).

**Shrinkage.** Every prior rate is shrunk toward the running league value, a standard remedy for noisy small-sample
rates (Efron & Morris, 1975):

  r = (x + k·m) / (n + k),

where x is the prior count, n its prior exposure, m the running league value and k a declared pseudo-count (Table 5a).

**Table 5a. Prior rates.**

| Rate | Denominator | k | Prior before any history (first study date, 2020-12-22) |
|---|---|---|---|
| Player fouls committed / drawn | on-court defensive / offensive possessions | 300 | 0.17 / 5 = 0.034 |
| Team fouls committed / drawn | defensive / offensive possessions | 1,000 | 0.17 |
| Referee foul rate (per official; crew mean, max, min) | possessions of games worked | 2,000 | 0.17 |
| Referee home-minus-away rate (home − away counted fouls, signed toward the current defense) | possessions of games worked | 2,000 | 0 |
| Rim share (FGA within 4 ft) | FGA with a recorded distance | 100 | none: missing on the first date |
| Free-throw percentage | FTA | 50 | none: missing on the first date |
| FTA rate, rebound share, usage | on-court possessions | 300 | none: missing on the first date |

*Source: `docs/FOUL_FEATURES.md`. 0.17 is the plan's base rate; the pseudo-counts for players, teams and referees are
the plan's (Section 7). All were declared before any data were examined.*

- **Stars.** `off_star` / `def_star` is 1 if any on-court player is in the league's top 30 by shrunk prior usage
  ((FGA + 0.44 FTA + TOV) per offensive possession) among players with at least 1,000 prior on-court offensive
  possessions. It is missing while fewer than 30 players are eligible (early 2020-21), never 0.
- **Consistent tallies.** A player's events count only in possessions where he is in that possession's reconstructed
  lineup on the matching side, so numerators and denominators come from the same possessions.
- **History from included games only.** The 4,758 quality-included games supply all player, team and referee history.
  Rest days use every metadata game.

**Two lineup reconstructions.**
- **Prefix lineups** feed the features. They use only events before the start event. A player's status follows his
  latest evidence in the period (appearance, substitution in or out). A side's lineup is known when exactly five
  players are on court, none fouled out, none with a team conflict, and the period has no unusable substitution record.
  Early in each period a lineup stays unknown until every player on the floor has been recorded. The defense is known
  for 80-82% of possessions, the offense for 79-81% and both for 73-76%. That is the price of strict availability:
  later events never decide who was on the floor.
- **Retrospective lineups** use the whole period and feed only the per-game tallies (known for about 99.9%). Those
  tallies reach only games on strictly later dates.

**Authoritative build.** The study uses the Stage 2 runs `state_v3`, `sequences_v3`, `crowd_v3`, `features_v5`
(schema `foul-features-v4`), `report_v5` and `dev_sanity_v5` (`foul_guard.CURRENT_STAGE2_RUNS`). Every earlier run is
superseded and refused by `foul_guard`. The feature table has one row per selected possession (943,418 rows). Its
content digest is recorded in the freeze manifest.

### 4.2 Feature groups

`foul_features.FEATURE_GROUPS` has 14 groups and 82 columns. The main tree model uses `MAIN_TREE_FEATURES`: the 65
columns of the 11 main groups, in declared order. Table 5 lists every group with its exact columns, as declared in the
specification (Section 4, generated from `foul_features`).

**Table 5. Possession-start feature groups (`foul-features-v4`).**

| Group | Main model | Columns | Definition | Motivation |
|---|---|---|---|---|
| `game_clock_score` | yes | `period`, `clock`, `game_seconds_left`, `is_overtime`, `offense_margin`, `offense_home`, `clock_squared`, `margin_squared` | period (5+ = overtime); seconds left in the period; regulation-basis game seconds left; overtime flag; offense margin; offense home; squares | fouls rise through games and spike late; Stage 5 context |
| `endgame_pressure` | yes | `endgame_window`, `defense_trailing_late`, `deficit_possessions`, `possessions_left_est`, `deficit_vs_time`, `foul_up_3`, `late_close` | window: period ≥ 4 and ≤ 180 s left; defense trailing in the window; deficit in possessions ⌈max(margin, 0)/3⌉; the defense's own possessions left, clock/28 (window only); deficit minus possessions left (window only); foul-up-3: period ≥ 4, ≤ 24 s, defense leads by exactly 3; late-close: period ≥ 4, ≤ 120 s, abs. margin ≤ 10 | deliberate fouling (Annis, 2006; McFarlane, 2019; Guan & Zhou, 2026) |
| `team_fouls_bonus` | yes | `defense_team_fouls`, `offense_team_fouls`, `defense_in_penalty`, `offense_in_penalty`, `fouls_to_give_defense`, `defense_last2min_foul` | each team's period team fouls; each team's penalty state (NBA Rule 12 B.V); defense fouls to give (0 in the penalty; 1 in the last 2 minutes of a period; else 4 − team fouls, 3 − team fouls in overtime); defense already has a team foul in the last 2 minutes | bonus logic; fouls to give |
| `possession_start` | yes | `prev_end`, `after_timeout`, `prev_possession_seconds` | how the previous decisive event ended (`made_fg`, `made_ft_last`, `missed_fg`, `missed_ft_last`, `turnover_live`, `turnover_dead`, `offensive_foul`, `jump_ball`, `period_start`, `other`); timeout since then; length of the previous possession | transition and dead-ball starts differ |
| `lineup_player_rates` | yes | `def_lineup_commit_sum`, `def_lineup_commit_max`, `off_lineup_draw_sum`, `off_lineup_draw_max` | sum and max over the 5 defenders of shrunk prior fouls committed per on-court defensive possession; the same for the 5 attackers' fouls drawn | stable player differences (Chu & Swartz, 2020) |
| `lineup_profiles` | yes | `off_lineup_rim_share_mean`, `off_lineup_rim_share_max`, `off_lineup_ft_pct_mean`, `off_lineup_ft_pct_min`, `off_lineup_fta_rate_sum`, `def_lineup_reb_share_max`, `off_lineup_reb_share_max`, `off_lineup_usage_max`, `off_star`, `def_star` | attackers' rim-attempt share (≤ 4 ft; mean, max), FT% (mean, min), FTA rate (sum); rebound rate (max, each side); attackers' usage (max); star on offense / defense | rim attempts draw fouls; intentional fouling of poor shooters; bigs; star treatment (Caudill et al., 2014) |
| `player_foul_trouble` | yes | `def_max_pf`, `def_sum_pf`, `def_in_trouble`, `off_max_pf`, `off_in_trouble` | max and sum of the defenders' personal fouls; defenders at or above 2/3/4/5 fouls in Q1/Q2/Q3/Q4+OT; the same max and count for the offense | coaches and players adjust (Maymin et al., 2012) |
| `game_flow` | yes | `game_possessions_so_far`, `game_foul_rate_so_far`, `def_committed_so_far`, `off_committed_so_far`, `foul_differential` | possessions so far; counted fouls (both teams) per possession so far; fouls committed so far by the current defense and by the current offense; foul differential | evening out (Anderson & Pierce, 2009; Noecker & Roback, 2012) |
| `referee_crew` | yes | `crew_rate_mean`, `crew_rate_max`, `crew_rate_min`, `crew_defense_bias` | mean, max and min over the 3 officials of shrunk prior counted fouls per possession; their shrunk prior home-minus-away foul rate, signed toward the current defense | crew tendencies; no prior crew-identity evidence (Section 2.1) |
| `team_prior_rates` | yes | `def_team_commit_rate`, `off_team_draw_rate` | the defense's shrunk prior fouls committed per possession; the offense's shrunk prior fouls drawn | team style |
| `schedule_setting` | yes | `off_rest_days`, `def_rest_days`, `off_season_opener`, `def_season_opener`, `off_b2b`, `def_b2b`, `playoff`, `playoff_game_number`, `era_2021`, `era_2022`, `era_2024b` | rest days (capped at 7) and back-to-back for each team; season-opener flags; playoff; game number in the series; rule eras: season ≥ 2021-22, season ≥ 2022-23, played date ≥ 2024-02-01 | fatigue; rule eras (NBA, 2022; Kram, 2022; Helin, 2024a, 2024b) |
| `team_identity` | no | `offense_team_id`, `defense_team_id` | offense and defense team ids | logistic models only (reference and analysis F) |
| `history_lags` | no | `recent_foul`, `lag_1`, `lag_2`, `lag_3`, `lag_4`, `lag_5`, `lag_6`, `lag_7`, `lag_8`, `lag_9`, `lag_10` | the Stage 5 recent-foul flag (a counted foul in either of the previous two possessions of the game); a counted-foul indicator for each of the previous 1-10 possessions of the game | `plan-stage5-v1`; evening out; analysis L only |
| `crew_pbp_sensitivity` | no | `crew_rate_mean_pbp`, `crew_rate_max_pbp`, `crew_rate_min_pbp`, `crew_defense_bias_pbp` | the `referee_crew` columns with play-by-play crews in every game, current game and history | analysis J(iv) only |

**Groups outside the main model.**
- `team_identity` enters only the reference and the all-feature logistic regression (analysis F). Stage 0 showed it
  makes trees worse on a new season.
- `history_lags` enters only analysis L and its paired test. The cumulative in-game counts stay in `game_flow`.
- `crew_pbp_sensitivity` enters only analysis J(iv). `foul_guard` refuses these columns unless the caller opts into
  that analysis.

**Categorical features.** `prev_end` enters every model as one 0/1 indicator column per category of
`foul_state.PREV_END`, in declared order, at its position in `MAIN_TREE_FEATURES`. It is never missing (`period_start`
when no decisive event precedes the start), so an out-of-list value is an error. Neither tree family uses native
categorical splits. In the project environment, shap 0.54.1 `TreeExplainer` (Lundberg et al., 2020) returned additivity
errors above 2 logits on scikit-learn native categorical splits without raising, against 1e-14 with numeric coding
(synthetic data). The SHAP value of `prev_end` is the sum over its indicators, and grouped analyses treat the indicators
as one column. Team ids enter only logistic models, one-hot with unseen teams as all zeros.

**Missing values.** Trees receive missing values as NaN, with no imputation. Logistic models use training-only median
imputation with missing-value indicators. Networks use NaN → 0 plus a missing indicator. Feature coverage is published
only where missingness does not depend on recorded calls (`feature_coverage.csv`): never for `recent_foul`, and for
the `*_pbp` columns only in 2020-21 and 2021-22. The main crew columns are the one published exception (Section 3.3).

**Schedule details.**
- Rest counts every metadata game of any season on actually played dates, plus the three NBA Cup finals that no archive
  holds (2023-12-09, 2024-12-17 and 2025-12-16; game recaps, `data_cup_finals`), capped at 7. Every season opener gets
  the cap and is flagged by `off_season_opener` / `def_season_opener`, so rest is never missing.
- `playoff_game_number` is the order of the game among the same two teams' games in that postseason; it is missing in
  the regular season.
- The 2024-02-01 era date comes from contemporaneous press reports (Helin, 2024a, 2024b), fixed before any data were
  examined. They report fewer free-throw attempts and less scoring from Feb. 1, 2024. The NBA denied a directive (Helin,
  2024b; Wojnarowski, 2024), so no official date exists. The feature contract names 2024-02-22 (the first game day after
  the 2024 All-Star break; NBA, 2024) as an alternative date; it is not among the frozen analyses A-P.

**Reference context.** The Stage 5 reference columns (`plan_stage5.NUMERIC` plus the two team ids) are contained in the
table and checked row by row against `plan_stage5.context`. The single tolerated difference is `late_close`, which
keeps `plan_stage5`'s NaN where the margin is unknown.

**Not built.**
- `elimination_game`: series state needs earlier games' winners, which are outcomes of locked seasons.
- `empty_arena`: dropped in Stage 2 (Section 3.8). Attendance is not a feature of the main table.

### 4.3 Event-sequence representation

The sequence models (analysis F) read the raw play-by-play before each possession start (`foul_sequences`,
`foul-sequences-v3`).

**Stored per event:** a token (`actionType|subType|descriptor`, lowercased), team side, period, clock, seconds since the
previous event, score margin before the event, a counted-foul flag (earlier events only), shot result, distance and
location, court side, 13 qualifier bits and a possession-start flag. `action_number` is kept for tracing only and is
never a model input.

**Vocabulary.** 190 tokens, built only from included 2020-21 and 2021-22 events. A key seen fewer than 20 times backs
off to `actionType|subType|*`, then to `<UNK>`.

**Slices.** `foul_sequences.slice_batch` returns the last K events strictly before the start event, from the same game,
left-padded with the most recent event last. Slices are offense-relative (side and margin from the offense's view) and
rotated so the attacked basket is on the left. No game id, date, season label or team id is a slice field.

**Network inputs.** Embeddings of the token (dimension 32), team side, shot result and period code (4 each), plus the
declared numeric fields scaled by fixed constants (`foul_spec.SEQUENCE_EVENT_SCALING`), never by data statistics.

**Leakage checks.** Tests delete or mutate the start event and later events and require identical slices of 1, 5 and
200 events. The events and each possession's event positions are outcome-bearing (a fouled possession adds the foul
and its free throws), so they are stored behind the outcome lock.

### 4.4 Leakage controls, outcome lock and pre-registration

1. **Strictly earlier dates.** Prior rates, rest days and the sequence vocabulary use only earlier information.
   - Deleting every game after a cut date leaves every earlier feature row bit-identical on synthetic data. The test
     holds the current game's crew identity fixed as game metadata (its synthetic world includes play-by-play crews) and
     is strict for every other feature.
   - The independent Stage 2 review (development seasons only) recomputed 20 prior-rate columns from the tallies with
     strictly earlier dates (maximum difference 3.9e-16) and the schedule features at 295 cut dates (0 mismatches).
2. **Deletion invariance within a game.** Deleting the start event and everything after it, or mutating the start event
   or its counted-foul status, leaves every earlier possession's state unchanged, on synthetic games and on a real
   2020-21 game. The review repeated the truncation test on 12,049 possessions of 60 development games (including
   overtime and playoff games) with 0 mismatches, and a mutant that lets the start event in was caught.
3. **Forbidden predictors.** `foul_guard.FORBIDDEN_PREDICTORS` and the `TARGET_LIKE` set refuse:
   - outcome columns and foul identities;
   - current-possession counts;
   - call-derived crew sets and crew-status flags (`crew_source`, `crew_known`);
   - any `*_pbp` column outside analysis J(iv).

   Game ids, dates and season labels are keys, never predictors. Rule-era indicators are allowed. Team identity is
   refused in `MAIN_TREE_FEATURES`.
4. **Locked storage.** Every outcome-bearing table (targets, features, prefix lineups, in-game state, per-game tallies,
   the crowd table, event history and its positions) is stored one season per file (`foul-locked-table-v2`, targets
   `foul-targets-v3`). Each file is padded to exactly 64 KiB + per_row × rows bytes, so file sizes depend on row counts
   only. Files are read only through `foul_lock.load_locked_frame`, `foul_lock.load_targets` and
   `foul_sequences.SequenceStore.load`, after `foul_guard.install()`; every loader checks the lock for the requested
   seasons before touching a file. Before every fit, Stage 4 and 5 code checks the feature directory against the
   hashes recorded in the committed Stage 2 report and refuses a mismatch.
5. **Outcome lock** (`foul_lock`, `foul-outcome-lock-v1`). The lock state is derived from git on every check, with a
   trusted git binary in a fixed environment, never from a flag or variable. Any failure keeps the lock on. The rule until
   phase 1 lifted was that no code prints, summarizes, plots or models a target, foul count, WMI or foul-based rate of
   2022-23 to 2025-26. Three exposures under that rule are recorded (Section 3.7): the guard gap, the lineup audit and
   the LL-1 log reads.
   - 2020-21 and 2021-22 are always readable. A season the study does not know is refused.
   - *Phase 1* (2022-23 to 2025-26 locked) lifts only when `main`'s tip, cloned into a fresh temporary directory, holds
     `docs/FOUL_PREDICTOR_SPEC.md` with exactly one hash line equal to the locally computed specification hash, **and**
     every bound repository file is identical to its blob at that tip (git object ids compared, no blob downloaded). A
     hash line pushed without the code and data it binds therefore lifts nothing. Phase 1 also lifts through the
     verified freeze tag, so a clean checkout of the tag does not depend on later commits to `main`.
   - *Phase 2* (2024-25 and 2025-26 locked) lifts only after phase 1, when the freeze tag `foul-spec-v1-freeze` is
     verified on origin by `foul_lock` itself and `foul_freeze.verify()` returns true: at the end of Stage 4.
   - *Phase 3* (2026-27 locked; amendment `foul-predictor-v1.1`, `foul_lock._phase3`) applies only when a complete
     local prospective registry verifies; without one, 2026-27 is not a study season and every read of it is refused.
     It lifts only when phase 2 has lifted, every file of the registry directory on `main`'s tip (cloned fresh) is
     identical to the local file and the local registry verifies against its sha256s, and the checkout is a clean
     checkout of the verified tag with only the registry directory added (the run's single-scoring ledger entry and
     attempt markers are the one exception). Even then, 2026-27 tables are read only from a prospective Stage 2 build
     that `foul_prospective.verify_stage2` accepts (spec §11 and the v1.1 amendment log; Section 4.11).
6. **File guard.** Every study command installs `foul_guard` before running, including inside every process-pool
   worker. It refuses:
   - legacy outcome files and the published explorer's data;
   - the Stage 1 cohort files that hold outcomes, except through `foul_lock`;
   - every locked file outside `foul_lock`, and every file of a superseded Stage 2 run;
   - the L2M box files, except for the declared attendance columns in the crowd stage;
   - copies of Stage 2 outputs (amendment `foul-predictor-v1.1`, addition of 2026-12-12). Unguarded development copies
     of full Stage 2 runs, which held every season's targets and locked tables, were found and removed; `foul_guard`
     now refuses every outcome-bearing file a Stage 2 build writes (matched by name and context, nothing opened to
     decide) anywhere in any checkout of the project, and any `.pkl` or `.npz` whose name holds a season label outside
     `foul_lock`. Allowed places are only the bound runs, the committed Stage 2 report, the bound Stage 1 outputs, a
     verified prospective build and a registered builder's own new run. The guard also wraps `posix.open`, the `open`
     that `bz2` and `tokenize` capture, and descriptor-relative opens (spec, v1.1 amendment log). Stage 4 model,
     runner, replay and freeze outputs are never matched.

   Guard tests check this statically and end to end with decoy files.
7. **Pre-registration and hash binding.** The specification `docs/FOUL_PREDICTOR_SPEC.md` holds the approved bar
   verbatim, and the features, splits, models, grids, seeds, metrics and every secondary analysis.
   `whistle_research.foul_spec.specification()` is its canonical declaration; where prose and declaration differ, the
   declaration governs. The document's hash line is the SHA-256 of that declaration's canonical JSON. The specification
   was first pushed to `main` on 2026-12-11 as `foul-predictor-v1` (`spec_sha256`
   `cf3a680e7c9e5237be14ff6156dda9a4d6ee305d6cf93f5122abcb56ba487819`); as amended by `foul-predictor-v1.1` its
   `spec_sha256` is `520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd`.
   - **Bound repository files:** the specification document and `PROPOSED_BAR.md`; the Stage 1 receipt, every artifact
     it lists and `source_manifest.json`; the committed Stage 2 report (`README.md`, `alignment.json`,
     `feature_coverage.csv`, `lineup_audit.csv`); the source of every study module on the data path (from v1.1 also
     `foul_prospective`) and its `whistle_research` import closure; `requirements.lock` and `requirements-foul.lock`.
   - **Gitignored data** are bound only by hashes inside the declaration: archive, assignments-file, selected-row,
     team-foul-state and cohort-receipt hashes from the Stage 1 receipt, and the Stage 2 receipt and locked-manifest
     hashes from the committed `alignment.json`.
   - The declaration fails closed when a bound file is missing or altered, when the bar block is not byte-equal to
     `PROPOSED_BAR.md`, when the feature groups or the crew rule differ from the declared ones, or when a pinned
     version differs. Stage 4 and 5 code imports every constant from `foul_spec` and never copies it.
   - `PYTHONPATH=src .venv/bin/python -m whistle_research.foul_spec --check docs/FOUL_PREDICTOR_SPEC.md` verifies the
     hash line, the verbatim bar, the feature-group table, a heading for every secondary analysis and the key constants
     in the prose.
8. **Amendments.** Any later change to a bound file is a dated, versioned amendment appended to the specification,
   reflected in `foul_spec` and pushed before the freeze. Each amendment changes the specification hash, and phase 1
   stays or returns in force until the amended document and every bound file are pushed. Joe Xiao's input may only add
   declared secondary metrics or analyses. The approved bar never changes, and nothing changes after the freeze.
   - **`foul-predictor-v1.1`** (2026-12-11, with a `foul_guard` addition and its review fixes of 2026-12-12; pushed to
     `main` before the freeze). It adds the prospective path that spec §12 requires before the freeze: the bound module
     `foul_prospective` (a data-only registry for 2026-27 in `research/foul_prospective_2026_27/`, a registry overlay
     that feeds the frozen Stage 1 and Stage 2 builders without editing them, the Stage 1 gates with an outcome-free
     completeness check, and a registry-driven build path whose Stage 2 output must reproduce the bound seasons'
     content exactly), outcome-lock phase 3, the runner interface for 2026-27, a third pre-freeze requirement (a dry
     run of that interface), and the Stage 2 copy rule of item 6. Unchanged: the bar, question, targets, features,
     splits, models, grids, seeds, metrics, analyses A-P, the decision rules, lock phases 1 and 2, and the bytes of the
     Stage 1 and Stage 2 builders `foul_archives`, `foul_metadata`, `foul_cohort`, `foul_parser`, `foul_stage1`,
     `foul_state`, `foul_sequences` and `foul_features`; `foul_stage2` (the Stage 2 report) changed:
     `PROTECTED_AUDIT_SEASONS` (spec, amendment log).

   At the freeze tag (`2fd449d`) the specification is `foul-predictor-v1.1` (`spec_sha256`
   `520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd`). It includes amendment v1.1 and no other.

### 4.5 Models

**Table 6. Models.**

| Model | Specification |
|---|---|
| Base rate | constant prediction equal to the pooled `y_any` rate of the training rows used to fit that model; for the final model, all selected possessions of the 2020-21 to 2023-24 regular seasons and playoffs |
| **Reference** (frozen) | the `plan-stage5-v1` context logistic regression (Model A), imported unchanged from the hash-bound `plan_stage5` module (sha256 `93534387…a7d2`), not re-implemented. Columns: `plan_stage5.NUMERIC` (offense home, period, clock, offense margin, clock², margin², playoff, both teams' period team fouls and penalty states, late-close) and offense and defense team ids. Design: 12 numeric columns, 12 fixed missing indicators, 2 team ids. Training-only median imputation, standardization, one-hot teams with unseen teams as zeros; L2, C = 0.1, lbfgs, `max_iter` 2,000, no class weights, no recalibration. Refit on exactly the main model's training rows in every fit, scored on exactly the test rows, paired by (`game_id`, `possession_number`). A row-set difference or nonconvergence withholds the comparison; `max_iter` is never changed |
| **Main: gradient-boosted trees** (Friedman, 2001) | scikit-learn `HistGradientBoostingClassifier` (HGB; Pedregosa et al., 2011) or LightGBM (Ke et al., 2017), whichever configuration scores best on the tuning fold (Section 4.6), on `MAIN_TREE_FEATURES` (no team identity, history lags or play-by-play crews), with `prev_end` as indicator columns and missing values as NaN. **Chosen in Stage 4: LightGBM configuration `lightgbm-024`** (`num_leaves` 31, learning rate 0.03, `min_child_samples` 100, λ_L2 0, feature fraction 0.8) with n* = 447 iterations, and no recalibration (Section 4.6, Table 11) |
| Logistic, all features (F) | `MAIN_TREE_FEATURES` plus team identity; training-only median imputation with missing indicators, standardization, one-hot `prev_end` and teams; L2, C ∈ {0.01, 0.1, 1} chosen on 2023-24 (first value on ties), lbfgs, `max_iter` 5,000; a fit that does not converge is withheld. Chosen: C = 0.01 |
| Best HGB, best LightGBM (F) | each family's best tuning-fold configuration, refit on all training seasons with its own iteration count. Chosen: `hgb-013` (L2 1, learning rate 0.03, 63 leaves, 100 samples per leaf; n* = 275) and `lightgbm-024` (the main configuration) |
| Sequence and feature networks (F) | five PyTorch (Paszke et al., 2019) networks: `seq_only_gru`, `seq_only_transformer`, `nn_features`, `nn_fused_gru`, `nn_fused_transformer` (Section 4.6). Chosen configurations and epochs e*: `gru_k200_l2_h64` (6), `transformer_k50_l1_h64` (10), `features_only` (5), `gru_k100_l1_h128` (5), `transformer_k50_l2_h128` (6) |

**Early-stopping holdout.** `foul_spec.holdout_size(n)` = max(1, floor(0.1 n + 0.5)) of the fit's training games (at
most n − 1), chosen at game level by a permutation of the games sorted by `game_id`
(`numpy.random.default_rng([SEED, 11])`). On the tuning fold it is the same holdout for every configuration and both
families.

**Tree grids** (tuning fold only).
- **HGB** (36 configurations): learning rate {0.03, 0.06}; max leaf nodes {15, 31, 63}; min samples per leaf {100, 400,
  1,600}; L2 {0, 1}. Fixed: log loss, no depth limit, all features per split, 255 bins, no class weights, no
  categorical features. Up to 3,000 iterations with early stopping on the holdout (50 iterations without improvement,
  tolerance 0).
- **LightGBM** (72 configurations): leaves {15, 31, 63}; learning rate {0.03, 0.06}; min child samples {100, 400,
  1,600}; λ_L2 {0, 1}; feature fraction {0.8, 1}. Fixed: binary objective, binary log loss, gbdt, no depth limit, 255
  bins, no bagging, `min_sum_hessian_in_leaf` 1e-3, deterministic, row-wise. Up to 3,000 rounds with early stopping on
  the holdout (50 rounds, minimum improvement 0). If LightGBM cannot be imported, the tuning is withheld rather than
  reduced to one family.
- **Best iteration.** n* = 1 + the index of the first minimum of the holdout log losses (both families).

**Networks** (`foul_spec.sequence_models()`).
- **Heads.** `seq_only`: encoder summary → head. `nn_features`: `MAIN_TREE_FEATURES` only (standardized on training
  statistics, clipped to ±10, NaN → 0 plus a missing indicator, `prev_end` one-hot) → a feature layer Linear(n, 128),
  GELU (Hendrycks & Gimpel, 2016), dropout 0.1 → head. `nn_fused`: the encoder summary concatenated with the same
  feature layer → head. The head is Linear(·, 128), GELU, dropout 0.1, Linear(128, 1).
- **Encoders.** GRU (Cho et al., 2014; summary = output at the most recent event) and a pre-norm (Xiong et al., 2020)
  Transformer encoder (Vaswani et al., 2017; 4 heads, feed-forward 2 × hidden, learned positional embeddings, a
  learned summary token after the most recent event, padding masked).
- **Grid** per (head, encoder): K {50, 100, 200} events; layers {1, 2}; hidden size {64, 128} (12 configurations);
  `nn_features` has one configuration.
- **Training.** AdamW (Loshchilov & Hutter, 2019), learning rate 0.001, weight decay 0.01, batch 512, gradient-norm clip
  1.0, no schedule, binary cross-entropy on the logit.

**Threads.** LightGBM uses 8 threads with deterministic mode. Every HGB fit and predict runs inside
`threadpoolctl.threadpool_limits(8)`. The limits are recorded in every receipt.

### 4.6 Tuning on 2023-24

**Tuning fold.** Every hyperparameter, the learner family, iteration counts, the calibration decision, the network
configurations and epochs, and the logistic C of analysis F are chosen only on a fold that fits on 2020-21 to 2022-23
(regular season + playoffs) and evaluates on 2023-24.

**Trees.**
- **Tuning score.** For each configuration, a refit on all tuning-fold training rows (holdout included) for exactly n*
  iterations, without early stopping, scored by log loss on 2023-24. This is the recipe of the final model.
- **Selection.** The configuration with the lowest 2023-24 tuning score over all 108 wins, and its family becomes the
  main learner. Exact ties go to HGB, then to the first configuration in grid order. Each family's best configuration
  is kept for analysis F.
- **Final model.** Refit on all four training seasons with the chosen configuration and the tuning-fold n*, without
  early stopping.

**Calibration.** Decided out of fold, on training seasons only, from 2023-24 predictions of the chosen tuning refit
(which never saw 2023-24).
- Fit the unpenalized logistic regression y ~ a + c·`era_2024b` + b·logit(p) on clipped probabilities, by IRLS
  (`foul_spec.calibration_fit`); b is the calibration slope of Cox (1958) (see also Van Calster et al., 2019).
  `era_2024b` is 0 on every row the tuning refit was trained on, so that refit cannot represent the February 2024
  level shift (Helin, 2024a, 2024b); c absorbs it. Neither the decision nor the map carries c into the final
  model, which learns `era_2024b` from 2023-24.
- Slope b inside [0.9, 1.1] (inclusive): no recalibration. Otherwise Platt scaling (Platt, 2000) with a and b from that
  fit: p_cal = sigmoid(a + b·logit(clip(p_final))). Isotonic scaling is not used.
- `plan_stage5`'s calibration slope and intercept on the same rows are reported next to it and decide nothing.
- The Platt map applies to the final main model only (and to its out-of-fold predictions for the classification
  threshold). Every variant, family and network comparison uses raw probabilities, so the calibration decision never
  enters a group or family contrast.

**Networks.** Early stopping on the main early-stopping holdout, with log loss after every epoch; training stops after
2 epochs without a strict improvement and keeps the best epoch.
- Step (a): every configuration on a 50% whole-game subsample of the non-holdout tuning-fold training games, at most 6
  epochs.
- Step (b): the 2 best step-(a) configurations retrained on all non-holdout tuning-fold training games, at most 15
  epochs (`nn_features`: step (b) only).
- The lowest 2023-24 log loss in step (b) (ties: grid order) fixes the configuration and the epoch count e*. Each of
  the five final networks is refit on all training seasons for exactly e* epochs, without early stopping.
- `torch.manual_seed(SEED)` before each network is built; batch order is the same for every configuration. Training
  runs on Apple MPS when available, else CPU (recorded). MPS training is not bit-reproducible, so the frozen weights
  are the reference, and frozen networks score on the CPU.

**Seeds and clipping.** SEED = 20261211 (the Stage 0 seed) everywhere. Every random generator is
`numpy.random.default_rng(foul_spec.stream(name, *indices))` = `[SEED, …]`, with the layouts declared in
`foul_spec.STREAM_LAYOUT`. Every probability, the reference's included, is clipped to [10⁻⁶, 1 − 10⁻⁶] before any
metric (rank metrics included), and before and after the Platt map.

**Stage 4 tuning-fold previews.** Stage 4 reports, labelled as tuning-fold results: the selection table (all 108 tree
configurations with n*, holdout log loss and tuning score), the calibration decision, the family comparison on 2023-24
(reference, main raw and calibrated, best HGB, best LightGBM, the all-feature logistic for each C, the five networks),
analysis A's drop-group refits and C's permutation importance on the tuning fold, M's 2023-24 learning-curve points,
and precision-recall curves. They select the configuration under the declared rules and preview rankings. They are not
held-out evidence, because 2023-24 is a training season of the final model, and they cannot change the analysis list,
the selection rules, the calibration rule or any constant.

**What the tuning fold chose** (Stage 4; tuning-fold results, Section 6.2;
`research/foul_predictors_2026_12_11/stage4/tuning_preview.md`). The selection and calibration rules above were
applied once, as declared, by `foul_model` and `foul_seqmodel`; an independent recomputation (scikit-learn metrics, an
own bootstrap, the selection and step-(b) rules re-applied to the logs, the calibration refit with scikit-learn)
agreed.
- **Main learner.** LightGBM `lightgbm-024` had the lowest 2023-24 tuning score of all 108 tree configurations
  (0.436049; the 108 scores span 0.000587), with n* = 447. No configuration reached the 3,000-iteration cap, and none
  was withheld. LightGBM is therefore the main family, and every refit variant (A, B, H, the offsets of I, J and L,
  J(iv), L's added group and M) uses its hyperparameters with its own early-stopped iteration count.
- **Calibration.** The calibration fit of the chosen tuning refit on 2023-24 gave a = 0.05812, c = −0.05864 and slope
  b = 1.05660, inside [0.9, 1.1]: **no recalibration**. There is no Platt map, so the final main model's probabilities
  are its raw probabilities (the runner's `p_main` equals `p_main@raw`), and the probabilities that E and the
  classification threshold call calibrated are the raw ones.
- **Final fits.** The final main model, every variant, the families of F and the five networks were refit on all four
  training seasons with these choices (Stage 4 `fit-all`). The fit-all files were regenerated at the final freeze
  candidate (`final_v5`, at `f20b9ce`): every sidecar's module hashes equal the candidate's files, and every model file
  is byte-identical to the earlier `final_v4`. The five networks were copied from `final_v4`, because MPS training is
  not bit-reproducible and the frozen weights are the reference. The freeze commit holds the final main model
  (`models/main.pkl`, sha256 `954fd806edeebf27c141f0991dfb8858a83fa0c79ed712dd37e56e08fdf68766`), the reference
  (`models/reference.pkl`, `4b080f034437eb1615b27a23c9697bb1e66c340390f14674e51218fa8f8ce59b`) and the five networks.
  The manifest binds every one of the 122 files of the model directory (125.7 MB) by sha256 (Section 4.11).

The preview was computed under `foul-predictor-v1` (`cf3a680e…`); amendment `foul-predictor-v1.1` changed no feature,
model, grid, seed or analysis, so the same configuration is selected.

**Unlocking 2022-23 and 2023-24.** These seasons are training data, but they were under the phase-1 lock until the
specification and every bound file were on `main`. Stage 4 therefore ran only after phase 1 lifted. The test seasons
stayed locked until the freeze tag.

### 4.7 Primary evaluation and the approved bar

**Primary metric.** The held-out McFadden log-loss skill (McFadden, 1974):

  skill = 1 − LL_model / LL_base,

where:
- LL is the mean over a test season's possessions of −[y ln p + (1 − y) ln(1 − p)], natural log, with p clipped to
  [10⁻⁶, 1 − 10⁻⁶];
- LL_base is the log loss on the test rows of a constant prediction equal to the pooled `y_any` rate of the training
  rows used to fit that model (for the final model, 2020-21 to 2023-24, regular seasons and playoffs).

Log loss is a strictly proper scoring rule (Good, 1952; Gneiting & Raftery, 2007), and on a fixed test set skill is a
decreasing affine function of log loss, so it ranks models exactly as log loss does. It rewards both ranking and
calibration, and log loss is what the models minimize. (The skill score itself is not a proper scoring rule in general;
see Section 2.8.)

**Paired comparison.** The main model and the reference score the same possessions. The reference is refit on
exactly the training rows of the final main model (all selected possessions of 2020-21 to 2023-24) in the same Stage 4
fit, frozen with it, and scored on exactly the test rows; the runner checks that both prediction vectors cover the
season's feature rows one to one and pairs them by (`game_id`, `possession_number`) (spec §6). The per-possession
difference d_t = ℓ_model,t − ℓ_ref,t is averaged over the test season.
- **Bootstrap.** A whole-game (cluster) percentile bootstrap (Efron, 1979; Davison & Hinkley, 1997; Field & Welsh,
  2007). For test season k (k = 1 for 2024-25, 2 for 2025-26, 3 for 2026-27), `rng =
  numpy.random.default_rng([SEED, k])` makes one call `rng.integers(n_games, size=(2000, n_games))` over the season's
  games sorted by `game_id`; row r is resample r.
- Per resample, the statistic is the sum of the resampled per-game loss-difference sums divided by the sum of the
  resampled per-game possession counts.
- The interval is the two-sided 95% percentile interval (`numpy.quantile`, linear, at 0.025 and 0.975).
- Resampling whole games respects within-game dependence. Intervals are conditional on the fitted models.
- Every paired bootstrap on a full test season (primary, ΔAUC, A, B, F, J(iv), L) reuses this draw matrix.

**The bar.** The bar was written and committed (`048e730`) before any multi-feature model was fitted. Ryan Kalfus, the
project owner, approved it on 2026-12-11. It is reproduced here verbatim from
`research/foul_predictors_2026_12_11/PROPOSED_BAR.md` (sha256
`ebee8be1e59bca6c1a269b33c01f651c16e535eb72466f24d2fdfd58528efefb`), the same block the specification copies
byte for byte in its Section 1.

<!-- BAR-VERBATIM-START -->
> # Proposed "good enough" bar — foul-predictor study
>
> Written 2026-12-11, BEFORE any multi-feature model was fitted on any season. Status: **APPROVED by Ryan (project owner) on 2026-12-11**, with his tutor's informal agreement, including the clarifications below. It is copied verbatim into the hash-bound spec, which is pushed before any test-season outcome is read.
>
> **Primary metric:** held-out log-loss skill over the training base rate, i.e. McFadden pseudo-R² = 1 − LL_model / LL_base_rate. It is a proper scoring rule, rewards both ranking and calibration, and is what the models minimize.
>
> **Pass, both required, on the held-out test seasons:**
>
> 1. **Statistical:** the 95% whole-game bootstrap interval of the paired log-loss difference (full model − frozen context-only logistic baseline) lies entirely below 0.
> 2. **Practical:** McFadden skill ≥ 0.02 (≈ ROC AUC 0.61 for a calibrated model at a 17% foul rate; the Stage 5 context model reached ≈ 0.006 / AUC 0.55).
>
> **Secondary (reported, not pass/fail):** ROC AUC, PR AUC (average precision) against the ≈ 0.17 base rate, Brier skill score, calibration slope and intercept, and a classification report (precision, recall, F1, confusion matrix) at a threshold chosen on training data only.
>
> **Why not accuracy or F1 as the bar:** at a 17% foul rate, "always no foul" is 83% accurate, and F1 depends on a chosen cut-off rather than on the probabilities.
>
> **Why 0.02 and not a published sports benchmark:** published AUCs of 0.70–0.80 (xG, VAEP, shot models) condition on information inside the play; this study stops at possession start, and recorded calls carry irreducible noise. 0.02 is about 3× the context model's skill: a clear, practically visible improvement.
>
> ## Clarifications added 2026-12-11, after Stage 0 development results
>
> These were written after the development-season (2020-21/2021-22) results were seen. That is allowed under the protocol, because no test season has been read. **The metric and the 0.02 value are unchanged.** The changes resolve ambiguities that an independent review found.
>
> - **Base rate:** LL_base is the log loss on the test rows of a constant prediction equal to the pooled foul rate of the training seasons used to fit that model (2020-21..2023-24 for the final model).
> - **Statistical condition:** the two-sided 95% whole-game percentile bootstrap interval (2,000 resamples) of the mean per-possession log-loss difference (model − frozen Stage 5 context logistic) lies entirely below 0.
> - **Applied to each test season separately.** The test seasons are 2024-25 (regular season + playoffs) and 2025-26 (regular season + playoffs). Both are retrospective, with exposures declared in docs/EXPOSURE_INVENTORY.md. The original line above named "2022-23..2024-25"; the plan's split (train 2020-21..2023-24, tune on 2023-24) supersedes it. The 2026-27 season is pre-registered as the prospective test once it is complete.
> - **Decision categories (approved):**
>   - *Useful:* both conditions hold in both test seasons.
>   - *Real but below the bar:* the statistical condition holds in both seasons, but McFadden skill is below 0.02 in at least one.
>   - *Unsupported:* the statistical condition fails in both seasons.
>   - *Inconclusive:* any other split between seasons.
> - **The AUC equivalence is removed.** "0.02 ≈ AUC 0.61" holds only under an idealized binormal model; Stage 0 reached 0.020 at AUC 0.585. The bar is defined on log-loss skill alone.
<!-- BAR-VERBATIM-END -->

*Note on the quoted bar.* The bar's "Stage 5 context model reached ≈ 0.006 / AUC 0.55" was written before any Stage 0
model had run: it first appears in `048e730` (2026-12-11 08:43:59 US Eastern), while the Stage 0 model log was created
at 08:46:56 and its first result file (`logistic_context` McFadden 0.00557) was written at 08:55:18. The figure's source
was not recorded; it may be an earlier context-model run. The `plan-stage5-v1` report, read for Table 9, was checked
against it (Section 5.4). Its Model A log losses give a McFadden skill of 0.0057 pooled and 0.0057, 0.0059 and 0.0056 by
test fold (arithmetic on `model_result.json`; Table 9b), consistent with "≈ 0.006". The report computes no AUC, so "AUC
0.55" has no counterpart there, and the source of the quoted pair remains not recorded. Stage 0 later reached McFadden
0.0056 and AUC 0.554 for the context model on the 2021-22 development season (Appendix B). The bar's 0.02 and its rule
do not depend on this figure; only the rationale quotes it.

**Structured restatement** (owner, 2026-12-11; `specification()["bar"]["restatement"]`).
- **Reference.** The Stage 5 context-only logistic regression, refit on exactly the same training rows as the main
  model, scored on exactly the same test rows, paired by possession.
- **Statistical condition.** The upper endpoint of the two-sided 95% whole-game percentile bootstrap interval (2,000
  resamples) of the mean per-possession difference logloss(model) − logloss(reference) is below 0.
- **Practical condition.** McFadden skill ≥ 0.02, compared unrounded.
- **Applied to each test season separately.** A test season is its regular season plus playoffs combined: 2024-25 and
  2025-26. The 2025-26 playoffs are incomplete: round 1 complete; round 2 partial (CLE–DET missing 4 games, MIN–SAS 3,
  LAL–OKC 1, NYK–PHI 1); conference finals (OKC–SAS, CLE–NYK) and Finals (NYK–SAS) missing; the cut is by date (the
  archive ends 2026-05-09; the missing games are 2026-05-10 to 2026-06-13), not by outcome.
- **Decision categories** (`foul_spec.decision_category`):
  - *useful*: both conditions hold in both test seasons;
  - *real but below the bar*: the statistical condition holds in both, and skill is below 0.02 in at least one;
  - *unsupported*: the statistical condition fails in both;
  - *inconclusive*: any other combination.
- **Withheld.** If a test season's comparison is withheld (a row-set difference or reference nonconvergence), the
  decision is reported as *withheld* with its reason. That is not one of the four categories; the other season's
  conditions are still reported.
- **Prospective.** 2026-27 (regular season + playoffs) is scored once with the same frozen code when it is complete and
  archived upstream (Section 4.11).
- The AUC equivalence is removed; the bar is defined on log-loss skill alone.

**Reporting rules.**
- The decision category comes only from the pre-selected final main model. The bar conditions of every other model or
  family are descriptive and never change it.
- Every number is reported whatever the category.
- Test 2 carries the 2025-26 playoff coverage note wherever it is reported.
- Nothing is refit or re-run after a test season is scored, except the independent replay (analysis P), the one
  permitted second scoring.

### 4.8 Secondary metrics

These are reported for each test season and are not pass/fail:
- ROC AUC; PR AUC (average precision), whose baseline is the season's prevalence (Saito & Rehmsmeier, 2015); Brier
  skill = 1 − Brier(model) / Brier(constant training base rate) (Brier, 1950);
- calibration slope and intercept (the `plan_stage5` functions; Cox, 1958; Van Calster et al., 2019);
- a reliability table of 10 equal-count bins (rows sorted by predicted probability, ties by `game_id` and
  `possession_number`): count, mean prediction, observed rate;
- paired ΔAUC (model − reference) with the primary draw matrix: per resample, the exact Mann-Whitney AUC of the
  resampled games (Bamber, 1975; Hanley & McNeil, 1982);
- the paired DeLong test (DeLong, DeLong & Clarke-Pearson, 1988), computed with Sun & Xu's (2014) algorithm, as a
  sensitivity check only, because it treats possessions as independent;
- a classification report (precision, recall, F1, confusion matrix) at the threshold t that maximizes F1 of the main
  model's out-of-fold predictions on the training seasons. The folds are 5 groups of whole training games (fold = rank
  mod 5 of a permutation of the sorted game ids, `[SEED, 12]`), with the final configuration, fixed n* and the Platt
  map if recalibration was chosen. A possession is predicted positive iff p ≥ t; ties go to the smallest t.

Every metric is reported overall and separately for:
- end-game possessions (`endgame_window` = 1: period ≥ 4 and ≤ 180 s left, that is, the last three minutes of the
  fourth quarter and of each overtime);
- all other possessions.

Tables 13, 13b and 13c report them, with PR AUC next to its baseline, the prevalence; Table 14 gives the classification
report. The runner computes the paired DeLong test for whole seasons only, and the subsets' 10-bin reliability tables
are in each season's runner `secondary_metrics/result.json`, whose sha256 the results bundle lists.

Subset intervals resample the subset's games with `[SEED, k, 1000 + j]`, where j is the subset's index in
`foul_spec.SUBSETS`.

### 4.9 Pre-declared secondary analyses

**Frozen list.** The list A-P below is frozen with the specification; its exact constants are in
`specification()["secondary_analyses"]`. Variant models are trained in Stage 4 on training data only, and test seasons
are scored only by the one-time Stage 5 runner. Every refit variant of the main model uses the main family and
hyperparameters, re-selects its iteration count with the tuning-fold early-stopping rule on its own columns, is refit
on all training seasons and is compared on raw probabilities. None of these analyses can change the primary decision.

**How the runner executes A-O.** Each analysis is one frozen step of `foul_runner` (`step_drop_group` …
`step_playoffs_alone`; the hook table is in the freeze manifest), run in declared order after the primary step and the
Section 4.8 metrics; O runs only for 2025-26, and P is the separate replay script. Variant, family and network
contrasts use raw probabilities (`p_main@raw` where the main model is one side); the primary analysis, G, N and O use
the final main model `p_main` (equal to `p_main@raw` here, Section 4.6). A step that fails writes its traceback and the
remaining steps still run; a frozen fit that was withheld (for example a nonconverged logistic) makes that comparison
withheld, not failed; a SHAP additivity failure withholds D and every read that ranks or plots by it. Each step writes
`<step>/result.json`, whose sha256 the season's receipt and the results ledger record.

**Multiplicity.** Eleven groups are tested per season in A. Ablation intervals are therefore reported at 95% and 99.5%,
with two-sided bootstrap p-values p = min(1, 2·min(1 + #{d* ≤ 0}, 1 + #{d* ≥ 0}) / (B + 1)), B = 2,000 (Davison &
Hinkley, 1997), Holm-adjusted (Holm, 1979) across the 11 groups within each test season.

**Table 7. Pre-declared secondary analyses and where their results appear.**

| Id | Analysis | Results in |
|---|---|---|
| A | **Drop-group refit ablation.** Each of the 11 main groups is dropped in turn and the model refit. Statistic: mean[logloss(without group) − logloss(full)] per test season (positive: the group adds held-out information), with 95% and 99.5% intervals from the primary draw matrix and Holm-adjusted p-values (Holm, 1979) | Table 15 |
| B | **Context plus one group.** Context = `game_clock_score` + `team_fouls_bonus` (trees). Each of the other nine main groups is added singly and paired against the context-only trees (95% intervals). Correlated groups can hide each other in A; B shows each group's information on its own | Table 16 |
| C | **Grouped permutation importance** (descriptive; Breiman, 2001). The final main model with one group's columns permuted jointly (`prev_end`'s indicators as one column), 5 repeats, one generator per season (`[SEED, k, 2000]`); mean log-loss increase. Descriptive, because permuting correlated features creates unrealistic rows (Hooker, Mentch & Zhou, 2021) | Table 16b, Figure 6 |
| D | **SHAP** (Lundberg & Lee, 2017). Exact path-dependent TreeSHAP (Lundberg et al., 2020) on the final main booster's raw log-odds (before any Platt map). Mean abs. SHAP per feature on a 50,000-possession sample per test season (`[SEED, k, 3000]`). Interaction values on a 5,000-row sample (`[SEED, k, 3001]`) for `clock` × `offense_margin`, `defense_in_penalty` × `clock`, `deficit_vs_time` × `clock` and `foul_differential` × `clock`, plus the top 5 other pairs by mean abs. total interaction; I(ii)'s `off_lineup_ft_pct_min` × `endgame_window` is reported too. Every call passes an additivity check (≤ 1e-6) or its output is withheld for that season, with every read that ranks or plots by it | Tables 17a-b, Figure 7 |
| E | **Partial dependence and ICE** (descriptive; Friedman, 2001; Goldstein et al., 2015) for the top 8 features by mean abs. SHAP, on calibrated probabilities over a 20,000-row sample (`[SEED, k, 3002]`). Grid: all distinct values if fewer than 20, otherwise 20 equally spaced points between the 5th and 95th percentiles; the prediction with the feature set to missing is a separate labelled value. ICE summary: 10th, 50th and 90th percentiles of centred curves. Withheld if D is withheld | Figure 8 |
| F | **Model families on identical rows.** Logistic (all features), best HGB, best LightGBM and the five networks. Paired tests: `nn_fused_gru` − `nn_features` and `nn_fused_transformer` − `nn_features` (does raw event history add information?), each fused network − main model, and each family and network − reference, all on raw probabilities | Tables 18-18b |
| G | **Where predictability lives.** For the final main model and the reference: end-game vs other; periods 1, 2, 3, 4 and overtime; regular season vs playoffs; season; rule era (`era_2020_21`; `era_2021_22`, the foul-baiting emphasis; `era_2022_23_to_shift`, the take-foul rule to 2024-01-31; `era_post_shift`, from 2024-02-01; Helin, 2024a, 2024b). Both test seasons lie wholly in the last era; training-season results come from the 5-fold out-of-fold predictions and are labelled out of fold. Metrics: McFadden skill against the training base rate and the training subset base rate, AUC, and the paired difference vs the reference | Table 19 |
| H | **Foul types.** `y_shooting` and `y_nonshooting` models with the main family, hyperparameters and features; iteration count re-selected per target; base rate = that target's pooled training rate. McFadden skill, AUC and the top 10 features by mean abs. SHAP (under D's additivity check) | Table 20 |
| I | **Players.** (i) Logistic regression with offset logit(main model refit without `lineup_player_rates` and `lineup_profiles`; out of fold on training, final model on test) and one on-court indicator per defender and per offensive player with ≥ 2,000 training on-court possessions; ridge penalty (le Cessie & van Houwelingen, 1992) λ ∈ {10, 30, 100, 300, 1,000, 3,000, 10,000} by 5-fold game-grouped CV (ties: larger λ); intervals from 200 game-bootstrap refits (Field & Welsh, 2007); top and bottom 20 per side; test-season replication by Pearson and Spearman correlation with the training effects. (ii) Lineup profiles via SHAP, PDP and the `lineup_profiles` ablation: bigs (rebound and rim-share features); hack-a-player (PDP of `off_lineup_ft_pct_min` outside the last 2 minutes of each period, `clock` > 120); intentional fouling when trailing (that PDP on end-game rows, and the `off_lineup_ft_pct_min` × `endgame_window` interaction). (iii) Stars and usage: SHAP and PDP of `off_star`, `def_star`, `off_lineup_usage_max` | Tables 21-21b, Figure 9 |
| J | **Referees** (metadata crews; unknown-crew games excluded from (i) and (ii) and counted). (i) Variance component: logit P(y = 1) = logit(p_offset) + b0 + the sum of the game's three official effects + a game effect, with p_offset from the main model refit without `referee_crew`; maximum Laplace-approximate marginal likelihood (lme4 `glmer` style; Bates et al., 2015). Reported: the officials' SD and variance on the logit scale with a 95% profile-likelihood interval, the game SD, and the officials' share of between-game variance 3s_o² / (3s_o² + s_g²); on the pooled training seasons (out-of-fold offsets) and each test season. A `statsmodels` (Seabold & Perktold, 2010) variational fit is a cross-check only. (ii) Per-official conditional modes and conditional SDs (empirical Bayes), top and bottom 10 with games officiated. (iii) The `referee_crew` entries of A and B. (iv) Sensitivity: the main model refit with `crew_pbp_sensitivity` in place of `referee_crew`, paired against the main model | Tables 22-22b |
| K | **Crowd** (L2M attendance subset only; selection stated; never imputed). Unpenalized logistic GLM, cluster-robust by game (Liang & Zeger, 1986; Cameron & Miller, 2015), of the target on `defense_home`, attendance = log(1 + attendance) centred at its mean, and `defense_home` × attendance, with the Stage 5 context covariates minus home and teams. No empty-arena term. Fit sets: the pooled training seasons and 2024-25 (regular season only); 2025-26 has no L2M attendance and is reported as missing. Plus, on all games, the home effect by season, and the contrast of 2020-21 with 2021-22 to 2023-24 from a pooled training model with season fixed effects and `defense_home` × 1{2020-21} | Tables 23-23b |
| L | **Evening out and history.** Two logistic regressions with offset logit(main model refit without `game_flow`): (a) `foul_differential` + `recent_foul` (comparable with `plan-stage5-v1`); (b) `foul_differential` + `lag_1`-`lag_10`, without `recent_foul`. Same rows for both (rows with a missing lag or covariate excluded and counted); 95% intervals from 200 game-cluster bootstrap refits (Field & Welsh, 2007; Cameron, Gelbach & Miller, 2008), plus game-clustered SEs (Liang & Zeger, 1986; Cameron & Miller, 2015). Plus the `history_lags` group added to the main model, paired against the main model | Tables 24-24b |
| M | **Learning curve** (descriptive). The main configuration on nested random subsets of training games (fractions 0.1, 0.2, 0.35, 0.5, 0.75, 1.0; 3 seeds), n* re-selected by the same early-stopping rule. Scored on 2023-24 (Stage 4) and on the test seasons (subset models frozen at the freeze). Fit skill(n) = a − b·n^(−c) over training possessions; extrapolated skill at 2× and 5× the full training size | Tables 25-25b, Figure 10 |
| N | **Calibration.** Reliability plots and tables, slope and intercept, and the classification report (Section 4.8); overall, end-game and other | Table 14, Figure 4 |
| O | **2025-26 playoffs alone** (descriptive; not a bar test). Primary and secondary metrics of the final main model and the reference on the 31 included 2025-26 playoff games, bootstrapped within them (`[SEED, 2, 1008]`). Coverage stated with every result (Section 3.1) | Table 26 |
| P | **Independent replay** (Section 4.10) | Table 27 |

### 4.10 Independent replay (analysis P)

A separate script, `research/foul_predictors_2026_12_11/stage5/independent_replay.py`, with its own target, feature,
model, metric and bootstrap code, reproduces the primary results of both test seasons. It checks the analysis code, not
the reconstruction.
- **Imports.** From `whistle_research` it may import only the guard, the lock, verified archive reading and the
  reconstruction (`foul_guard`, `foul_lock`, `foul_archives`, `foul_parser`, `possessions`, `reconcile`). The study's
  state, feature, model, evaluation, specification and team-foul modules are forbidden; the static import graph is the
  enforced check.
- **Targets** are re-derived from the raw archive events by the replay's own code and compared row by row with
  `foul_lock.load_targets`; any difference fails the replay.
- **Features and reference.** Its own implementation of `MAIN_TREE_FEATURES`, including its own team-foul, penalty and
  fouls-to-give rules, and of the reference, reimplemented from the declared constants with scikit-learn directly.
- **Models.** It refits the final main model and the reference with the frozen family, hyperparameters, n*, `prev_end`
  encoding, thread settings and Platt coefficients read from the freeze manifest. Nothing is re-tuned.
- **Bootstrap.** Its own implementation with `[SEED, k]`.

**Agreement criterion** (declared in advance):
- the same decision category;
- abs. Δ McFadden skill ≤ 0.002 per season;
- every Δ log-loss interval endpoint within 0.0005 (float slack 1e-12).

A failed agreement is reported next to the primary result as "not reproduced", with the differences; it never replaces
the primary result.

**Once per season, in a fixed order.** The replay runs once per test season, after that season's runner receipt, in the
order runner 2024-25, replay 2024-25, runner 2025-26, `foul_runner --decide`, replay 2025-26 (with the 2024-25 replay
receipt as its prior receipt, so the decision category is compared once both seasons exist). Before anything is read
it requires the outcome lock, evaluated in a separate guarded child interpreter so the replay process never imports
`foul_spec` or `foul_freeze`, to have lifted phase 2 through the verified tag; its own bytes to equal the freeze
manifest's entry; the season's `scoring_completed` entry under the same freeze; and every input path inside the
checkout whose git state decides the lock. Only then does it create a one-time marker `replay-<season>.json` beside
the runner's attempt markers; its receipt records, by sha256, the runner results it compared with.

### 4.11 Freeze protocol, single scoring and the prospective season

**Before the freeze commit.** Three requirements, all met while dated amendments are still allowed
(`freeze_protocol()["pre_freeze_requirements"]`):
- a full dry run of the Stage 5 runner and of the replay script, from a clean checkout of the candidate freeze commit,
  on the development seasons and on synthetic test-season tables (no protected target is read);
- the prospective path: outcome-lock phase 3, a reader for the prospective registry, and a registry-driven Stage 1 and
  Stage 2 build path for 2026-27, with tests that the code refuses 2026-27 without a verified registry and accepts a
  synthetic verified one. These touch bound modules, so they arrive in the dated amendment `foul-predictor-v1.1`,
  pushed before the freeze;
- (added by v1.1) a dry run of the runner's prospective path, from a clean checkout of the candidate freeze commit, on a
  synthetic verified registry and a synthetic prospective build that `verify_stage2` accepts: the runner must find
  2026-27 only through the declared interfaces, refuse it while phase 3 is in force, and complete with every output
  written when a test double lifts phase 3.

**How the requirements were met** (`docs/DECISIONS.md`, 2026-12-13, freeze go-ahead):
- *Requirement 1.* A development-season dry run from a clean checkout of the candidate `55ac5da` completed (runner 17
  of 17 steps; the replay's own targets equal `load_targets` on 302,831 of 302,831 rows, and 65 of 65 feature columns
  equal the Stage 2 table). A strict synthetic dry run then built synthetic 2024-25 and 2025-26 seasons from the 2022-23
  and 2023-24 raw archives (relabelled and date-shifted, the 2025-26 playoff cut mirrored), rebuilt every Stage 1 and
  Stage 2 table with the frozen builders, froze a scratch tag on a local scratch origin and ran Stage 5 in the declared
  order. Both runners and both replays completed, the replay's targets equal `load_targets` row for row, and runner and
  replay agree to |Δ| ≤ 1.7e-18 with the same decision. This closed the gap recorded on 2026-12-12, when the replay's
  final split had stopped at the first archive. A variant with 563 injected 2025-26-format heaves completed with
  equal targets and features.
- *Requirement 2.* Amendment `foul-predictor-v1.1`.
- *Requirement 3.* A strict prospective dry run at `55ac5da`, with no file edited: the phase-3 and rescore refusals
  held, the prospective scoring completed under a test double, and the abandon path was exercised.
- *Fit-all files.* Regenerated at `f20b9ce` (Section 4.6).
- *Go-ahead.* The hold of specification Section 14 passed on 2026-12-11, and the owner's go-ahead was recorded
  on 2026-12-13. No tutor amendment was recorded before the freeze. The rule against test-season target reads outside
  the runner stayed an operator rule (*Single scoring* below).

**Freeze commit.** At the end of Stage 4, before any 2024-25 or 2025-26 outcome is read, a freeze commit contains:
- the final model file(s), and every variant model file (or their sha256 if they exceed 50 MB in total, with the files
  deterministically reproducible);
- the freeze manifest `research/foul_predictors_2026_12_11/freeze/freeze_manifest.json`, with the sha256 of every bound
  path;
- the specification hash, the feature-table digest and the secondary-analysis list.

It is tagged `foul-spec-v1-freeze` and pushed. That is the only freeze tag; there is no re-freeze. The freeze binds the
import closure of the state, feature, sequence, model, network, evaluation, analysis, runner and specification modules,
the gatekeepers `foul_freeze`, `foul_lock` and `foul_guard`, the replay script with its import closure, and the
`features_v5` receipt, data dictionary and locked-table manifests. By the owner's instruction (specification
Section 14), the freeze commit and tag were held past the tutoring session scheduled for 2026-12-11, and any amendment
from that session was to be pushed first (none was recorded; the scheduled session was cancelled). The freeze commit is `2fd449d` (the merge of the freeze pull request
#31), with the manifest written at 2026-12-13T23:54:56Z. It was tagged `foul-spec-v1-freeze` and pushed on 2026-12-13
at 19:13 US Eastern (2026-12-14 00:13 UTC).

**Verification.** `foul_freeze.verify()` fetches the tag from origin with `foul_lock`'s hardened git, reads the
manifest and every bound blob from the fetched tag, checks each against the manifest, and requires every local bound
file to be identical to its blob at the tag. Any failure returns false. The Stage 5 runner refuses to score unless
`verify()` passes and the tag is on origin; it runs from a clean checkout of the tag.

**Single scoring** (`foul_runner`, `foul-runner-v1`). Each test season is scored exactly once.
- *Refusals first.* The season must be a declared test season and the output a new directory; the ledger may hold no
  entry for the season in the working tree, `HEAD`, any committed version reachable from a local ref or reflog entry,
  or `origin/main`; no attempt marker may exist; `foul_freeze.verify_report(deep=True)` must pass with the tag on
  origin; every earlier ledger entry must carry the same freeze (manifest sha256, tag commit, specification hash); the
  checkout must be a clean checkout of the tag; and every frozen model, threshold, out-of-fold file and input must be
  bound.
- *Marker before data.* Before any feature, lineup or target row of the season is read, the runner creates an attempt
  marker exclusively and appends a `scoring_started` entry to the committed ledger
  `research/foul_predictors_2026_12_11/results/scoring_ledger.json`, and commits both locally. From then on the season
  counts as scored, so a crash cannot be followed by a silent rerun; a hard-killed run is recorded with `--abandon`,
  which withholds that season's comparison.
- *Predict, then outcomes.* Every frozen predictor writes `p_*` probabilities keyed by possession while the targets
  are unavailable; they are checked against the expected format (one row per scored possession, finite, in [0, 1],
  every required `p_*` column present) and written to `predictions.pkl`. Only then are the season's targets and the
  pooled training targets (for the base rate) read, once, through `foul_lock.load_targets`.
- *Limit: reads outside the runner.* These guarantees bind the runner only. `foul_lock` does not tie
  `load_targets` to the single-scoring records: once the tag lifts phase 2, any process in a checkout at the freeze
  bytes can read the 2024-25 and 2025-26 targets without the runner's marker or a ledger entry, and such a read is
  recorded only in that process's own `foul_lock` access log. No amendment closed this gap before the freeze, so the
  rule that no process reads a test season's targets (or its locked tables) before the runner's `scoring_started`
  entry for that season is an operator rule, written into the freeze-preparation steps, not a check the lock enforces
  (Section 7.4).
- *Record.* `receipt.json` records the sha256 of every output file, the freeze, the lock state, the libraries and
  threads; a `scoring_completed` entry with the same hashes is appended to the ledger and committed. Integrity problems
  (a bound module changed, a guard violation, a target read outside the scored and training seasons or before the
  predictions were written) mark the run invalid. The commit is pushed before the next season is scored.
- *Decision.* `foul_runner --decide` reads both seasons' primary results, checks each against its ledger hash and the
  verified freeze, applies `foul_spec.decision_category` (or *withheld*) and records the decision once
  (`decision_recorded`).
- Nothing changes after the freeze except the data-only prospective registry. A defect found after the freeze is
  reported, never fixed by new code. An output the frozen code cannot produce is reported as withheld with the reason,
  recorded in `docs/DECISIONS.md`.

**Execution.** Stage 5 ran on 2026-12-14 UTC (2026-12-13 US Eastern; times below are UTC) from one checkout whose
`HEAD` was the tag commit and whose tree was clean, in the declared order. Process times are from the operator log
(`output/foul-study/stage5_logs/progress.log`), as in `docs/DECISIONS.md`: runner 2024-25 (00:27:15 to 00:38:21; its
`scoring_started` ledger entry at 00:28:15), replay 2024-25 (00:38:23 to 00:41:02), runner 2025-26 (00:41:39 to
00:54:01; `scoring_started` at 00:42:46, `scoring_completed` at 00:53:59), `--decide` (00:54:03 to 00:54:43; decision
recorded at 00:54:41), replay 2025-26 (00:54:45 to 01:00:16). The runner receipts' own start times are 00:27:16 and
00:41:41. The runner's
ledger commits and the replay markers went on top of the tag commit and were pushed to `main` after each step.
While each season's targets were read, its `scoring_started` commit was local; it reached origin about seven to eight
minutes later, as the procedure declares. Both runner receipts record no failed step, no withheld model and no
integrity problem. A later integrity audit found exactly one attempt per season and no second attempt anywhere.

**Prospective season (2026-27).**
- *Data.* When 2026-27 is complete and archived upstream, it enters through a data-only registry and receipt in
  `research/foul_prospective_2026_27/` (`registry.json`, `foul-prospective-registry-v1`: the regular-season and playoff
  archives with upstream commit, URL, bytes and sha256, the source manifest, the 2026-27 NBA Cup final, and the Stage 1
  content hashes built by the frozen code; `receipt.json`). The registry lies outside the specification and freeze
  bindings, so neither hash changes. `foul_prospective` builds Stage 1 through an overlay of the frozen builders and
  gates it (label census, an outcome-free completeness check from the archive's own schedule structure, home/away
  resolution, and exact reproduction of the bound cohort), then builds Stage 2 and refuses unless every bound season of
  the new feature table has exactly the bound content (spec, v1.1 amendment log).
- *Code.* A clean checkout of the freeze tag with only the registry directory added; `foul_freeze.verify()` must pass.
- *Lock.* 2026-27 targets stay locked (phase 3) until the registry and its receipt are pushed to `origin/main` and
  verified, and the run is from the verified tag checkout (Section 4.4).
- *Scoring.* Once, with the same final models, reference fit, metrics and bootstrap (k = 3). The runner reaches 2026-27
  only through `foul_prospective.read_registry`, `verify_stage2`, `foul_lock.study_seasons()`, `lock_state()["phase3"]`,
  `phase3_record` and `prospective_output_problems`. Because phase 3 needs `HEAD` to stay the tag commit, its
  single-scoring records are committed on the local ref `refs/foul-runner/prospective`, pushed, and then appended to
  `main` (`--publish-prospective`).
- *Criterion* (`foul_spec.prospective_state`), the approved bar's two conditions with no new threshold:
  *prospectively confirmed*, both conditions hold in 2026-27; *statistical only*, the statistical condition holds and
  skill is below 0.02; *not confirmed*, the statistical condition fails; *withheld*, the comparison is withheld, with
  its reason. The decision category over 2024-25 and 2025-26 is reported as computed, next to the 2026-27 state.

### 4.12 Software and environment

- CPython 3.14.7 (macOS, arm64).
- numpy 2.5.4 (Harris et al., 2020), pandas 3.1.0 (McKinney, 2010), scikit-learn 1.9.1 (Pedregosa et al., 2011),
  scipy 1.18.1 (Virtanen et al., 2020), statsmodels 0.15.0 (Seabold & Perktold, 2010) (`requirements.lock`).
- Study extras, pinned in `requirements-foul.lock` and kept out of the core install: LightGBM 4.7.0 (Ke et al., 2017),
  SHAP 0.54.1 (Lundberg & Lee, 2017; Lundberg et al., 2020), PyTorch 2.15.0 (Paszke et al., 2019). Both lock files are
  bound by the specification, and Stage 4 and 5 code refuses a version mismatch.
- On macOS, LightGBM loads scikit-learn's bundled OpenMP runtime (`libomp`) through `DYLD_FALLBACK_LIBRARY_PATH`;
  nothing is downloaded or installed.
- Every receipt records the environment, thread limits, input and output hashes, and module hashes.
- Freeze manifest (`platform`, `libraries`): Darwin arm64; Python 3.14.7; numpy 2.5.4, pandas 3.1.0, scikit-learn
  1.9.1, scipy 1.18.1, statsmodels 0.15.0, LightGBM 4.7.0, SHAP 0.54.1, PyTorch 2.15.0. Both runner receipts record the
  same versions.

### 4.13 From the scoring run to this paper

Every test-season number in Section 6, in the results artifact and in the explorer's foul-probability view is inserted
mechanically by `research/foul_predictors_2026_12_11/stage6/ingest_results.py` (`foul-results-ingest-v1`). It reads
only the Stage 5 output paths it is given and refuses, writing nothing, unless every check holds:
- the freeze manifest's sha256 is the one every ledger entry, runner receipt, the decision record and both replay
  receipts name, under one tag commit and one specification hash equal to this repository's hash line;
- the ledger holds exactly one started and one completed scoring per test season with the same attempt, and one
  decision (an *invalid* scoring is refused; an *aborted* one withholds that season);
- each runner directory holds exactly the files its receipt and ledger entry list, each with the recorded sha256, and
  the receipt hashes to the ledger's value;
- the decision record hashes to the ledger's value, and its category equals the approved rule recomputed from the two
  verified primary results;
- each replay receipt was written by the frozen replay script under the same freeze, compared with runner files whose
  sha256s the ledger records, chains to the earlier replay receipt, and its own agreement verdict equals the declared
  criterion recomputed from the verified numbers;
- the freeze manifest and the ledger are anchored in git: the freeze tag points at the ledger's tag commit locally
  and on origin, the manifest given is byte for byte the manifest committed at the tag, and the ledger given is byte
  for byte the ledger committed on `main` (a named commit reachable from `origin/main`). A rehearsal or scratch-clone
  scoring under a draft manifest therefore cannot be ingested as the study's results.

A replay that could not run is declared with `--replay-missing SEASON=REASON`. The bundle and Table 27 then show that
season's replay as *not run* with the reason, the replay's decision as not computed (it needs both seasons' replays),
and the agreement as *incomplete* (or *not run* when neither season was replayed); the declared one replay per test
season (spec §10P) is reported as not met. *Not reproduced* is reserved for a compared season or a computed decision
that disagrees. A runner step that failed or was withheld is never dropped: its reason is printed under the table of
its section, and the other season's values are still shown.

It writes one results bundle: `results.json`, which lists every verified input with its sha256 and records the git
anchor, and `SHA256SUMS`. `ingest_results.py render-paper --bundle <bundle> --in-place` then fills the generated
blocks of Section 6; the bundle is committed inside the repository with the paper, and every block names its path and
`results.json` sha256, so `render-paper --check` (and the test suite) re-render the blocks from that bundle. The results
artifact (`build_artifact.py --bundle`) and the explorer export (`export_predictor_site.py --results-bundle`, plus each
season's runner `predictions.pkl`, checked against the sha256 the bundle records) read the same bundle; `render-paper`,
the artifact and the explorer each re-check the git anchor before they use a study bundle. A synthetic dry-run bundle is
marked as a sample, carries no real season label, and is never written into this paper. The explorer and its exporter
come with PR #34 (branch `codex/foul-stage6-writeup`), which releases the explorer on the project site; the results
artifact is a private page built into ignored `output/`.

**The real ingest.** On 2026-12-14 UTC (2026-12-13 US Eastern) the ingest read the Stage 5 layout (both runner directories, the decision
directory, both replay directories, the ledger, the manifest and the Stage 1 metadata), verified 47 inputs and passed
every check above, the git anchor included: the tag at `2fd449d` locally and on origin, the manifest byte-equal to the
tag's, and the ledger byte-equal to the one committed at `origin/main` `dda8322`. It wrote the committed bundle
`research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256
`a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`). No step was failed, withheld or aborted, so no
section carries a withheld reason; the replay agreement is *reproduced*. The only unavailable rows are G's three
earlier rule eras on the test seasons, which lie wholly in the last era.

---

## 5. The completed recent-foul-history study (`plan-stage5-v1`)

### 5.1 Question

**Does a called defensive foul in either of the two previous possessions help predict a called defensive foul in the
current possession?** The idea was that calls might cluster in time ("momentum"), or alternatively even out.

This was Stage 5 of the project's earlier agreed plan. Its context-only model became the reference model of the
present study.

### 5.2 Design

**Table 8. `plan-stage5-v1` design** (`docs/PLAN_STAGE5.md`; `research/plan_stage5_2026_11_09/specification.json`).

| Element | Specification |
|---|---|
| Target | F_t: at least one counted defensive foul in possession t (the target of Section 3.6); recorded calls only |
| Model A | L2 logistic regression on the shared context (Table 6, reference row) |
| Model B | Model A plus L_t = 1{F_(t−1) = 1 or F_(t−2) = 1}: the previous two possessions of the same game, regardless of team, crossing period boundaries |
| Paired sample | the first two possessions of each game are excluded from both models |
| Penalty | one shared C from {0.1, 1, 10}, chosen with Model A trained on 2020-21 and evaluated on 2021-22 (lowest log loss; first grid value on ties); applied unchanged to both models in every fold |
| Folds | Test 1: train 2020-21 to 2021-22 → evaluate 2022-23. Test 2: train to 2022-23 → evaluate 2023-24. Test 3: train to 2023-24 → evaluate 2024-25 RS + PO |
| Cohort | 2020-21 to 2024-25 regular seasons and the 2024-25 playoffs; `canonical_candidate_v7`; `whole_game_quality_filter_v1` |
| Team fouls | reconstructed for both teams under NBA Rule No. 12, Section B.V (official rule page, read 2026-11-09); cross-checked against the parser's defense count on every row |
| Primary | pooled, possession-weighted mean of logloss(B) − logloss(A) over the three test seasons; negative favours history |
| Uncertainty | 2,000 paired whole-game bootstrap resamples, seed 137, percentile 95% intervals; per-season intervals with `default_rng([137, k])` |
| Decision rule | an interval entirely below zero supports improvement; an interval containing zero is reported without claiming equivalence; no meaningful-gain threshold was declared |

### 5.3 Execution and verification

These facts are from `research/plan_stage5_2026_11_09/README.md` and its execution receipt.

- **Declared before fitting.** The specification was saved and pushed before any real fit. It binds the hashes of the
  nine modules on the data and model path. Plan sha256: `6bc5bfc8a3670a860d885b14fcf5971b3f15e8793d9cbbeb3196ea38c91249be`.
- **Preflight.** On 2026-11-09 a no-fit preflight loaded the full cohort and derived team fouls for all **3,829**
  selected games. The derived defense count matched the parser's count on all **759,372** rows, with no unknown counts
  and no season or partition disagreements.
- **Checkpoint.** The plan and code were committed and pushed at `fd22907` before the fit. A pre-fit checkpoint hashed
  the plan, code and every protected input.
- **Single fit.** The fit ran once, on 2026-11-09.
- **Independent replay.** A separate script with its own context, imputation, scaling and one-hot code:
  - reproduced the shared penalty choice;
  - refit all three test folds to within a few trillionths in probability;
  - recomputed every pooled and per-season metric and bootstrap interval exactly.

  It checks software and arithmetic consistency only.
- **Protected inputs.** All were byte-unchanged after the fit.
- **Exposure.** Every season was previously analysed in project work, so the result is labelled retrospective.

### 5.4 Results

**Source and read.** The run's model values exist only in ignored local output
(`output/v2/plan-stage5-2026-11-09/analysis/`); its committed execution receipt
(`research/plan_stage5_2026_11_09/execution_receipt.json`) records that no model values were committed and pins the
sha256 of every output file. The run wrote one report for all three folds and the pooled row (`report.json`,
`report.md`, `model_result.json`), so its 2022-23 and 2023-24 rows could not be read before the freeze without also
exposing the 2024-25 fold. The earlier record therefore made the read wait for the owner's approval
(`docs/DECISIONS.md`, Stage 6 writeup entry). The lock lifted at the freeze tag (2026-12-14 UTC, 2026-12-13 US Eastern),
Stage 5 scoring of both test seasons was complete, and the owner asked for the paper to be completed with this study as
a section. The existing files were then read on 2026-12-14 UTC (2026-12-13 US Eastern): `model_result.json` (sha256
`a990fd88…699c`), `report.md` (`56a516b5…403f`) and `report.json` (`0e5b4e04…6c36`, which holds the cohort and artifact
hashes but no model values), each equal to the receipt's hash. The run was not repeated and nothing was refit. The read
is recorded in `docs/EXPOSURE_INVENTORY.md` and `docs/DECISIONS.md`.

**Table 9. `plan-stage5-v1` results.** Held-out log loss per possession of Model A (context) and Model B (context +
L_t), retrospective. Possessions are the paired rows: the first two possessions of each game are excluded from both
models. 95% intervals: 2,000 paired whole-game bootstrap resamples, percentile. The last column is the stored
`relative_reduction`, Δ / logloss(A); negative values favour history.

| Season | Games | Possessions | logloss(A) | logloss(B) | Δ (B − A) | 95% CI | Δ / logloss(A) |
|---|---|---|---|---|---|---|---|
| 2022-23 RS | 727 | 143,388 | 0.454417 | 0.454407 | −0.0000093 | [−0.0000918, +0.0000778] | −0.0020% |
| 2023-24 RS | 821 | 160,615 | 0.443607 | 0.443572 | −0.0000351 | [−0.0001001, +0.0000285] | −0.0079% |
| 2024-25 RS + PO | 838 | 164,656 | 0.443079 | 0.442978 | −0.0001008 | [−0.0001604, −0.0000393] | −0.0227% |
| Pooled | 2,386 | 468,659 | 0.446729 | 0.446679 | −0.0000503 | [−0.0000907, −0.0000124] | −0.0113% |

Source: `model_result.json`, keys `evaluation.seasons.<season>` (pooled row: `evaluation.pooled`) → `games`, `rows`,
`models.context_a.logloss`, `models.history_b.logloss`, `paired_logloss.estimate`, `paired_logloss.interval`,
`paired_logloss.relative_reduction`. `report.md` prints the same log losses, Δ and intervals, rounded. The shared
penalty is C = 0.1 (`evaluation.shared_C`), chosen with Model A on 2021-22 (validation log loss 0.457501 at C = 0.1,
0.457517 at 1 and 0.457519 at 10; `diagnostics.validation.candidate_scores`). The equal-game pooled difference is
−0.0000488 (`evaluation.pooled.paired_logloss.equal_game_estimate`). By game type (`evaluation.game_type_breakdown`), Δ
is −0.0000465 over 461,215 regular-season possessions and −0.0002812 over the 7,444 possessions of the 39 2024-25
playoff games; the run computed no interval for these.

**Table 9b. History coefficient and Model A's calibration, by test fold.** The history coefficient is Model B's
coefficient on L_t after training-only standardization; "per unit" divides it by the training standard deviation of L_t
(arithmetic), giving the logit-scale change for L_t = 1. McFadden skill is 1 − logloss / logloss(base rate), the base
rate being the training prevalence (arithmetic on `models.base_rate.logloss`: 0.457006, 0.446243, 0.445567; pooled
0.449299).

| Test fold | Training seasons (RS) | History coefficient (standardized) | Per unit of L_t | Model A Brier | Model A calibration intercept | Model A calibration slope | Model A McFadden skill |
|---|---|---|---|---|---|---|---|
| 2022-23 RS | 2020-21, 2021-22 | −0.0429 | −0.093 | 0.140828 | +0.0044 | 0.8776 | 0.0057 |
| 2023-24 RS | 2020-21 to 2022-23 | −0.0375 | −0.081 | 0.136358 | −0.0440 | 0.9292 | 0.0059 |
| 2024-25 RS + PO | 2020-21 to 2023-24 | −0.0345 | −0.075 | 0.136136 | −0.0356 | 0.9001 | 0.0056 |
| Pooled | — | — | — | 0.137647 | −0.0261 | 0.9034 | 0.0057 |

Source: `model_result.json`. History coefficient:
`diagnostics.folds.<season>.history_b.coefficients.recent_defensive_foul`; its scale:
`diagnostics.folds.<season>.history_b.scaler_scale.recent_defensive_foul`; training seasons:
`diagnostics.folds.<season>.train_seasons`. Model A: `evaluation.seasons.<season>.models.context_a.brier`,
`calibration_intercept` (logit offset) and `calibration_slope` (pooled: `evaluation.pooled.models.context_a.*`).

**Model A's AUC was not computed by this run.** AUC is not among its declared metrics (`specification.json`,
`secondary`), and neither `model_result.json` nor `report.json` holds one. This paper does not compute it after the
fact. For comparison only, the same Model A specification refit on this study's training rows reached ROC AUC 0.559 on
the 2023-24 tuning fold (Table 11c) and 0.557 and 0.548 in the two test seasons (Table 13).

**Interpretation.** The point estimate of Δ is negative in every test fold and pooled. The pooled difference is
−0.0000503 per possession, 95% interval [−0.0000907, −0.0000124], entirely below zero, which the plan's decision rule
reads as supporting an improvement (Table 8). By fold, the 2022-23 and 2023-24 intervals include zero and the 2024-25
interval lies below zero. The gain is very small: 0.011% of Model A's pooled log loss, moving the pooled McFadden skill
from 0.0057 to 0.0058 (arithmetic). The history coefficient is negative in all three folds (about −0.075 to −0.093 on
the logit scale for L_t = 1): a counted defensive foul in either of the two previous possessions went with slightly
lower odds of one in the current possession. Analysis L finds the same sign against the full model (Section 6.12). The
plan declared no meaningful-gain threshold (`evaluation.decision.classification` = `NOT_SPECIFIED`), so the gain is not
classified as practically meaningful or not, and an interval that includes zero is not read as equivalence. Model A's
calibration slope is below 1 in every fold (0.88 to 0.93), so its predictions are somewhat too spread out on these
seasons. These are retrospective held-out evaluations of recorded calls on seasons analysed in earlier project work. The
intervals condition on the fitted models and treat games as independent within a season. The 2024-25 fold, the only one
whose interval excludes zero, holds the same 838 quality-filtered games that this study later scored as its first test
season (Section 3.5); this run is one of that season's recorded exposures (Section 3.7). The association says nothing
about why calls follow one another, whether any call was correct, or what officials intended.

### 5.5 Relation to the present study

- **Target.** The same.
- **Reference model.** Model A, refit on 2020-21 to 2023-24 including the playoffs, is the frozen reference. In
  `plan-stage5-v1` the playoff indicator was constant in training, because only the 2024-25 playoffs were archived.
  Here the training seasons include four playoffs, so its coefficient is learned.
- **History.** The history question is re-asked against the full model by analysis L:
  - (a) foul differential plus the Stage 5 recent-foul flag, comparable with `plan-stage5-v1`;
  - (b) foul differential plus ten lags, without the flag (in one model the flag would be identified only through
    the `lag_1` × `lag_2` product);
  - the `history_lags` group added to the main model, paired against it.

---

## 6. Results

Every test-season number in this section is generated by `ingest_results.py render-paper` from the hash-verified
Stage 5 results bundle (Section 4.13), inside the `<!-- BEGIN GENERATED: … -->` blocks; nothing in those blocks is
typed by hand. The text under each block quotes them. A number that no block prints comes from a runner result file
whose sha256 the bundle lists (`<step>/result.json`, named where it is used) or is arithmetic on bundle values, labelled
as such. Section 6.2 holds the Stage 4 tuning-fold results on 2023-24, which are not held-out evidence. The labels "(training seasons, out of fold)" and
"(tuning fold)" are kept wherever those appear. Uncertainty is whole-game bootstrap throughout. Every generated block
with a 2025-26 row carries the playoff coverage note of Section 3.1 (in full under Tables 12 and 26, its first sentence
elsewhere). An output the frozen code cannot produce, a failed step and an aborted scoring are shown as withheld, with
the runner's reason under the table.

### 6.1 Cohort, features and lineups

- **Table 10.** Feature coverage (non-missing share per feature, where missingness does not depend on recorded calls)
  and prefix-lineup known rates per season and game type; the lineup audit (fouler/drawer agreement and the full-lineup
  window check). Source: the committed Stage 2 report, `research/foul_predictors_2026_12_11/stage2/`
  (`feature_coverage.csv`, `lineup_audit.csv`, `alignment.json`).

![Flow diagram of the study. Play-by-play, referee assignments and team schedules give 7,712 games, 7,697 with a known crew; parser v8 reconstructs 1,521,161 possessions in 7,658 of them; the whole-game filter keeps 4,758 games and 943,418 possessions; the main model has 65 feature columns in 11 groups. The training seasons go through tuning, a final fit on 3,174 games and the freeze. The held-out seasons 2024-25 (838 games) and 2025-26 (746 games) are then scored once.](figures/figure_01.svg)

**Figure 1.** Study flow: sources, metadata and crews, parser v8, whole-game filter, features, tuning, freeze and
one-time test. Each step is annotated with game and possession counts from Tables 3-4, recomputed from the committed
cohort ledger; the crew counts are from the committed game metadata. A crew comes from the play-by-play only where the
game has no pre-game assignment: all of 2025-26 and some late 2024-25 playoff games (Section 3.3). The 7,658
reconstructed games are the 4,758 kept and the 2,900 excluded. 2025-26 is its regular season plus 31 early-round playoff
games (Section 3.1). What was known about the test seasons before the freeze is in Section 3.7. The figure uses no
outcomes.

### 6.2 Model selection on the tuning fold (2023-24)

**Tuning-fold results, not held-out evidence.** Every number in this subsection is trained on 2020-21 to 2022-23
(457,181 possessions in 2,307 games) and evaluated on 2023-24 (170,783 possessions in 867 games), regular seasons and
playoffs. 2023-24 is a training season of the final model. These results selected the configuration under the declared
rules (Section 4.6) and preview rankings; they cannot change the A-P list, the selection rules, the calibration rule or
any constant (spec §10). Source: `research/foul_predictors_2026_12_11/stage4/tuning_preview.md` (independent
recomputation: ok). Pooled tuning-train base rate 0.169438; the constant-at-base-rate log loss on 2023-24 is 0.445145
(the McFadden baseline here); 2023-24 prevalence 0.163242. Early-stopping holdout: 231 tuning-train games (45,696
possessions), the same for all 108 tree configurations and the five networks.

**Table 11. Tree selection (tuning fold).** The five best of the 108 configurations by 2023-24 tuning score, and the
best HGB. The full table is in the preview.

| Rank | Configuration | Family | Parameters | n* | Holdout log loss at n* | 2023-24 tuning score |
|---|---|---|---|---|---|---|
| 1 | `lightgbm-024` (chosen) | LightGBM | feature fraction 0.8, λ_L2 0, learning rate 0.03, min child samples 100, 31 leaves | 447 | 0.447263 | 0.436049 |
| 2 | `lightgbm-026` | LightGBM | feature fraction 0.8, λ_L2 1, learning rate 0.03, min child samples 100, 31 leaves | 369 | 0.447304 | 0.436051 |
| 3 | `lightgbm-050` | LightGBM | feature fraction 0.8, λ_L2 1, learning rate 0.03, min child samples 100, 63 leaves | 225 | 0.447393 | 0.436061 |
| 4 | `lightgbm-014` | LightGBM | feature fraction 0.8, λ_L2 1, learning rate 0.06, min child samples 100, 15 leaves | 320 | 0.447349 | 0.436069 |
| 5 | `lightgbm-002` | LightGBM | feature fraction 0.8, λ_L2 1, learning rate 0.03, min child samples 100, 15 leaves | 634 | 0.447347 | 0.436070 |
| 10 | `hgb-013` (best HGB) | HGB | L2 1, learning rate 0.03, 63 leaves, 100 samples per leaf | 275 | 0.447365 | 0.436109 |

The 108 tuning scores span 0.436049 to 0.436637 (range 0.000587). No configuration was withheld or reached the
3,000-iteration cap. The winner sits at the lowest declared learning rate, minimum child samples, λ_L2 and feature
fraction; the rules add no grid points.

**Table 11b. Calibration decision (tuning fold).** `foul_spec.calibration_fit(y, p, era_2024b)` on 2023-24 of the
chosen tuning refit (`lightgbm-024`, n* = 447; `era_2024b` covers 45.3% of the 2023-24 possessions).

| a | c | b (slope) | Inside [0.9, 1.1] | Platt | `plan_stage5` slope (reported only) | `plan_stage5` intercept (reported only) |
|---|---|---|---|---|---|---|
| 0.05812 | −0.05864 | 1.05660 | yes | no (method `none`) | 1.0590 | −0.0557 |

**Table 11c. Model families on 2023-24 (tuning fold).** Raw probabilities. Δ = mean[log loss(model) − log
loss(reference)] over the 2023-24 possessions with a 95% paired whole-game bootstrap interval (2,000 resamples of the
867 games, `[SEED, 0, 9000]`); McFadden skill against the 2020-21 to 2022-23 base rate.

| Model | Log loss | McFadden | ROC AUC | PR AUC | Δ log loss vs reference [95%] |
|---|---|---|---|---|---|
| Reference (`plan-stage5-v1` Model A, C = 0.1) | 0.442123 | 0.00679 | 0.55881 | 0.19442 | 0 (reference) |
| Main, raw (LightGBM `lightgbm-024`) | 0.436049 | 0.02043 | 0.58653 | 0.22639 | −0.006073 [−0.006618, −0.005495] |
| Main, calibrated (no recalibration: same as raw) | 0.436049 | 0.02043 | 0.58653 | 0.22639 | −0.006073 [−0.006618, −0.005495] |
| Best HGB (`hgb-013`) | 0.436109 | 0.02030 | 0.58632 | 0.22667 | −0.006014 [−0.006555, −0.005445] |
| Best LightGBM (`lightgbm-024`) | 0.436049 | 0.02043 | 0.58653 | 0.22639 | −0.006073 [−0.006618, −0.005495] |
| All-feature logistic, C = 0.01 (chosen) | 0.440033 | 0.01148 | 0.57390 | 0.20829 | −0.002090 [−0.002472, −0.001710] |
| All-feature logistic, C = 0.1 | 0.440091 | 0.01135 | 0.57364 | 0.20817 | −0.002031 [−0.002419, −0.001647] |
| All-feature logistic, C = 1 | 0.440100 | 0.01133 | 0.57359 | 0.20815 | −0.002023 [−0.002410, −0.001639] |
| `seq_only_gru` (`gru_k200_l2_h64`, e* 6) | 0.439614 | 0.01242 | 0.56785 | 0.20910 | −0.002508 [−0.002969, −0.002050] |
| `seq_only_transformer` (`transformer_k50_l1_h64`, e* 10) | 0.439337 | 0.01305 | 0.56875 | 0.20986 | −0.002786 [−0.003291, −0.002302] |
| `nn_features` (`features_only`, e* 5) | 0.438012 | 0.01602 | 0.57845 | 0.21820 | −0.004111 [−0.004584, −0.003660] |
| `nn_fused_gru` (`gru_k100_l1_h128`, e* 5) | 0.436873 | 0.01858 | 0.58448 | 0.22588 | −0.005249 [−0.005912, −0.004617] |
| `nn_fused_transformer` (`transformer_k50_l2_h128`, e* 6) | 0.437574 | 0.01701 | 0.58113 | 0.21978 | −0.004549 [−0.005031, −0.004101] |

**Table 11d. Drop-group refits on 2023-24 (A, tuning fold).** Each refit on 2020-21 to 2022-23 without one group (n*
re-selected) against the chosen tuning refit; Δ = mean[log loss(without group) − log loss(chosen refit)], positive when
the group helps; same bootstrap; two-sided bootstrap p, Holm across the 11 groups. Intervals are conditional on each
refit's iteration count.

| Group | Features | Δ log loss | 95% | 99.5% | Holm p |
|---|---|---|---|---|---|
| `game_clock_score` | 8 | +0.001266 | [+0.001055, +0.001472] | [+0.000964, +0.001537] | 0.0110 |
| `team_fouls_bonus` | 6 | +0.000514 | [+0.000378, +0.000661] | [+0.000318, +0.000720] | 0.0110 |
| `lineup_player_rates` | 4 | +0.000457 | [+0.000307, +0.000600] | [+0.000249, +0.000666] | 0.0110 |
| `possession_start` | 3 | +0.000453 | [+0.000264, +0.000638] | [+0.000195, +0.000742] | 0.0110 |
| `schedule_setting` | 11 | +0.000232 | [+0.000116, +0.000346] | [+0.000063, +0.000403] | 0.0110 |
| `endgame_pressure` | 7 | +0.000181 | [+0.000043, +0.000313] | [−0.000005, +0.000362] | 0.0480 |
| `player_foul_trouble` | 5 | +0.000057 | [−0.000053, +0.000166] | [−0.000093, +0.000213] | 1.0000 |
| `game_flow` | 5 | +0.000049 | [−0.000064, +0.000164] | [−0.000124, +0.000213] | 1.0000 |
| `referee_crew` | 4 | +0.000046 | [−0.000059, +0.000156] | [−0.000102, +0.000204] | 1.0000 |
| `lineup_profiles` | 10 | +0.000006 | [−0.000118, +0.000130] | [−0.000179, +0.000185] | 1.0000 |
| `team_prior_rates` | 2 | −0.000103 | [−0.000218, +0.000013] | [−0.000258, +0.000058] | 0.4348 |

**Table 11e. Grouped permutation importance on 2023-24 (C, tuning fold, descriptive).** Chosen tuning refit, raw
probabilities, 5 repeats (`[SEED, 0, 2000]`); mean log-loss increase over the unpermuted 0.436049. `game_clock_score`
0.006567; `endgame_pressure` 0.004326; `lineup_player_rates` 0.001547; `game_flow` 0.001356; `possession_start` 0.001172
(12 indicator and numeric columns); `team_fouls_bonus` 0.000951; `lineup_profiles` 0.000573; `player_foul_trouble`
0.000234; `team_prior_rates` 0.000099; `referee_crew` 0.000034; `schedule_setting` 0.000025. Permuting correlated
features creates unrealistic rows, so C ranks differently from A.

**Table 11f. Learning curve on the tuning fold (M, descriptive).** Nested subsets of the 2020-21 to 2022-23 games, n*
re-selected inside each subset, scored on 2023-24; skill against the pooled tuning-train base rate.

| Fraction | Mean possessions | Mean skill | Per-seed skill |
|---|---|---|---|
| 0.1 | 45,754 | 0.01509 | 0.01473, 0.01612, 0.01440 |
| 0.2 | 91,262 | 0.01706 | 0.01633, 0.01741, 0.01745 |
| 0.35 | 159,803 | 0.01853 | 0.01830, 0.01838, 0.01890 |
| 0.5 | 228,646 | 0.01940 | 0.01918, 0.01937, 0.01964 |
| 0.75 | 342,774 | 0.01999 | 0.02013, 0.01983, 0.02001 |
| 1 | 457,181 | 0.02043 | 0.02043, 0.02043, 0.02043 |

The fitted power law extrapolates to 0.0214 at twice the tuning-train size (95% interval [0.0210, 0.0220]) and 0.0224 at
five times ([0.0215, 0.0238]), with intervals from resampling the seeds (training-subset variability only). The
asymptote and exponent are not identified on six points spanning one decade, so no ceiling on attainable skill is
read from them.

![Precision against recall on the tuning fold, 2023-24. The main model's curve lies above the reference's at every recall drawn: about 0.23 against 0.21 at recall 0.2. Both fall to the prevalence, 0.163, at recall 1.](figures/figure_02.svg)

**Figure 2.** Precision-recall curves of the chosen tuning refit (average precision 0.22639) and the reference (0.19442)
on 2023-24, prevalence 0.16324 (curves in `tuning_preview.json`, 101 quantile thresholds). Tuning fold, not held-out
evidence. The last threshold, the largest prediction itself, has recall below 0.0001 and is not drawn. The reliability
diagram of the chosen tuning refit is not drawn, because its bins are in no committed file.

These tuning-fold numbers say how the choices were made. The held-out answer comes only from Sections 6.3 to 6.15.

### 6.3 Primary result

<!-- BEGIN GENERATED: primary_result (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 12. Primary result by test season.** McFadden skill against the pooled training base rate; Δ = mean[log loss(main) − log loss(reference)] with its 95% whole-game bootstrap interval. A value next to a bar threshold is printed with enough decimals to show its side.

| Season | Games | Possessions | McFadden (main) | McFadden (reference) | Δ log loss [95%] | Log loss (main) | Statistical | Practical |
|---|---|---|---|---|---|---|---|---|
| 2024-25 | 838 | 166,332 | 0.0190 | 0.0063 | −0.00566 [−0.00617, −0.00513] | 0.43571 | yes | no |
| 2025-26 | 746 | 149,122 | 0.0153 | 0.0043 | −0.00505 [−0.00558, −0.00448] | 0.45147 | yes | no |

**Decision category (approved bar, both test seasons): real but below the bar.** Training base rate 0.1678.

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. The archive is cut by date at 2026-05-09, not by outcome: round 1 is complete, round 2 is partial (CLE–DET missing 4 games, MIN–SAS 3, LAL–OKC 1, NYK–PHI 1), and the conference finals (OKC–SAS, CLE–NYK) and the Finals (NYK–SAS) are missing entirely (25 games, 2026-05-10 to 2026-06-13). 31 of the 60 archived games pass the quality filter. The owner accepted this gap on 2026-12-11.
<!-- END GENERATED: primary_result -->

The decision is *real but below the bar*. The statistical condition holds in both test seasons: the 95% interval of
the paired log-loss difference lies entirely below zero, at −0.00566 [−0.00617, −0.00513] per possession in 2024-25
and −0.00505 [−0.00558, −0.00448] in 2025-26. The practical condition fails in both: McFadden skill is 0.0190 and
0.0153, against 0.02. The reference reaches 0.0063 and 0.0043, so the main model's skill is three to three and a half
times the reference's.

The runner also wrote descriptive extras that are not part of the bar (`primary/result.json`): the 99.5% interval of
Δ ([−0.00643, −0.00490] and [−0.00578, −0.00420]), a bootstrap p of 0.0010 in both seasons, and a percentile interval
for skill that the runner labels `undeclared_descriptive`: [0.0175, 0.0205] in 2024-25 and [0.0138, 0.0169] in
2025-26. The 2024-25 interval includes 0.02. The pre-registered practical condition compares the point estimate with
0.02, so the decision does not change; but the 2024-25 shortfall is within the resampling spread, while in 2025-26 the
whole interval lies below 0.02.

![Two panels by test season. Top: the paired log-loss difference is -0.00566 in 2024-25 and -0.00505 in 2025-26, and both the 95% and the 99.5% intervals lie wholly below zero. Bottom: McFadden skill of the main model is 0.0190 and 0.0153, left of the 0.02 bar; the reference reaches 0.0063 and 0.0043.](figures/figure_03.svg)

**Figure 3.** Paired Δ log loss per test season, with zero marked, and McFadden skill per season with the 0.02 line
(drawn from the bundle). The top panel shows the estimate with its 95% (thick) and 99.5% (thin, descriptive) whole-game
bootstrap intervals. The shape of the bootstrap distribution is not drawn, because its 2,000 draws are in no committed
file. The bar compares the point estimate of skill with 0.02.

### 6.4 Secondary metrics and calibration (analysis N)

<!-- BEGIN GENERATED: secondary_metrics (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 13. Secondary metrics (reported, not pass/fail).** ΔAUC uses the primary draw matrix; DeLong is a sensitivity check only. PR AUC is read against its baseline, the season's prevalence (the share of possessions with a recorded defensive foul).

| Season | ROC AUC (main / ref.) | ΔAUC [95%] | DeLong p | PR AUC (main / ref.) | PR AUC baseline (prevalence) | Brier skill | Calibration slope | Calibration intercept |
|---|---|---|---|---|---|---|---|---|
| 2024-25 | 0.581 / 0.557 | 0.0247 [0.0216, 0.0276] | < 0.0001 | 0.222 / 0.192 | 0.163 | 0.0193 | 0.993 | 0.038 |
| 2025-26 | 0.574 / 0.548 | 0.0262 [0.0231, 0.0291] | < 0.0001 | 0.229 / 0.198 | 0.172 | 0.0161 | 0.933 | 0.103 |

**Table 13b. End game (last 3 minutes of the fourth quarter and of every overtime) and the rest of the game: bar-rule values.** Skill against the pooled training base rate; subset intervals use their own streams.

| Season | Subset | Possessions | McFadden (main) | McFadden (reference) | Δ log loss [95%] |
|---|---|---|---|---|---|
| 2024-25 | endgame | 10,976 | 0.1040 | 0.0190 | −0.04354 [−0.04952, −0.03800] |
| 2024-25 | other | 155,356 | 0.0120 | 0.0052 | −0.00299 [−0.00336, −0.00258] |
| 2025-26 | endgame | 9,711 | 0.1028 | 0.0223 | −0.04223 [−0.04795, −0.03638] |
| 2025-26 | other | 139,411 | 0.0083 | 0.0029 | −0.00246 [−0.00289, −0.00204] |

**Table 13c. End game and the rest of the game: secondary metrics.** As Table 13, within each subset (the DeLong sensitivity check is computed for whole seasons only).

| Season | Subset | ROC AUC (main / ref.) | ΔAUC [95%] | PR AUC (main) | PR AUC baseline (prevalence) | Brier skill | Calibration slope | Calibration intercept |
|---|---|---|---|---|---|---|---|---|
| 2024-25 | endgame | 0.665 / 0.583 | 0.0816 [0.0682, 0.0960] | 0.421 | 0.205 | 0.1247 | 1.017 | 0.012 |
| 2024-25 | other | 0.573 / 0.550 | 0.0226 [0.0195, 0.0258] | 0.197 | 0.160 | 0.0101 | 0.988 | 0.040 |
| 2025-26 | endgame | 0.663 / 0.575 | 0.0873 [0.0740, 0.1001] | 0.429 | 0.213 | 0.1224 | 1.020 | 0.080 |
| 2025-26 | other | 0.566 / 0.542 | 0.0234 [0.0203, 0.0266] | 0.204 | 0.169 | 0.0072 | 0.891 | 0.104 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: secondary_metrics -->

<!-- BEGIN GENERATED: calibration (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 14. Classification report at the training-only threshold (analysis N).**

Threshold t = 0.1559 (maximizing out-of-fold F1 on the training seasons (5 folds of whole games; training data only)).

| Season | Subset | Precision | Recall | F1 | TN / FP / FN / TP |
|---|---|---|---|---|---|
| 2024-25 | overall | 0.194 | 0.589 | 0.292 | 72,891 / 66,385 / 11,112 / 15,944 |
| 2024-25 | endgame | 0.240 | 0.845 | 0.374 | 2,717 / 6,008 / 349 / 1,902 |
| 2024-25 | other | 0.189 | 0.566 | 0.283 | 70,174 / 60,377 / 10,763 / 14,042 |
| 2025-26 | overall | 0.199 | 0.578 | 0.296 | 64,159 / 59,370 / 10,810 / 14,783 |
| 2025-26 | endgame | 0.251 | 0.833 | 0.385 | 2,491 / 5,152 / 346 / 1,722 |
| 2025-26 | other | 0.194 | 0.555 | 0.288 | 61,668 / 54,218 / 10,464 / 13,061 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: calibration -->

- **Discrimination.** ROC AUC is 0.581 and 0.574 for the main model against 0.557 and 0.548 for the reference. The
  paired ΔAUC intervals lie above zero in both seasons. By the usual guidance (Section 2.7) this is poor
  discrimination, as expected from information at possession start. PR AUC is 0.222 and 0.229 against prevalences of
  0.163 and 0.172, a lift of 1.37 and 1.33.
- **Calibration.** In 2024-25 the main model is close to calibrated (slope 0.993, intercept +0.038). In 2025-26 it
  under-predicts (slope 0.933, intercept +0.103): in each of the 10 reliability bins the observed rate is above the mean
  prediction, from 0.089 predicted against 0.102 observed in the lowest bin to 0.241 against 0.252 in the highest
  (`secondary_metrics/result.json`). The 2025-26 foul rate (0.172) is above the pooled training base rate (0.168) and
  above 2024-25 (0.163). The under-prediction sits in the rest of the game (intercept +0.104, slope 0.891) more than in
  the end game (+0.080, 1.020).
- **End game and the rest.** End-game possessions are 6.6% (2024-25) and 6.5% (2025-26) of the test possessions. There
  the main model reaches skill 0.104 and 0.103 (reference 0.019 and 0.022) and ROC AUC 0.665 and 0.663. In the rest of
  the game it reaches 0.012 and 0.008 (reference 0.005 and 0.003) and ROC AUC 0.573 and 0.566. The paired Δ is below
  zero in both subsets in both seasons (Table 13b).
- **Classification.** At the training-only threshold t = 0.1559, about half of all possessions are flagged, with
  precision 0.194 and 0.199 and recall 0.589 and 0.578. In the end game, recall is 0.845 and 0.833 at precision 0.240
  and 0.251. The threshold maximizes out-of-fold F1 on the training seasons; it is not a recommended operating point.

![Reliability diagrams for 2024-25 and 2025-26. In 2024-25 the ten points follow the diagonal, slightly above it in the middle. In 2025-26 all ten points lie above the diagonal: calls were recorded more often than predicted, by about 0.01 to 0.02.](figures/figure_04.svg)

**Figure 4.** Reliability diagrams (10 equal-count bins) per test season. Each point is a tenth of the season's
possessions: about 16,600 in 2024-25 and 14,900 in 2025-26. Both axes start at 0.05.

![ROC and precision-recall points of the main model in 2024-25 and 2025-26. The ROC points lie above the diagonal, with areas 0.581 and 0.574. Precision falls from about 0.24 and 0.25 when the top 10% of possessions are flagged to near the prevalence, 0.163 and 0.172, when 90% are.](figures/figure_05.svg)

**Figure 5.** ROC and precision-recall performance per test season. The main model is drawn at the committed operating
points, not as a full curve. Each dot flags the highest 1 to 9 of the 10 equal-count bins of Figure 4 (exact counts,
arithmetic on bundle values), and the diamond is the training-only threshold of Table 14, which flags about half of all
possessions. The lines in the ROC panels only join the dots. The full curves of both models and every operating point of
the reference are in no committed file, so the reference appears only through its areas (Table 13).

### 6.5 Which information matters (analyses A-E)

<!-- BEGIN GENERATED: groups (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 15. Drop-group refit ablation (A).** mean[log loss(without group) − log loss(full)] (positive: the group adds held-out information), 95% and 99.5% intervals, Holm-adjusted p within each season.

| Group | 2024-25 | 2025-26 |
|---|---|---|
| `game_clock_score` | +0.00129 [0.00108, 0.00150] [0.00096, 0.00158] p_Holm 0.0110 | +0.00106 [0.00085, 0.00128] [0.00073, 0.00138] p_Holm 0.0110 |
| `endgame_pressure` | +0.00011 [−0.00001, 0.00025] [−0.00006, 0.00029] p_Holm 0.5107 | +0.00015 [0.00002, 0.00028] [−0.00003, 0.00034] p_Holm 0.1149 |
| `team_fouls_bonus` | +0.00055 [0.00040, 0.00069] [0.00036, 0.00075] p_Holm 0.0110 | +0.00052 [0.00037, 0.00067] [0.00032, 0.00072] p_Holm 0.0110 |
| `possession_start` | +0.00048 [0.00032, 0.00064] [0.00027, 0.00070] p_Holm 0.0110 | +0.00027 [0.00011, 0.00043] [0.00005, 0.00051] p_Holm 0.0180 |
| `lineup_player_rates` | +0.00041 [0.00026, 0.00056] [0.00019, 0.00065] p_Holm 0.0110 | +0.00033 [0.00016, 0.00049] [0.00010, 0.00058] p_Holm 0.0110 |
| `lineup_profiles` | +0.00004 [−0.00006, 0.00016] [−0.00012, 0.00020] p_Holm 1.0000 | +0.00004 [−0.00008, 0.00017] [−0.00014, 0.00021] p_Holm 0.5957 |
| `player_foul_trouble` | +0.00002 [−0.00008, 0.00014] [−0.00015, 0.00018] p_Holm 1.0000 | +0.00006 [−0.00005, 0.00017] [−0.00008, 0.00022] p_Holm 0.5957 |
| `game_flow` | +0.00002 [−0.00010, 0.00013] [−0.00015, 0.00018] p_Holm 1.0000 | −0.00010 [−0.00022, 0.00002] [−0.00028, 0.00006] p_Holm 0.3358 |
| `referee_crew` | −0.00001 [−0.00012, 0.00009] [−0.00016, 0.00015] p_Holm 1.0000 | −0.00017 [−0.00026, −0.00007] [−0.00031, −0.00003] p_Holm 0.0140 |
| `team_prior_rates` | −0.000003 [−0.00010, 0.00010] [−0.00014, 0.00014] p_Holm 1.0000 | −0.00010 [−0.00019, 0.000003] [−0.00023, 0.00004] p_Holm 0.2239 |
| `schedule_setting` | +0.00007 [−0.00009, 0.00023] [−0.00015, 0.00030] p_Holm 1.0000 | −0.00053 [−0.00069, −0.00036] [−0.00075, −0.00030] p_Holm 0.0110 |

**Table 16. Context plus one group (B).** mean[log loss(context + group) − log loss(context)] (negative: the group adds information on its own), 95% intervals.

| Group | 2024-25 | 2025-26 |
|---|---|---|
| `endgame_pressure` | −0.00003 [−0.00011, 0.00004] | −0.00006 [−0.00013, 0.00002] |
| `possession_start` | −0.00027 [−0.00047, −0.00007] | −0.00005 [−0.00025, 0.00016] |
| `lineup_player_rates` | −0.00074 [−0.00094, −0.00053] | −0.00075 [−0.00099, −0.00050] |
| `lineup_profiles` | −0.00036 [−0.00055, −0.00018] | −0.00056 [−0.00080, −0.00033] |
| `player_foul_trouble` | −0.00004 [−0.00013, 0.00005] | −0.00005 [−0.00016, 0.00005] |
| `game_flow` | −0.00003 [−0.00013, 0.00006] | +0.00010 [0.00001, 0.00021] |
| `referee_crew` | −0.00007 [−0.00013, −0.000003] | +0.00010 [0.00003, 0.00016] |
| `team_prior_rates` | −0.00008 [−0.00019, 0.00002] | −0.00012 [−0.00023, −0.00001] |
| `schedule_setting` | +0.00002 [−0.00014, 0.00018] | +0.00078 [0.00062, 0.00095] |

**Table 16b. Grouped permutation importance (C, descriptive).** Mean log-loss increase over 5 repeats.

| Group | 2024-25 | 2025-26 |
|---|---|---|
| `game_clock_score` | 0.00657 (SD 0.00030) | 0.00622 (SD 0.00028) |
| `endgame_pressure` | 0.00405 (SD 0.00014) | 0.00394 (SD 0.00010) |
| `team_fouls_bonus` | 0.00107 (SD 0.00003) | 0.00103 (SD 0.00006) |
| `possession_start` | 0.00091 (SD 0.00005) | 0.00075 (SD 0.00013) |
| `lineup_player_rates` | 0.00134 (SD 0.00012) | 0.00122 (SD 0.00006) |
| `lineup_profiles` | 0.00031 (SD 0.00007) | 0.00035 (SD 0.00004) |
| `player_foul_trouble` | 0.00027 (SD 0.00003) | 0.00032 (SD 0.00002) |
| `game_flow` | 0.00119 (SD 0.00010) | 0.00104 (SD 0.00005) |
| `referee_crew` | 0.00005 (SD 0.00003) | 0.00002 (SD 0.00004) |
| `team_prior_rates` | 0.00004 (SD 0.00002) | 0.00009 (SD 0.00002) |
| `schedule_setting` | 0.00009 (SD 0.00001) | 0.00005 (SD 0.00001) |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: groups -->

<!-- BEGIN GENERATED: shap (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 17a. Mean |SHAP| on the raw log-odds (D)**, the top features of each test season (a sample of 50,000 possessions per season).

| Feature | Group | 2024-25 | 2025-26 |
|---|---|---|---|
| `game_seconds_left` | `game_clock_score` | 0.0801 | 0.0800 |
| `prev_end` | `possession_start` | 0.0610 | 0.0603 |
| `offense_margin` | `game_clock_score` | 0.0498 | 0.0506 |
| `off_lineup_draw_sum` | `lineup_player_rates` | 0.0439 | 0.0457 |
| `era_2024b` | `schedule_setting` | 0.0437 | 0.0430 |
| `def_lineup_commit_sum` | `lineup_player_rates` | 0.0425 | 0.0436 |
| `clock` | `game_clock_score` | 0.0419 | 0.0425 |
| `off_committed_so_far` | `game_flow` | 0.0389 | 0.0390 |
| `foul_differential` | `game_flow` | 0.0327 | 0.0349 |
| `game_possessions_so_far` | `game_flow` | 0.0252 | 0.0248 |

**Table 17b. SHAP interactions (D)**: mean |Φ_jk + Φ_kj| on a sample of 5,000 possessions per season, the five named pairs and the top 5 other pairs per season.

| Pair | Kind | 2024-25 | 2025-26 |
|---|---|---|---|
| `clock` × `offense_margin` | declared | 0.00187 | 0.00194 |
| `defense_in_penalty` × `clock` | declared | 0.00944 | 0.00964 |
| `deficit_vs_time` × `clock` | declared | 0.00140 | 0.00158 |
| `foul_differential` × `clock` | declared | 0.00356 | 0.00358 |
| `off_lineup_ft_pct_min` × `endgame_window` | declared | 0.00000 | 0.00000 |
| `prev_end` × `era_2024b` | top 5 | 0.01649 | 0.01644 |
| `game_seconds_left` × `era_2024b` | top 5 | 0.01479 | 0.01531 |
| `prev_end` × `era_2022` | top 5 | 0.01277 | 0.01236 |
| `possessions_left_est` × `late_close` | top 5 | 0.00906 | 0.00940 |
| `game_seconds_left` × `foul_differential` | top 5 | 0.00804 | 0.00836 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: shap -->

![Bar chart of grouped permutation importance by test season. game_clock_score is largest (0.00657 and 0.00622), then endgame_pressure (0.00405 and 0.00394). The other nine groups are at or below 0.00134, and referee_crew, team_prior_rates and schedule_setting are near zero.](figures/figure_06.svg)

**Figure 6 (C).** Grouped permutation importance per test season (mean over 5 repeats; the line is one standard
deviation over the repeats either way). Descriptive: permuting correlated features creates unrealistic rows. Values are
those of Table 16b.

![Bar charts by test season. Mean absolute SHAP is largest for game_seconds_left (0.080), then prev_end (0.061 and 0.060) and offense_margin (0.050 and 0.051). Among declared interaction pairs, defense_in_penalty with clock is largest (0.0094 and 0.0096). The largest other pair is prev_end with era_2024b (0.0165 and 0.0164).](figures/figure_07.svg)

**Figure 7 (D).** Mean absolute SHAP value per feature per test season (samples of 50,000 possessions), and the
interaction pairs of Table 17b (samples of 5,000). The features are the ten of Table 17a; the bundle also holds values
for the seven lineup features of Figure 9, and the main model's other columns have none in a committed file, so they are
not drawn. The rule-era indicators are constant on every test row, so their attributions are a level learned from
training rows, not information that separates test possessions.

![Partial dependence of eight features in 2024-25 and 2025-26, nearly the same in both seasons. The predicted probability falls from 0.18 to 0.13 as regulation seconds left rise, falls with the offense's lead, and rises with the lineups' prior foul-drawing and foul-committing rates. By previous event it is highest after live turnovers (0.17) and lowest after offensive fouls (0.14).](figures/figure_08.svg)

**Figure 8 (E).** Partial dependence with ICE summaries (10th, 50th and 90th percentiles of centred curves) for the top
8 features, numbered by mean absolute SHAP, with the missing-value prediction shown separately as a diamond (drawn from
the bundle, samples of 20,000 possessions). The bundle holds a missing-value prediction for `off_lineup_draw_sum` and
`def_lineup_commit_sum` only. ICE curves are centred at the first grid value (`made_fg` for `prev_end`) and drawn from
the partial dependence there, so the band has no width at that value. For `prev_end`, bars and ticks replace the band
and the median line. `era_2024b` is 1 on every test row, so it has a single point. The probability axes start at 0.10.

- **Unique information (A).** Four groups worsen held-out log loss when they are removed, in both seasons, with
  99.5% intervals above zero and Holm-adjusted p ≤ 0.018: `game_clock_score` (+0.00129 and +0.00106 per possession),
  `team_fouls_bonus` (+0.00055, +0.00052), `possession_start` (+0.00048, +0.00027) and `lineup_player_rates` (+0.00041,
  +0.00033). The first two keep their order in both seasons; the last two swap, with overlapping intervals.
  `endgame_pressure`'s 95% interval excludes zero only in 2025-26, where its Holm p is 0.115 (0.511 in 2024-25). No
  other group shows a unique contribution. In 2025-26, removing `schedule_setting` (−0.00053, Holm p 0.011) or
  `referee_crew` (−0.00017, Holm p 0.014) *improves* held-out log loss: the model does better without them.
- **Information on its own (B).** Added alone to the context trees, `lineup_player_rates` (−0.00074, −0.00075) and
  `lineup_profiles` (−0.00036, −0.00056) help most in both seasons. Because `lineup_profiles` has no unique
  contribution in A, its information overlaps that of other groups. `possession_start` helps on its own in 2024-25
  only. `schedule_setting` adds nothing in 2024-25 and hurts in 2025-26 (+0.00078). `referee_crew` helps marginally in
  2024-25 (−0.00007, upper end −0.000003) and hurts in 2025-26 (+0.00010), and `game_flow` hurts in 2025-26 (+0.00010).
  B's intervals are unadjusted, so single borderline ones are read with the multiplicity caveat of Section 7.4. The
  context trees alone are not a stored Stage 5 number; the verification review recomputed their skill as 0.0157 and
  0.0140.
- **Permutation (C, descriptive).** The order is the same in both seasons: game clock and score, end-game pressure,
  lineup foul rates, game flow, team fouls and bonus, possession start. End-game pressure ranks second here but has no
  clear unique contribution in A: its columns overlap the clock and score, and permuting correlated columns creates
  unrealistic rows.
- **SHAP (D).** Every additivity check passes (largest error 1.8e-14). The time left in the game (`game_seconds_left`)
  has the largest mean |SHAP| in both seasons, followed by how the previous possession ended (`prev_end`), the
  offense's margin, and the lineups' prior foul-drawing and foul-committing rates (`off_lineup_draw_sum`,
  `def_lineup_commit_sum`). `era_2024b`, like `era_2021` and `era_2022`, equals 1 on every test row: its SHAP is a
  constant level shift (mean −0.043), not information that separates possessions. D ranks single features, not groups:
  the best end-game-pressure feature, `deficit_vs_time`, ranks only 21st and 20th. The largest declared interaction is
  `defense_in_penalty` × `clock` (0.0094 and 0.0096). The `off_lineup_ft_pct_min` × `endgame_window` interaction is
  exactly zero because the booster never splits on `endgame_window`.
- **Partial dependence (E, descriptive; `analysis_E/result.json`).** Across each top feature's 5th-95th percentile
  range, the model's average prediction moves by 0.016 to 0.051 for the seven features that vary on the test rows;
  the constant `era_2024b` has range 0. In 2024-25 it rises from about 0.13 early in the game
  to 0.178 with 135 s left; it is highest after a live-ball turnover (0.168) or a missed field goal (0.165) and lowest
  after an offensive foul (0.140); and it is higher when the offense trails (0.172 at −20 points, 0.146 at +19). 2025-26
  is similar. These curves describe the model, not the game.

### 6.6 Model families (analysis F)

<!-- BEGIN GENERATED: families (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 18. Model families on identical rows (F).** McFadden skill (ROC AUC) and Δ = mean[log loss(model) − log loss(reference)] (negative: the model predicts better) with 95% intervals; raw probabilities. Descriptive: the decision comes only from the main model.

| Model | 2024-25 | 2025-26 |
|---|---|---|
| Reference (context logistic) | 0.0063 (AUC 0.557) | 0.0043 (AUC 0.548) |
| Main model (raw) | 0.0190 (AUC 0.581); Δ −0.00566 [−0.00617, −0.00513] | 0.0153 (AUC 0.574); Δ −0.00505 [−0.00558, −0.00448] |
| Logistic, all features | 0.0097 (AUC 0.569); Δ −0.00152 [−0.00190, −0.00114] | 0.0053 (AUC 0.561); Δ −0.00044 [−0.00086, −0.000001] |
| Best HGB | 0.0187 (AUC 0.580); Δ −0.00554 [−0.00604, −0.00501] | 0.0152 (AUC 0.574); Δ −0.00497 [−0.00549, −0.00442] |
| Best LightGBM | 0.0190 (AUC 0.581); Δ −0.00566 [−0.00617, −0.00513] | 0.0153 (AUC 0.574); Δ −0.00505 [−0.00558, −0.00448] |
| GRU, sequence only | 0.0094 (AUC 0.567); Δ −0.00140 [−0.00184, −0.00096] | 0.0087 (AUC 0.557); Δ −0.00200 [−0.00243, −0.00156] |
| Transformer, sequence only | 0.0096 (AUC 0.564); Δ −0.00150 [−0.00197, −0.00103] | 0.0070 (AUC 0.555); Δ −0.00124 [−0.00174, −0.00076] |
| Network, features only | 0.0130 (AUC 0.575); Δ −0.00301 [−0.00357, −0.00245] | 0.0076 (AUC 0.567); Δ −0.00151 [−0.00212, −0.00091] |
| Fused GRU | 0.0172 (AUC 0.583); Δ −0.00485 [−0.00545, −0.00425] | 0.0114 (AUC 0.573); Δ −0.00326 [−0.00396, −0.00259] |
| Fused Transformer | 0.0146 (AUC 0.574); Δ −0.00370 [−0.00411, −0.00330] | 0.0121 (AUC 0.566); Δ −0.00357 [−0.00402, −0.00313] |

**Table 18b. Declared paired comparisons (F).** mean[log loss(first) − log loss(second)] (negative: the first-named model predicts better), 95% intervals.

| Comparison | 2024-25 | 2025-26 |
|---|---|---|
| Fused GRU − Network, features only | −0.00184 [−0.00217, −0.00150] | −0.00175 [−0.00211, −0.00139] |
| Fused Transformer − Network, features only | −0.00069 [−0.00104, −0.00036] | −0.00207 [−0.00242, −0.00172] |
| Fused GRU − Main model (raw) | +0.00081 [0.00038, 0.00127] | +0.00179 [0.00128, 0.00225] |
| Fused Transformer − Main model (raw) | +0.00196 [0.00164, 0.00229] | +0.00147 [0.00113, 0.00180] |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: families -->

The main model, which is the best LightGBM configuration chosen on the tuning fold, has the lowest log loss of every
family in both seasons. Every family beats the reference on log loss, and none reaches 0.02. The best HGB is close
behind (0.0187 and 0.0152). The all-feature logistic regression reaches about half the trees' skill in 2024-25 and
about a third in 2025-26 (0.0097 and 0.0053); its 2025-26 interval ends at −0.0000008, which Table 18 prints as
−0.000001. Raw event history adds information
to the networks: both fused networks beat the features-only network in both seasons (Table 18b). Both fused networks
still predict worse than the main model (+0.00081 to +0.00196). On rank metrics the main model does not lead
everywhere: the fused GRU has a slightly higher ROC AUC in 2024-25 (0.5825 against 0.5812) and a higher PR AUC in both
seasons (0.2253 against 0.2224; 0.2308 against 0.2285; `analysis_F/result.json`).

**Correction, 2026-12-23 (after the fact).** Most of the fused GRU's gain comes from a quirk of the feed. When a foul
follows an in-bounds bad pass or lost ball at once, the feed often names no player who stole the ball. The networks see
that turnover event without a steal, which hints at a foul that had not happened yet. This concerns 172 possessions of
2024-25 (85% had a foul) and 173 of 2025-26 (83%), about 0.1% of each season. Re-reading the stored forecasts without
them, with nothing refitted (`research/foul_simulator_2026_12_23/feed_artifact.json`):

- the fused GRU's difference from the features-only network shrinks from −0.00184 to −0.00058 [−0.00084, −0.00030] in
  2024-25, and from −0.00175 to −0.00040 [−0.00067, −0.00012] in 2025-26;
- the fused transformer's difference barely changes (−0.00060 and −0.00199);
- the fused GRU no longer leads the main model on any metric (ROC AUC 0.5804 against 0.5814 in 2024-25; PR AUC 0.2170
  against 0.2218 and 0.2222 against 0.2278);
- the main model's difference from the reference is slightly larger (−0.00575 and −0.00515), and the contribution of
  how the possession started is about the same (+0.00050 and +0.00028).

So raw event history adds a little information, less than Table 18b suggests for the GRU. The main model's own
previous-ending input, `prev_end`, reads the same missing name: it labels these turnovers dead. There they are mixed
with all other dead-ball turnovers (2% of them in the training seasons), which dilutes the hint. Neither the main
model's gain over the reference nor the decision rests on these possessions.

### 6.7 Where predictability lives (analysis G)

<!-- BEGIN GENERATED: where (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 19. Where predictability lives (G).** Main-model skill against the pooled training base rate and against the training base rate of the same subset, the reference's skill, AUC and Δ = mean[log loss(main) − log loss(reference)] (negative: the main model predicts better). Training rows are out-of-fold.

| Group | Subset | Season | Source | McFadden (training base) | McFadden (training subset base) | Reference | AUC | Δ vs reference [95%] | Possessions |
|---|---|---|---|---|---|---|---|---|---|
| Each season as a whole | `overall` | 2024-25 | test season | 0.0190 | — | 0.0063 | 0.581 | −0.00566 [−0.00617, −0.00513] | 166,332 |
| Each season as a whole | `overall` | 2025-26 | test season | 0.0153 | — | 0.0043 | 0.574 | −0.00505 [−0.00558, −0.00448] | 149,122 |
| Each season as a whole | `overall` | 2020-21 | out-of-fold, training | 0.0241 | — | 0.0074 | 0.593 | −0.00753 [−0.00818, −0.00686] | 149,441 |
| Each season as a whole | `overall` | 2021-22 | out-of-fold, training | 0.0222 | — | 0.0066 | 0.591 | −0.00716 [−0.00774, −0.00657] | 153,390 |
| Each season as a whole | `overall` | 2022-23 | out-of-fold, training | 0.0193 | — | 0.0070 | 0.582 | −0.00563 [−0.00616, −0.00511] | 154,350 |
| Each season as a whole | `overall` | 2023-24 | out-of-fold, training | 0.0214 | — | 0.0077 | 0.588 | −0.00610 [−0.00663, −0.00557] | 170,783 |
| End game against the rest | `endgame` | 2024-25 | test season | 0.1040 | 0.0959 | 0.0190 | 0.665 | −0.04354 [−0.04952, −0.03800] | 10,976 |
| End game against the rest | `other` | 2024-25 | test season | 0.0120 | 0.0117 | 0.0052 | 0.573 | −0.00299 [−0.00336, −0.00258] | 155,356 |
| End game against the rest | `endgame` | 2025-26 | test season | 0.1028 | 0.0909 | 0.0223 | 0.663 | −0.04223 [−0.04795, −0.03638] | 9,711 |
| End game against the rest | `other` | 2025-26 | test season | 0.0083 | 0.0084 | 0.0029 | 0.566 | −0.00246 [−0.00289, −0.00204] | 139,411 |
| By period | `period_1` | 2024-25 | test season | 0.0270 | 0.0155 | 0.0156 | 0.588 | −0.00450 [−0.00531, −0.00362] | 42,020 |
| By period | `period_2` | 2024-25 | test season | 0.0090 | 0.0091 | 0.0023 | 0.564 | −0.00298 [−0.00365, −0.00225] | 41,818 |
| By period | `period_3` | 2024-25 | test season | 0.0080 | 0.0080 | 0.0023 | 0.555 | −0.00260 [−0.00331, −0.00188] | 41,480 |
| By period | `period_4` | 2024-25 | test season | 0.0306 | 0.0291 | 0.0055 | 0.577 | −0.01201 [−0.01362, −0.01040] | 40,254 |
| By period | `overtime` | 2024-25 | test season | 0.1121 | 0.0955 | 0.0225 | 0.668 | −0.04911 [−0.07748, −0.02019] | 760 |
| By period | `period_1` | 2025-26 | test season | 0.0163 | 0.0114 | 0.0101 | 0.578 | −0.00258 [−0.00346, −0.00164] | 37,924 |
| By period | `period_2` | 2025-26 | test season | 0.0059 | 0.0058 | −0.0003 | 0.556 | −0.00286 [−0.00361, −0.00206] | 37,436 |
| By period | `period_3` | 2025-26 | test season | 0.0057 | 0.0052 | −0.0010 | 0.548 | −0.00308 [−0.00388, −0.00233] | 37,310 |
| By period | `period_4` | 2025-26 | test season | 0.0312 | 0.0268 | 0.0088 | 0.578 | −0.01100 [−0.01273, −0.00937] | 35,691 |
| By period | `overtime` | 2025-26 | test season | 0.1079 | 0.0900 | 0.0123 | 0.637 | −0.05294 [−0.07497, −0.03092] | 761 |
| Regular season against playoffs | `regular_season` | 2024-25 | test season | 0.0192 | 0.0192 | 0.0063 | 0.581 | −0.00573 [−0.00626, −0.00517] | 158,810 |
| Regular season against playoffs | `playoffs` | 2024-25 | test season | 0.0144 | 0.0128 | 0.0055 | 0.577 | −0.00429 [−0.00705, −0.00158] | 7,522 |
| Regular season against playoffs | `regular_season` | 2025-26 | test season | 0.0149 | 0.0149 | 0.0042 | 0.573 | −0.00491 [−0.00551, −0.00436] | 143,182 |
| Regular season against playoffs | `playoffs` | 2025-26 | test season | 0.0249 | 0.0228 | 0.0080 | 0.593 | −0.00828 [−0.01094, −0.00567] | 5,940 |
| By rule era | `era_post_shift` | 2024-25 | test season | 0.0190 | 0.0190 | 0.0063 | 0.581 | −0.00566 [−0.00618, −0.00516] | 166,332 |
| By rule era | `era_post_shift` | 2025-26 | test season | 0.0153 | 0.0168 | 0.0043 | 0.574 | −0.00505 [−0.00560, −0.00450] | 149,122 |
| By rule era | `era_2020_21` | Training seasons | out-of-fold, training | 0.0241 | 0.0241 | 0.0074 | 0.593 | −0.00753 [−0.00814, −0.00688] | 149,441 |
| By rule era | `era_2021_22` | Training seasons | out-of-fold, training | 0.0222 | 0.0221 | 0.0066 | 0.591 | −0.00716 [−0.00778, −0.00660] | 153,390 |
| By rule era | `era_2022_23_to_shift` | Training seasons | out-of-fold, training | 0.0196 | 0.0196 | 0.0070 | 0.582 | −0.00575 [−0.00620, −0.00531] | 247,765 |
| By rule era | `era_post_shift` | Training seasons | out-of-fold, training | 0.0229 | 0.0221 | 0.0085 | 0.593 | −0.00629 [−0.00706, −0.00558] | 77,368 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: where -->

**End-game share (sub-question c).** End-game possessions are 6.6% (2024-25) and 6.5% (2025-26) of the test
possessions but carry 51% and 54% of the main model's total log-loss reduction over the reference. This is arithmetic
on Tables 12 and 13b: possessions × Δ, that is 10,976 × 0.04354 of 166,332 × 0.00566, and 9,711 × 0.04223 of
149,122 × 0.00505. The rest of the game still shows a reliable but small gain: skill 0.012 and 0.008, with Δ intervals
below zero. The end-game window contains deliberate fouling but is not limited to it, and no feature marks a
deliberate foul. This split therefore locates the gain in the end game; it does not measure how much of it comes from
deliberate fouling.

Other patterns in Table 19:
- Skill is higher in the first and fourth quarters (0.027 and 0.016; 0.031 and 0.031) and in overtime (0.112 and 0.108;
  35 and 31 games) than in the second and third (0.006 to 0.009).
- In 2025-26 the reference's skill is negative in the second and third quarters (−0.0003, −0.0010): there the context
  model predicts worse than the constant training base rate.
- Playoff skill is 0.014 in 2024-25 (39 games) and 0.025 in 2025-26 (31 games; Section 6.14).
- The training seasons' out-of-fold skill (0.019 to 0.024; out of fold, not held out) is a little above both test
  seasons.
- The three earlier rule-era rows are unavailable on the test seasons, which lie wholly in the last era.

### 6.8 Foul types (analysis H)

<!-- BEGIN GENERATED: foul_types (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 20. Foul types (H).** Skill against each target's pooled training base rate; top 10 features by mean |SHAP|.

| Target | Season | McFadden | ROC AUC | Training base rate | Top features |
|---|---|---|---|---|---|
| Shooting foul | 2024-25 | 0.0090 | 0.567 | 0.0985 | `prev_end`, `offense_margin`, `off_lineup_fta_rate_sum`, `game_seconds_left`, `clock`, `era_2024b`, `game_possessions_so_far`, `def_lineup_commit_sum`, `foul_differential`, `off_committed_so_far` |
| Shooting foul | 2025-26 | 0.0079 | 0.563 | 0.0985 | `off_lineup_fta_rate_sum`, `prev_end`, `offense_margin`, `clock`, `game_seconds_left`, `era_2024b`, `game_possessions_so_far`, `def_lineup_commit_sum`, `foul_differential`, `off_committed_so_far` |
| Non-shooting foul | 2024-25 | 0.0365 | 0.605 | 0.0742 | `game_seconds_left`, `era_2022`, `prev_end`, `def_lineup_commit_sum`, `foul_differential`, `off_lineup_draw_sum`, `off_committed_so_far`, `clock`, `off_lineup_draw_max`, `offense_margin` |
| Non-shooting foul | 2025-26 | 0.0313 | 0.597 | 0.0742 | `game_seconds_left`, `era_2022`, `prev_end`, `def_lineup_commit_sum`, `foul_differential`, `off_lineup_draw_sum`, `off_committed_so_far`, `clock`, `off_lineup_draw_max`, `offense_margin` |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: foul_types -->

Non-shooting fouls are more predictable than shooting fouls in both seasons: skill 0.0365 and 0.0313 (ROC AUC 0.605,
0.597) against 0.0090 and 0.0079 (0.567, 0.563), each against its own training base rate (0.074 and 0.099). The
non-shooting model's top features are the time left, how the previous possession ended, the defenders' prior
foul-committing rates and the foul differential. The shooting model's are how the previous possession ended, the
margin and the offense's prior free-throw-attempt rate (`off_lineup_fta_rate_sum`, first in 2025-26). `era_2022` is
constant on the test rows, so its place in the non-shooting list is a level shift. The runner did not record H's SHAP
additivity error; the verification review recomputed it (≤ 1.2e-14 for both targets in both seasons, with identical
top-10 lists).

### 6.9 Players (analysis I)

<!-- BEGIN GENERATED: players (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 21. Player on-court effects (I(i)), training seasons out of fold.** Logit-scale effects with 95% bootstrap intervals.

Training λ = 300; players with ≥ 2,000 training on-court possessions; 200 game-bootstrap refits. Top and bottom 5 of the 20 per side reported in the results artifact.

| Side | Rank | Player | Effect | 95% interval | Possessions |
|---|---|---|---|---|---|
| Defenders | top | Player 1627739 | 0.1292 | [0.0597, 0.1813] | 2,503 |
| Defenders | top | Player 203463 | 0.1107 | [0.0711, 0.1592] | 2,460 |
| Defenders | top | Player 1630192 | 0.1064 | [0.0555, 0.1551] | 2,548 |
| Defenders | top | Player 1626166 | 0.0905 | [0.0452, 0.1368] | 5,257 |
| Defenders | top | Player 1630267 | 0.0848 | [0.0205, 0.1362] | 3,038 |
| Defenders | bottom | Player 1641705 | −0.1418 | [−0.1946, −0.0797] | 2,335 |
| Defenders | bottom | Player 203999 | −0.1322 | [−0.1803, −0.0777] | 12,885 |
| Defenders | bottom | Player 201950 | −0.1147 | [−0.1545, −0.0712] | 11,373 |
| Defenders | bottom | Player 202683 | −0.1038 | [−0.1572, −0.0489] | 2,503 |
| Defenders | bottom | Player 203497 | −0.1038 | [−0.1491, −0.0584] | 10,277 |
| Offensive players | top | Player 203507 | 0.2121 | [0.1636, 0.2587] | 9,976 |
| Offensive players | top | Player 203954 | 0.1812 | [0.1306, 0.2243] | 8,365 |
| Offensive players | top | Player 1631094 | 0.1300 | [0.0713, 0.1885] | 5,166 |
| Offensive players | top | Player 203939 | 0.1290 | [0.0848, 0.1840] | 4,488 |
| Offensive players | top | Player 1629006 | 0.1195 | [0.0615, 0.1772] | 3,948 |
| Offensive players | bottom | Player 1631099 | −0.1164 | [−0.1611, −0.0651] | 5,302 |
| Offensive players | bottom | Player 1628436 | −0.1120 | [−0.1576, −0.0654] | 2,482 |
| Offensive players | bottom | Player 1626171 | −0.1060 | [−0.1477, −0.0658] | 8,607 |
| Offensive players | bottom | Player 1627741 | −0.1013 | [−0.1476, −0.0573] | 10,824 |
| Offensive players | bottom | Player 203115 | −0.0901 | [−0.1264, −0.0399] | 5,339 |

**Table 21b. Test-season replication (I(i)).**

| Side | Season | Pearson | Spearman | Players |
|---|---|---|---|---|
| Defenders | 2024-25 | 0.291 | 0.284 | 118 |
| Defenders | 2025-26 | 0.189 | 0.197 | 63 |
| Offensive players | 2024-25 | 0.511 | 0.529 | 114 |
| Offensive players | 2025-26 | 0.287 | 0.350 | 59 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: players -->

- **On-court effects (I(i)).** With λ = 300 (the cross-validation minimum), 401 defenders and 399 offensive players
  qualify in training. Their out-of-fold bootstrap intervals exclude zero for 93 defenders and 104 offensive players.
  The training effects replicate in the test seasons with Pearson correlation 0.29 and 0.19 for defenders and 0.51 and
  0.29 for offensive players (Table 21b). So offensive players' associations with drawing calls replicate more than
  defenders' associations with committing them, and both replicate less in 2025-26, where fewer players qualify. In the
  test-season fits, intervals exclude zero for 25 defenders and 25 offensive players in 2024-25 and for 15 and 20 in
  2025-26 (`analysis_I/result.json`). These coefficients are associations between a player being on court and recorded
  calls, given the offset model. They say nothing about how players play or how officials treat them.
- **Lineup profiles (I(ii)).** *Bigs:* the defensive lineup's maximum rebound share has a mean |SHAP| of 0.0205 in both
  seasons and a partial-dependence range of 0.013; the other bigs measures are at or below 0.0074. The
  `lineup_profiles` group has no unique contribution in A (Table 15). *Hack-a-player:* the partial dependence of the
  offensive lineup's lowest free-throw percentage outside the last two minutes of each period is flat (range 0.0017 and
  0.0014). *Intentional fouling when trailing:* the same curve on end-game rows (1,313 and 1,239 rows) is flat too
  (0.0015, 0.0013). The declared interaction with `endgame_window` is exactly zero because the booster never splits on
  `endgame_window`, so this read is uninformative.
- **Stars and usage (I(iii)).** Mean |SHAP| is at most 0.0026 (`off_star` 0.0004, `def_star` 0.0023 and 0.0022,
  `off_lineup_usage_max` 0.0024 and 0.0026) and partial-dependence ranges are at most 0.0007: these features play no
  visible role in this model.

![Partial dependence of the declared lineup features in both test seasons. Only def_lineup_reb_share_max moves the prediction visibly, from 0.168 down to 0.156 and 0.155 as the defense's highest rebound rate rises. The rim-share curves rise slightly at the top of their range. The free-throw, star and usage curves are flat.](figures/figure_09.svg)

**Figure 9.** The lineup-profile reads: bigs (rebound and rim-share features), hack-a-player (minimum FT% outside the
last 2 minutes of each period), intentional fouling when trailing (minimum FT% on end-game rows, and its interaction
with `endgame_window`, which is 0 in both seasons), and stars and usage. Marks are as in Figure 8, drawn from the bundle.
The number under a season is the feature's mean absolute SHAP value; the bundle holds none for the two free-throw reads.
All panels span 0.036 in probability, but the end-game panels have their own range. No probability axis starts at zero.

### 6.10 Referees (analysis J)

<!-- BEGIN GENERATED: referees (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 22. Officials' variance component (J(i)).** Laplace maximum likelihood; s_o with its 95% profile-likelihood interval, s_g, and the officials' share of between-game variance 3s_o²/(3s_o² + s_g²) (point estimate). "(bound)" marks a standard deviation at its lower bound (1e-4); the share is then not identified and is not printed.

| Fit set | Offsets | s_o | s_o 95% | s_g | Officials' share | Games | Officials | Unknown-crew games |
|---|---|---|---|---|---|---|---|---|
| Training seasons | out-of-fold offsets | 0.0219 | [0.0167, 0.0282] | 0.0001 (bound) | not identified (s_g at the lower bound) | 3,171 | 92 | 3 |
| 2024-25 | test season | 0.0293 | [0.0178, 0.0413] | 0.0393 | 0.625 | 837 | 77 | 1 |
| 2025-26 | test season | 0.0137 | [0.0000, 0.0280] | 0.0001 (bound) | not identified (s_g at the lower bound) | 745 | 83 | 1 |

Runner's note on the share: "point estimate 3 s_o^2 / (3 s_o^2 + s_g^2); when s_g is at its lower bound (1e-4) the share is near 1 by construction (flag game.at_lower_bound)".

**Table 22b. Play-by-play crews everywhere (J(iv)).** mean[log loss(main refit with play-by-play crews) − log loss(main)] (negative: the play-by-play crews predict better), 95% interval, primary draw matrix.

| Season | Δ log loss [95%] |
|---|---|
| 2024-25 | −0.00004 [−0.00013, 0.00005] |
| 2025-26 | −0.00014 [−0.00023, −0.00004] |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: referees -->

**Crew rule.** The crew is the pre-game assignment where `assignments.csv` has a row, otherwise the play-by-play set of
exactly three officials. In all of 2025-26 and in 18 late 2024-25 playoff games the crew is therefore measured from
recorded calls, and its missingness there depends on calls (Section 3.3). One unknown-crew game per test season (193 and
185 possessions) and three training games are excluded from J(i) and J(ii).
- **Variance (J(i)).** After the offset, recorded-call rates differ between officials with a standard deviation s_o of
  0.029 on the logit scale in 2024-25 (95% profile interval [0.018, 0.041]) and 0.014 in 2025-26 ([0, 0.028]); 0.022
  in training. In training and in 2025-26 the game SD is at its lower bound, so the officials' share is not identified;
  in 2024-25 it is 0.63. The variational cross-check did not converge in training or in 2025-26 (in 2024-25 it gave
  0.030). s_o measures how much recorded-call rates differ between officials beyond the model; it is not a measure of
  bias or of call accuracy.
- **Conditional modes (J(ii)).** Per-official modes span −0.044 to +0.034 in 2024-25 and −0.015 to +0.014 in 2025-26
  (logit scale; `analysis_J/result.json`). The top and bottom 10 officials are in the results artifact.
- **Held-out value (J(iii)).** These are the `referee_crew` rows of Tables 15 and 16. In 2024-25 crew features add no
  unique information (A includes zero) and a very small amount on their own (B −0.000066, unadjusted). In 2025-26 they
  hurt held-out log loss in both A and B.
- **Play-by-play crews everywhere (J(iv)).** In 2024-25 this changes nothing measurable; in 2025-26 it predicts better
  than the main model (−0.00014 [−0.00023, −0.00004]). The 2025-26 crews are play-by-play measurements while the
  training crews are assignments, and J(iv) uses play-by-play crews in training too. That fits a measurement mismatch
  behind the 2025-26 harm, but these analyses do not establish it.

### 6.11 Crowd (analysis K)

<!-- BEGIN GENERATED: crowd (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 23. Crowd, L2M attendance subset (K).** Logit coefficients, cluster-robust 95% intervals; a selected subset of close finishes.

| Fit set | Games | Term | Estimate [95%] |
|---|---|---|---|
| Training seasons (pooled) | 897 | `defense_home` | −0.0367 [−0.0603, −0.0132] |
| Training seasons (pooled) | 897 | `attendance` | 0.0282 [0.0054, 0.0509] |
| Training seasons (pooled) | 897 | `defense_home:attendance` | −0.0169 [−0.0494, 0.0156] |
| 2024-25 | 249 | `defense_home` | −0.0172 [−0.0652, 0.0308] |
| 2024-25 | 249 | `attendance` | −0.1853 [−0.5294, 0.1588] |
| 2024-25 | 249 | `defense_home:attendance` | −0.0908 [−0.5378, 0.3562] |
| 2025-26 | — | — | missing: 2025-26 has no L2M attendance: reported as missing, not fitted (spec 10K) |

**Table 23b. Home (defense) effect by season, all games (K).**

| Season | Note | defense_home [95%] |
|---|---|---|
| 2020-21 | closed or limited attendance for much of the season | −0.0272 [−0.0535, −0.0010] |
| 2021-22 |  | −0.0019 [−0.0275, 0.0236] |
| 2022-23 |  | −0.0352 [−0.0610, −0.0093] |
| 2023-24 |  | −0.0310 [−0.0559, −0.0061] |
| 2024-25 |  | −0.0230 [−0.0492, 0.0033] |
| 2025-26 |  | −0.0232 [−0.0501, 0.0038] |

Contrast `defense_home` × 1{first training season}: −0.0028 [−0.0323, 0.0267].

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: crowd -->

**Selection.** The L2M attendance subset holds only close finishes that have a Last Two Minute report and recorded
attendance. It is selected on the score and does not represent all games. 2025-26 and the 2024-25 playoffs have no L2M
attendance, so the 2025-26 fit is reported as missing.
- **L2M subset.** In training (897 games), possessions with the home team on defense had slightly lower odds of a
  recorded defensive foul (−0.037 [−0.060, −0.013]) and higher attendance went with slightly higher odds (+0.028
  [+0.005, +0.051]); the interaction includes zero. In 2024-25 (249 regular-season games) all three intervals include
  zero and are wide.
- **Dropped terms** (spec §10K). One term was dropped in analysis K: `playoff`, as constant (every row 0), in the
  2024-25 L2M fit, which holds regular-season games only. No term was dropped in the training L2M fit or in any
  all-games home-effect fit (per season or pooled). Source: each season's runner `analysis_K/result.json` (2024-25
  sha256 `7a0d5fcf…8f38`, 2025-26 `40999ed3…026b`; both listed in the results bundle), keys
  `l2m_scored.dropped_terms` (2024-25: term `playoff`, reason `constant`, values [0.0]), `l2m_training.dropped_terms`
  and `home_effect_by_season.per_season[*].dropped_terms` / `.pooled.dropped_terms` (all empty);
  `research/foul_predictors_2026_12_11/stage5/RESULTS.md`, analysis K.
- **All games.** The home-defense coefficient is negative in every season (−0.002 to −0.035). Its interval excludes zero
  in 2020-21, 2022-23 and 2023-24 and includes it in 2021-22, 2024-25 and 2025-26. The 2020-21 contrast (closed or
  limited attendance) is −0.003 [−0.032, +0.027]: no difference from 2021-22 to 2023-24 is detected, which is not
  evidence that there is none.
- These are associations in recorded calls. They do not show crowd influence, home bias or call accuracy.

### 6.12 Evening out and history (analysis L)

<!-- BEGIN GENERATED: history (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 24. Evening out and history (L).** Offset logistic regressions; 95% intervals from 200 game-cluster bootstrap refits and game-clustered SEs.

| Model | Fit set | Rows | Term | Estimate [95%] | Clustered SE |
|---|---|---|---|---|---|
| stage5_comparable | Training seasons | 596,224 | `foul_differential` | −0.0087 [−0.0107, −0.0069] | 0.0011 |
| stage5_comparable | Training seasons | 596,224 | `recent_foul` | −0.0568 [−0.0718, −0.0401] | 0.0077 |
| stage5_comparable | 2024-25 | 157,952 | `foul_differential` | −0.0074 [−0.0121, −0.0036] | 0.0021 |
| stage5_comparable | 2024-25 | 157,952 | `recent_foul` | −0.0836 [−0.1114, −0.0549] | 0.0152 |
| stage5_comparable | 2025-26 | 141,662 | `foul_differential` | −0.0022 [−0.0072, 0.0016] | 0.0022 |
| stage5_comparable | 2025-26 | 141,662 | `recent_foul` | −0.1005 [−0.1302, −0.0625] | 0.0156 |
| lags | Training seasons | 596,224 | `foul_differential` | −0.0076 [−0.0099, −0.0058] | 0.0011 |
| lags | Training seasons | 596,224 | `lag_1` | −0.0221 [−0.0396, −0.0053] | 0.0095 |
| lags | Training seasons | 596,224 | `lag_2` | −0.0739 [−0.0919, −0.0558] | 0.0095 |
| lags | Training seasons | 596,224 | `lag_3` | 0.0062 [−0.0112, 0.0228] | 0.0089 |
| lags | Training seasons | 596,224 | `lag_4` | −0.0234 [−0.0414, −0.0027] | 0.0094 |
| lags | Training seasons | 596,224 | `lag_5` | −0.0053 [−0.0240, 0.0095] | 0.0094 |
| lags | Training seasons | 596,224 | `lag_6` | −0.0140 [−0.0304, 0.0057] | 0.0094 |
| lags | Training seasons | 596,224 | `lag_7` | −0.0060 [−0.0240, 0.0104] | 0.0093 |
| lags | Training seasons | 596,224 | `lag_8` | −0.0010 [−0.0204, 0.0197] | 0.0094 |
| lags | Training seasons | 596,224 | `lag_9` | 0.0182 [−0.0023, 0.0345] | 0.0093 |
| lags | Training seasons | 596,224 | `lag_10` | 0.0114 [−0.0049, 0.0286] | 0.0094 |
| lags | 2024-25 | 157,952 | `foul_differential` | −0.0053 [−0.0101, −0.0015] | 0.0022 |
| lags | 2024-25 | 157,952 | `lag_1` | −0.0313 [−0.0681, 0.0063] | 0.0188 |
| lags | 2024-25 | 157,952 | `lag_2` | −0.1137 [−0.1428, −0.0772] | 0.0184 |
| lags | 2024-25 | 157,952 | `lag_3` | 0.0006 [−0.0334, 0.0371] | 0.0184 |
| lags | 2024-25 | 157,952 | `lag_4` | −0.0504 [−0.0921, −0.0142] | 0.0189 |
| lags | 2024-25 | 157,952 | `lag_5` | −0.0069 [−0.0437, 0.0269] | 0.0190 |
| lags | 2024-25 | 157,952 | `lag_6` | −0.0066 [−0.0440, 0.0339] | 0.0190 |
| lags | 2024-25 | 157,952 | `lag_7` | 0.0175 [−0.0173, 0.0479] | 0.0176 |
| lags | 2024-25 | 157,952 | `lag_8` | −0.0063 [−0.0464, 0.0283] | 0.0191 |
| lags | 2024-25 | 157,952 | `lag_9` | 0.0265 [−0.0086, 0.0657] | 0.0194 |
| lags | 2024-25 | 157,952 | `lag_10` | −0.0111 [−0.0492, 0.0252] | 0.0187 |
| lags | 2025-26 | 141,662 | `foul_differential` | −0.0010 [−0.0062, 0.0032] | 0.0023 |
| lags | 2025-26 | 141,662 | `lag_1` | −0.0627 [−0.0965, −0.0171] | 0.0187 |
| lags | 2025-26 | 141,662 | `lag_2` | −0.1169 [−0.1633, −0.0793] | 0.0197 |
| lags | 2025-26 | 141,662 | `lag_3` | −0.0479 [−0.0843, −0.0113] | 0.0183 |
| lags | 2025-26 | 141,662 | `lag_4` | −0.0376 [−0.0706, 0.0019] | 0.0191 |
| lags | 2025-26 | 141,662 | `lag_5` | −0.0209 [−0.0506, 0.0130] | 0.0192 |
| lags | 2025-26 | 141,662 | `lag_6` | −0.0314 [−0.0714, 0.0089] | 0.0188 |
| lags | 2025-26 | 141,662 | `lag_7` | 0.0183 [−0.0153, 0.0560] | 0.0177 |
| lags | 2025-26 | 141,662 | `lag_8` | −0.0401 [−0.0742, −0.0046] | 0.0203 |
| lags | 2025-26 | 141,662 | `lag_9` | 0.0154 [−0.0163, 0.0505] | 0.0184 |
| lags | 2025-26 | 141,662 | `lag_10` | 0.0042 [−0.0337, 0.0433] | 0.0183 |

**Table 24b. `history_lags` added to the main model (L).** mean[log loss(main + `history_lags`) − log loss(main)] (negative: the history group predicts better), 95% interval, primary draw matrix.

| Season | Δ log loss [95%] |
|---|---|
| 2024-25 | −0.00012 [−0.00023, −0.00001] |
| 2025-26 | −0.00023 [−0.00035, −0.00011] |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: history -->

Rows with fewer than 10 earlier possessions in the game are excluded (10 per game: 8,380 and 7,460 rows). No term was
dropped in any analysis L fit (spec §10K's constant-term rule; every `*.models.*.dropped_terms` list in both seasons'
`analysis_L/result.json`, scored and out of fold, is empty).
- **Recent fouls.** Given the offset model, a recorded defensive foul in either of the two previous possessions goes
  with *lower* odds of one in the current possession: −0.057 in training, −0.084 [−0.111, −0.055] in 2024-25 and
  −0.101 [−0.130, −0.063] in 2025-26 (logit scale, 200-refit game bootstrap). In the lag model the second lag is the
  strongest in every fit set (−0.074, −0.114, −0.117).
- **Foul differential.** The more recorded fouls the defense has relative to the offense, the lower the odds of another
  call on it: −0.0087 per foul in training and −0.0074 in 2024-25. In 2025-26 the interval includes zero (−0.0022
  [−0.0072, +0.0016]).
- **Context-adjusted.** Adding the ten lags (`history_lags`) to the main model improves held-out log loss slightly in
  both seasons (Table 24b); the 2024-25 interval ends just below zero and is unadjusted.
- **Reading.** Only part of this pattern points the "evening out" way. Possessions mostly alternate, so an even lag
  (`lag_2`, `lag_4`, `lag_8`) is usually a call on the current defense, and an odd lag (`lag_1`, `lag_3`) a call on
  the current offense. Evening out (the next call going to the team with fewer recent calls) predicts lower odds after
  a call on the current defense and higher odds after a call on the current offense.
  - Compatible with evening out: the negative foul differential and the negative even lags whose intervals exclude
    zero (`lag_2` in every fit set, `lag_4` in training and 2024-25, `lag_8` in 2025-26).
  - Not compatible with evening out alone: `lag_1` is negative in training and 2025-26, and `lag_3` in 2025-26, with
    intervals excluding zero, where evening out predicts positive values.
  - `recent_foul` (`lag_1` or `lag_2`) mixes both directions: a recent call on either team goes with lower odds, which
    evening out alone does not predict.
  - Other readings fit the same pattern, for example structure the offset model misses: its intercepts are positive in
    the test seasons (+0.058 and +0.128; `analysis_L/result.json`), in line with the 2025-26 under-prediction of
    Section 6.4.

  All of these are associations in recorded calls, conditional on the offset model. They do not show that officials
  balance calls on purpose, and they say nothing about whether any call was correct.

### 6.13 Learning curve (analysis M)

<!-- BEGIN GENERATED: learning_curve (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 25. Learning curve (M, descriptive).** Mean skill over 3 seeds per fraction of training games (range over seeds).

| Evaluated on | Training possessions | Mean skill | Seed range |
|---|---|---|---|
| 2024-25 | 62,681 | 0.0150 | [0.0142, 0.0157] |
| 2024-25 | 125,624 | 0.0164 | [0.0157, 0.0167] |
| 2024-25 | 219,816 | 0.0176 | [0.0175, 0.0177] |
| 2024-25 | 313,876 | 0.0182 | [0.0181, 0.0182] |
| 2024-25 | 471,145 | 0.0186 | [0.0183, 0.0189] |
| 2024-25 | 627,964 | 0.0190 | [0.0190, 0.0190] |
| 2025-26 | 62,681 | 0.0126 | [0.0117, 0.0137] |
| 2025-26 | 125,624 | 0.0139 | [0.0127, 0.0146] |
| 2025-26 | 219,816 | 0.0149 | [0.0146, 0.0151] |
| 2025-26 | 313,876 | 0.0152 | [0.0150, 0.0154] |
| 2025-26 | 471,145 | 0.0152 | [0.0149, 0.0157] |
| 2025-26 | 627,964 | 0.0154 | [0.0154, 0.0154] |

**Table 25b. Extrapolated skill (descriptive).**

| Evaluated on | Size | Skill | 95% (seed resampling) | Failed fits |
|---|---|---|---|---|
| 2024-25 | 2× | 0.0198 | [0.0193, 0.0203] | 0 |
| 2024-25 | 5× | 0.0206 | [0.0197, 0.0218] | 0 |
| 2025-26 | 2× | 0.0157 | [0.0153, 0.0163] | 0 |
| 2025-26 | 5× | 0.0158 | [0.0153, 0.0171] | 0 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: learning_curve -->

Skill rises with training size and flattens: from 0.0150 at 10% of the training games to 0.0190 at all of them in
2024-25, and from 0.0126 to 0.0154 in 2025-26, with almost no gain past half the data there. The power-law
extrapolation (descriptive) gives 0.0198 at twice and 0.0206 at five times the training size in 2024-25, and 0.0157
and 0.0158 in 2025-26. In 2025-26 the fitted curve stays below 0.02 even at five times the training size. As Section
6.2 notes, such fits identify no ceiling, and their intervals reflect seed variation only (the 2024-25 five-times
interval, [0.0197, 0.0218], spans 0.02).
Two of the 10% subset models read the unknown-crew game's missing crew values as 0 (one game, 193 and 185 possessions;
recorded in `analysis_M/result.json`).

![Learning curves in three panels. Skill on 2023-24 rises from 0.0151 to 0.0204 with the full tuning-training data. On 2024-25 it rises from 0.0150 to 0.0190, and the fitted curve is near 0.02 at twice the data (0.0198) and above it at five times (0.0206). On 2025-26 it rises from 0.0126 to 0.0154 and flattens, staying below 0.02 (0.0158 at five times the data).](figures/figure_10.svg)

**Figure 10.** Skill against the number of training possessions, with the fitted a − b·n^(−c) curves for 2023-24 (tuning
fold, Table 11f) and both test seasons. Dots are means over 3 seeds, with the range over seeds; n is scaled by the full
training size of each panel. The dashed parts and open circles are extrapolations to 2 and 5 times that size. They are
descriptive, and their 95% intervals reflect seed variation only. The skill axis starts at 0.010.

### 6.14 2025-26 playoffs (analysis O)

<!-- BEGIN GENERATED: playoffs (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 26. The 2025-26 playoffs alone (O, descriptive; not a bar test).**

| Set | Games | Possessions | McFadden (main) | McFadden (reference) | Δ log loss [95%] | ROC AUC | PR AUC |
|---|---|---|---|---|---|---|---|
| 2025-26 playoffs alone, descriptive | 31 | 5,940 | 0.0249 | 0.0080 | −0.00828 [−0.01094, −0.00567] | 0.593 | 0.269 |

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. The archive is cut by date at 2026-05-09, not by outcome: round 1 is complete, round 2 is partial (CLE–DET missing 4 games, MIN–SAS 3, LAL–OKC 1, NYK–PHI 1), and the conference finals (OKC–SAS, CLE–NYK) and the Finals (NYK–SAS) are missing entirely (25 games, 2026-05-10 to 2026-06-13). 31 of the 60 archived games pass the quality filter. The owner accepted this gap on 2026-12-11.
<!-- END GENERATED: playoffs -->

On the 31 archived 2025-26 playoff games alone (5,940 possessions, early rounds only, cut by date), skill is 0.0249
against the reference's 0.0080, with Δ −0.00828 [−0.01094, −0.00567]. The runner's bar flags for this subset are
descriptive only: O is not a bar test, and the subset is a date-cut 31-of-85-game sample. The model under-predicts
these games (calibration intercept +0.151, slope 1.204; `analysis_O/result.json`). O does not report the paired DeLong
check or the reference's and paired end-game breakdown that Section 4.8 lists.

*Post hoc completion, **not pre-registered*** (`research/foul_predictors_2026_12_11/stage5/posthoc_O.py`, output
`posthoc_O.json`; Stage 5 record `RESULTS.md` §3 O). After every Stage 5 outcome had been seen, a script called the
frozen `foul_eval` functions on the stored 2025-26 predictions and targets, after first reproducing the stored O and
secondary-metric results exactly. The DeLong ΔAUC is +0.04224 (p 1.8e-08), a sensitivity check that treats
possessions as independent. In the end game (393 possessions, 90 recorded fouls) Δ is −0.06452 [−0.08786, −0.04178];
on the other possessions it is −0.00430 [−0.00633, −0.00237]. Its bootstrap streams are a post hoc choice. These
numbers are descriptive, decide nothing and are not part of the results bundle.

### 6.15 Independent replay (analysis P)

<!-- BEGIN GENERATED: replay (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 27. Independent replay (P).** Declared criterion: same decision, |Δ McFadden| ≤ 0.002 per season, interval endpoints within 0.0005. Agreement is *reproduced* (every season within the criterion and the same decision), *not reproduced* (a compared season or the decision differs), *incomplete* (nothing compared differs, but a season was not replayed or no replay decision was computed) or *not run*.

| Season | McFadden (runner) | McFadden (replay) | Interval (runner) | Interval (replay) | Status |
|---|---|---|---|---|---|
| 2024-25 | 0.0190 | 0.0190 | [−0.00617, −0.00513] | [−0.00617, −0.00513] | reproduced |
| 2025-26 | 0.0153 | 0.0153 | [−0.00558, −0.00448] | [−0.00558, −0.00448] | reproduced |

Decision: runner real but below the bar, replay real but below the bar. **Agreement: reproduced.**

**2025-26 coverage.** Playoffs incomplete: 60 of the 85 games are archived. Full note: Table 12 and Section 3.1.
<!-- END GENERATED: replay -->

The replay re-derived the targets from the raw archives with its own code (794,296 rows for the 2024-25 run and
777,086 for 2025-26, training plus season, with no mismatch and no unmatched row), rebuilt the features and both
models, and reproduced both seasons' skill and interval endpoints exactly (difference 0.0, against tolerances 0.002 and
0.0005) and the decision. Its import graph is clean and it recorded no guard violation. Its own Platt estimate
(b = 1.057, inside [0.9, 1.1]) also implies no recalibration. The final-split receipts carry no
diagnostic feature cross-check (`crosscheck: null`), and none is declared there: spec §10P declares it on the
development seasons. The same frozen script bytes (`8d90a4b1…`, the receipts' `module_sha256` of `replay.py`) ran it in
the pre-freeze development dry run at candidate `55ac5da`: all 65 feature columns equal the Stage 2 table on 302,831
rows (maximum difference 6.7e-16; receipt sha256 pinned in `research/foul_predictors_2026_12_11/stage5/records.json`).
The receipts record the separate team-foul state check as "not run", because `foul_guard` refuses the Stage 1 file
outside the lock; the team-foul features are covered by that cross-check. The replay checks the analysis code, not the reconstruction.

### 6.16 Provenance

<!-- BEGIN GENERATED: provenance (ingest_results.py render-paper) -->
Generated by `ingest_results.py render-paper` from results bundle `research/foul_predictors_2026_12_11/stage6/results_bundle` (`results.json` sha256 `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`; bundle foul-results-bundle-v1, 47 hash-verified inputs).

**Table 28. Provenance of the results.**

| Item | Value |
|---|---|
| Specification | study `foul-predictor-v1`, version `foul-predictor-v1.1`, spec_sha256 `520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd` |
| Freeze | tag `foul-spec-v1-freeze` at `2fd449d19e22f33cf095ffd2bb9be708d3ebdf8d`; manifest sha256 `2eb17af61f7de36349c17042ce16b44889ddf1957d9ff780a5170e6fc6180e27` |
| Feature-table digest | `6dbe94eb6d92d9ced093f9106e8f63445bf9fd0c3b1a3aeda09632916a63d98d` |
| Receipt 2024-25 | `c46ac659d0682e7866a8ef6168d84cee22d31999ac4ab3e86faec51ef6ca1d39` (2026-12-14T00:38:21Z) |
| Receipt 2025-26 | `6cd94b4fc55b9a266fee71858e0531dbada5568fdccb8524e97689ac393c3f5c` (2026-12-14T00:53:59Z) |
| Results ledger | sha256 `a3272c75a3e266cb8b637cdb25469a090d387e563eeb86958e8d7e4339113dbf`, committed at `dda83225bcbfcb761bb9e4e1c4882ed48262c971` |
| Decision record | sha256 `9caf8b4411b6ac6033a297e0df3155bcc9f9050267f97d04744011942ff15af9` |
<!-- END GENERATED: provenance -->

The replay receipts are `594cfea62dc59b63b7e1bc7be17c5c82bac6c49761b73e2f76af3cee782766bb` (2024-25) and
`9c8be6b4e6ac286aff228c6a49e0959817e17b3852b1b2374f5732adb836aa07` (2025-26); the bundle lists them, every runner
output and the metadata, 47 inputs in all, each with its sha256.

---

## 7. Discussion

### 7.1 Answer to the main question

**Decision.** The pre-registered decision is *real but below the bar*: a reliable but small gain. The main model
predicts recorded defensive fouls better than the context-only reference in both held-out seasons, with intervals well
clear of zero, but its McFadden skill (0.0190 and 0.0153) is below the practical threshold of 0.02 in both (Section 6.3
gives the descriptive skill intervals).

**How much skill.** On whole seasons, possession-start play-by-play reaches McFadden skill of about 0.015 to 0.019 and
ROC AUC of about 0.57 to 0.58. That is about three times the context reference's skill, but poor discrimination by any
absolute standard. From this information, most recorded calls are not predictable.

**What carries the information.** Ranked by unique held-out contribution, the same four groups lead in both seasons
(this is the 2024-25 order; in 2025-26 the last two swap, with overlapping intervals):
1. the game clock and score;
2. the team-foul and bonus state;
3. how the possession started;
4. the prior foul rates of the ten players on the floor.

The lineups' profiles (bigs, free-throw shooting) carry information on their own that overlaps the others. End-game
pressure is mostly captured by the clock and score. Foul trouble, game flow, team prior rates, the schedule and
rule-era group and referee crews add no unique information. In 2025-26, the schedule and rule-era group and the crew
features made held-out predictions worse.

### 7.2 Sub-questions

- **(a) Flexible vs linear models.** Most of the gain over the reference needs a flexible learner. On nearly the same
  features (the logistic also has team identity), the trees reach two to three times the all-feature logistic
  regression's skill (0.0190 against 0.0097; 0.0153 against 0.0053). Sequence models over raw events do not beat hand-built
  features: the sequence-only networks reach about half the trees' skill. Adding the event sequence to the
  features-only network helps a little (for the GRU, mostly through a quirk of the feed; correction in Section 6.6), and
  the fused networks stay below the trees on log loss.
- **(b) Unique vs redundant groups.** Clock and score, bonus state, possession start and lineup foul rates are unique.
  Lineup profiles and end-game pressure show no clear unique contribution given them. The schedule and rule-era group
  and the crew features are not just redundant: in 2025-26 they hurt. The schedule group holds the rule-era
  indicators, which are constant on the test rows; its harm in 2025-26 is consistent with the era level shift
  (Section 7.4, item 8), and no cause is claimed.
- **(c) End-game share.** About half of the log-loss gain over the reference (51% and 54%) comes from the 6.6% and
  6.5% of possessions in the end game, where skill is about 0.10 against about 0.01 elsewhere. On the rest of the game the
  model's skill (0.012 and 0.008) is far below 0.02 in both seasons. The end-game window contains, but is not limited
  to, deliberate fouling, so this locates the gain without measuring the share due to deliberate fouling.

### 7.3 Relation to the literature

Each comparison below crosses a difference in unit, label or data, named in the item.
- **Guan & Zhou (2026).** Their context-only logistic model reached AUC 0.543 on 2015-16 tracking segments: pair-level
  offense-defense proximity segments, about 2% of them called, scored out of fold. Our context reference reaches 0.557
  and 0.548 on whole possessions of other seasons, and the full possession-start model 0.581 and 0.574. Only the order
  of magnitude is comparable. Both studies find that context information gives little discrimination.
  There, player geometry during the play raised AUC to 0.84 to 0.87; that information is outside this study.
- **Evening out** (Anderson & Pierce, 2009; Noecker & Roback, 2012). Those studies model which team receives the next
  foul in NCAA games. Here the outcome is whether any defensive foul is called in a possession, conditional on a model
  of the rest of the context. The sign of the foul differential agrees: the more recorded fouls the defense has
  relative to the offense, the lower the odds of another call on it (training and 2024-25; the 2025-26 interval
  includes zero). A recent call on either team also goes with lower odds of a call (Table 24), which evening out
  alone does not predict; only the foul differential and the same-defense lags point its way (Section 6.12). The
  units differ, so the magnitudes are not comparable, and neither design shows intent.
- **Players** (Chu & Swartz, 2020). They found large between-player differences in time between fouls and did not test
  stability across seasons. Here on-court player associations, estimated on training seasons, replicate in held-out
  seasons with correlations of 0.19 to 0.51 (Table 21b). The replication is stronger for offensive players than for
  defenders, at a different unit (on-court indicators in possessions, not a player's own fouls).
- **Crowds and home advantage** (Section 2.2). The home-defense association is small and negative in every season,
  and the 2020-21 contrast detects no difference (Table 23b). This sits with the split NBA evidence (no measurable
  crowd effect in Gong, 2022, and Ehrlich & Potter, 2023; a smaller home whistle edge without fans in Pelechrinis, 2023,
  and Liao, Zheng & Jane, 2023). Our design cannot separate crowds from other 2020-21 changes, and the L2M subset is
  selected on close finishes.
- **`plan-stage5-v1`** (Section 5). Adding the recent-foul flag to the context model lowered held-out log loss by a very
  small amount (the pooled interval lies below zero; two of the three fold intervals include zero), with a negative
  history coefficient in every fold (Tables 9 and 9b). Analysis L asks the question again against the full model: the
  recent-foul association is negative in training and in both test seasons, and the ten-lag history group improves
  held-out log loss slightly (unadjusted).

### 7.4 Limitations

**Stated in advance** (specification Section 15, whose prospective-season limits are in Section 7.5; item 1 adds the
exposures recorded outside it, Section 3.7):
1. **Retrospective, previously exposed test seasons.** The recorded exposures (`docs/EXPOSURE_INVENTORY.md` and
   Section 3.7):
   - 2024-25 regular season: the expansion study, the hypothesis evaluation, the matched validation (which published
     possession-level context-model log losses for it, `research/validation_2026_09_12/report.md`) and the sequence
     forecasts. The provisional exploratory run (2026-11-08) and `meeting-ab-v1` (2026-11-09) were fitted on it, and it
     was a `plan-stage5-v1` test fold.
   - 2024-25 playoffs: all 84 games analysed in the hypothesis and matched-validation reports, and part of the
     `plan-stage5-v1` fold.
   - These earlier analyses used context and recent-foul history features, never this study's features, but they
     scored 2024-25 possession outcomes.
   - The 2025-26 regular season is partly exposed: a stored snapshot holds game-level WMI, scores and distribution
     artifacts for 1,034 games.
   - This study's first Stage 2 lineup audit (`7724afb`) let the 2022-23 to 2025-26 playoff counts of fouls with a
     known prefix lineup be recovered, and so roughly each playoff foul rate (Section 3.7).
   - The guard gap of 2026-12-11 let the Stage 2 review print per-season foul rates, the protected seasons included,
     after the bar was committed and before the specification was written (Section 3.7).
   - During Stage 4, Stage 2 console-log lines naming a test season with numbers were displayed to a build agent
     (finding LL-1; Section 3.7).
   - The freeze rehearsals of 2026-12-13 hard-linked, hashed or loaded all-season files for identity fields, hashes and
     season codes only; no protected outcome was printed, summarized or modelled (Section 3.7).

   The bar was fixed before this study read any test-season outcome, and the specification before the test seasons
   were scored. The seasons are still not untouched data. Only 2026-27 is unseen.
2. **Reconstruction.** Its quality rests on automated evidence: parser and cross-feed agreement, the v7/v8
   equivalence, the team-foul cross-check, lineup audits and the Stage 2 leakage tests. The replay checks the analysis
   code, not the reconstruction. Crews and team-foul states are reconstructed from corrected play-by-play and the
   assignment file, not from live officiating records.
3. **Selected games.** The whole-game quality filter keeps 58-67% of regular-season and 46-58% of playoff games.
   Results describe the included games.
4. **Crews.** 15 of the 7,712 metadata games have an unknown crew; 2 are in the test seasons (`0042400305`,
   `0042500122`). In all of 2025-26 and in 18 late 2024-25 playoff games the crew is measured from recorded calls
   (agreement with assignments 0.9931 where both exist), while training crews are almost all pre-game assignments. A
   new official id starts from the league prior (22 of the 1,230 2025-26 regular-season games).
5. **Incomplete 2025-26 playoffs.** 60 of 85 games are archived, cut by date at 2026-05-09, not by outcome: round 1
   complete, round 2 partial, conference finals and Finals missing; 31 games are included. Test 2 and analysis O
   describe early-round playoff games only.
6. **Crowd data.** Analysis K covers only close games with an L2M report; 2025-26 and the 2024-25 playoffs have no L2M
   attendance.
7. **Recorded calls, possession-start information.** The outcome is the recorded call in final play-by-play. Missed
   fouls are invisible, and nothing here bears on call correctness or referee intent. Contact, player positions and the
   play itself are not observed.

**Seen in the results** (interpretation, not execution errors):
8. **Base-rate shift in 2025-26.** The 2025-26 foul rate (0.172) is above the pooled training rate (0.168). The model
   under-predicts that season (calibration intercept +0.103), the schedule and rule-era group hurts there, and skill
   is lower. These coincide; no cause is claimed. That group holds the rule-era indicators (`era_2021`, `era_2022`,
   `era_2024b`; Table 5), which are constant on the test rows, so the level the model learned for February to June
   2024 applies unchanged to both test seasons.
9. **Heave attribution from 2025-26.** Parser v8 keeps a normalised heave's `personId "0"`, following the league's
   2025-26 scorekeeping rule (ESPN News Services, 2025; Pereles, 2025; Section 3.4). From 2025-26, a missed heave with
   the feed's `heave` label therefore counts toward neither the shooter's usage nor the shooter's rim-share history,
   while earlier seasons count it as the shooter's three-point attempt. This is a small definition shift between
   training and 2025-26 player-profile features. It was accepted at the freeze rather than changed by a bound-module
   amendment.
10. **Shrunk rates.** Early-season and new-player or new-official rates lean on the league prior.
11. **Associations, not causes.** Feature effects are associations within one predictive model. SHAP and partial
    dependence describe the model, not the game.
12. **Conditional intervals.** Every bootstrap interval is conditional on the fitted models; refit noise is not
    included.
13. **Multiplicity.** Only analysis A has a declared multiplicity family (Holm over its 11 groups per season). The
    intervals of B to O are per contrast and unadjusted, so a few will exclude zero by chance. Single borderline ones,
    such as B's `referee_crew` in 2024-25, B's `game_flow` in 2025-26 and L's `history_lags` in 2024-25, are read with
    that in mind.
14. **Descriptive extras.** The primary 99.5% interval and bootstrap p, the primary and O skill intervals (labelled
    `undeclared_descriptive` by the runner), B's unadjusted p-values, G's training out-of-fold "all" row and O's bar
    flags were reported by the runner without being declared. They are quoted here as descriptive and never decide
    anything.

**Audit trail and reporting:**
15. **Single scoring rests partly on an operator rule.** `foul_lock` does not tie test-season target reads to the
    runner's records (Section 4.11). The operator procedure kept every such read up to the decision inside the runner and
    the replay, and the integrity audit found exactly one attempt per season; afterwards the read-only verification
    review and the post hoc O completion read targets, as the status note records. A read outside them would have left no committed trace,
    so this rests on the procedure and its logs. While each season's targets were read, its `scoring_started` commit
    was local; it reached origin about seven to eight minutes later, as declared.
16. **Gaps in the records.** Each runner receipt keeps one of its five locked-read records (the target read); the other
    four rest on the runner's in-process integrity check (`integrity_problems` empty). The decision record and the
    ledger's `decision_recorded` entry carry no `spec_sha256`; the specification is bound to them only through the
    freeze manifest (`2eb17af6…`, which holds `520b5efd…`). O omits the paired DeLong check and the reference's
    end-game breakdown, which exist only as a labelled post hoc completion (Section 6.14). H's SHAP
    additivity rests on the review's recomputation (Section 6.8). J's variational cross-check did not converge in
    training or 2025-26. Two learning-curve subset models read one game's missing crew values as 0 (Section 6.13).
    None of these is fixed after the freeze; they are stated.
17. **Interval ends near zero.** Generated tables print an interval end that would round to zero with more decimals,
    so its side of zero shows: −0.000001 for the all-feature logistic in 2025-26 (Table 18; the value is −0.0000008),
    −0.000003 for B's `referee_crew` in 2024-25 (Table 16) and 0.000003 for A's `team_prior_rates` in 2025-26 (Table
    15; that interval includes zero).

### 7.5 Future work

- **The pre-registered 2026-27 prospective test.** When 2026-27 (regular season and playoffs) is complete and archived
  upstream, it enters through the data-only registry (Section 4.11). It is scored once with the same frozen code,
  models and reference fit, from a clean checkout of the tag (k = 3). The bar is unchanged: the same two conditions, the
  same 0.02 and the same interval rule. The outcome is one of *prospectively confirmed*, *statistical only*, *not
  confirmed* or *withheld*. It is reported next to the retrospective decision, which stays *real but below the bar*.
  It is the only test on unseen data.
- **Limits of the prospective test** (specification Section 15). Completeness of 2026-27 is checked from the archive's
  own schedule structure, not against an independent schedule feed. Whether a decided series or the Finals ended at its
  last archived game is not checked. A cancelled regular-season game fails the check closed, and 2026-27 is then
  withheld. 2026-27 crews come from play-by-play, as in 2025-26. Phase 3 detects added, changed and shadowing files,
  not a forged bytecode file beside a tracked module; once it lifts, any process can call `load_targets`, so the
  clean-checkout condition is a procedural safeguard.
- **A later, separately pre-registered version.** Any change to features, crew sources, calibration or the
  heave attribution is a new study version with its own specification and unseen evaluation data, never a change to
  v1.
- **Tracking data.** A comparison with tracking-based features on overlapping seasons, if such data become available,
  would measure how much of the call is decided after the possession starts.

---

## 8. Reproducibility

**Committed artifacts.**
- Data contract: `docs/FOUL_DATA.md`.
- Stage 1 artifacts: `research/foul_sources_2026_12_11/` (metadata, ledger, exclusions, crew agreement, ESPN
  manifests, completeness report, receipt).
- Feature contract: `docs/FOUL_FEATURES.md`.
- Stage 2 report: `research/foul_predictors_2026_12_11/stage2/` (`README.md`, `alignment.json`,
  `feature_coverage.csv`, `lineup_audit.csv`).
- Pre-registration: `docs/FOUL_PREDICTOR_SPEC.md` (`foul-predictor-v1`, `spec_sha256`
  `cf3a680e7c9e5237be14ff6156dda9a4d6ee305d6cf93f5122abcb56ba487819` as first pushed; amended by
  `foul-predictor-v1.1`, `spec_sha256` `520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd`) and the
  approved bar `research/foul_predictors_2026_12_11/PROPOSED_BAR.md`. At the freeze tag the specification is
  `foul-predictor-v1.1` (`520b5efd…`).
- Freeze: `research/foul_predictors_2026_12_11/freeze/freeze_manifest.json` and the frozen models in
  `research/foul_predictors_2026_12_11/models/` (Section 4.6), at the tag `foul-spec-v1-freeze`.
- Results: the ledger and attempt markers in `research/foul_predictors_2026_12_11/results/`, and the results bundle
  `research/foul_predictors_2026_12_11/stage6/results_bundle/`.
- Stage 4 tuning-fold preview: `research/foul_predictors_2026_12_11/stage4/tuning_preview.md` and `.json`.

**Checking the specification** (from the repository root):

```bash
PYTHONPATH=src .venv/bin/python -m whistle_research.foul_spec --check docs/FOUL_PREDICTOR_SPEC.md
PYTHONPATH=src .venv/bin/python -m whistle_research.foul_spec --feature-table
PYTHONPATH=src .venv/bin/python -m whistle_research.foul_spec --bound-files
```

**Uncommitted, hash-bound artifacts.** Archive bytes stay in ignored cache directories. Outcome-bearing intermediate
files (selected rows, team-foul states, targets, locked feature tables) stay in ignored `output/` and are bound by
SHA-256 in the receipts and the specification.

**Rebuilding.** Every stage rebuilds from the commands in its contract. Each command:
- refuses an existing output directory;
- verifies input hashes;
- records module hashes in its receipt.

**Results.** After the one-time scoring (Section 4.11), from a checkout holding the committed ledger and the freeze
tag, with `origin/main` fetched (the runner outputs are in ignored `output/foul-study/stage5/` and
`output/foul-study/replay/`):

```bash
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/ingest_results.py ingest \
    --ledger research/foul_predictors_2026_12_11/results/scoring_ledger.json \
    --manifest research/foul_predictors_2026_12_11/freeze/freeze_manifest.json \
    --season 2024-25=<runner output> --season 2025-26=<runner output> --decision <decision output> \
    --replay 2024-25=<replay output> --replay 2025-26=<replay output> \
    --metadata research/foul_sources_2026_12_11/game_metadata.csv \
    --output research/foul_predictors_2026_12_11/stage6/results_bundle
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/ingest_results.py render-paper \
    --bundle research/foul_predictors_2026_12_11/stage6/results_bundle --in-place
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/ingest_results.py render-paper --check
```

The bundle directory is committed with the paper; the last command re-renders every block from it. The results
artifact is built from the same bundle:

```bash
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/artifact/build_artifact.py \
    --bundle research/foul_predictors_2026_12_11/stage6/results_bundle --output <new path>/index.html
```

**Hashes of the scored study.**

| Item | Value |
|---|---|
| Freeze commit | `2fd449d19e22f33cf095ffd2bb9be708d3ebdf8d` (tag `foul-spec-v1-freeze`, tag object `7e3cc4fe79c460c952fa2e7f5edcc33699f7e764`) |
| Freeze manifest | `2eb17af61f7de36349c17042ce16b44889ddf1957d9ff780a5170e6fc6180e27` |
| Runner receipt 2024-25 | `c46ac659d0682e7866a8ef6168d84cee22d31999ac4ab3e86faec51ef6ca1d39` |
| Runner receipt 2025-26 | `6cd94b4fc55b9a266fee71858e0531dbada5568fdccb8524e97689ac393c3f5c` |
| Decision record | `9caf8b4411b6ac6033a297e0df3155bcc9f9050267f97d04744011942ff15af9` |
| Results ledger | `a3272c75a3e266cb8b637cdb25469a090d387e563eeb86958e8d7e4339113dbf`, committed at `dda83225bcbfcb761bb9e4e1c4882ed48262c971` |
| Replay receipt 2024-25 | `594cfea62dc59b63b7e1bc7be17c5c82bac6c49761b73e2f76af3cee782766bb` |
| Replay receipt 2025-26 | `9c8be6b4e6ac286aff228c6a49e0959817e17b3852b1b2374f5732adb836aa07` |
| Results bundle `results.json` | `a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14` |

**Data availability.** The play-by-play archives (`shufinskiy/nba_data`), the referee assignments and L2M files
(`atlhawksfanatic/L2M`) and the ESPN schedules are public, and are pinned here by commit or snapshot hash.

---

## Acknowledgments

Joe Xiao advised on the study design.

---

## References

BibTeX keys in `docs/paper/references.bib`. Only citations that passed the 2026-12-11 source check or the second
check of 2026-12-14 UTC (2026-12-13 US Eastern) are included; each entry's `note` says what was read.

- Anderson & Pierce (2009) `anderson2009officiating`
- Annis (2006) `annis2006optimal`
- Anzer & Bauer (2021) `anzer2021goal`
- Bamber (1975) `bamber1975area`
- Basketball-Reference, league averages `bbref_league_averages`
- Bates et al. (2015) `bates2015lme4`
- Belasen, Belasen & Olbrecht (2025) `belasen2025betting`
- Breiman (2001) `breiman2001random`
- Brier (1950) `brier1950verification`
- Cameron, Gelbach & Miller (2008) `cameron2008bootstrap`
- Cameron & Miller (2015) `cameron2015practitioner`
- Caudill, Mixon & Wallace (2014) `caudill2014red`
- Cho et al. (2014) `cho2014learning`
- Chu & Swartz (2020) `chu2020foul`
- Cox (1958) `cox1958two`
- Davison & Hinkley (1997) `davison1997bootstrap`
- DeLong, DeLong & Clarke-Pearson (1988) `delong1988comparing`
- Deutscher (2015) `deutscher2015noreferee`
- Duma & Benaharon (2026) `duma2026referee`
- Efron (1979) `efron1979bootstrap`
- Efron & Morris (1975) `efron1975data`
- Ehrlich & Potter (2023) `ehrlich2023attendance`
- ESPN News Services (2025) `espn2025heave`
- Field & Welsh (2007) `field2007bootstrapping`
- Friedman (2001) `friedman2001greedy`
- Gift (2015) `gift2015sequential`
- Gift & Rodenberg (2014) `gift2014napoleon`
- Gneiting & Raftery (2007) `gneiting2007strictly`
- Goldstein et al. (2015) `goldstein2015peeking`
- Gong (2022) `gong2022crowd`
- Good (1952) `good1952rational`
- Grinsztajn, Oyallon & Varoquaux (2022) `grinsztajn2022tree`
- Guan & Zhou (2026) `guan2026missed`
- Hanley & McNeil (1982) `hanley1982meaning`
- Harris & Roebber (2019) `harris2019home`
- Harris et al. (2020) `harris2020numpy`
- Helin (2024a) `nbc2024ftdown`
- Helin (2024b) `nbc2024memo`
- Hendrycks & Gimpel (2016) `hendrycks2016gelu`
- Holm (1979) `holm1979simple`
- Hooker, Mentch & Zhou (2021) `hooker2021unrestricted`
- Hosmer, Lemeshow & Sturdivant (2013) `hosmer2013applied`
- Iapteff et al. (2025) `iapteff2025xg`
- Ke et al. (2017) `ke2017lightgbm`
- Kram (2022) `kram2022take`
- le Cessie & van Houwelingen (1992) `lecessie1992ridge`
- Leota et al. (2022) `leota2022home`
- Liang & Zeger (1986) `liang1986longitudinal`
- Liao, Zheng & Jane (2023) `liao2023home`
- Long (2022) `long2022rule`
- Loshchilov & Hutter (2019) `loshchilov2019decoupled`
- Lundberg & Lee (2017) `lundberg2017unified`
- Lundberg et al. (2020) `lundberg2020local`
- Maymin, Maymin & Shen (2012) `maymin2012trouble`
- McFadden (1974) `mcfadden1974conditional`
- McFadden (1979) `mcfadden1979quantitative`
- McFarlane (2019) `mcfarlane2019endgame`
- McHill & Chinoy (2020) `mchill2020bubble`
- McKinney (2010) `mckinney2010pandas`
- Mead, O'Hare & McMenemy (2023) `mead2023xg`
- Mocan & Osborne-Christenson (2024) `mocan2024ingroup`
- NBA (2017), Last Two Minute report changes `nba2017l2m`
- NBA (2022), transition take foul `nba2022takefoul`
- NBA (2024), Starting 5, Feb. 22 `nba2024starting5`
- NBA, Official Rule No. 12 (read 2026-11-09) `nba_rule12`
- Noecker & Roback (2012) `noecker2012new`
- Paszke et al. (2019) `paszke2019pytorch`
- Paulauskas et al. (2022) `paulauskas2022euroleague`
- Pedregosa et al. (2011) `pedregosa2011scikit`
- Pelechrinis (2023) `pelechrinis2023implicit`
- Pereles (2025) `cbs2025heave`
- Platt (2000) `platt2000probabilities`
- Pope, Price & Wolfers (2018) `pope2018awareness`
- Price & Wolfers (2010) `price2010racial`
- Price, Remer & Stone (2012) `price2012subperfect`
- Saito & Rehmsmeier (2015) `saito2015precision`
- Seabold & Perktold (2010) `seabold2010statsmodels`
- Shu et al. (2026) `shu2026cba`
- Shwartz-Ziv & Armon (2022) `shwartzziv2022tabular`
- Sicilia, Pelechrinis & Goldsberry (2019) `sicilia2019deephoops`
- Simpson et al. (2022) `simpson2022seq2event`
- Sun & Xu (2014) `sun2014fast`
- Van Calster et al. (2019) `vancalster2019calibration`
- Vaswani et al. (2017) `vaswani2017attention`
- Virtanen et al. (2020) `virtanen2020scipy`
- Wojnarowski (2024) `espn2024memo`
- Xiong et al. (2020) `xiong2020layer`
- Yang et al. (2021) `yang2021congestion`
- Data: `data_shufinskiy_nba_data`, `data_l2m`, `data_espn_schedules`, `data_cup_finals`

---

## Appendix A. Source hashes

| File | Commit | Bytes | sha256 |
|---|---|---|---|
| `cdnnba_2020.tar.xz` | `e829d4678be1e075f99e5d41a1c5f97089be446b` | 15,548,680 | `e45e1b4a70a33ce93525c58f04362b6c275f7e514789772d4a8360f22a13f4f2` |
| `cdnnba_2021.tar.xz` | `e829d46…` | 17,660,924 | `0c116aff50b829de70902023f108ee78c0f44bec569521ebf1fa292e01bda28f` |
| `cdnnba_2022.tar.xz` | `e829d46…` | 18,705,272 | `de895e3474365fc14b028f514eb0f8c9c1503b95d3f1a5aef5a408305ddfb41f` |
| `cdnnba_2023.tar.xz` | `e829d46…` | 18,598,380 | `33d49fefc809f73d5d6cbad6d1d6690e0df6c89fe2b5a4d814ecc9ea4df6101b` |
| `cdnnba_2024.tar.xz` | `e829d46…` | 18,886,652 | `35a82e6b29821adb22b8474dea8c51e08847d8e00690d1d5ffde7d000e0087d1` |
| `cdnnba_po_2024.tar.xz` | `e829d46…` | 1,255,524 | `065798b27908f9e16d8f9b6f19f429d0a798d98ce67aad116c9c9b7786f801f7` |
| `cdnnba_2025.tar.xz` | `46488f0f8e1cab58fc1256511ea808166a443a15` | 19,290,552 | `a5d1bed30778430816b755676649cb2e3690ea62df5d96f4d9d6e9a8b8839339` |
| `cdnnba_po_2020.tar.xz` | `46488f0…` | 1,183,336 | `b2e04db1d6a9110241152871adb4787b758a1cc4c1fbe55650830593f2bc9322` |
| `cdnnba_po_2021.tar.xz` | `46488f0…` | 1,199,840 | `942eee56d0afba2b0b3934d0d3eff93d85a56f7889abc12f58ea1ec5705f4afa` |
| `cdnnba_po_2022.tar.xz` | `46488f0…` | 1,218,416 | `2f20055f6d7d54fdc74fb910ef8db0901166fca3a701a2a4f50448af3a32298c` |
| `cdnnba_po_2023.tar.xz` | `46488f0…` | 1,160,972 | `5c347769636d136504a3ccb028417333edc7a67ead0aba7e61ba5bf6cc304685` |
| `cdnnba_po_2025.tar.xz` | `46488f0…` | 919,392 | `3a633c7f53f7012b49836e0687a29eaabaca570bafef45b08bab94a6e0828f0a` |
| `assignments.csv` (L2M) | `330ab64acf052fbfd7b4b111294e4b835f26799e` | 3,396,656 | `1c09dbb32d07dd9e8003e1d6dca78565312668d6e4941ed552e2daa91d197c72` |
| `box.csv` (L2M, attendance only) | `330ab64…` | 28,207,265 | `36a46aecb09e0c29d294c99753038cf9ac893155103e71757803ac6b62f4c165` |
| `attendance.csv` (L2M, attendance only) | `330ab64…` | 11,304,909 | `577de12b00cb1f6933b4f994a8a837480327ac3e74f3be172e81b8719cda5099` |

**Other bound artifacts** (`research/foul_sources_2026_12_11/stage1_receipt.json`):

| Artifact | sha256 |
|---|---|
| ESPN legacy manifest | `7911aff928cf1630e6af90948e74ec38117f5d4222d15d2beaee6ecc3d559086` |
| ESPN new-cohort manifest | `8e1cf4b1147d83577441f25538d2c785564a24e4269cbfe7e33d53b674e850c1` |
| `game_metadata.csv` | `ab99acd1a843e0f8ff06e6131b63488d977ba25e40f613abb1f922be90af3103` |
| `cohort_ledger.csv` | `d4473ee2602d72caa3df8b1792b5cc5916fdf1ffbd1ff07da1d62e6844e29aa0` |
| Selected rows (canonical digest) | `a5521d6f4f5059cd956e65a7774217af4968b6d9aacfed4f6ec1b6e2aeb9eeb4` |
| `possessions.py` (`canonical_candidate_v7`) | `9ee7d5e81b5a99f0b42bf94e617269104bcb90e47f796af02fa4d0bb256d991f` |
| `foul_parser.py` (`canonical_candidate_v8`) | `f9ba7a86a486a1da00317eabee8ece7b97e188b21e350946da68d862c2fed808` |

**Specification, bar and reference model:**

| Artifact | sha256 |
|---|---|
| Specification `foul-predictor-v1` as first pushed (`spec_sha256`) | `cf3a680e7c9e5237be14ff6156dda9a4d6ee305d6cf93f5122abcb56ba487819` |
| Specification as amended by `foul-predictor-v1.1` (`spec_sha256`) | `520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd` |
| `PROPOSED_BAR.md` (approved bar) | `ebee8be1e59bca6c1a269b33c01f651c16e535eb72466f24d2fdfd58528efefb` |
| `plan_stage5.py` (reference model) | `93534387c3ea699c6690024fec883fd99fb95537a0922fc1f7008b3c9eada7d2` |

**Freeze** (`research/foul_predictors_2026_12_11/freeze/freeze_manifest.json`, `foul-freeze-v1`):

| Artifact | sha256 |
|---|---|
| Freeze commit (tag `foul-spec-v1-freeze`) | `2fd449d19e22f33cf095ffd2bb9be708d3ebdf8d` (git commit id) |
| Freeze manifest | `2eb17af61f7de36349c17042ce16b44889ddf1957d9ff780a5170e6fc6180e27` |
| Specification at the tag (`spec_sha256`, v1.1) | `520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd` |
| Feature-table digest (`features_content_sha256`, `features_v5`) | `6dbe94eb6d92d9ced093f9106e8f63445bf9fd0c3b1a3aeda09632916a63d98d` |
| Data dictionary (`features_v5/data_dictionary.json`) | `4317514e33b6d534da81a8f49b5acb38781292081a055fbb95e774503fa190fe` |
| Final main model (`models/main.pkl`) | `954fd806edeebf27c141f0991dfb8858a83fa0c79ed712dd37e56e08fdf68766` |
| Reference model (`models/reference.pkl`) | `4b080f034437eb1615b27a23c9697bb1e66c340390f14674e51218fa8f8ce59b` |
| Replay script (`stage5/independent_replay.py`) | `8d90a4b14f8a0b7faf64efc60ca21c3a3a0bcac4a2c16706d0a54a7a96bc14a8` |
| `foul_features.py` | `2098ab8ffe5f07fc5d1197938fc4673b4c1c434a5a9da16491f4099572d81631` |
| `foul_model.py` | `9a24d38233a41c60ab4ac94f54f4c640411b6357b3cd3b8b14f715ada9aa4f42` |
| `foul_seqmodel.py` | `873349a35613d38519b6beb764e1e655114237f3f66d920de6f6e7863a575783` |
| `foul_eval.py` | `53ccf7a80daaeaaaaf3bdc1e1a0c6a71f4ec2cc5bd7c2f8fa757c3f86afed325` |
| `foul_analysis.py` | `9a25ee1b0b5da0048d1c5733e390bbfaa9170eb3e095db39b935d4e6d736dad8` |
| `foul_runner.py` | `4beff284e2f6e268a12997d8e795105aedb9ba022155195d57d5ee589cfcb29a` |
| `foul_spec.py` | `4f8a65e7def27b0c3401bf777093690a5651aee8d906dfd57f1b2f6fb537e23c` |
| `foul_lock.py` | `fd97ba5f872db2af73e31a4dbca8c934f1beb459e55b0eff06322761c8c95627` |
| `foul_freeze.py` | `97d1207a50603b80c425fdc40cace2eb29cb197b66dffe301c77e88e20948995` |
| `foul_guard.py` | `4d499466c5c31e84d30e7301e963b5a192a7748426f803c348c80bdeb692e0bb` |

The manifest's `modules` block lists all 40 bound modules with their sha256s, and its `models` block every one of the
122 files of the model directory.

## Appendix B. Stage 0 development exploration (2020-21 / 2021-22)

**EXPLORATORY ONLY.** Training was on 2020-21 regular-season possessions (140,142) and evaluation on 2021-22
(145,799 possessions, 740 games). Several variants were compared on 2021-22, so these numbers are optimistic. They
informed the design and are not evidence for the paper's question. No test season was touched.

| Model (2021-22) | McFadden skill | ROC AUC | PR AUC | Calibration slope |
|---|---|---|---|---|
| Stage 5 context logistic (reference) | 0.0056 | 0.554 | 0.201 | 0.81 |
| Trees, all features, without team identity, plus literature features | 0.0202 | 0.5855 | 0.237 | 0.99 |

- **Best trees against the reference:** paired log loss −0.0067 per possession, 95% interval [−0.0073, −0.0061]
  (1,000 whole-game resamples).
- **Drop-group ablation (99.5% intervals):**
  - clear: game clock and score; how the possession started; lineup player rates;
  - borderline: team fouls/bonus and game flow;
  - no unique signal: player foul trouble, referee crew, schedule, team prior rates.
- **Team identity hurt** on the new season. That is why it is excluded from the trees.
- **End game.** Tree AUC was 0.663 in the last 3 minutes of the fourth quarter and of overtime, against 0.574 on all
  other possessions.

Source: `research/foul_predictors_2026_12_11/README.md`; `docs/FOUL_PREDICTOR_PLAN.html` Section 13.
