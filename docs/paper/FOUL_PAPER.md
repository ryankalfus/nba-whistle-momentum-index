# What Predicts a Called Foul? Possession-Start Prediction of NBA Defensive Fouls from Play-by-Play Data

Ryan Kalfus

**Draft skeleton, 2026-12-11.** Study `foul-predictor-v1` (plan: `docs/FOUL_PREDICTOR_PLAN.pdf`). The Introduction,
Related work, Data and Methods sections are complete drafts. Results and Discussion are placeholders that name the
table or figure each part will hold. When the frozen specification `docs/FOUL_PREDICTOR_SPEC.md` exists, it is the
binding text, and this draft follows it wherever they differ.

Markers used in this draft:
- **[S2]**: a Stage 2 feature detail taken from the in-progress `src/whistle_research/foul_features.py`,
  `foul_state.py` and `foul_sequences.py` (and the planned `docs/FOUL_FEATURES.md`). It may change before the freeze.
- **[FREEZE]**: a value fixed only at the freeze, such as a hash, seed or tag commit.
- **[PLACEHOLDER]**: filled only from the one-time Stage 5 run, after the freeze tag.

Outcome lock: this draft holds no target, foul count, foul rate, model score or WMI value for 2022-23 to 2025-26. Its
numbers are game and possession counts, agreement rates, hashes, and development-season (2020-21, 2021-22) results
labelled as such.

---

## Abstract

[PLACEHOLDER: about 250 words, written after the Stage 5 run. Fixed parts:]

- **Question.** Which information available when an NBA possession starts best predicts whether a defensive foul will
  be called during it?
- **Data.** Public NBA play-by-play for 2020-21 to 2025-26, regular seasons and playoffs: 4,758 whole games and
  943,418 possessions that pass a whole-game quality filter.
- **Methods.** Possession-start features in 11 groups. Gradient-boosted trees as the main model, against a frozen
  context-only logistic reference. The specification and the bar were declared and hash-bound before any test-season
  outcome was read.
- **Evaluation.** One retrospective held-out run on 2024-25 and 2025-26. Primary metric: McFadden log-loss skill.
  Whole-game bootstrap intervals.
- [Result sentence: decision category, McFadden skill and paired log-loss interval for each test season.]
- [Importance sentence: which groups carry unique information.]
- [Limit sentence: recorded calls only; possession-start information only.]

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

1. **A possession-level foul-prediction model from play-by-play alone.** It is evaluated once, on whole held-out
   seasons, against a bar fixed before any test outcome was read. The closest published benchmark (Guan & Zhou, 2026)
   uses tracking data and a different unit. Its context-only model is weak; adding player positions during the play
   makes it strong. We measure what is achievable before the play starts.
2. **One model, many hypotheses.** Feature groups for referees, lineups, foul trouble, end-game state, schedule,
   crowd and evening-out are compared side by side, each with an interval for its unique held-out contribution.
3. **Leakage-safe player, team and referee rates.** They are built only from games on strictly earlier played dates,
   shrunk toward the league mean, and checked by deletion-invariance tests [S2: tests in progress].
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
- **Reconstruction quality.** It rests on automated checks: parser and cross-feed agreement, lineup audits, leakage
  tests and independent replays.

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

**Call correctness in Last Two Minute (L2M) reports.** These are the league's own reviews of late, close games.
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
defensive foul in either of the two previous possessions. Here, foul differential, the recent-foul flag and ten lags
are tested again inside the full model (analysis L).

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
  are not, so models are selected on raw log loss and skill is reported descriptively (Gneiting & Raftery, 2007).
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
| NBA CDN play-by-play, `shufinskiy/nba_data` (GitHub): 12 archives | `cdnnba_2020`-`cdnnba_2024` and `cdnnba_po_2024` at commit `e829d46` (`research/hypotheses_2026_09_12/source_manifest.json`); `cdnnba_2025`, `cdnnba_po_2020`-`cdnnba_po_2023` and `cdnnba_po_2025` at commit `46488f0` (`research/foul_sources_2026_12_11/source_manifest.json`) | events, lineups, in-game state, played dates, home/away, targets |
| Official NBA referee assignments, `assignments.csv` (`atlhawksfanatic/L2M` at `330ab64`) | sha256 `1c09dbb3…7c72` | pre-game crews; a second game list for 2020-21 to 2024-25 |
| ESPN team schedules, legacy cohorts | snapshot of 2026-11-02, manifest sha256 `7911aff9…9086` | independent schedule cross-check |
| ESPN team schedules, new cohorts (2025-26; 2020-21 to 2023-24 playoffs) | snapshot of 2026-12-11, manifest sha256 `8e1cf4b1…50c1` | independent schedule cross-check |
| L2M box files `box.csv` (stats.nba.com) and `attendance.csv` (Basketball-Reference), same L2M commit | sha256 `36a46aec…4c165` and `577de12b…5099` | attendance, crowd subset only (Section 3.8) |

**Archive coverage.** The archives cover:
- the 2020-21 to 2025-26 regular seasons;
- the 2020-21 to 2024-25 playoffs in full;
- the 2025-26 playoffs only up to 2026-05-09, through part of round 2.

`cdnnba_po_2025` at the pinned commit holds 60 games. ESPN lists 85. The 25 missing games are:
- the rest of four unfinished second-round series;
- both conference finals;
- the Finals.

They are unavailable at the approved commit, not dropped, and no other source was used to fill them.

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
- The 25 unmatched ESPN games are the truncated 2025-26 playoff games above.
- The comparison is therefore recorded as `unverified` for that one archive. The report builder fails closed on any
  other mismatch.

**Postponements.**
- 55 postponed games are linked to the game actually played.
- 30 historical dates were corrected.
- All features use actually played dates.

### 3.3 Referee crews

The plan's crew features need exactly three officials per game.

**Rule.**
1. Use `official1`-`official3` from the `assignments.csv` row whose date equals the played date.
   - `official4`, the playoff alternate, is not used.
2. Only when `assignments.csv` has no row for the game, use the distinct play-by-play `officialId` values, ignoring
   instant-replay events.
   - Exactly three ids give the crew.
   - Four ids mean an alternate entered mid-game, so the crew is unknown.
3. Otherwise the crew is unknown. It is never partial or guessed.

**Alias.** One id alias is applied: `26672` → `1630886`. `assignments.csv` itself switches that official from one id to
the other between 2023-12-20 and 2023-12-23.

**Agreement.** Before the fallback was used, its agreement with the assignment file was measured on every game that has
both (Table 2). Exact three-person agreement is **99.31%** (6,352 of 6,396 games). When the play-by-play shows at
least three officials it is 99.55%. Most playoff disagreements are the alternate stepping in.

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
- `assignments.csv`: every game of 2020-21 to 2024-25, except eight games where it lists only two officials and 18 late
  2024-25 playoff games it does not cover.
- Play-by-play fallback: 16 of those 18 games, 55 of the 60 archived 2025-26 playoff games and all 1,230 2025-26
  regular-season games.
- Unknown: 15 games in total.

**Measurement difference between training and test seasons.**
- Training seasons use the pre-game assignment. All of 2025-26 and 16 late 2024-25 playoff games use the three
  officials who made a recorded call.
- The two methods agree on 99.6% of regular-season games but only 91-99% of playoff games.
- The main model therefore uses the metadata crew everywhere. A pre-declared sensitivity analysis refits it with
  play-by-play crews in every season (analysis J-iv).
- The forbidden column is the diagnostic `crew_pbp` (with `n_pbp_officials`, `crew_known` and `crew_source`;
  `foul_guard.FORBIDDEN_PREDICTORS`). But for all of 2025-26 and 16 late 2024-25 playoff games, the main model's
  metadata crew is itself identified from the officials with a recorded call in that game. In those games the
  `referee_crew` features, and whether they are missing (an official with no call, or four officials, makes the crew
  unknown), depend on the game's calls, including calls after the possession. This is a possession-start availability
  limit (Section 7.4). The pre-registered sensitivity J(iv) and the crew-definition record in `docs/DECISIONS.md`
  address it.

**Unaliased ids.** Ten distinct play-by-play ids never appear in `assignments.csv`. In 2025-26 they fill nine slots of
primary crews. No further alias is applied, so these slots carry no prior history.

### 3.4 Possession reconstruction

**Parser.** Possessions are reconstructed by the project's audited parser `canonical_candidate_v7` (`possessions.py`,
pinned sha256 `9ee7d5e8…d991f`).
- It assigns each event to a possession and tracks control, clock, period and score.
- It counts defensive fouls under the NBA's team-foul rules.
- It flags ambiguous sequences rather than resolving them silently.

**The 2025-26 `heave` label.**
- From 2025-26 the feed records an unsuccessful end-of-period heave as a team field-goal attempt with the new
  `actionType = heave`.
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
- Every Stage 2 possession must align with exactly one reconstructed possession and start event, or the game fails.
- On 150 sampled 2021-22 games (Stage 0), the player called for a counted foul was in the reconstructed defensive
  lineup 99.3% of the time, and the drawer was in the offensive lineup 99.5%.
- The per-season lineup audit is a Stage 2 output (Table 10) **[S2]**.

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
identical to `docs/FOUL_DATA.md`.*

**Inclusion rates.**
- 59-67% of regular-season games in 2020-21 to 2024-25; 58% in 2025-26.
- 46-58% of playoff games.

The cohort is a data-quality selection, not a random sample of possessions. Excluded games are recorded with their
reasons and are never imputed.

**Equivalence with Stage 5.** For 2020-21 to 2024-25 the cohort is identical to the `plan-stage5-v1` cohort in every
season and game type it covered:
- the same games (703, 740, 727, 821 and 799 regular-season games, and 39 2024-25 playoff games);
- the same possession numbers;
- the same dates.

### 3.6 Target

For possession *t*, **Y_t = 1** if it contains at least one counted defensive foul, and 0 otherwise (`y_any`, primary
target).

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
- **Secondary targets:**
  - `y_shooting`: at least one counted foul labelled shooting in its subType or descriptor;
  - `y_nonshooting`: at least one counted foul not labelled shooting.
  - A possession can have both. Flagrant and punching fouls do not record whether the fouled player was shooting, so
    they count as non-shooting **[S2]**.

The target is the same as in `plan-stage5-v1`, so the two studies are directly comparable. In the development seasons
about 17% of possessions have a counted foul (2021-22: 0.171).

Targets are recorded calls in final, corrected play-by-play. Calls overturned on review that remain in the feed are
counted, and missed fouls cannot be seen.

### 3.7 Seasons, roles and exposure

Splits are by whole season, so no game is ever split.

**Table 4. Study roles, included games and possessions (from Table 3).**

| Role | Seasons | Games | Possessions | Prior exposure (`docs/EXPOSURE_INVENTORY.md`) |
|---|---|---|---|---|
| Development (Stage 0 only) | 2020-21 train, 2021-22 evaluate (regular seasons) | 1,443 | 285,941 | exposed; Stage 0 compared variants on 2021-22 |
| Model training | 2020-21 to 2023-24, regular season + playoffs | 3,174 | 627,964 | all development-exposed in earlier project work |
| Tuning fold: fit | 2020-21 to 2022-23, RS + PO | 2,307 | 457,181 | as above |
| Tuning fold: evaluate | 2023-24, RS + PO | 867 | 170,783 | as above |
| Test 1 (retrospective) | 2024-25, RS + PO | 838 | 166,332 | outcomes seen in earlier studies, including `plan-stage5-v1`, but never with these features |
| Test 2 (retrospective) | 2025-26, RS + PO (PO = rounds 1-2) | 746 | 149,122 | never modelled by the v2 pipeline; a legacy file holds game-level WMI and scores for 1,034 regular-season games; the playoffs have no recorded exposure |
| Prospective test | 2026-27, RS + PO | — | — | pre-registered; run once complete and archived upstream |

**Exposure.** Re-running a season through a new parser does not undo earlier exposure. Results on 2024-25 and 2025-26
are therefore a retrospective held-out evaluation: the specification is frozen before their outcomes are read in this
study, but they are not unseen data.

### 3.8 Crowd subset

**Coverage.** Attendance exists only in the L2M box files, which cover games with a Last Two Minute report, that is,
close finishes. Coverage therefore depends on the score, and attendance stays out of the main model.

**The crowd table.** The crowd table (`foul_crowd`, `foul-crowd-v1`) **[S2]**:
- joins `box.csv` on the NBA game id;
- joins `attendance.csv` on (date, home team), after checking a fixed Basketball-Reference-to-NBA team-code map;
- reads only id, date, home/away and attendance columns, after verifying both files' hashes.

**Missing values.** In both files, months with closed arenas show attendance as missing, not 0. A missing value stays
missing: `empty_arena` is set only from a recorded 0. Attendance is never imputed.

**Selection.** The crowd analysis (K) states this selection plainly and adds an all-games comparison of the home
effect in 2020-21 (mostly limited or empty arenas) against later seasons.

### 3.9 Known data limits

- **2025-26 playoffs.** Only rounds 1-2 are available at the pinned commit (60 of 85 games), and 31 pass the filter.
- **Selection.** Whole-game filtering keeps 58-67% of regular-season games and 46-58% of playoff games. Results describe
  the included games.
- **Crews.**
  - Test-season crews come from officials with a recorded call, not the pre-game assignment, and agreement is lower in
    the playoffs (Section 3.3).
  - Seven playoff crews are unknown because a fourth official appears.
  - Nine 2025-26 crew slots use ids with no history.
- **Play-in games** appear in no archive. Rest after a play-in game is therefore overstated.
- **Recorded calls only**, from final play-by-play (Section 3.6).

---

## 4. Methods

### 4.1 Possession-start reference point

**Reference point.** Every feature is computed from information strictly before the possession's start event, the
same reference point as `plan-stage5-v1`. The start event itself is never read for its own possession, because it can
be the counted foul.

**Two passes.** Features come from two passes **[S2]**:
- **In-game pass** (`foul_state`, `foul-state-v1`).
  - Replays each included game with `canonical_candidate_v8`, exactly as the cohort does.
  - Aligns every selected possession with its start event.
  - Snapshots the game state before that event.
  - Writes targets to a separate, lock-guarded file.
- **Prior-rate pass** (`foul_features`, `foul-features-v1`).
  - Walks games in played-date order and attaches player, team and referee rates built only from games on
    **strictly earlier dates**.
  - Every game of a date is featurized from the history before that date. The date's tallies are added only after all
    its games are processed, so same-date games never see each other.

**Shrinkage.** Each rate is shrunk toward the running league mean:

  r = (x + k·m) / (n + k),

where:
- x is the player's, team's or official's prior count and n its prior exposure;
- m is the league mean over strictly earlier dates;
- k is a declared pseudo-count:
  - 300 on-court possessions for players;
  - 1,000 possessions for teams;
  - 2,000 possessions for referees;
  - 100 field-goal attempts for rim share;
  - 50 free-throw attempts for free-throw percentage.

Before any league history exists, the foul-rate prior is the declared constant 0.17, which is 0.17/5 per on-court
player. These constants come from plan Section 7 and were decided before any data were examined **[S2]**.

**Two lineup reconstructions** **[S2]**.
- **Prefix lineups** feed the features. They use only events before the start event. A player is on the floor if his
  latest evidence in the period is a substitution in or an on-court action. A side is known only with exactly five
  such players, none fouled out and no team conflict. Early in a period, before all five have appeared, the lineup is
  unknown. That is the price of strict availability: later events never decide who was on the floor.
- **Retrospective lineups** feed only the per-game tallies. They use the whole period. Those tallies reach only games
  on strictly later dates.

### 4.2 Feature groups

There are 11 main groups. All are available at possession start. Table 5 lists them with the literature that
motivates each.

**Table 5. Possession-start feature groups [S2: names, members and definitions may change before the freeze].**

| Group | Features | Motivation |
|---|---|---|
| `game_clock_score` | period; seconds left in period; regulation-basis game seconds left; overtime flag; offense margin; offense home; clock²; margin² | fouls rise through games and spike late; Stage 5 context |
| `endgame_pressure` | end-game window (period ≥ 4, ≤ 180 s left); defense trailing late; deficit in possessions ⌈max(margin, 0)/3⌉; estimated possessions left (clock/14 in the window); deficit minus possessions left; foul-up-3 (period ≥ 4, ≤ 24 s, defense leads by exactly 3); late-close (period ≥ 4, ≤ 120 s, abs. margin ≤ 10) | deliberate fouling (Annis, 2006; McFarlane, 2019; Guan & Zhou, 2026) |
| `team_fouls_bonus` | each team's period team fouls; each team's penalty state (NBA Rule 12 B.V); defense fouls to give; defense already fouled in the last two minutes | bonus logic; fouls to give |
| `possession_start` | how the previous possession ended (made FG, made last FT, missed FG, missed last FT, live-ball turnover, dead-ball turnover, offensive foul, jump ball, period start, other); timeout since then; length of the previous possession | transition and dead-ball starts differ |
| `lineup_player_rates` | sum and max over the 5 defenders of shrunk prior fouls committed per on-court defensive possession; sum and max over the 5 offensive players of shrunk prior fouls drawn | stable player differences (Chu & Swartz, 2020) |
| `lineup_profiles` | offense rim-attempt share (≤ 4 ft; mean, max); offense FT% (mean, min: hack-a-player proxy); offense FTA rate (sum); rebound share (max, each side); offense usage (max); star on offense / defense (prior usage in the league top 30 among players with ≥ 1,000 prior offensive possessions) | rim attempts draw fouls; intentional fouling of poor shooters; star treatment (Caudill et al., 2014) |
| `player_foul_trouble` | max and sum of defenders' personal fouls; defenders at or above 2/3/4/5 fouls in Q1/Q2/Q3/Q4+OT; the same max and count for the offense | coaches and players adjust (Maymin et al., 2012) |
| `game_flow` | possessions so far; counted fouls per possession so far; each team's committed fouls so far; foul differential; recent-foul flag (either of the two previous possessions) | evening out (Anderson & Pierce, 2009; Noecker & Roback, 2012) |
| `referee_crew` | mean, max and min over the 3 officials of shrunk prior game fouls per possession; mean shrunk prior home-minus-away foul rate | crew tendencies; no prior crew-identity evidence (Section 2.1) |
| `team_prior_rates` | defense's shrunk prior fouls committed per possession; offense's shrunk prior fouls drawn | team style |
| `schedule_setting` | rest days (capped at 7) and back-to-back for each team; season-opener flags; playoff; playoff game number in the series; rule-era indicators (2021-22; 2022-23; on or after 2024-02-01) | fatigue; rule eras (NBA, 2022; Kram, 2022) |

The main tree model uses these 11 groups (66 columns at the time of writing **[S2]**).

**Groups outside the main model.**
- `team_identity` (offense and defense team ids). Used only in logistic models. Stage 0 showed it makes trees worse on
  a new season.
- `history_lags` (`lag_1` to `lag_10`). Used only in analysis L.
- `crew_pbp_sensitivity`. The crew features recomputed with play-by-play crews in every season; used only in analysis
  J-iv. They are not available at possession start.

**Missing values.** Missing values stay missing. Trees handle them natively; logistic models use training-only median
imputation with missing-value indicators. Nothing is zero-filled.

**Not built.**
- An elimination-game indicator. Series state needs earlier games' winners, which are outcomes of locked seasons.
- The 2024-02-01 era date comes from contemporaneous press reports, recorded in the feature module. No official date
  exists. The first game day after the 2024 All-Star break is a natural sensitivity alternative.

<!-- CITE: the era_2024b press sources (NBC Sports, 2024-03-14 and 2024-03-15) are named in
foul_features.ERA_2024B_SOURCE but are not in literature_verification.md; add to references.bib only after they are
checked. -->

### 4.3 Event-sequence representation

The sequence models read the raw play-by-play before each possession start (`foul_sequences`, `foul-sequences-v1`)
**[S2]**.

**Event encoding.** Each event is encoded as:
- a vocabulary token for its action type, subtype and descriptor (built only from 2020-21 and 2021-22 events; rare
  keys back off to a coarser key and then to `<UNK>`);
- team side (offense, defense, none);
- period and clock;
- seconds since the previous event;
- score margin before the event;
- a counted-foul flag (history only);
- shot result, distance and court coordinates (rotated so the attacked basket is on the left);
- qualifier bits;
- a possession-start flag.

**Leakage checks on slices.** A slice holds the last *K* events strictly before the start event, from the same game.
- The start event and everything after it are never read.
- Tests delete or mutate the start and later events and require identical slices.
- No game id, date, season label or team id is a slice field.

### 4.4 Leakage controls and outcome lock

1. **Strictly earlier dates.** Prior rates, rest days and the sequence vocabulary use only games on strictly earlier
   played dates (development seasons only, for the vocabulary).
   - Tests show that same-date games never see each other.
   - Deleting later games leaves earlier rows' features unchanged.
2. **Deletion invariance within a game.** For every possession of synthetic games and of a real 2020-21 game, deleting
   the start event and all later events leaves that possession's features unchanged. Sequence slices pass the same
   test **[S2: tests in progress]**.
3. **Forbidden predictors.** A guard rejects any feature set containing:
   - targets or foul identities;
   - current-possession counts;
   - the play-by-play crew or its official count;
   - crew-source flags.

   Game ids, dates and season labels are keys, never predictors. Rule-era indicators are allowed.
4. **Outcome lock** (`foul_lock`, `foul-outcome-lock-v1`). Targets are stored one season per file and read only
   through a loader that refuses locked seasons. The lock state is derived from git on every check, never from a flag
   or environment variable.
   - *Phase 1* locks 2022-23 to 2025-26. It lifts only when the fetched `origin/main` contains
     `docs/FOUL_PREDICTOR_SPEC.md` whose recorded `spec_sha256` equals the locally computed specification hash.
   - *Phase 2* locks 2024-25 and 2025-26. It lifts only when the tag `foul-spec-v1-freeze` exists on origin and
     `foul_freeze.verify()` returns true.
   - 2020-21 and 2021-22 are always readable.
5. **File guard.** Every study command installs `foul_guard` before running, including inside every process-pool
   worker. It refuses:
   - legacy outcome files and the published explorer's data;
   - the L2M box files, except for the declared attendance columns in the crowd stage.

   Guard tests check this statically and end to end with decoy files.
6. **Pre-registration and hash binding.** The specification `docs/FOUL_PREDICTOR_SPEC.md` (`foul-predictor-v1`) holds:
   - the approved bar verbatim;
   - features, models, grids, splits, metrics, seeds and every secondary analysis.

   It binds the SHA-256 of:
   - the cohort ledger, parser and selected rows;
   - the feature table digest and data dictionary;
   - every module on the data, model and evaluation path.

   Editing a bound file invalidates the specification instead of silently changing it.
7. **Freeze.** At the end of Stage 4 a freeze commit records:
   - the final and variant model files, or their hashes;
   - module, specification and feature-table hashes;
   - the frozen secondary-analysis list.

   It is tagged `foul-spec-v1-freeze` and pushed. The Stage 5 runner scores only if `foul_freeze.verify()` recomputes
   every hash and the tag is on origin. It scores each test season exactly once: it writes a one-time receipt per season
   and refuses if one already exists.
8. **Amendments.** Before the freeze, any change is a dated, versioned amendment (`foul-predictor-v1.1`, …). Advisor
   input may only add declared secondary metrics or analyses. The approved bar never changes. After the freeze,
   nothing changes. [FREEZE: spec sha256, freeze commit, tag date.]

### 4.5 Models

**Table 6. Models.**

| Model | Specification |
|---|---|
| Base rate | constant prediction equal to the pooled foul rate of all training rows (2020-21 to 2023-24, RS + PO, selected possessions) |
| **Reference** (frozen) | the `plan-stage5-v1` context logistic (Model A). Numeric context: offense home, period, clock, offense margin, clock², margin², playoff, both teams' period team fouls and penalty states, late-close. Plus offense and defense team identity. Training-only median imputation with missing indicators; standardization; one-hot teams with unseen teams as zeros. L2, C = 0.1, lbfgs, max_iter 2,000. Imported from the hash-bound `plan_stage5` module (sha256 `93534387…a7d2`), not re-implemented. Refit on exactly the main model's training rows; scored on exactly the test rows; paired by (game id, possession number) |
| **Main: gradient-boosted trees** | scikit-learn `HistGradientBoostingClassifier` or LightGBM, whichever is better on the tuning fold (Section 4.6), on the main features (no team identity, history lags or play-by-play crews); `prev_end` as a native categorical |
| Logistic, all features | ridge; C ∈ {0.01, 0.1, 1} tuned on 2023-24; team identity included, as in Stage 0 |
| Sequence models | PyTorch GRU and Transformer encoder over the last K ∈ {64, 128} events, 1-2 layers, hidden size {64, 128}. Three variants with the same MLP head: (i) sequence only; (ii) hand-built features only; (iii) fused sequence + hand-built. Tuned on 2023-24 with early stopping on tuning-fold epochs; final refit for the chosen number of epochs; Apple MPS if available, else CPU; seeds fixed [FREEZE] |

**Tree grids** (tuning fold only).
- **HGB:**
  - learning rate {0.03, 0.06};
  - max leaf nodes {15, 31, 63};
  - min samples per leaf {100, 400, 1,600};
  - L2 {0, 1};
  - up to 3,000 iterations with early stopping (50 rounds without improvement) on a 10% **game-level** holdout of the
    tuning-fold training games.
- **LightGBM:**
  - leaves {15, 31, 63};
  - learning rate {0.03, 0.06};
  - min child samples {100, 400, 1,600};
  - λ_L2 {0, 1};
  - feature fraction {0.8, 1.0};
  - deterministic mode with a fixed seed;
  - the same early-stopping protocol.

**Calibration.** The calibration slope of the chosen configuration is computed on 2023-24.
- If it is outside [0.9, 1.1], Platt scaling (a logistic fit on logit *p*) is fitted on the tuning model's 2023-24
  predictions and applied to the final model.
- Otherwise there is no recalibration.

All probabilities are clipped to [10⁻⁶, 1 − 10⁻⁶].

### 4.6 Tuning on 2023-24

**Tuning fold.** All hyperparameters, the learner family, iteration counts and the calibration decision are chosen
only on a fold that fits on 2020-21 to 2022-23 (regular season + playoffs) and evaluates on 2023-24.
- The configuration with the lowest 2023-24 log loss wins, and its family becomes the main learner. An exact tie goes
  to HGB.
- The final model is refit on all four training seasons with the chosen configuration and the tuning fold's best
  iteration count. The final fit uses no early stopping.

**Unlocking 2022-23 and 2023-24.** These seasons are training data, but they are under the phase-1 lock until the
specification is pushed. Stage 4 therefore runs only after phase 1 lifts. Test seasons stay locked until the freeze
tag.

### 4.7 Primary evaluation and the approved bar

**Primary metric.** The held-out McFadden log-loss skill:

  skill = 1 − LL_model / LL_base,

where:
- LL is the mean per-possession log loss on a test season;
- LL_base is the log loss of a constant prediction equal to the pooled training-season foul rate.

Log loss is a strictly proper scoring rule, and on a fixed test set skill is a decreasing affine function of log loss,
so it ranks models exactly as log loss does. It rewards both ranking and calibration, and log loss is what the models
minimize. (The skill score itself is not a proper scoring rule in general; see Section 2.8.)

**Paired comparison.** The model and the reference score the same possessions. The per-possession difference
d_t = ℓ_model,t − ℓ_ref,t is averaged over the test season.
- The interval is a two-sided 95% percentile interval from 2,000 **whole-game** bootstrap resamples.
- Games are sorted by id, with one generator per season: `numpy.random.default_rng([SEED, k])` for test season k
  [FREEZE: SEED].
- Resampling games, not possessions, respects within-game dependence.
- Intervals are conditional on the fitted models.

**The bar.** The bar was written and committed (`048e730`) before any multi-feature model was fitted. Ryan Kalfus, the
project owner, approved it on 2026-12-11. It is reproduced here verbatim from
`research/foul_predictors_2026_12_11/PROPOSED_BAR.md` (sha256
`ebee8be1e59bca6c1a269b33c01f651c16e535eb72466f24d2fdfd58528efefb`).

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

*Note on the quoted bar.* The bar's "Stage 5 context model reached ≈ 0.006 / AUC 0.55" refers to the 2021-22
development-season values from Stage 0 (McFadden 0.0056, AUC 0.554; Section 5), not to `plan-stage5-v1` test-season
scores.

**Notes on the bar text.**
- Each test season pools its regular season and playoffs. For 2025-26 the playoffs are rounds 1-2 only.
- The decision category is computed across both test seasons. It is reported whatever it turns out to be.

### 4.8 Secondary metrics

These are reported for each test season, not pass/fail:
- ROC AUC;
- PR AUC (average precision) against the base rate;
- Brier skill score;
- calibration slope and intercept (the `plan_stage5` functions);
- a reliability table of 10 equal-count bins;
- paired ΔAUC with a 2,000-resample whole-game bootstrap;
- the DeLong test for correlated AUCs, as a sensitivity check only, because it assumes independent possessions;
- a classification report (precision, recall, F1, confusion matrix) at the threshold that maximizes out-of-fold F1 on
  the training seasons (5-fold `GroupKFold` by game, final configuration).

Every metric is reported overall and separately for:
- end-game possessions (period ≥ 4 and ≤ 180 s left, that is, the last three minutes of the fourth quarter and of each
  overtime);
- all other possessions.

<!-- CITE: DeLong et al. (1988) is not in literature_verification.md; cite only after it is checked. -->

### 4.9 Pre-declared secondary analyses

**Frozen list.** The list below is frozen with the specification. Variant models are trained in Stage 4 on training
data only. Test seasons are scored only by the one-time Stage 5 runner. None of these analyses can change the primary
decision.

**Multiplicity.** Eleven groups are tested per season. Ablation intervals are therefore reported at 95% and 99.5%,
with Holm-adjusted bootstrap p-values.

**Table 7. Pre-declared secondary analyses and where their results appear.**

| Id | Analysis | Results in |
|---|---|---|
| A | **Drop-group refit ablation.** Each of the 11 main groups is removed and the model refit; paired Δ log loss (dropped − full) with 95% and 99.5% intervals and Holm-adjusted p-values across the 11 tests per season | Table 15 |
| B | **Context + one group.** Context = `game_clock_score` + `team_fouls_bonus` (trees); each other group added singly; paired against context-only trees. This guards against correlated groups hiding each other in A | Table 16 |
| C | **Grouped permutation importance** on each test season, 5 repeats, fixed seed; descriptive (permutation forces extrapolation) | Figure 6 |
| D | **SHAP.** TreeSHAP (LightGBM `pred_contrib` as a fallback): mean abs. SHAP per feature on a fixed 50,000-possession sample per test season. Interaction values on a 5,000 sample for clock × margin, penalty × clock, deficit-vs-time × clock, foul differential × clock, and the top 5 pairs | Figure 7 |
| E | **Partial dependence and ICE summaries** for the top 8 features by mean abs. SHAP, 20,000-row sample; descriptive | Figure 8 |
| F | **Model families on identical rows.** Logistic (all features), HGB best, LightGBM best, and the three sequence variants. Paired tests: fused − hand-built-only network (does raw history add information?); fused − main tree; each against the reference | Table 17 |
| G | **Where predictability lives.** End-game vs other; each period (1-4, OT); regular season vs playoffs; season; rule era (pre-2021-22, 2021-22, 2022-23 to Feb 2024, after). McFadden skill (with both the training base rate and the subset base rate), AUC, paired Δ vs reference with bootstrap. Training-season era results come from Stage 4 out-of-fold and tuning predictions and are labelled as such | Table 18 |
| H | **Foul types.** Separate models for `y_shooting` and `y_nonshooting` (main configuration, same features): skill, AUC, top SHAP features | Table 19 |
| I | **Players.** (i) Penalized logistic with offset logit(main model without lineup groups, out of fold on training) and on-court indicators for defenders and offensive players with ≥ 2,000 training on-court possessions; ridge penalty by 5-fold game CV; intervals from 200 game-bootstrap refits; top/bottom 20; test-season replication = correlation of training and test effects estimated the same way. (ii) Lineup profiles: rim share, FT% (hack-a-player: minimum FT% × end game), rebound share, via SHAP/PDP and group ablation. (iii) Star and usage features via SHAP and PDP | Table 20, Figure 9 |
| J | **Referees.** (i) Variance component: `statsmodels` `BinomialBayesMixedGLM` with random intercepts for each game's 3 officials and offset logit(drop-crew model). Report the logit-scale variance and its share of between-game variance, on training seasons (out-of-fold offsets) and each test season. (ii) Per-official shrunk effects with posterior SDs, top/bottom 10. (iii) Held-out value of the crew group = A + B for `referee_crew`. (iv) Sensitivity: main model refit with play-by-play crews in every season, paired against main | Table 21 |
| K | **Crowd** (L2M subset only; selection stated; never imputed). Logistic of Y on defense home, defense home × empty arena, defense home × log(1 + attendance), with the Stage 5 context covariates minus home and teams; cluster-robust SE by game. Plus the all-games home effect by season, 2020-21 against later seasons, adjusted for context | Table 22 |
| L | **Evening out and history.** Foul differential, recent-foul flag and lags 1-10 in a logistic model with offset logit(main model without `game_flow`); game-cluster bootstrap CIs. Plus `history_lags` added to the main model (paired test) | Table 23 |
| M | **Learning curve.** Main configuration on random subsets of training games (fractions 0.1, 0.2, 0.35, 0.5, 0.75, 1.0; 3 seeds), iterations re-selected by the same early-stopping rule. Scored on 2023-24 (Stage 4) and on test seasons (frozen subset models). Fit skill(n) = a − b·n^(−c); extrapolation descriptive | Figure 10 |
| N | **Calibration.** Reliability plots, slope and intercept, classification report (Section 4.8) | Table 14, Figure 4 |
| O | **2025-26 playoffs alone** (31 included games, rounds 1-2), descriptive; not a bar test | Table 24 |
| P | **Independent replay** (Section 4.10) | Table 25 |

### 4.10 Independent replay (analysis P)

A separate script with its own feature and model code reproduces the primary results. It does not import the study's
state, feature or model modules.

**Agreement criterion** (declared in advance):
- the same decision category;
- abs. Δ McFadden skill ≤ 0.002 per season;
- every Δ log-loss interval endpoint within 0.0005.

The replay checks software and arithmetic consistency. It does not independently re-derive the data sources.

### 4.12 Software and environment

- CPython 3.14.7 (macOS, arm64).
- numpy 2.5.4, pandas 3.1.0, scikit-learn 1.9.1, scipy 1.18.1, statsmodels 0.15.0.
- Optional study extras, pinned in `requirements-foul.lock` and kept out of the core install: LightGBM 4.7.0, SHAP
  0.54.1, PyTorch 2.15.0.
- Every receipt records the environment, input and output hashes, and module hashes.
- [FREEZE: final environment block from the freeze receipt.]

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

**Table 9. `plan-stage5-v1` results** [PLACEHOLDER].

| Season | Games | Possessions | logloss(A) | logloss(B) | Δ (B − A) | 95% CI | Relative reduction |
|---|---|---|---|---|---|---|---|
| 2022-23 RS | | | | | | | |
| 2023-24 RS | | | | | | | |
| 2024-25 RS + PO | | | | | | | |
| Pooled | | | | | | | |

The run's model values exist only in ignored local output (`output/v2/plan-stage5-2026-11-09/analysis/`); the receipt
records that no model values were committed. All three test seasons are under this study's phase-1 outcome lock, and
2024-25 is also under phase 2. Table 9 is filled from that run only after the freeze tag lifts phase 2, with the
owner's approval. The run is not repeated.

Placeholders that go with Table 9:
- the per-fold history coefficient;
- Model A's AUC and calibration.

[PLACEHOLDER: one-paragraph interpretation. It should state the sign and size of Δ with its interval, the direction of
the history coefficient, and that the decision rule declared no meaningful-gain threshold.]

### 5.5 Relation to the present study

- **Target.** The same.
- **Reference model.** Model A, refit on 2020-21 to 2023-24 including the playoffs, is the frozen reference. In
  `plan-stage5-v1` the playoff indicator was constant in training, because only the 2024-25 playoffs were archived.
  Here the training seasons include four playoffs, so its coefficient is learned.
- **History.** The history question is re-asked inside the full model by analysis L:
  - foul differential;
  - the recent-foul flag;
  - ten lags;
  - `history_lags` added to the main model.

---

## 6. Results [PLACEHOLDER]

Every number in this section comes from the one-time Stage 5 run or from Stage 4 training-season outputs. The labels
"(training season, out of fold)" and "(tuning season)" are kept wherever those appear. Uncertainty is whole-game
bootstrap throughout.

### 6.1 Cohort, features and lineups

- **Table 10.** Feature coverage (non-missing share per feature group) and prefix-lineup known rate per season. Lineup
  audit per season: the share of counted-foul committers in the reconstructed defensive lineup, and of drawers in the
  offensive lineup. Source: Stage 2 receipts **[S2]**.
- **Figure 1.** Study flow:
  - sources;
  - metadata and crews;
  - parser v8;
  - whole-game filter;
  - features;
  - tuning;
  - freeze;
  - one-time test.

  Each step is annotated with game and possession counts from Tables 3-4. This figure can be drawn now; it uses no
  outcomes.

### 6.2 Model selection on the tuning season (2023-24)

- **Table 11.** Best configuration per learner family (HGB, LightGBM, logistic C, GRU, Transformer). Columns:
  - 2023-24 log loss;
  - McFadden skill;
  - AUC;
  - chosen iteration count or epochs;
  - calibration slope and the Platt decision.

  Also the full grid size and the selected configuration.
- **Figure 2.** Reliability diagram of the chosen configuration on 2023-24, before and after any Platt step.

### 6.3 Primary result

- **Table 12.** One row per test season (2024-25, 2025-26) with:
  - games and possessions;
  - LL_base, LL_reference and LL_model;
  - McFadden skill of model and reference;
  - mean paired Δ log loss (model − reference) with its 95% interval;
  - statistical condition met (yes/no);
  - practical condition met (yes/no).

  The final row gives the **decision category** across both seasons: useful, real but below the bar, unsupported or
  inconclusive.
- **Figure 3.** Bootstrap distribution of the paired Δ log loss per test season, with zero marked, and McFadden skill
  per season with the 0.02 line.
- [Text: two to four sentences stating the category and the numbers, with no adjectives beyond the category name.]

### 6.4 Secondary metrics and calibration (analysis N)

- **Table 13.** For each test season, overall / end-game / other, for model and reference:
  - ROC AUC;
  - PR AUC with the base rate;
  - Brier skill;
  - calibration slope and intercept;
  - paired ΔAUC with its 95% interval;
  - the DeLong p-value (sensitivity).
- **Table 14.** Classification report at the training out-of-fold F1 threshold: precision, recall, F1, accuracy and
  the confusion matrix, per test season. Also the threshold value and the share of possessions predicted positive at
  0.5.
- **Figure 4.** Reliability diagrams (10 equal-count bins) per test season, model and reference.
- **Figure 5.** ROC and precision-recall curves per test season, model and reference.

### 6.5 Which information matters (analyses A-E)

- **Table 15 (A).** Drop-group ablation: 11 groups × 2 seasons. Columns:
  - Δ log loss (dropped − full);
  - 95% and 99.5% intervals;
  - Holm-adjusted p.

  Groups are ordered by the 2024-25 Δ.
- **Table 16 (B).** Context + one group: Δ log loss against context-only trees, with 95% intervals.
- **Figure 6 (C).** Grouped permutation importance per test season (mean and range over 5 repeats). Labelled
  descriptive.
- **Figure 7 (D).**
  - Panel a: mean abs. SHAP, top 20 features, per test season.
  - Panel b: SHAP interaction values for the four declared pairs and the top 5 pairs.
- **Figure 8 (E).** Partial dependence with ICE summaries for the top 8 features.
- [Text: the groups whose 99.5% ablation interval excludes zero in both seasons, and the groups that matter only when
  added alone (B), which means they are redundant with others.]

### 6.6 Model families (analysis F)

- **Table 17.** Per test season, on identical rows:
  - logistic (all features), HGB, LightGBM, and the three sequence variants (sequence only, hand-built only, fused):
    log loss and McFadden skill;
  - paired Δ (fused − hand-built-only network);
  - paired Δ (fused − main tree);
  - paired Δ of each model against the reference.

### 6.7 Where predictability lives (analysis G)

- **Table 18.** For model and reference, on each stratum:
  - end-game vs other;
  - periods 1, 2, 3, 4 and OT;
  - regular season vs playoffs;
  - season;
  - rule era.

  Reported: McFadden skill (training base rate and subset base rate), AUC, and paired Δ with its interval. Training-era
  rows are labelled out of fold.
- [Text: answer to sub-question (c), the share of the model's log-loss gain over the reference that comes from
  end-game possessions.]

### 6.8 Foul types (analysis H)

- **Table 19.** For `y_shooting` and `y_nonshooting` models, per test season: skill, AUC and the top 5 features by mean
  abs. SHAP.

### 6.9 Players (analysis I)

- **Table 20.**
  - Training-season player effects: top/bottom 20 defenders and top/bottom 20 offensive players, with bootstrap
    intervals.
  - Test-season replication correlations.
- **Figure 9.** PDPs for the lineup-profile features: rim share, minimum FT% × end game, rebound share, star on
  offense/defense.

### 6.10 Referees (analysis J)

- **Table 21.**
  - Official random-intercept variance (logit scale) and its share of between-game variance, for training seasons and
    each test season.
  - Top/bottom 10 shrunk official effects with posterior SDs.
  - Ablation and add-one rows for `referee_crew`, repeated from Tables 15-16.
  - The play-by-play-crew sensitivity: paired Δ against main.
- [Text must restate that crews in the test seasons are measured differently from training seasons, and that in all
  of 2025-26 and 16 late 2024-25 playoff games the crew features and their missingness depend on the game's recorded
  calls, a possession-start availability limit (Section 3.3).]

### 6.11 Crowd (analysis K)

- **Table 22.**
  - L2M-subset logistic: coefficients and cluster-robust SEs for defense home, defense home × empty arena and defense
    home × log(1 + attendance), with the subset's games and possessions.
  - All-games home effect by season, 2020-21 against later seasons.
- [Text: the selection statement (close finishes only).]

### 6.12 Evening out and history (analysis L)

- **Table 23.**
  - History-offset model: coefficients for foul differential, the recent-foul flag and lags 1-10, with game-cluster
    bootstrap CIs.
  - Paired Δ for adding `history_lags` to the main model.

### 6.13 Learning curve (analysis M)

- **Figure 10.** Skill against the number of training games:
  - points are subset means over 3 seeds;
  - the fitted a − b·n^(−c) curve;
  - 2023-24 and both test seasons.

  The extrapolated asymptote a is labelled descriptive.

### 6.14 2025-26 playoffs (analysis O)

- **Table 24.** The 31 included 2025-26 playoff games (rounds 1-2), descriptive: games, possessions, McFadden skill,
  AUC, paired Δ with its interval. Not a bar test.

### 6.15 Independent replay (analysis P)

- **Table 25.** Main pipeline against replay, per test season:
  - decision category;
  - McFadden skill and its difference;
  - Δ log-loss interval endpoints and their differences;
  - pass/fail against the declared tolerance.

---

## 7. Discussion [PLACEHOLDER]

### 7.1 Answer to the main question

[Written from Table 12 and Tables 15-16.]
- The decision category in one sentence.
- How much skill possession-start play-by-play reaches.
- Which groups carry unique information.

Interpretation by category:

| Category | Reading |
|---|---|
| Useful | the bar holds |
| Real but below the bar | a reliable but small gain |
| Unsupported | this model did not beat the reference; that does not show the information is absent |
| Inconclusive | which season disagrees, and how |

### 7.2 Sub-questions

- **(a) Flexible vs linear models.** From Table 17: trees against logistic, sequence against hand-built features.
- **(b) Unique vs redundant groups.** From Tables 15-16.
- **(c) End-game share.** From Table 18.

### 7.3 Relation to the literature

[Each comparison must name the unit and label difference.]
- Guan & Zhou's (2026) context-only AUC (tracking segments).
- The evening-out literature (Table 23 against Anderson & Pierce, 2009; Noecker & Roback, 2012).
- Player-rate literature (Table 20 against Chu & Swartz, 2020).
- Crowd literature (Table 22 against Section 2.2).
- The `plan-stage5-v1` history result (Table 9).

### 7.4 Limitations

These are known before the run:
1. **Retrospective test seasons.** Both test seasons were exposed in earlier project work: 2024-25 in several earlier
   analyses including `plan-stage5-v1`, and part of 2025-26 in a legacy descriptive snapshot. The specification is
   frozen before this study reads them, but they are not unseen. The pre-registered 2026-27 run is the prospective
   test.
2. **Selected games.** The whole-game quality filter keeps 58-67% of regular-season and 46-58% of playoff games.
   Results describe the included games.
3. **Recorded calls.** The outcome is the recorded call in final play-by-play. Missed fouls are invisible, and the
   model says nothing about call correctness or referee intent.
4. **Information ceiling.** Features stop at possession start, so contact, player positions and the play itself are
   not observed. Much of the foul signal plausibly arrives after the start (Guan & Zhou, 2026).
5. **Crew measurement and availability.** Test-season crews (all of 2025-26 and 16 late 2024-25 playoff games) come
   from officials with a recorded call, while training crews come from pre-game assignments (Section 3.3). In those
   games the crew features and their missingness are call-derived, so they are not strictly available at possession
   start. J(iv) measures the sensitivity; the crew-definition choice is recorded in `docs/DECISIONS.md`.
6. **Truncated 2025-26 playoffs.** Rounds 1-2 only.
7. **Shrunk rates.** Early-season and new-player rates lean on the league prior.
8. **Associations, not causes.** Feature effects are associations within one predictive model. SHAP and partial
   dependence describe the model.

### 7.5 Future work

- The pre-registered 2026-27 prospective run with the frozen code.
- A tracking-data comparison on overlapping seasons, if one becomes available.
- [Others from the results.]

---

## 8. Reproducibility

**Committed artifacts.**
- Data contract: `docs/FOUL_DATA.md`.
- Stage 1 artifacts: `research/foul_sources_2026_12_11/` (metadata, ledger, exclusions, crew agreement, ESPN
  manifests, receipt).
- Feature contract: `docs/FOUL_FEATURES.md` **[S2]**.
- Frozen specification: `docs/FOUL_PREDICTOR_SPEC.md` [FREEZE].

**Uncommitted, hash-bound artifacts.** Archive bytes stay in ignored cache directories. Outcome-bearing intermediate
files (selected rows, team-foul states, targets) stay in ignored `output/` and are bound by SHA-256 in the receipts.

**Rebuilding.** Every stage rebuilds from the commands in its contract. Each command:
- refuses an existing output directory;
- verifies input hashes;
- records module hashes in its receipt.

[FREEZE: freeze commit, tag, Stage 5 receipts per season, replay receipt.]

**Data availability.** The play-by-play archives (`shufinskiy/nba_data`), the referee assignments and L2M files
(`atlhawksfanatic/L2M`) and the ESPN schedules are public, and are pinned here by commit or snapshot hash.

---

## Acknowledgments

Joe Xiao advised on the study design.

---

## References

BibTeX keys in `docs/paper/references.bib`. Only citations that passed the 2026-12-11 source check are included.

- Anderson & Pierce (2009) `anderson2009officiating`
- Annis (2006) `annis2006optimal`
- Anzer & Bauer (2021) `anzer2021goal`
- Basketball-Reference, league averages `bbref_league_averages`
- Belasen, Belasen & Olbrecht (2025) `belasen2025betting`
- Caudill, Mixon & Wallace (2014) `caudill2014red`
- Chu & Swartz (2020) `chu2020foul`
- Deutscher (2015) `deutscher2015noreferee`
- Duma & Benaharon (2026) `duma2026referee`
- Ehrlich & Potter (2023) `ehrlich2023attendance`
- Gift (2015) `gift2015sequential`
- Gift & Rodenberg (2014) `gift2014napoleon`
- Gneiting & Raftery (2007) `gneiting2007strictly`
- Gong (2022) `gong2022crowd`
- Grinsztajn, Oyallon & Varoquaux (2022) `grinsztajn2022tree`
- Guan & Zhou (2026) `guan2026missed`
- Harris & Roebber (2019) `harris2019home`
- Hooker, Mentch & Zhou (2021) `hooker2021unrestricted`
- Hosmer, Lemeshow & Sturdivant (2013) `hosmer2013applied`
- Iapteff et al. (2025) `iapteff2025xg`
- Kram (2022) `kram2022take`
- Leota et al. (2022) `leota2022home`
- Liao, Zheng & Jane (2023) `liao2023home`
- Long (2022) `long2022rule`
- Lundberg et al. (2020) `lundberg2020local`
- Maymin, Maymin & Shen (2012) `maymin2012trouble`
- McFadden (1979) `mcfadden1979quantitative`
- McFarlane (2019) `mcfarlane2019endgame`
- McHill & Chinoy (2020) `mchill2020bubble`
- Mead, O'Hare & McMenemy (2023) `mead2023xg`
- Mocan & Osborne-Christenson (2024) `mocan2024ingroup`
- NBA (2022), transition take foul `nba2022takefoul`
- NBA, Official Rule No. 12 (read 2026-11-09) `nba_rule12`
- Noecker & Roback (2012) `noecker2012new`
- Paulauskas et al. (2022) `paulauskas2022euroleague`
- Pelechrinis (2023) `pelechrinis2023implicit`
- Pope, Price & Wolfers (2018) `pope2018awareness`
- Price & Wolfers (2010) `price2010racial`
- Price, Remer & Stone (2012) `price2012subperfect`
- Shu et al. (2026) `shu2026cba`
- Shwartz-Ziv & Armon (2022) `shwartzziv2022tabular`
- Sicilia, Pelechrinis & Goldsberry (2019) `sicilia2019deephoops`
- Simpson et al. (2022) `simpson2022seq2event`
- Van Calster et al. (2019) `vancalster2019calibration`
- Yang et al. (2021) `yang2021congestion`
- Data: `data_shufinskiy_nba_data`, `data_l2m`, `data_espn_schedules`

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

[FREEZE: feature-table digest, data dictionary, feature/model/evaluation module hashes, spec sha256, freeze commit.]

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
