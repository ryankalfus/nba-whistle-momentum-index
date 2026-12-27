# Stage 6: from the one-time scoring to the paper, the artifact and the explorer

Stage 5 is done (2026-12-13): each test season was scored once under the freeze `foul-spec-v1-freeze` (`2fd449d`),
the decision is *real but below the bar* and the independent replay reproduced both seasons. The real results bundle
is committed here as `results_bundle/` (`results.json` sha256
`a34d209b55699e56df62d30b865eb365c3894e300ce6521c3ba10daa74e4bb14`), and the paper's Section 6 blocks are rendered from
it.

| File | Role |
|---|---|
| `ingest_results.py` | Verifies the Stage 5 output tree against the ledger, receipts and freeze manifest and writes ONE results bundle; fills the paper's generated blocks (`render-paper`). |
| `freeze_anchor.py` | The git anchor of a study bundle: the freeze tag (local and origin), the manifest committed at the tag and the ledger committed on `main`; used by the ingest and re-checked by every consumer. |
| `bar_contract.json` | Decision enum, withheld state, bar parameters, declared seasons, groups, subsets and the 2025-26 coverage note, shared by the artifact, the explorer and the ingest (`tests/v2/test_foul_artifact.py` checks it against `foul_spec`). |
| `artifact/` | The private results page (`build_artifact.py --bundle`). |
| `results_bundle/` | The real results bundle (`results.json`, `SHA256SUMS`), written by the ingest below on 2026-12-13. |

## Ingest (`foul-results-ingest-v1`)

```sh
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/ingest_results.py ingest \
    --ledger research/foul_predictors_2026_12_11/results/scoring_ledger.json \
    --manifest research/foul_predictors_2026_12_11/freeze/freeze_manifest.json \
    --season 2024-25=<runner output> --season 2025-26=<runner output> \
    --decision <foul_runner --decide output> \
    --replay 2024-25=<replay output> --replay 2025-26=<replay output> \
    --metadata research/foul_sources_2026_12_11/game_metadata.csv \
    --output research/foul_predictors_2026_12_11/stage6/results_bundle \
    [--repo <checkout>] [--ledger-ref refs/remotes/origin/main]
ingest_results.py verify <bundle directory> [--repo <checkout>] [--skip-anchor REASON]
ingest_results.py render-paper --bundle research/foul_predictors_2026_12_11/stage6/results_bundle --in-place
ingest_results.py render-paper --check [--skip-anchor REASON]   # blocks current: placeholders, or the bundle the paper names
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
7. Git anchor (study bundles; `freeze_anchor.py`, in `--repo`): the freeze tag resolves to the ledger's tag commit
   locally and on origin; the manifest given is byte for byte the manifest committed at the tag; the ledger given is
   byte for byte the ledger committed at `--ledger-ref` (default `refs/remotes/origin/main`), a commit reachable from
   `refs/remotes/origin/main`. A rehearsal or scratch-clone layout under a draft manifest is refused. Run last, so a
   content problem is reported as such.

The declared training and tuning seasons are `foul_spec`'s constants (`TRAINING_SEASONS`, `TUNING_EVAL_SEASON`),
never the manifest's own values, so check 1 compares the manifest with the declaration.

**Failed, withheld and aborted steps.** A runner step that failed (`error.txt`), was withheld (`{"withheld": true,
"reason": ...}`) or belongs to an aborted scoring is never dropped: its reason is recorded per section and season.
`meta.withheld_seasons` {section: {season: reason}} lets the artifact show the other season's values with the
reason; `meta.withheld_sections` withholds a section that has nothing else to show; `bundle.withheld` holds every
reason for the paper, whose blocks print them under their tables and mark the season's cells or rows "withheld".

**Replay agreement.** *reproduced* (every season within the criterion and the replay's decision equal to the
runner's), *not reproduced* (a compared season or a computed decision differs), *incomplete* (nothing compared
differs, but a season was declared with `--replay-missing` or no replay decision was computed; the decision needs
both seasons' replays) or *not run* (no season replayed). The paper reports the declared one replay per season
(spec 10P) as not met for a season that was not replayed.

**Bundle.** A new directory with `results.json` and `SHA256SUMS` (one line: the sha256 of `results.json`).
`results.json` is the results artifact's schema `foul-predictor-results-v1` (bar, model, A–P sections, provenance;
see `artifact/README.md`) plus a `bundle` block (`foul-results-bundle-v1`): the declared seasons, the verified freeze,
the ledger and decision sha256s, the git anchor, the scoring status and error of every step, every withheld or failed
step's reason, the paper's extras (log losses, conditions, end-game
and rest-of-game bar values, reference PR AUC and Brier skill), the recomputed replay agreement, each season's
predictions record (`predictions.pkl` sha256, rows, games, `p_main`/`p_reference`), the game list, the subset rows the
runner reported as unavailable, the checks that passed, and every input with its role, path (relative to its input
directory), sha256, size and the record its expected hash came from. The output is deterministic (no timestamps of
its own).

**Consumers.** `render-paper` (the paper's Section 6 blocks), `artifact/build_artifact.py --bundle` and
`scripts/export_predictor_site.py --results-bundle` (the explorer's exporter, which comes with the explorer in PR #34,
branch `codex/foul-stage6-writeup`; plus each season's runner `predictions.pkl`, checked against the bundle's
sha256 before it is unpickled) each re-check `SHA256SUMS` and, for a study bundle, the git anchor
(`freeze_anchor.verify`, in `--repo`), and read nothing else. `render-paper --in-place` needs the bundle inside this
repository: it is committed with the paper, and every block names its path and `results.json` sha256.
`render-paper --check` and `tests/v2/test_foul_results_ingest.py` re-render the blocks from the bundle the paper
names (placeholders while it names none), so the results commit keeps the test unchanged. `verify` and
`render-paper --check` also re-check the git anchor of a study bundle (since the 2026-12-14 UTC review fix C5); an
explicit `--skip-anchor REASON`, printed, is the only opt-out (for a clone without the freeze tag). The offline tests
call `expected_paper`, which does not check the anchor.

**Synthetic dry runs.** `--synthetic` (a synthetic Stage 5 layout only) replaces every season label by `Test A`,
`Test B` and `Training season N`, marks the results as a sample and reads no metadata. `render-paper` refuses to write
a sample bundle into the paper (`--in-place`, `--check`); use `--output` with a scratch path. The tests seal
`tests/v2/fixtures/foul_stage5_synthetic.json` (synthetic runner results with fictitious far-future seasons) into a
layout with consistent hashes (`tests/v2/foul_results_fixture.py`).

## The real ingest (2026-12-13)

Run from a worktree of this repository with `origin/main` at `dda8322` (the ledger's commit) fetched, the Stage 5
outputs in the main checkout's ignored `output/foul-study/`:

```sh
O=<main checkout>/output/foul-study
PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage6/ingest_results.py ingest \
    --ledger research/foul_predictors_2026_12_11/results/scoring_ledger.json \
    --manifest research/foul_predictors_2026_12_11/freeze/freeze_manifest.json \
    --season 2024-25=$O/stage5/2024-25 --season 2025-26=$O/stage5/2025-26 --decision $O/stage5/decision \
    --replay 2024-25=$O/replay/2024-25 --replay 2025-26=$O/replay/2025-26 \
    --metadata research/foul_sources_2026_12_11/game_metadata.csv \
    --output research/foul_predictors_2026_12_11/stage6/results_bundle --repo .
```

It verified 47 inputs and passed all eight check groups (`bundle.checks`), the git anchor included (tag at `2fd449d`
locally and on origin, the manifest equal to the tag's, the ledger equal to `origin/main`'s at `dda8322`). No step was
failed, withheld or aborted; the replay agreement is *reproduced*. `ingest_results.py verify` and
`render-paper --check` pass on the committed bundle. The ingest code was not changed for this run; the bundle records
the script that made it (`ingest_script_sha256` `f3cb5539…`). Later changes (2026-12-14 UTC review fixes) touch only the
paper renderer's number format, the `verify`/`--check` anchor re-check and documentation, not the bundle-building code,
so the committed bundle stands without a new ingest.

## Read-only prediction audit (2026-12-27)

From the repository root with the study environment and original operator files, run

```sh
PYTHONPATH=src nice -n 18 .venv/bin/python -m research.foul_predictors_2026_12_11.stage6.audit_predictions
```

This needs the local and origin freeze tag, the committed ledger and manifest, the Stage 1 metadata and cohort
ledger, the complete Stage 2 `features_v5` tree, the pinned tuning preview and its
`output/foul-study/stage4/tune_trees/tune/tune_predictions.pkl`, the five network files
`output/foul-study/stage4/tune_seq/<network>/tuning_predictions.pkl`, the frozen `models/tuning_predictions.pkl`,
`models/threshold.json` and
`models/oof_predictions.pkl`, and both seasons' original runner, replay and decision directories under
`output/foul-study`. A source-only checkout lacks private inputs. The audit stops on a missing input or
hash mismatch. Never recreate a missing file by repeating Stage 5.

It checks the identity and eligibility of games, the time split, the exact possession keys, within-game
lags and missing values, training folds, the F1 threshold, tuning and test calibration equations, bins and
confusion matrices. It recomputes tuning Tables 11c and 11d, the paired primary loss comparisons, A and B (including the within-season
Holm correction for A), family metrics and contrasts, foul-type scores, J(iv), the L addition and M point skills.
It prints aggregates and raises on disagreement. No training, scoring run, prospective-season read or write to
the archive is involved. These checks cannot certify the live timing of the archived feed. See the
[paper audit](../../../docs/paper/AUDIT_2026-12-27.md) for scope, changed passages and the separate checks.
