# Stage 6: from the one-time scoring to the paper, the artifact and the explorer

No test season has been scored. Nothing here holds a 2024-25 or 2025-26 result; the paper's generated blocks hold
placeholders until the real Stage 5 outputs exist.

| File | Role |
|---|---|
| `ingest_results.py` | Verifies the Stage 5 output tree against the ledger, receipts and freeze manifest and writes ONE results bundle; fills the paper's generated blocks (`render-paper`). |
| `bar_contract.json` | Decision enum, withheld state, bar parameters, declared seasons, groups, subsets and the 2025-26 coverage note, shared by the artifact, the explorer and the ingest (`tests/v2/test_foul_artifact.py` checks it against `foul_spec`). |
| `artifact/` | The private results page (`build_artifact.py --bundle`). |

## Ingest (`foul-results-ingest-v1`)

```sh
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/ingest_results.py ingest \
    --ledger research/foul_predictors_2026_12_11/results/scoring_ledger.json \
    --manifest research/foul_predictors_2026_12_11/freeze/freeze_manifest.json \
    --season 2024-25=<runner output> --season 2025-26=<runner output> \
    --decision <foul_runner --decide output> \
    --replay 2024-25=<replay output> --replay 2025-26=<replay output> \
    --metadata research/foul_sources_2026_12_11/game_metadata.csv \
    --output <new bundle directory>
ingest_results.py verify <bundle directory>
ingest_results.py render-paper --bundle <bundle directory> --in-place      # after the real run only
ingest_results.py render-paper --check                                    # placeholders are current
```

**Inputs** (all paths on the command line; nothing is guessed): the committed results ledger
(`foul-scoring-ledger-v1`), the freeze manifest, each test season's runner output directory (`receipt.json`,
`predictions.pkl`, `predictions.json`, `primary/`, `secondary_metrics/`, `analysis_A/` … `analysis_O/`, and `error.txt`
for a failed step), the `--decide` output directory (`decision.json`), each season's replay output directory
(`replay_receipt.json`, optionally `replay_features.pkl`), and the Stage 1 `game_metadata.csv` (outcome-free; dates
and teams for the explorer). A replay that could not run is declared with `--replay-missing SEASON=REASON`.

**Hash checks (fail closed, nothing written on any failure).**

1. Freeze manifest: study `foul-predictor-v1`, tag `foul-spec-v1-freeze`, the declared seasons, a sha256 for the replay
   script; its `spec.spec_sha256` equals the hash line of `docs/FOUL_PREDICTOR_SPEC.md` in this checkout.
2. Ledger: every entry carries the manifest's sha256, one tag commit and that spec hash; per test season exactly one
   `scoring_started` and one `scoring_completed` (same attempt, final mode); `invalid` refuses, `aborted` withholds the
   season; exactly one `decision_recorded`.
3. Runner directory: `receipt.json` hashes to the ledger's `receipt_sha256` and names the same season, attempt,
   status, mode, runner version, freeze and `output_files`; no integrity problems; the directory holds exactly the
   recorded files, each with its recorded sha256; `predictions.json` names the recorded `predictions.pkl` sha256; every
   step marked `ok`/`withheld` has its `result.json`.
4. Decision: `decision.json` (the only file of its directory) hashes to the ledger's `decision_sha256` under the same
   freeze; its category equals `decision_category` recomputed from the two verified primary results.
5. Replay: a final-split `foul-replay-v1` receipt of exactly its season; `module_sha256["replay.py"]` and
   `final_preconditions.script_sha256` equal the manifest's sha256 for the replay script; same manifest and tag commit;
   every runner result it compared with has a sha256 the ledger records; the 2025-26 receipt's `prior_receipt` is the
   verified 2024-25 receipt; `replay_features.pkl`, if present, has the recorded sha256; its own per-season verdict
   equals the declared criterion recomputed from the verified numbers (same decision, |Δ McFadden| ≤ 0.002, interval
   endpoints within 0.0005, float slack 1e-12).
6. Metadata: hashes to the manifest's `inputs.metadata` entry.

**Bundle.** A new directory with `results.json` and `SHA256SUMS` (one line: the sha256 of `results.json`).
`results.json` is the results artifact's schema `foul-predictor-results-v1` (bar, model, A–P sections, provenance;
see `artifact/README.md`) plus a `bundle` block (`foul-results-bundle-v1`): the declared seasons, the verified freeze,
the ledger and decision sha256s, the scoring status of every step, the paper's extras (log losses, conditions, end-game
and rest-of-game bar values, reference PR AUC and Brier skill), the recomputed replay agreement, each season's
predictions record (`predictions.pkl` sha256, rows, games, `p_main`/`p_reference`), the game list, the subset rows the
runner reported as unavailable, the checks that passed, and every input with its role, path (relative to its input
directory), sha256, size and the record its expected hash came from. The output is deterministic (no timestamps of
its own).

**Consumers.** `render-paper` (the paper's Section 6 blocks), `artifact/build_artifact.py --bundle` and
`scripts/export_predictor_site.py --results-bundle` (plus each season's runner `predictions.pkl`, checked against the
bundle's sha256 before it is unpickled) each re-check `SHA256SUMS` and read nothing else.

**Synthetic dry runs.** `--synthetic` (a synthetic Stage 5 layout only) replaces every season label by `Test A`,
`Test B` and `Training season N`, marks the results as a sample and reads no metadata. `render-paper` refuses to write
a sample bundle into the paper (`--in-place`, `--check`); use `--output` with a scratch path. The tests seal
`tests/v2/fixtures/foul_stage5_synthetic.json` (synthetic runner results with fictitious far-future seasons) into a
layout with consistent hashes (`tests/v2/foul_results_fixture.py`).
