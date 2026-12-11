# Research report: predictors of NBA foul calls, metrics and models

Compiled 2026-12-11 for the foul-predictor study. "Read" codes: **FT** full text read, **ABS** abstract or landing page only, **SEC** secondary coverage only. Items marked *unverified* were not confirmed against a primary source and must be checked before they are cited in the paper.

## 1. Bottom line

- **No published play-by-play, possession-level foul model with held-out AUC or log loss was found.** The closest benchmark is a tracking-data preprint:
  - Guan & Zhou (Nov 2026), "Missed Fouls under Selective Review: What the NBA's Last Two Minute Reports Identify", arXiv 2611.39689 (FT HTML; existence confirmed by search; not peer reviewed).
  - Context-only features (clock, margin, team fouls, home) give AUC **0.543**. Adding player positions during the play gives 0.84–0.87.
  - Our Stage 5 context model (AUC 0.55) matches the context-only number. Most foul signal arrives after the possession starts.
- **Late close games:** in the same preprint, call odds are higher late in close games (OR 1.331 [1.218, 1.454]). That vanishes once end-game deliberate-fouling situations are removed (OR 1.008 [0.898, 1.130]). The late-game spike is strategy, not referees.
- **Realistic target at possession start:** McFadden skill of a few percent (AUC ≈ 0.58–0.65). This is an inference, not a published number.

## 2. Predictor families (evidence)

| Family | Key finding | Source (read) |
|---|---|---|
| Foul differential ("evening out") | NCAA: the next foul goes to the team with fewer fouls 69% of the time at a differential of 5 | Anderson & Pierce 2009, *J. Sports Sci.* 27(7):687–94 (SEC) |
| Foul differential ("evening out") | About 19.9% higher odds per unit of differential; subjective offensive fouls most sensitive; no individual-referee differences | Noecker & Roback 2012, *JQAS* 8(3) (ABS) |
| Makeup calls | After a judgment call against a team, the same call type on the opponent's next possession is 16–66% more likely; decays over ~6 possessions; not shown for defensive fouls | Gift (~2015), *Economic Inquiry*, via Grantland (SEC; title/volume unverified) |
| Referee bias | Discretionary calls favor home teams, teams trailing in the game, and teams trailing in a playoff series | Price, Remer & Stone 2012, *JEMS* 21(1):271–300 (ABS; magnitudes unverified) |
| Referee crews | Crew differences are real but tiny (4.13 vs 4.03 fouls per player-48) | Gift & Rodenberg 2014, *J. Sports Econ.* 15(5) (SEC) |
| Race bias | Opposite-race crews called more fouls in 1991–2002; gone after 2007 publicity | Price & Wolfers 2010, *QJE* 125(4); Pope, Price & Wolfers 2018, *Mgmt Sci* 64(11) (ABS) |
| Home advantage | Home teams get ~1.3 more FTA per game | Harris & Roebber 2019, *PLOS ONE* (SEC; unverified that the figure is from the paper) |
| Crowds (Euroleague) | Home FTA advantage fell from 14.9% to 3.5% without crowds | Paulauskas et al. 2022, *Front. Psychol.* 13:979518 (FT) |
| Crowds (NBA 2020–21) | Crowds not associated with foul differential | Leota et al. 2022, *J. Sports Sci.* 40(20) (SEC) |
| Player foul rates | Bigs foul fastest, then forwards, then guards; large stable player differences; time between fouls *shrinks* as foul count rises | Chu & Swartz 2020, *JQAS* 16(4):301–09 (FT preprint) |
| Foul trouble | Coaches bench players in "period+1" foul trouble 67% of the time | Maymin, Maymin & Shen 2012, Sloan SAC (ABS) |
| End-game fouling | Call rates spike when the trailing defense's deficit exceeds possessions remaining; player "committing skill" adds little | Rochford 2018, Bayesian L2M model (blog, FT) |
| End-game fouling | Trailing teams should foul earlier and more than they do | Kenter 2015, Sloan SAC; Annis 2006, *JQAS* 2(2) (ABS) |
| Shot location | Share of attempts that draw FTs (2023–24): rim 21.5%, short mid 11.5%, long mid 5.7% | Kram, The Ringer, Dec 2023 (FT, journalism) |
| Shot location | Threes were ~40% of shots but ~5% of shooting fouls (2020–21) | Phillips, The F5, 2021 (FT, journalism) |
| Playoffs | FTr 24.3% in the regular season vs 26.9% in the 2024–25 playoffs; fouls rose in the playoffs in 66 of 80 seasons | ESPN/ABC 2025–26 (FT, journalism) |
| Rule eras | FTA fell from 21.8 to ~19.9 per team-game early in 2021–22 (non-basketball-move emphasis) | Fox Sports (SEC) |
| Rule eras | ~5.2 fewer FTA per game after Feb 2024 | NBC Sports (FT, journalism) |
| Rule eras | Take fouls fell from ~1.4 to ~0.33 per game after the 2022–23 rule | The Ringer (SEC) |
| Schedule | Back-to-backs: 20.4 vs 19.7–19.8 personal fouls per game, n.s. | Yang et al. 2021, *Front. Psychol.* 12:630769 (SEC) |
| Officiating accuracy | 8.2% of reviewed L2M plays were wrong | The Pudding 2017 (FT) |
| Officiating accuracy | At most ~78% of graded true fouls are called | Guan & Zhou 2026 (FT, preprint) |

## 3. Ranked candidate features (possession start)

1. **Directional end-game fouling state:** defense trailing, deficit in possessions vs possessions left, late in the 4th quarter or OT. Strong positive.
2. **How the possession started:** steal (transition), dead-ball turnover, made shot, defensive rebound. Transition is positive.
3. **Offensive lineup foul-drawing rate and rim-attempt share.** Positive.
4. **Defensive lineup foul-commit rate;** bigs on the floor. Positive.
5. **Bonus state and fouls to give.** Mixed.
6. **In-game foul differential.** The team with fewer fouls is more likely to be called next.
7. **Rule era and within-season date.**
8. **Playoffs.** Positive.
9. **Poor free-throw shooter on the floor late** (intentional fouling). Positive.
10. **Home/away × crowd present.**
11. **Defenders in foul trouble.** Ambiguous.
12. **Star or high-usage player on the floor.** Weak.
13. **Referee crew prior foul rate.** Small.
14. **Score margin sign outside the end game.** Small.
15. **Rest days.** Likely null.

## 4. Metrics and the bar

- **Accuracy and F1 are poor headline metrics.**
  - At a 17% foul rate, "always no foul" is 83% accurate.
  - Both depend on a cut-off rather than the probabilities.
- **Log loss and Brier score are strictly proper scoring rules** (Gneiting & Raftery 2007, *JASA* 102).
  - McFadden R² = 1 − LL/LL_base normalizes log loss.
- **Report calibration slope and intercept** (Van Calster et al. 2019, *BMC Medicine* 17:230).
- **AUC ignores calibration** and can mislead when ROC curves cross (Hand 2009, *Machine Learning* 77).
- **The PR AUC baseline is the prevalence,** not 0.5 (Saito & Rehmsmeier 2015, *PLOS ONE* 10(3)).

Simulated mapping for a calibrated model at 16.6% prevalence (subagent simulation, 400k draws):

| AUC | McFadden R² | Brier skill |
|---|---|---|
| 0.557 | 0.006 | 0.006 |
| 0.585 | 0.014 | 0.013 |
| 0.609 | 0.023 | 0.021 |
| 0.636 | 0.037 | 0.034 |
| 0.661 | 0.051 | 0.048 |
| 0.705 | 0.085 | 0.081 |

Published sports benchmarks, for context only. Each uses information from inside the play:

| Benchmark | Result |
|---|---|
| VAEP, soccer (Decroos et al. 2019, KDD) | AUC 0.769 |
| Expected goals models | AUC ~0.78–0.82 (unverified) |
| DeepHoops, NBA tracking LSTM (Sicilia et al. 2019, KDD) | Brier skill 0.27 |

The proposed bar is in [PROPOSED_BAR.md](PROPOSED_BAR.md).

## 5. Importance methods

- **Avoid impurity/gain importance.** It is biased toward high-cardinality and correlated features (Strobl et al. 2007, 2008).
- **Permutation importance** hides correlated partners and forces extrapolation (Hooker, Mentch & Zhou 2021). Use grouped permutation, descriptively.
- **Main test: drop-group refit (LOCO).** Lei et al. 2018, *JASA* 113; Williamson et al. 2023, *JASA* 118. Also report "group alone".
- **SHAP** (Lundberg & Lee 2017; TreeSHAP, Lundberg et al. 2020). Describes the model, not the world.
- **Bootstrap whole games.** DeLong (1988) assumes independent rows, so use it only as a sensitivity check.

## 6. Models

- **Gradient-boosted trees usually match or beat deep nets on tabular data:**
  - Grinsztajn et al. 2022, NeurIPS;
  - Shwartz-Ziv & Armon 2022, *Information Fusion*;
  - McElfresh et al. 2023, NeurIPS.
- **Sequence models in sports:**
  - Seq2Event (Simpson et al. 2022, KDD) beat Markov baselines in soccer.
  - baller2vec (Alcorn & Nguyen 2021) and DeepHoops use tracking data.
  - The only GBDT-vs-sequence head-to-head found was a hobby soccer project. LSTM, GRU and Transformer each came within ~0.01 AUC of GBDT, and none beat it.
- **No peer-reviewed NBA play-by-play sequence model for fouls was found.**
- **Expect a sequence model to tie trees.** If one is built:
  - use a causal cut at possession start;
  - fit encoders on training seasons only;
  - compare with the same paired test.

## 7. Unverified items (check before citing)

- Price & Wolfers magnitudes, and Price, Remer & Stone magnitudes.
- The exact citation for Gift's makeup-call paper.
- Mocan & Osborne-Christenson's "27%" figure.
- Mixon et al.'s FTA figure.
- The Sloan 2010 star loose-ball figures and their authorship.
- The *Scorecasting* magnitudes.
- Deutscher 2015's title and authorship.
- Maymin et al.'s venue.
- Harris & Roebber's 1.3 FTA attribution.
- Yang et al.'s means.
- Hosmer–Lemeshow AUC bands (secondary sources only).
- McFadden's "0.2–0.4 excellent" rule.
- The xG "0.78–0.82" figure.
- No evidence was found on altitude or travel effects on fouls.
