# Live reader check on the 2023–24 archives

The revised reader matched the study's possession count in **129 of 130 games**, up from 128 in the
December 23 validation. Both checks use the original 82-game sample and 48 other games. These are
development games. The checks measure agreement between two reconstructions and exercise the software.
They do not estimate forecast accuracy or establish what a live viewer saw.

## What changed

In game `0022300562` the feed lists a rebound after an offensive goaltending turnover. The same player's
rebound has an earlier wall-clock timestamp even though the game clock has advanced. Treating it as a new
possession added a spurious start. The reader now ignores that rebound only when the preceding ball event
is the same player's offensive goaltending in the same period, the wall clock goes back at least three
seconds and the game clock advances by at most two seconds.

In game `0022300783` ESPN's plays omit a three-point score in the fourth quarter. The score can be
recovered, but the time of the missing basket cannot. The reader has one fewer possession than the study.
One subsequent start has an uncertain time and is withheld on the page. Two games overall have an
incomplete feed and no displayed call tally. The comparison below includes the reader's flagged row.

## Cross-feed agreement

The existing [validator](validate_live.py) aligns starts in order within each game and period, matching
offense and minimizing clock differences. It charges 12 seconds per unmatched start. Of 26,082 study
starts, 26,081 aligned. One was study-only and none was reader-only.

| Field | Matches | Compared |
| --- | ---: | ---: |
| Score margin | 26,081 | 26,081 |
| Defense team fouls | 26,081 | 26,081 |
| Offense team fouls | 26,081 | 26,081 |
| Clock within two seconds | 26,078 | 26,081 |
| Defense on court | 20,914 | 20,916 |
| Offense on court | 20,543 | 20,545 |
| Officials, by game | 120 | 130 |

The study knew the offense on 20,546 starts. One had no reader counterpart. The lineup comparisons use
only starts where both sides of the comparison provide a five. Substitutions entered around the same
clock time can have different orders in the feeds. Within the last minute of a period only 241 of 2,362
clocks matched exactly. Elsewhere 23,714 of 23,719 did. The [receipt](live_recheck_2026_12_31.json) includes
the other fields, missing counts, source hashes and software versions.

## Replaying partial feeds

[The prefix check](recheck_prefixes.cjs) supplies the plays one at a time in archived order. It strips final
scores, team records, active-player flags and player totals. It retains the listed starters. Separate synthetic
tests exercise score discrepancies and the live box-score fallback, which require information stripped from
these archives. Across 61,862 updates the check tests the clock, history length and lineup when present.
All 61,597 candidate forecasts
were finite probabilities. Some candidates represent the same possession at successive updates.

Five new plays revised a previously reconstructed start when same-clock events arrived together. This is
why the page tracks a paused selection by play and offense. The archives contain the final order and
corrections. They cannot recover actual network delays, earlier versions of plays or the live box score.

## Reproduce

Use the original local `output/foul-study/v2/live/` game lists and summary cache, the v2 player directory
and the study's locked 2023–24 inputs. The check verifies hashes and stops on changed or missing inputs.
It makes no ESPN requests. The study's existing guards can check Git provenance. Pick a new output
directory on each run. The December 23 validation files stay intact.

```sh
.venv/bin/python research/foul_simulator_2026_12_23/recheck_live.py --output output/foul-study/v2/live-recheck-2026-12-31
```
