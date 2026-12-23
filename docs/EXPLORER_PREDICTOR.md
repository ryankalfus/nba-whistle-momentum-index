# Foul-probability explorer (`predictor/`)

A self-contained third page for the foul-predictor study (`docs/FOUL_PREDICTOR_PLAN.html`). It shows the pass bar,
model metrics, drop-group importance, calibration, and a per-game chart of foul probability through the game. Recorded
fouls are marked only when the input carries them; the results-bundle path (the real test seasons) carries none, so
its charts mark no fouls. It is built like `v2/`: plain HTML/CSS/JavaScript, every external string rendered with
`textContent`, and a `validate()` that throws on an unknown schema, an unknown key or an impossible value instead of
showing a fallback.

The committed `predictor/data.json` and `predictor/data/games/` are the **study export**: the verified Stage 5 results
bundle (`research/foul_predictors_2026_12_11/stage6/results_bundle`, `results.json` sha256 `a34d209b…4bb14`) and each
test season's runner `predictions.pkl`, exported on 2026-12-13 (see *Committed study export* below). It holds the
retrospective held-out evaluation of 2024-25 and 2025-26 (decision *real but below the bar*), 1,584 game timelines
(838 and 746 games, every scored possession once) and the declared 2025-26 coverage note. The runner's predictions
carry no period, clock or recorded outcome, so the timelines mark no fouls. The page is released: it merged to `main`
with PR #34 on 2026-12-14, and GitHub Pages serves `main`'s root (`docs/DECISIONS.md`, "Release on the project site").

The seeded **synthetic development sample** (season label `Sample`, no dates, read from no file and no NBA outcome) is
kept as the test fixture `tests/fixtures/predictor_sample/`. The page labels such a payload "Development sample — not
results" and marks every game panel as generated data; a synthetic payload can never carry a bar decision: both the
page and the exporter reject one.

## Files

| File | Role |
|---|---|
| `predictor/index.html`, `app.js`, `styles.css` | the page; `app.js` exports its pure helpers through `module.exports` for node tests |
| `predictor/data.json` | explorer payload, schema `foul-predictor-explorer-v2` |
| `predictor/data/games/<game_id>.json` | one possession timeline per game, schema `foul-predictor-game-v1` |
| `research/foul_predictors_2026_12_11/stage6/bar_contract.json` | shared with the results artifact: the decision enum (`foul_spec.DECISION_CATEGORIES`), the withheld state (`foul_spec.WITHHELD`), the prospective states (`foul_spec.PROSPECTIVE_STATES`, withheld included), bar-row fields and the comparison fields a withheld row may not carry, declared test and prospective seasons, the eleven main feature groups, subsets, and the 2025-26 coverage note; `tests/v2/test_foul_artifact.py` checks it against `foul_spec` |
| `scripts/export_predictor_site.py` | the only writer of the payload and timelines (synthetic, results-bundle or study inputs) |
| `tests/test_predictor_site.cjs` | `node --test`: schema, text-only rendering, missing values, chart geometry, `#game=` links, exporter, the committed export against the committed bundle |
| `tests/fixtures/predictor_sample/` | the synthetic development sample (`--synthetic`), used by the page and exporter tests |
| `tests/v2/test_predictor_export.py` | the exporter against sealed synthetic Stage 5 bundles: bundle and prediction hashes, the git anchor, partial seasons |

## Serving

Browsers cannot fetch JSON from `file://`. From the repository root run `.venv/bin/python -m http.server 8000` and
open `http://localhost:8000/predictor/`. `#game=<game_id>` in the URL opens that game, both when the page loads and
when the hash changes on an open page (it clears the season filter if the game is outside it); section links such as
`#bar` leave the game alone. An id that is not in the export shows the first listed game with a notice naming the
missing id. Choosing a game from the menu does not rewrite the URL. The root page's navigation links to this page.
The v2 notebook does not link to it yet: a `../predictor/` link would leave the self-contained
`export_v2_site.py --bundle` output (`tests/v2/test_site_export.py` checks that every bundled link resolves inside the
bundle), so that exporter's owner must first strip or rewrite the link.

## Payload `foul-predictor-explorer-v2`

Unknown keys are refused at every level listed here.

| Key | Contents |
|---|---|
| `schema_version`, `data_kind` | `synthetic` or `study` |
| `study` | `spec_id`, `spec_sha256` (64 hex; required for study data), `freeze_tag`, `status` |
| `seasons` | every season label found anywhere in the export (`Sample` for synthetic data) |
| `coverage_notes` | required when `seasons` holds 2025-26: the declared coverage note, byte-equal to `bar_contract.json` |
| `bar` (optional) | `threshold_mcfadden` (must be 0.02), `seasons[]` of `{season, mcfadden, delta_logloss, delta_logloss_ci95: [lo, hi]}` or, for a withheld comparison, `{season, withheld: "<reason>"}` (optional `mcfadden`, no `delta_logloss` or interval), `decision` |
| `models[]` | `name`, `season`, `skill` (McFadden), `auc`, `pr_auc`, `brier_skill`, `rows` |
| `importance[]` | `group` (one of the eleven main groups, `foul_spec.MAIN_GROUPS`), `season`, `delta` (dropped − full mean log loss, analysis A), `lo95`, `hi95`, `lo995`, `hi995` |
| `calibration[]` | `season`, `bin`, `mean_pred`, `observed`, `n` |
| `games[]` | `game_id` (10 digits), `date` (absent for synthetic games), `season`, `home`, `away`, `possessions` |
| `lock` | the outcome-lock receipt written by the exporter (`synthetic` for the sample); its `seasons` must equal `seasons` |
| `input_files[]` | `{path, sha256, bytes, role}` for every study input (empty for synthetic) |
| `generator` | synthetic only: name, seed, games, bootstrap resamples, season label |
| `exporter` | script path and sha256, Python version |

`study.status` is `development-sample` for synthetic data, and one of `development-seasons`,
`retrospective-held-out-evaluation` or `prospective-evaluation` for study data. Test-season results are
retrospective held-out evaluations.

**Bar.** A bar is accepted only with status `retrospective-held-out-evaluation`, over exactly the declared test seasons
`2024-25` then `2025-26`, or with status `prospective-evaluation`, over exactly `2026-27`. `bar.decision` must follow
from the per-season values by the approved rule (`PROPOSED_BAR.md`, `foul_spec.decision_category`): `useful` when both
seasons have skill ≥ 0.02 and a 95% interval entirely below 0; `real_but_below_bar` when both intervals are below 0
but a skill is below 0.02; `unsupported` when neither interval is below 0; otherwise `inconclusive` (the statistical
condition holds in one season only). For 2026-27 the states are `prospectively_confirmed`, `statistical_only` and
`not_confirmed` (`foul_spec.prospective_state`). A stated decision that does not follow is rejected.

**Withheld.** A season whose comparison with the reference is withheld (row-set difference or reference
nonconvergence, spec Section 6) carries `withheld` with its reason and no `delta_logloss` or interval. Any withheld
season makes the decision (or the 2026-27 state) `withheld`, which is not one of the four categories. The page and the
exporter refuse a category or state beside a withheld season, `withheld` when no season is withheld, an empty reason,
and comparison numbers on a withheld row. The page shows "Decision: Withheld" with each season's reason, and
"Withheld" in that season's condition cells, never a number or zero.

**2025-26 coverage.** Wherever 2025-26 appears, the page shows the declared note above the bar, the model table and
the game list: only 60 of the 85 playoff games are archived (cut by date at 2026-05-09, not by outcome; round 2
partial; conference finals (OKC–SAS, CLE–NYK) and Finals (NYK–SAS) missing; 31 archived games included; accepted by
the owner on 2026-12-11).

Game timeline: `schema_version`, `game_id`, `season`, `possessions[]` of `{possession_number, period, clock,
p_model, p_reference, foul}`. Possession numbers strictly increase; periods are integers that never decrease, or
missing on every possession of the game (the runner's predictions carry no period); `clock` is seconds left in the
period (0–720); probabilities are in [0, 1]; and `foul` is 0, 1 or missing (unknown outcome).

Missing values are `null` and render as "Not available"; they are never coerced to zero. Probabilities outside [0, 1],
non-finite numbers, strings in numeric fields and reversed intervals are rejected.

## Chart

x is the possession number (gaps from unselected possessions stay visible); y runs from 0 to the smallest of 10%,
20%, 30%, 40%, 50%, 60%, 80% or 100% that covers every probability in the game. The main model is a solid line, the
context reference a dashed line. Both break at missing probabilities. Recorded fouls are a dot on the model line and a
tick on the baseline; unknown outcomes are not marked. Dashed verticals separate periods; a game without periods (the
runner predictions) shows possession-number ticks instead, and the axis is titled "Possession number". Pointer
movement or the arrow keys (with the chart focused) show one possession's values; the "Every possession" table lists
all of them. A game whose possessions carry no period and clock, or no recorded outcome, leaves those columns out of
the readout and the table, hides the foul key and says "Recorded outcomes are not included in this export" instead
of counting zero fouls. The chart and the forest plots are drawn at the measured width (redrawn on resize), so their
text keeps its size on a phone. A followed `#game=<id>` link scrolls the game explorer into view (instantly under
reduced motion), and choosing a game writes its `#game=` link to the address bar.

## Exporter

```sh
# synthetic development sample (writes nothing but the new directory)
.venv/bin/python scripts/export_predictor_site.py --synthetic --output NEW_DIR [--seed 20261211] [--games 8] [--bundle]

# the verified Stage 5 results bundle and each test season's runner predictions (the documented path)
.venv/bin/python scripts/export_predictor_site.py --results-bundle BUNDLE_DIR \
    --predictions 2024-25=RUN_2024_25/predictions.pkl --predictions 2025-26=RUN_2025_26/predictions.pkl \
    --output NEW_DIR --allow-season 2024-25 --allow-season 2025-26 [--game GAME_ID ...] [--repo CHECKOUT] [--bundle]

# study outputs
.venv/bin/python scripts/export_predictor_site.py --summary SUMMARY.json --possessions POSSESSIONS.csv \
    --output NEW_DIR --allow-season 2024-25 --allow-season 2025-26 [--bundle]
```

**Results bundle.** `--results-bundle` reads only the bundle that
`research/foul_predictors_2026_12_11/stage6/ingest_results.py` writes after verifying every Stage 5 file against the
ledger, receipts and freeze manifest: `SHA256SUMS` must list exactly `results.json` with its sha256, and the directory
may hold nothing else. The bar, the main model and reference metrics, analysis A's drop-group rows, analysis N's
reliability bins and the game list (date and teams from the hash-checked Stage 1 metadata) come from `results.json`.
The per-possession probabilities come from each season's runner `predictions.pkl` (`p_main`, `p_reference`), whose
sha256 must equal the one the bundle records before the file is unpickled. Those predictions carry no period, clock or
recorded outcome, so the timelines carry none and the chart marks no fouls. A season whose scoring
left no predictions (an aborted run; the bundle records none) is exported without games, and its bar row carries the
withheld reason; every season the bundle records predictions for must be given. A season whose reference fit was
withheld has no `p_reference` column (the bundle records `reference_column: null` and the reason), and its timelines
show no reference line. A study bundle must carry its git anchor, re-checked in `--repo` (default: this checkout): the
freeze tag at the bundle's tag commit locally and on origin, the manifest committed at the tag and the ledger committed
on `main` (`research/foul_predictors_2026_12_11/stage6/freeze_anchor.py`). The bar is validated at full precision, so
its recomputed decision never depends on rounding. The models, importance and calibration tables also keep full
precision, so the page rounds them once, at display, and prints the same digits as the paper and the results artifact
(the timelines' probabilities are rounded to 6 decimals). Games are listed by date within each season. Input paths are
recorded relative to the checkout that holds them (for the runner predictions, the main checkout's
`output/foul-study/stage5/<season>/predictions.pkl`). A sample bundle (a synthetic dry run, `meta.sample: true`) is
exported as a synthetic sample: its first test-season slot only, labelled `Sample`, with no bar and no date; its
`generator` names the results bundle as its `source` instead of a seed. The lock check is the same as for study
outputs.

- `foul_guard` is installed before any input is read. Only `--synthetic` runs without it; a study or bundle export
  is refused when `whistle_research.foul_guard` cannot be imported.
- `SUMMARY.json` holds `study`, optional `bar`, `models`, `importance`, `calibration` and `games` in exactly the
  payload shape above; unknown keys are refused. `POSSESSIONS.csv` has the columns `game_id, season,
  possession_number, period, clock, p_model, p_reference, foul`; an empty cell is missing. Every game in the index
  needs exactly one timeline.
- The output directory must not exist. Files are opened exclusively, and JSON is written with `allow_nan=False`.
  `--bundle` also copies the three page files. In the bundled `index.html`, links that leave the bundle (the root
  explorer, the v2 notebook, the favicon, the method documents) become plain text, so every remaining link resolves
  inside the directory; the exporter refuses to write a bundled page that still points outside it.
- Inputs are hashed from the bytes that are parsed. The exporter refuses root `wmi_*.csv`, anything under
  `site-data/`, and `cdnnba_*_games.csv`.

### Outcome lock

Before anything is written, every season label found anywhere in the inputs must:

1. be in `--allow-season` (default: `2021-22` only), and
2. pass `whistle_research.foul_lock.summarize_guard`, imported from this checkout's `src/`. When `foul_lock` does not
   exist in the checkout, the 2022-23 to 2025-26 seasons are always refused, because their lock state cannot be
   established. Any other import error aborts the export.

"Anywhere" means the season fields plus any `YYYY-YY` label in any key or string of the summary and the timelines,
so a protected label hidden in a free-text field or an extra key is refused like any other. The receipt (method,
allowlist, seasons and the lock state) is stored in `lock`. A refusal exits with status 2 and writes nothing. The
synthetic sample reads no outcome; its receipt says so (`method: synthetic`).

### Committed study export

`predictor/data.json` and `predictor/data/games/` were first written on 2026-12-14 UTC (2026-12-13 US Eastern) from
the committed results bundle and the two runner prediction files (`output/foul-study/stage5/<season>/predictions.pkl`
in the main checkout; sha256s `dd2bdb20…6edc9` and `3b262ed6…0f3a9e`, equal to the bundle's records), into a new
scratch directory, then copied into `predictor/` in place of the synthetic sample. After the Stage 6 review fixes
(2026-12-14 UTC: full-precision tables, date order, repository-relative input paths) they were exported again the same
way from the same bundle and predictions; only `data.json` changed (sha256 `826792ff…f1abb`), and every game file is
byte-identical:

```sh
MAIN=<main checkout on main, holding the gitignored frozen models and Stage 2 outputs>
PYTHONPATH=$MAIN/src DYLD_FALLBACK_LIBRARY_PATH=$MAIN/.venv/lib/python3.14/site-packages/sklearn/.dylibs \
  .venv/bin/python -c 'import sys, runpy, whistle_research; sys.argv = ["export_predictor_site.py", *sys.argv[1:]];
runpy.run_path("scripts/export_predictor_site.py", run_name="__main__")' \
  --results-bundle research/foul_predictors_2026_12_11/stage6/results_bundle \
  --predictions 2024-25=$MAIN/output/foul-study/stage5/2024-25/predictions.pkl \
  --predictions 2025-26=$MAIN/output/foul-study/stage5/2025-26/predictions.pkl \
  --allow-season 2024-25 --allow-season 2025-26 --repo . --output NEW_DIR
```

The outcome lock is evaluated by `foul_lock` from the main checkout (`whistle_research` is imported from `$MAIN/src`
before the script runs, so the exporter's `foul_guard` and `foul_lock` are that checkout's frozen modules, byte-equal to
this branch's): phase 2 lifts only where `foul_freeze.verify()` finds every bound file, the gitignored frozen models and
Stage 2 outputs included, and a worktree of this branch holds none of them, so a run with this branch's own `src/`
refuses the test seasons (fail closed, as it should). The export's `lock` receipt records the main checkout's `HEAD`
(`dda8322`) and no locked season. `tests/test_predictor_site.cjs` checks the committed export against the committed
bundle: its sha256, the bar values at full precision, the decision, every game's season, date and teams, the per-season
game and possession counts and the predictions' sha256s.

### Regenerating the synthetic sample fixture

```sh
.venv/bin/python scripts/export_predictor_site.py --synthetic --output predictor-sample-new
rm -r tests/fixtures/predictor_sample && mv predictor-sample-new tests/fixtures/predictor_sample
```

The node test regenerates the sample twice in a temporary directory and fails if the two exports or the fixture
differ. It ignores the `exporter` and `lock` receipts.

The synthetic generator draws possessions with a known foul probability built from the study's eleven feature-group
names. It includes an end-game intentional-foul effect, a short foul-history effect and game-level crew effects. The
"main model" is that probability with noise, and the "reference" sees only clock, team fouls and part of the end-game
effect. Metrics, drop-group deltas (with 2,000 whole-game bootstrap resamples) and reliability bins are computed from
these generated possessions. They show the page working; they say nothing about NBA fouls.

## Tests

`node --test tests/test_predictor_site.cjs` (also run by `scripts/check.py`). It covers:

- missing-value formatting;
- schema rejection (unknown schema or keys, out-of-range probabilities and metrics, a bar
  outside a test or prospective evaluation, a bar over other seasons, a decision that does not follow, a synthetic
  payload with a bar or a real season label, a missing 2025-26 coverage note, an importance group outside the eleven
  main groups);
- timeline rejection;
- the four-way bar rule, the prospective states and `withheld` (any withheld season, even beside an incomplete one),
  on fictitious far-future labels injected as the contract;
- withheld rows: reason required, no comparison numbers, and only `withheld` as the decision; its rendering;
- that the page's contract equals `bar_contract.json`, key for key;
- exact chart, forest and reliability geometry;
- rendering in a fake DOM whose `innerHTML`, `outerHTML` and `insertAdjacentHTML` throw;
- error and empty states, and the coverage note in all three places;
- the synthetic sample fixture's labels and completeness;
- the committed study export against the committed results bundle, and its rendering (decision, coverage note,
  no synthetic badge).

The exporter tests run the script with `.venv/bin/python`, or `PREDICTOR_PYTHON` when set. Without either they
**fail**; `PREDICTOR_SKIP_PYTHON=1` skips them explicitly. They check:

- that the synthetic sample fixture is reproducible;
- that an existing output directory is refused;
- a study export the page accepts, with hashed inputs, and a bundle whose every link resolves inside it;
- refusal of NaN values, unknown keys and a bar on development seasons;
- the exporter's withheld rules and main-group list, called directly (the same cases as the page);
- refusal of seasons outside the allowlist, including a protected label hidden in a free-text field;
- the lock logic, with stub lock modules, so the test needs no git or network.

Test fixtures use the development seasons and `99…` game ids. Protected seasons (2022-23 to 2025-26) appear only as
labels without values; the prospective-bar tests use made-up values for the not-yet-played 2026-27. Withheld retrospective rows carry labels and reasons only.
