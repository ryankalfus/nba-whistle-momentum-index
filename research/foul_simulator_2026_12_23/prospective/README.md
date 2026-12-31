# Prospective comparison of the shipped forecast

Prepared 2026-12-31 for [Section 6 of the forecast specification](../../../docs/FOUL_FORECAST.md#6-2026-27).
The season must be complete, archived and scored under the frozen v1 protocol before this comparison can run.
No 2026–27 game, schedule or result was used in development.

## What is fixed

The scorer reads only v1's scored possessions, in both game types. It uses the original Section 8 model and ratings.
For a missing lineup it reconstructs the five from the period where possible. It counts personal fouls strictly before
the possession starts. Where the five remains unknown the shipped engine uses that team's usual lineup effect, with
the foul-trouble inputs missing. Unknown players and officials receive zero effect. The receipt counts missing and
restored sides, unknown crews and changed turnover labels.

The scoring files are `comparison.py`, `handoff.py`, `page.py`, `predict.cjs` and `score.py`. In filename order,
write each file's lowercase SHA-256, two spaces, its basename and one LF. Hash those five lines with SHA-256.
The resulting digest belongs in the specification before the data registry reaches main. The scorer restores the
four page files from commit `34b404b0eb52899348e770281a0d30136a26cc33` in a temporary directory. It checks their
hashes against `page.ASSETS` there and again inside Node. A later website edit cannot change the forecast. The
scorer also verifies the imported study modules against the tag. The rehearsal has no role in scoring.

From the repository root, print the digest without reading a game.

```bash
.venv/bin/python -c 'from research.foul_simulator_2026_12_23.prospective.handoff import digest; print(digest())'
```

## Offline verification

The tests build an invented regular season and playoffs through the frozen Stage 1 and Stage 2 builders. They use
local Git repositories to test the start tag, with no network or production record. They compare the paired interval
against an independent implementation that expands sampled games possession by possession.

```bash
.venv/bin/python -m pytest -q tests/v2/test_forecast_prospective.py
```

The optional development rehearsal needs that season's archives, Stage 1 metadata, Stage 2 stores, v2 history
and personal-foul tables, and the [study extras](../README.md). Run it with the OpenMP path described there on macOS.

```bash
.venv/bin/python -m research.foul_simulator_2026_12_23.prospective.rehearse --season 2021-22
```

On 2026-12-31 the prior code and the scorer agreed on every turnover recode, lineup and foul-trouble input in all
four development seasons. Direct `engine.predict` agreed with the scoring path on all 627,964 probabilities
(maximum absolute difference 0). The rehearsal accepts only the four seasons below. It reads no target table
and estimates no accuracy.

| Season | Games | Possessions | Endings recoded | Defense restored | Offense restored | Defense unknown | Offense unknown | Games without crew |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020–21 | 751 | 149,441 | 145 | 28,986 | 30,910 | 70 | 70 | 0 |
| 2021–22 | 780 | 153,390 | 128 | 29,360 | 31,407 | 32 | 34 | 2 |
| 2022–23 | 776 | 154,350 | 147 | 29,453 | 31,498 | 73 | 68 | 1 |
| 2023–24 | 867 | 170,783 | 163 | 32,590 | 34,844 | 38 | 38 | 0 |
| Total | 3,174 | 627,964 | 583 | 120,389 | 128,659 | 213 | 210 | 3 |

## Future operator procedure

Keep two disjoint checkouts. In the v1 checkout retain the original, verified `foul-spec-v1-freeze` run with its
published registry, caches, build, ledger and outputs. Store v1's run under that checkout's `output/` directory.
Publish the v1 records using its own procedure first.
Use the full forecast repository history with the verified main commit fetched locally. Keep the scoring source
that preceded the registry. Retain v1's exact Python patch version and library versions. The comparison checks
them against v1's receipt before claiming the attempt and also records the Node version.

Set `V1_ROOT` to the v1 checkout. The default invocation checks the published records, source and build bindings,
game metadata, v1 predictions and training base. It can read the already published v1 summary. It never reserves an attempt, opens
a prospective raw game, or loads the prospective target table.

```bash
.venv/bin/python -I -B research/foul_simulator_2026_12_23/prospective/score.py --v1-root "$V1_ROOT"
```

**Only for the authorized scoring run.** The flag below publishes a lightweight tag named
`foul-forecast-v2-2026-27-started` pointing to the verified, already public main commit. It publishes no game or
forecast. The scorer checks the compressed archives' hashes before claiming the tag and verifies them again
when decoding. It uses v1's Git settings in a fresh bare repository to check the remote tip, test access with a dry
run, create the tag and read it back. Git must be able to write noninteractively, for example with an SSH agent
and SSH origin or the macOS Keychain for HTTPS. Global Git configuration and terminal prompts are disabled.

Only the process that created and confirmed the new tag may continue. A failed dry run creates nothing. A
failed push followed by verified absence of the tag stops before a claim. In either case, correct the access
problem before starting again. An existing tag, an unconfirmed remote state or an existing output directory
blocks scoring. Never remove the tag, including after a crash.

```bash
.venv/bin/python -I -B research/foul_simulator_2026_12_23/prospective/score.py --v1-root "$V1_ROOT" --score-and-push-start-tag
```

The local receipt goes in `output/foul-study/v2/prospective/2026-27/`. The program writes `started.json`, then
`forecasts.csv` before loading the target table. It rechecks v1's published arithmetic and writes `results.json`
with both comparisons, the file hashes and the locked-read record. `v1_published` preserves v1's original arithmetic.
Both comparison blocks instead use the common clipping rule in Section 6. Only a refused lock check is retried
using v1's existing schedule. The receipt records each refusal. A failure after reservation consumes the attempt.
Preserve the available files, including `aborted.json` if written, and withhold the comparison. A hard stop can leave
only the tag. Results stay local pending review.
