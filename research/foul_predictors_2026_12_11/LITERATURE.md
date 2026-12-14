# Research report: predictors of NBA foul calls, metrics and models

Compiled 2026-12-11 for the foul-predictor study. "Read" codes: **FT** full text read, **ABS** abstract or landing page only, **SEC** secondary coverage only. **UNVERIFIABLE** marks a figure with no primary or reputable secondary confirmation; it is not cited as fact. Citations were checked on 2026-12-11: status and remaining limits are in §7, added sources in §8, and the method in §9.

## 1. Bottom line

- **No published play-by-play, possession-level foul model with held-out AUC or log loss was found.** The closest benchmark is a tracking-data preprint:
  - Guan, T. & Zhou, Y. (29 Nov 2026), "Missed Fouls under Selective Review: What the NBA's Last Two Minute Reports Identify", arXiv:2611.39689 [stat.AP], doi:10.48550/arXiv.2611.39689 (FT PDF; not peer reviewed). One season (2015–16) of tracking data, 631 games.
  - The unit is a pair-level offense–defense proximity segment (~1.05M segments, ~2.0% called), not a possession; features come from the second before contact. Context-only logistic (game and shot clock, margin, team-foul state, home) gives AUC **0.543** (exploratory; 0.530 within L2M review scope). Full logistic 0.841, geometry-only 0.841, gradient boosting 0.866.
  - Our Stage 5 context model reached AUC 0.554 (McFadden 0.0056) on the 2021-22 development season in Stage 0, not on a `plan-stage5-v1` test season; this is similar in size to the context-only number, though the unit and label differ. (An earlier version of this note, and the bar, quoted "AUC 0.55" before Stage 0 had run; that figure's source was not recorded. See the paper's note on the quoted bar.) Inference: most foul signal arrives after the possession starts.
- **Late close games:** in the same preprint, segments late in close games have higher call odds at equal geometric score (registered: OR 1.331 [1.218, 1.454]). After a post-hoc filter removing end-game deliberate-fouling situations, the remaining sample gives OR 1.008 [0.898, 1.130] (exploratory). The authors say this does not show equal calling rates, and neither estimate separates foul frequency from calling propensity.
- **Realistic target at possession start:** McFadden skill of a few percent (AUC ≈ 0.58–0.65). This is an inference, not a published number.

## 2. Predictor families (evidence)

| Family | Key finding | Source (read) |
|---|---|---|
| Foul differential ("evening out") | NCAA 2004–05 (365 games, Big Ten/Big East/ACC): the next foul tends to go to the team with fewer fouls, more so as the gap grows (abstract: up to 0.70). Press-release figures: next foul on the visitor >60% of the time when the home team has 3+ more fouls, 69% at a gap of 5. Fouls also lean against visiting and leading teams | Anderson & Pierce 2009, *J. Sports Sci.* 27(7):687–94, doi:10.1080/02640410902729733 (ABS; 60%/69% SEC) |
| Foul differential ("evening out") | Odds that a foul is on the home team rise 19.9% per unit of differential (mixed model on the 2004–05 Anderson & Pierce data; 12.5% in a plain logistic model), weakening as the game goes on, especially when the home team leads; in 2009–10, offensive fouls were more sensitive than personal or shooting fouls; a preliminary analysis found no significant individual-referee effects | Noecker & Roback 2012, *JQAS* 8(3), doi:10.1515/1559-0410.1402 (ABS) |
| Makeup calls | After a possibly questionable offensive foul, traveling or three-second call against a team, the same call type on the opponent's next possession is 16–66% more likely; decays over ~6 possessions; evidence of a change toward the originally called team is inconclusive; not studied for defensive fouls | Gift 2015, "Sequential Judgment Effects in the Workplace: Evidence from the National Basketball Association," *Econ. Inquiry* 53(2):1259–74, doi:10.1111/ecin.12186 (ABS; 16–66% and ~6-possession decay from Grantland, SEC) |
| Referee bias | Discretionary turnover calls (vs less discretionary turnover types) favor home teams, teams losing in the game, and teams losing in a playoff series; fouls are not the identifying outcome | Price, Remer & Stone 2012, *JEMS* 21(1):271–300, doi:10.1111/j.1530-9134.2011.00325.x (ABS; magnitudes unverifiable) |
| Referee crew height | Relatively shorter crews call slightly more personal fouls (press: 4.13 vs 4.03 fouls per player-48, shortest vs tallest of three referee height groups); player height has no effect; 4,463 games, 2008–12. Not evidence on crew identity | Gift & Rodenberg 2014, "Napoleon Complex: Height Bias Among National Basketball Association Referees," *J. Sports Econ.* 15(5):541–58, doi:10.1177/1527002514535168 (ABS; 4.13/4.03 SEC) |
| Race bias | Players drew ~0.18 more fouls per 48 min from an all-opposite-race than an all-own-race crew (2.5–4.5% across specifications; ~1 pp win probability per referee's race; NBER WP sample 1991–92 to 2003–04). Pope et al. (sample labelled 1991–2002): 0.182 (SE 0.062); 2003–06: 0.230 (0.093); 2007–10, after May 2007 publicity: −0.0002 (0.089); the change is significant only at p<0.1 | Price & Wolfers 2010, *QJE* 125(4):1859–87, doi:10.1162/qjec.2010.125.4.1859 (ABS; magnitudes from NBER WP 13206, FT); Pope, Price & Wolfers 2018, *Mgmt Sci* 64(11):4988–95, doi:10.1287/mnsc.2017.2901 (FT, Brookings WP version) |
| Home advantage | Home teams attempt ~1.3 more FTA per game (106.6 per season; NBA 1983–84 to 2017–18, lockout seasons excluded); a team-season association, not evidence of referee bias | Harris & Roebber 2019, *PLOS ONE* 14(7):e0220630, doi:10.1371/journal.pone.0220630 (FT) |
| Crowds (Euroleague) | Home FTA advantage fell from 14.9% to 3.5% without crowds | Paulauskas et al. 2022, *Front. Psychol.* 13:979518 (FT) |
| Crowds (NBA 2020–21) | 1,080 games, 53.4% without crowds; home win% 58.65 with crowds vs 50.60 without; crowds not associated with foul differential. Other NBA evidence is split: Gong 2022 and Ehrlich & Potter 2023 find no crowd effect on officiating; Pelechrinis 2023 and Liao et al. 2023 find a smaller home whistle edge without crowds | Leota et al. 2022, *J. Sports Sci.* 40(20):2343–52, doi:10.1080/02640414.2022.2154933 (ABS; foul-differential null SEC) |
| Player foul rates | Bigs reach their next foul fastest, then forwards, then guards (2013–14 to 2015–16); large between-player differences (shown via extreme players; stability across seasons not tested); mean playing time to the next foul decreases as foul count rises (overall p = 5.1e-10; only 6 of 15 pairwise contrasts significant) | Chu & Swartz 2020, *JQAS* 16(4):301–09, doi:10.1515/jqas-2019-0119 (FT preprint) |
| Foul trouble | Coaches benched players within 30 s of reaching Q+1 foul trouble (one more foul than the quarter) 72% of the time, 2006–07 to 2009–10; benching on Q+1 is generally win-optimal. About substitution, not call rates | Maymin, Maymin & Shen 2012, "How Much Trouble Is Early Foul Trouble? Strategically Idling Resources in the NBA," *Int. J. Sport Finance* 7(4):324–39 (FT; the 67% is the 2011 Sloan version, SEC) |
| End-game fouling | Call rates spike when the trailing defense's deficit exceeds possessions remaining; player "committing skill" adds little | Rochford 2018, Bayesian L2M model (blog, FT) |
| End-game fouling | Trailing teams should foul earlier and more than they do | Kenter 2015, Sloan SAC (ABS; not re-checked 2026-12-11) |
| End-game fouling | Leading by 3 in the final seconds, intentionally fouling beats tight defense | Annis 2006, *JQAS* 2(2), doi:10.2202/1559-0410.1030 (ABS) |
| Shot location | Share of attempts that draw FTs, by shot zone (rim, short mid-range, long mid-range); the 2023–24 figures are omitted here under the study's outcome lock | Kram, The Ringer, Dec 2023 (FT, journalism) |
| Shot location | Threes were ~40% of shots but ~5% of shooting fouls (2020–21) | Phillips, The F5, 2021 (FT, journalism) |
| Playoffs | Compares regular-season and playoff free-throw rates and foul counts across league history; the figures are omitted here because they include protected seasons (outcome lock) | ESPN/ABC 2025–26 (FT, journalism) |
| Rule eras | FTA fell from 21.8 to ~19.9 per team-game early in 2021–22 (non-basketball-move emphasis), but not over the full season: 21.8 (2020–21) vs 21.9 (2021–22). The league said personal non-shooting fouls were up slightly; the effect was concentrated on 3-point shooting fouls | Fox Sports/AP, Nov 2021 (SEC); Basketball-Reference league averages (FT); Bontemps, ESPN, 2 Nov 2021 (FT, journalism); Long 2022, Clemson MS thesis (ABS) |
| Rule eras | Reports a change in FTA per game after the February 2024 officiating shift; the figure is omitted here under the outcome lock | NBC Sports (FT, journalism) |
| Rule eras | Take fouls were ~1.4 per game in 2021–22 (a development season); the 2022–23 rule (one FT plus possession; not in the last 2:00 of the 4th quarter or OT) is reported to have changed that rate, and the 2022–23 figure is omitted here under the outcome lock; fouls with a legitimate play on the ball remain ordinary fouls | Kram, The Ringer, 10 Nov 2022 (FT, journalism); NBA.com, 13 Jul 2022 (FT) |
| Schedule | Team personal fouls 20.4 (back-to-back) vs 19.7 (one day of rest) vs 19.8 (two or more days), 2016–17; reported n.s. (P = 0.118), though the reported F = 6.963 is inconsistent with that P | Yang et al. 2021, *Front. Psychol.* 12:630769, doi:10.3389/fpsyg.2021.630769 (FT) |
| Officiating accuracy | 8.2% of reviewed L2M plays were wrong | The Pudding 2017 (FT) |
| Officiating accuracy | Exploratory upper bound from report counts: at most ~78% (0.777 [0.744, 0.806]) of true fouls are called, among plays listed in 2015–16 L2M reports | Guan & Zhou 2026 (FT, preprint) |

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
- **Log loss and Brier score are strictly proper scoring rules** (Gneiting & Raftery 2007, *JASA* 102(477):359–78). Skill scores built on them, including Brier skill, are generally not proper: select models on raw log loss or Brier and report skill descriptively.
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
| Expected goals models (Iapteff et al. 2025; Mead et al. 2023; Anzer & Bauer 2021) | AUC ~0.78–0.82 across studies (0.781 and StatsBomb 0.801; 0.80; 0.807–0.823 with tracking) |
| DeepHoops, NBA tracking LSTM (Sicilia et al. 2019, KDD, doi:10.1145/3292500.3330719) | Brier skill 0.21–0.27 (0.27 at K=2); outcomes include shooting and non-shooting fouls; updates within the possession |

The proposed bar is in [PROPOSED_BAR.md](PROPOSED_BAR.md).

## 5. Importance methods

- **Avoid impurity/gain importance.** It is biased toward high-cardinality and correlated features (Strobl et al. 2007, 2008).
- **Permutation importance** hides correlated partners and forces extrapolation (Hooker, Mentch & Zhou 2021). Use grouped permutation, descriptively.
- **Main test: drop-group refit (LOCO).** Lei et al. 2018, *JASA* 113; Williamson et al. 2023, *JASA* 118. Also report "group alone".
- **SHAP** (Lundberg & Lee 2017; TreeSHAP, Lundberg et al. 2020, *Nat. Mach. Intell.* 2(1):56–67). Describes the model, not the world. Declare path-dependent vs interventional TreeSHAP; attributions on correlated features depend on the choice.
- **Bootstrap whole games.** DeLong (1988) assumes independent rows, so use it only as a sensitivity check.

## 6. Models

- **Gradient-boosted trees usually match or beat deep nets on tabular data:**
  - Grinsztajn et al. 2022, "Why do tree-based models still outperform deep learning on typical tabular data?", NeurIPS Datasets & Benchmarks (medium-sized data, ~10K samples);
  - Shwartz-Ziv & Armon 2022, *Information Fusion* 81:84–90;
  - McElfresh et al. 2023, NeurIPS.
- **Sequence models in sports:**
  - Seq2Event (Simpson et al. 2022, KDD, pp. 3898–3908): transformer next-event prediction on soccer event streams, the nearest precedent for a play-by-play sequence model (performance vs baselines not re-checked).
  - baller2vec (Alcorn & Nguyen 2021) and DeepHoops use tracking data.
  - No citable GBDT-vs-sequence head-to-head was found.
- **No peer-reviewed NBA play-by-play sequence model for fouls was found.**
- **Expect a sequence model to tie trees.** If one is built:
  - use a causal cut at possession start;
  - fit encoders on training seasons only;
  - compare with the same paired test.

## 7. Verification status (checked 2026-12-11)

The 13 items previously listed here were checked against primary or reputable secondary sources. Corrected citations are in §1, §2 and §4. These limits remain:

- **Price, Remer & Stone 2012:** magnitudes UNVERIFIABLE (full text not reachable). Cite the direction only.
- **Price & Wolfers 2010:** magnitudes are from NBER WP 13206 (1991–92 to 2003–04); the QJE final tables and sample years were not read.
- **Gift 2015:** the 16–66% and ~6-possession decay come from Grantland (Lowe, 24 Oct 2014) only; the paper's full text was not read.
- **Mocan & Osborne-Christenson 2024**, *J. Law Econ.* 67(4):731–66, doi:10.1086/731740: "27%" is the relative increase in L2M-identified *missed* fouls under referee–player race match (≈2.2 pp on an 8.5% baseline, IZA WP). The paper finds no in-group bias in called fouls. Games within 3 points in the last 2 minutes only. Not evidence about recorded calls.
- **Caudill, Mixon & Wallace 2014** (not "Mixon et al."), *Int. J. Econ. Bus.* 21(2):245–53, doi:10.1080/13571516.2014.903110: All-Stars drew ~0.32 more FTA *per minute* in 4th quarters of playoff games (abstract). Table and SE not checked.
- **Moskowitz & Wertheim 2010**, "Whistle Swallowing: Officiating & the Omission Bias", MIT SSAC paper (not publicly located): contested loose-ball fouls, 42% of calls on stars vs 57% on non-stars; 28% on the star when the star is in foul trouble. Secondary only (ESPN TrueHoop, 6 Mar 2010); call shares with unknown denominators; not peer reviewed.
- **Moskowitz & Wertheim 2011**, *Scorecasting* (Crown Archetype; trade book): NBA home-bias figures are known only through Birnbaum's 2011 review quoting the book. No star-treatment or whistle-swallowing NBA magnitudes were found; do not cite any.
- **Deutscher 2015**, *J. Sports Anal.* 1(2):91–96, doi:10.3233/JSA-150012: verified. Close-game L2M call correctness only (113 games, 1,229 calls; no foul-calling bias).
- **Gift & Rodenberg 2014:** 4.13/4.03 are press figures; the referee height grouping was not confirmed.
- **Leota et al. 2022:** the foul-differential null is from phys.org coverage, not the abstract.
- **Yang et al. 2021:** reported F = 6.963 with P = 0.118 is internally inconsistent; weak descriptive evidence only.
- **Hosmer, Lemeshow & Sturdivant 2013**, *Applied Logistic Regression* 3rd ed., §5.2.4 p. 177 (via a secondary source; page not seen): AUC 0.7–0.8 acceptable, 0.8–0.9 excellent, ≥0.9 outstanding. These are guidelines, not a standard. By them the §1 target is "poor" discrimination.
- **McFadden's "0.2–0.4 excellent fit"** for ρ²: verified in Cowles Foundation DP 474 (1977), pp. 35–36, published in Hensher & Stopher (eds.) 1979, *Behavioural Travel Modelling*, pp. 279–318. It is a footnote about travel-choice models and does not transfer to rare-outcome foul prediction.
- **Not re-checked in this pass:** Kenter 2015; Rochford 2018; Kram (Dec 2023); Phillips 2021; ESPN/ABC 2025–26; NBC Sports; The Pudding 2017; Decroos et al. 2019; Hand 2009; Saito & Rehmsmeier 2015; Strobl et al. 2007/2008; Lei et al. 2018; Williamson et al. 2023; McElfresh et al. 2023; Lundberg & Lee 2017; Alcorn & Nguyen 2021; DeLong 1988; Seq2Event's performance claim.
- **Altitude and travel:** no direct evidence on altitude. McHill & Chinoy 2020 (*Sci. Rep.* 10:21827) report a higher FTA rate in the no-travel 2020 bubble (+2.6% vs pre-COVID home games), confounded with crowd absence.

## 8. Additional verified sources (2026-12-11)

Each source below was opened at a primary or publisher-metadata source and independently re-checked. Where the check found an error, the corrected form is shown.

### NBA referee bias and L2M call accuracy

- **Pelechrinis, K. (2023).** Quantifying implicit biases in refereeing using NBA referees as a testbed. *Scientific Reports* 13:4664. doi:10.1038/s41598-023-31799-y. The arXiv 2210.13687 preprint has a different title. Uses L2M reports, games within 5 points, since 2015. Home "net whistle gain" was significant in 2015–19 (regular season p=0.02; 2.2% overall) and ~0 in 2020–22 (p=0.45). No racial bias. The author flags the coach's challenge (2019–20) and the bubble as confounders. *Relevance:* home × era/crowd feature; weak player-specific star effects.
- **Mocan & Osborne-Christenson (2024)** (§7). *Relevance:* the bias sits in missed calls, which play-by-play cannot see. It argues against race-match features for predicting recorded calls.
- **Belasen, A., Belasen, A. T. & Olbrecht, A. M. (2025).** With the Game on the (Betting) Line: NBA Referee Performance in the Last Two Minutes. *J. Sports Economics* 26(8):913–935. doi:10.1177/15270025251369447. Abstract: "23% fewer incorrect calls for visiting team underdogs" (42% for home underdogs) vs favored opponents. *Relevance:* a pre-game strength gap (betting line) is a candidate possession-start feature missing from the §3 list.
- **Deutscher (2015)** (§7). *Relevance:* close-game null on foul-call bias.
- **Guan & Zhou (2026)** (§1). *Relevance:* the only near-benchmark.

### Crowds, COVID-19 and home advantage (NBA evidence is split)

- **Leota, J. et al. (2022).** Home is where the hustle is: the influence of crowds on effort and home advantage in the National Basketball Association. *J. Sports Sciences* 40(20):2343–2352. doi:10.1080/02640414.2022.2154933. 2020–21, 1,080 games, 53.4% without crowds; home win% 58.65 with crowds vs 50.60 without. The foul-differential null comes from phys.org coverage (SEC). *Relevance:* game-level null for crowds on fouls.
- **Gong, H. (2022).** The Effect of the Crowd on Home Bias: Evidence from NBA Games During the COVID-19 Pandemic. *J. Sports Economics* 23(7):950–975. doi:10.1177/15270025211073337. L2M plays, 2017–20 vs empty-arena 2020–21: no differential home/away treatment in crucial situations. *Relevance:* play-level close-game null; conflicts with Pelechrinis 2023.
- **Liao, P.-A., Zheng, Y.-L. & Jane, W.-J. (2023).** Home Court Advantage and Referee Bias: Evidence from NBA Games Amid the COVID-19 Pandemic. *Asian J. Applied Economics* 30(2):120–140. FT, difference-in-differences on 7,059 games (665 without fans), 2015–16 to 2020–21. Home teams were called for ~0.6 fewer fouls pre-pandemic; the gap narrowed by ~0.44–0.48 without fans (p<0.05 or <0.10 by model). Lower-tier journal; partial-crowd coding unclear. *Relevance:* the only direct estimate of the home foul gap shrinking without crowds.
- **Ehrlich, J. & Potter, J. (2023).** Estimating the effect of attendance on home advantage in the National Basketball Association. *Applied Economics Letters* 30(11):1471–1482. doi:10.1080/13504851.2022.2061898. Abstract: no fans eliminated home advantage; officials were not measurably influenced by fan presence or numbers. *Relevance:* code crowd as none/partial/full, not by size.
- **McHill, A. W. & Chinoy, E. D. (2020).** Utilizing the National Basketball Association's COVID-19 restart "bubble" to uncover the impact of travel and circadian disruption on athletic performance. *Scientific Reports* 10:21827. doi:10.1038/s41598-020-78901-2. FT: bubble FTA rate +2.6% vs pre-COVID home games (p<0.01). *Relevance:* travel/circadian confound for any home flag; the only travel-related, foul-adjacent evidence found.
- **Paulauskas et al. (2022)**, already cited in §2: an FT re-check confirms the home FTA advantage fell from 14.87% to 3.46% (p=0.002); the home–away gaps in fouls committed (p=0.119) and received (p=0.131) did not change significantly, although the paper's abstract reports significant changes in fouls overall between the periods. *Relevance:* FTA and foul counts are separate outcomes.
- *Takeaway:* pre-specify any home × crowd feature, keep it separate from season and coach's-challenge era, and claim no direction ahead of time.

### Foul differential ("evening out") replication

- **Shu, F., Zhang, L., Xu, X. & Xu, R. (2026).** Situational influences on officiating performance: An analysis of foul calls in the Chinese basketball association league (CBA). *PLoS ONE* 21(2):e0342151. doi:10.1371/journal.pone.0342151. FT: 18,182 foul events, 439 CBA games. The team with fewer accumulated fouls was more likely to be called next (39% more often at a 5-foul gap in Q1). Cite the descriptive percentages, not the odds ratios, whose labelling is unclear. *Relevance:* recent non-NBA replication of feature 6.

### Referee-level metrics

- **Duma, N. & Benaharon, L. (2026).** Quantifying Officiating Impact in the NBA: A Referee Impact Metric Analysis Using ESPN Win-Probability Data. arXiv:2605.17845 (preprint). Abstract: per-referee, per-game win-probability swings from foul events, 2021–22 to 2024–25; the authors call the results "observational screening signals". *Relevance:* recent play-by-play precedent for crew features.

### Star treatment

- **Caudill, Mixon & Wallace (2014)** and **Moskowitz & Wertheim (2010)** (both §7), **Pelechrinis (2023)** (above). *Relevance:* feature 12 stays "Weak"; the reported effects are playoff-, late-game- or loose-ball-specific.

### End-game fouling

- **Annis, D. H. (2006).** Optimal End-Game Strategy in Basketball. *JQAS* 2(2). doi:10.2202/1559-0410.1030. Abstract: with a 3-point lead in the final seconds, intentional fouling beats tight defense. *Relevance:* the foul-up-3 state (margin +3, final seconds). This is the *leading* team fouling, not the trailing team (§2 lists it separately from Kenter 2015).
- **McFarlane, P. S. (2019).** Evaluating NBA end-of-game decision-making. *J. Sports Analytics* 5(1):17–22. doi:10.3233/JSA-180231. Abstract: a logistic win-probability model evaluates end-game choices, including intentional fouling; the decision gap (ETM) correlates with close-game win% at r = −0.64. *Relevance:* deliberate end-game fouls need their own stratum or flag.

### Rule eras

- **NBA.com (13 Jul 2022).** NBA Board of Governors approves heightened penalty for transition take foul. From 2022–23: one FT plus possession; not applied in the last 2:00 of the 4th quarter or OT; modeled on the G League (since 2018–19). *Relevance:* official era start date; the clock × era interaction must be modeled.
- **Reynolds, T. (AP), NBA.com (23 Sep 2022).** Gives the league's take-foul wording: "during a transition scoring opportunity or immediately following a change of possession". *Relevance:* take fouls cluster right at possession start, so any play-by-play classifier should copy this wording.
- **Kram, Z., The Ringer (10 Nov 2022).** Take That! The NBA Is Speeding Up, Thanks to a New Rule. Take fouls rose from 0.32 per game (2017–18) to 1.4 (2021–22), then fell after the rule (§2 rule-era row); fouls with a legitimate play on the ball stay ordinary fouls. *Relevance:* confirms the §2 take-foul row; foul-type labels are not stable across eras.
- **Bontemps, T., ESPN (2 Nov 2021).** League VP Evan Wasch: personal non-shooting fouls "actually up slightly"; no rise in missed calls. *Relevance:* the 2021–22 change moved shooting fouls; model by foul type.
- **Long, J. (2022).** The 2021 NBA Rule Change: Analyzing Strategic Adjustments and Changes in Worker Productivity. MS thesis (Economics), Clemson University (advisor R. Sauer). Abstract: the effect was localized to the foul rate on 3-point shots. Not peer reviewed. *Relevance:* era × shot-context interaction, not a single era dummy.
- **Basketball-Reference, NBA League Averages – Per Game.** FTA/PF per team-game: 2019–20 23.1/20.8; 2020–21 21.8/19.3; 2021–22 21.9/19.6. Values for 2022–23 onward are left out of this file under the study's outcome lock. *Relevance:* the early-2021–22 FTA dip (§2) did not persist over the full season.

### Metrics, importance and models

- **Gneiting, T. & Raftery, A. E. (2007).** Strictly proper scoring rules, prediction, and estimation. *JASA* 102(477):359–378. doi:10.1198/016214506000001437. Confirms §4. Skill scores are "generally improper, even if the underlying scoring rule S is proper". *Relevance:* select on raw log loss/Brier; report Brier skill descriptively.
- **Van Calster, B. et al. (STRATOS TG6) (2019).** Calibration: the Achilles heel of predictive analytics. *BMC Medicine* 17:230. doi:10.1186/s12916-019-1466-7. Confirms §4 (calibration slope and intercept).
- **Lundberg, S. M. et al. (2020).** From local explanations to global understanding with explainable AI for trees. *Nature Machine Intelligence* 2(1):56–67. doi:10.1038/s42256-019-0138-9. *Relevance:* TreeSHAP and interaction values; declare the path-dependent vs interventional choice.
- **Hooker, G., Mentch, L. & Zhou, S. (2021).** Unrestricted permutation forces extrapolation: variable importance requires at least one more model, or there is no free variable importance. *Statistics and Computing* 31(6):82. doi:10.1007/s11222-021-10057-z. *Relevance:* confirms §5; supports drop-group refit as the primary importance test.
- **Grinsztajn, L., Oyallon, E. & Varoquaux, G. (2022).** Why do tree-based models still outperform deep learning on typical tabular data? NeurIPS 35, Datasets & Benchmarks. 45 datasets, medium-sized (~10K samples). *Relevance:* GBDT as the primary learner; only suggestive at possession-level N.
- **Shwartz-Ziv, R. & Armon, A. (2022).** Tabular data: Deep learning is not all you need. *Information Fusion* 81:84–90. doi:10.1016/j.inffus.2021.11.011. Confirms §6; a deep + XGBoost ensemble beat XGBoost alone.
- **Sicilia, A., Pelechrinis, K. & Goldsberry, K. (2019).** DeepHoops: Evaluating Micro-Actions in Basketball Using Deep Feature Representations of Spatio-Temporal Data. *Proc. 25th ACM SIGKDD*, 2096–2104. doi:10.1145/3292500.3330719 (a conference paper, not a working paper; the arXiv PDF's DOI is a placeholder). FT: terminal actions include separate shooting-foul and non-shooting-foul classes; Brier skill 0.2114–0.2686 vs climatology (0.2686 at K=2). *Relevance:* the closest prior foul-outcome model; it uses in-possession tracking, so it is not like-for-like.
- **Simpson, I., Beal, R. J., Locke, D. & Norman, T. J. (2022).** Seq2Event: Learning the language of soccer using transformer-based match event prediction. *Proc. 28th ACM SIGKDD*, 3898–3908. doi:10.1145/3534678.3539138. Citation verified; performance vs baselines not checked. *Relevance:* precedent for an event-stream (play-by-play-like) sequence model.
- **Expected-goals sources for the §4 benchmark row:** Iapteff et al. (2025), *Front. Sports Act. Living* 7:1504362, doi:10.3389/fspor.2025.1504362 (Bayesian xG 0.781, StatsBomb 0.801); Mead, O'Hare & McMenemy (2023), *PLoS ONE* 18(4):e0282295, doi:10.1371/journal.pone.0282295 (best model 0.80); Anzer & Bauer (2021), *Front. Sports Act. Living* 3:624475, doi:10.3389/fspor.2021.624475 (tracking: LR 0.807, GB 0.822, combined 0.823; event-only 0.772). All FT. No single paper states "0.78–0.82"; it is a cross-study range. Mead et al. attribute 0.814 to Anzer & Bauer, which does not match their Table 2; cite the table.
- **Hosmer, Lemeshow & Sturdivant (2013)** and **McFadden (1977/1979):** see §7.

### Checked, not used

- Morgulev et al. (2018), *Front. Psychol.* 9:2637 (Searching for Judgment Biases Among Elite Basketball Referees): Israeli league offensive-foul incidents; off-target.
- Lawhorn (82games.com, ~2006) and Dartmouth Sports Analytics student posts (2022): informal, small samples.
- Zapata-Hall, arXiv:2402.13289: college data. Price & Yan, arXiv:2103.02832: no foul result.

## 9. Verification log (2026-12-11)

- **Scope:** the 13 items formerly in §7, the core references in §1–§2 (Guan & Zhou, Anderson & Pierce, Noecker & Roback, Gift & Rodenberg, Chu & Swartz) and every source added in §8.
- **Method:** each claim went to a primary source first: publisher page, DOI metadata via Crossref, arXiv, RePEc, SSRN or the author's PDF. A second pass re-checked every item independently; anything it flagged as wrong was corrected or dropped. Each citation carries the depth actually read (FT, ABS or SEC).
- **Corrections applied:** Guan & Zhou's unit (proximity segments, not possessions), AUCs and late-game odds ratios, with the "strategy, not referees" conclusion removed; Gift & Rodenberg recast as a referee-height study, not crew identity; Maymin et al. moved to *Int. J. Sport Finance* with Q+1 benching at 72% (67% is the 2011 Sloan version); Price, Remer & Stone identified from turnover calls, not fouls; Annis 2006 split from Kenter 2015 (leading team fouling); the early-2021–22 FTA dip shown not to persist over the full season; Yang et al.'s F/P inconsistency noted; full citations and DOIs added for Gift 2015, Price & Wolfers, Pope et al., Harris & Roebber, Chu & Swartz, Noecker & Roback, Anderson & Pierce and DeepHoops; the xG range tied to its three sources.
- **Removed:** claims that could not be confirmed at a primary or reputable secondary source are no longer cited, including the uncitable GBDT-vs-sequence comparison formerly in §6.
- **Remaining limits:** listed in §7, including the sources not re-checked in this pass.
