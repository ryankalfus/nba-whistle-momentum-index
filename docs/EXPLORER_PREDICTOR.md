# Foul-probability explorer (`predictor/`)

A self-contained third page for the foul-predictor study (`docs/FOUL_PREDICTOR_PLAN.html`). It shows the pass bar,
model metrics, drop-group importance, calibration, and a per-game chart of foul probability through the game with the
recorded fouls marked. It is built like `v2/`: plain HTML/CSS/JavaScript, every external string rendered with
`textContent`, and a `validate()` that throws on an unknown schema, an unknown key or an impossible value instead of
showing a fallback. Residual WMI was dropped from the study by the owner on 2026-12-11; the page and the exporter
refuse any `wmi`, `residual` or `residual_wmi` key, as `build_artifact.py` does.

The committed `predictor/data.json` and `predictor/data/games/` are a **synthetic development sample**. They are
produced by a seeded generator that reads no file and no NBA outcome. Its season label is `Sample`, never a real
season, and its games carry no date. The page labels it "Development sample — not results" and marks every game panel
as generated data. A synthetic payload can never carry a bar decision: both the page and the exporter reject one.

## Files

| File | Role |
|---|---|
| `predictor/index.html`, `app.js`, `styles.css` | the page; `app.js` exports its pure helpers through `module.exports` for node tests |
| `predictor/data.json` | explorer payload, schema `foul-predictor-explorer-v2` |
| `predictor/data/games/<game_id>.json` | one possession timeline per game, schema `foul-predictor-game-v1` |
| `research/foul_predictors_2026_12_11/stage6/bar_contract.json` | the decision enum, bar-row fields, declared test and prospective seasons, and the 2025-26 coverage note shared with the results artifact |
| `scripts/export_predictor_site.py` | the only writer of the payload and timelines (synthetic or study inputs) |
| `tests/test_predictor_site.cjs` | `node --test`: schema, text-only rendering, missing values, chart geometry, exporter |

## Serving

Browsers cannot fetch JSON from `file://`. From the repository root run `.venv/bin/python -m http.server 8000` and
open `http://localhost:8000/predictor/`. `#game=<game_id>` in the URL opens that game. The root page's navigation
links to it. The v2 notebook does not link to it yet: a `../predictor/` link would leave the self-contained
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
| `bar` (optional) | `threshold_mcfadden` (must be 0.02), `seasons[]` of `{season, mcfadden, delta_logloss, delta_logloss_ci95: [lo, hi]}`, `decision` |
| `models[]` | `name`, `season`, `skill` (McFadden), `auc`, `pr_auc`, `brier_skill`, `rows` |
| `importance[]` | `group`, `season`, `delta` (dropped − full mean log loss), `lo95`, `hi95`, `lo995`, `hi995` |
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
but a skill is below 0.02; `unsupported` when neither interval is below 0; otherwise `inconclusive`. For 2026-27 the
states are `prospectively_confirmed`, `statistical_only` and `not_confirmed` (`foul_spec.prospective_state`). A stated
decision that does not follow is rejected.

**2025-26 coverage.** Wherever 2025-26 appears, the page shows the declared note above the bar, the model table and
the game list: only 60 of the 85 playoff games are archived (cut by date at 2026-05-09, not by outcome; round 2
partial; conference finals and Finals missing; 31 archived games included; accepted by the owner on 2026-12-11).

Game timeline: `schema_version`, `game_id`, `season`, `possessions[]` of `{possession_number, period, clock,
p_model, p_reference, foul}`. Possession numbers strictly increase, periods never decrease, `clock` is seconds left in
the period (0–720), probabilities are in [0, 1], and `foul` is 0, 1 or missing (unknown outcome).

Missing values are `null` and render as "Not available"; they are never coerced to zero. Probabilities outside [0, 1],
non-finite numbers, strings in numeric fields and reversed intervals are rejected.

## Chart

x is the possession number (gaps from unselected possessions stay visible); y runs from 0 to the smallest of 10%,
20%, 30%, 40%, 50%, 60%, 80% or 100% that covers every probability in the game. The main model is a solid line, the
context reference a dashed line. Both break at missing probabilities. Recorded fouls are a dot on the model line and a
tick on the baseline; unknown outcomes are not marked. Dashed verticals separate periods. Pointer movement or the
arrow keys (with the chart focused) show one possession's values; the "Every possession" table lists all of them.

## Exporter

```sh
# synthetic development sample (writes nothing but the new directory)
.venv/bin/python scripts/export_predictor_site.py --synthetic --output NEW_DIR [--seed 20261211] [--games 8] [--bundle]

# study outputs
.venv/bin/python scripts/export_predictor_site.py --summary SUMMARY.json --possessions POSSESSIONS.csv \
    --output NEW_DIR --allow-season 2024-25 --allow-season 2025-26 [--bundle]
```

- `foul_guard` is installed before any input is read, when this checkout has it.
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

### Regenerating the committed sample

```sh
.venv/bin/python scripts/export_predictor_site.py --synthetic --output predictor-sample-new
rm -r predictor/data predictor/data.json && mv predictor-sample-new/data predictor-sample-new/data.json predictor/
rmdir predictor-sample-new
```

The node test regenerates the sample in a temporary directory and fails if the committed files differ. It ignores the
`exporter` and `lock` receipts.

The synthetic generator draws possessions with a known foul probability built from the study's eleven feature-group
names. It includes an end-game intentional-foul effect, a short foul-history effect and game-level crew effects. The
"main model" is that probability with noise, and the "reference" sees only clock, team fouls and part of the end-game
effect. Metrics, drop-group deltas (with 2,000 whole-game bootstrap resamples) and reliability bins are computed from
these generated possessions. They show the page working; they say nothing about NBA fouls.

## Tests

`node --test tests/test_predictor_site.cjs` (also run by `scripts/check.py`). It covers:

- missing-value formatting;
- schema rejection (unknown schema or keys, out-of-range probabilities and metrics, any residual-WMI key, a bar
  outside a test or prospective evaluation, a bar over other seasons, a decision that does not follow, a synthetic
  payload with a bar or a real season label, a missing 2025-26 coverage note);
- timeline rejection;
- the four-way bar rule and the prospective states, on fictitious far-future labels injected as the contract;
- that the page's contract equals `bar_contract.json`;
- exact chart, forest and reliability geometry;
- rendering in a fake DOM whose `innerHTML`, `outerHTML` and `insertAdjacentHTML` throw;
- error and empty states, and the coverage note in all three places;
- the committed sample's labels and completeness.

The exporter tests run the script with `.venv/bin/python`, or `PREDICTOR_PYTHON` when set. Without either they
**fail**; `PREDICTOR_SKIP_PYTHON=1` skips them explicitly. They check:

- that the committed sample is reproducible;
- that an existing output directory is refused;
- a study export the page accepts, with hashed inputs, and a bundle whose every link resolves inside it;
- refusal of NaN values, unknown keys, residual-WMI keys and a bar on development seasons;
- refusal of seasons outside the allowlist, including a protected label hidden in a free-text field;
- the lock logic, with stub lock modules, so the test needs no git or network.

Test fixtures use the development seasons and `99…` game ids. Protected seasons (2022-23 to 2025-26) appear only as
labels without values; one rendering test uses made-up values for the not-yet-played 2026-27 to exercise the
prospective bar.
