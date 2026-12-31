# Foul forecast: research code for `foul-predictor-v2`

The specification is `docs/FOUL_FORECAST.md`; the page is `forecast/`. LightGBM comes from `requirements-foul.lock`. The
study's tables and targets are read through `foul_lock` under `foul_guard`. `players.py` and `personal_fouls.py` parse the
raw archives once and store the result through `foul_lock`; `validate_live.py` and `build_replays.py` read finished games
from ESPN's public feed. `harness.py` refuses 2024-25 and 2025-26 unless a script is meant to read them. The development scripts refuse 2026-27. Only the separate
[prospective scorer](prospective/README.md) can run the Section 6 comparison, after v1 is recorded.

| File | What it does |
| --- | --- |
| `harness.py` | Season splits, tables, log loss, skill and paired whole-game intervals |
| `players.py` | The matchup effect: ridge effects of players, teams and officials |
| `event_history.py` | The recoded previous-possession ending, and history features that were tried |
| `personal_fouls.py` | Personal fouls as each game goes on, for lineups the study leaves unknown |
| `learner.py` | The bagged boosters |
| `forecast_model.py` | v2: its inputs, its fit, and possessions as the page sees them |
| `level_drift.py`, `regime.py` | Tried: online corrections; compared: ways to train for ratings that stop before a season |
| `shares.py` | Who commits and who draws a foul, given that one is called |
| `score_test.py`, `scoring/` | The one scoring on 2024-25 and 2025-26, and its result |
| `feed_artifact.py` | Check of the published study's forecasts without the possessions behind the recoded ending |
| `build_directory.py`, `priors.py`, `tree_export.py`, `export_page.py`, `export_record.py` | Write `forecast/data/` |
| `build_replays.py`, `replay.cjs` | Write `forecast/data/replays/` with the page's own reader and engine |
| `check_engine.py`, `situations.py` | Compare the browser engine with the study's table and LightGBM |
| `validate_live.py` | Compare the live-game reader with the study's reconstruction of the same games |
| `recheck_live.py`, `recheck_prefixes.cjs` | [Repeat the comparison from the original 130 archived games and test partial feeds](LIVE_RECHECK_2026-12-31.md) |
| `CONTRACT.md` | The object that describes a possession start |

On macOS, LightGBM needs scikit-learn's OpenMP library on the path:

```bash
export DYLD_FALLBACK_LIBRARY_PATH="$PWD/.venv/lib/python3.14/site-packages/sklearn/.dylibs"
```
