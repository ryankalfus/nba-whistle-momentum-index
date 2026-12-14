#!/bin/zsh
# Stage 5, real scoring (rehearsed as output/foul-study/stage4/rehearsal/strict_synthetic/scripts/score.sh).
# Order (freeze_prep README section 3, DECISIONS 2026-12-13): network/status check; runner 2024-25; push; replay
# 2024-25; commit+push marker; network/status check; runner 2025-26; push; --decide; push; replay 2025-26
# (--prior-receipt, results x2); commit+push marker; status. One checkout (this main checkout) only. Stops at the
# first failure: after a hard kill of a runner, close the season with --abandon, never rescore.
set -u
R=/Users/ryankalfus_1/Downloads/codex-projects/nba-whistle-project
cd $R
PY=$R/.venv/bin/python
export DYLD_FALLBACK_LIBRARY_PATH=$R/.venv/lib/python3.14/site-packages/sklearn/.dylibs
unset PYTHONPATH OMP_THREAD_LIMIT
MAN=research/foul_predictors_2026_12_11/freeze/freeze_manifest.json
ATT=research/foul_predictors_2026_12_11/results/attempts
LEDGER=research/foul_predictors_2026_12_11/results/scoring_ledger.json
RP=research/foul_predictors_2026_12_11/stage5/independent_replay.py
COHORT=output/foul-study/stage1/cohort_v8_r2
META=research/foul_sources_2026_12_11/game_metadata.csv
TG=output/foul-study/stage2/features_v5
S5=output/foul-study/stage5
RO=output/foul-study/replay
L=$R/output/foul-study/stage5_logs
mkdir -p $L
note() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a $L/progress.log; }
step() {
  local name=$1; shift
  note "$name start"
  /usr/bin/time -l -o $L/$name.time "$@" > $L/$name.log 2>&1
  local rc=$?
  note "$name exit=$rc rss=$(awk '/maximum resident set size/ {print $1}' $L/$name.time 2>/dev/null)"
  return $rc
}
precheck() {
  git ls-remote origin refs/heads/main > $L/precheck_$1_lsremote.txt 2>&1 || { note "STOP: origin unreachable before $1"; exit 1; }
  step status_before_$1 $PY -m whistle_research.foul_runner --status || { note "STOP: --status failed before $1"; exit 1; }
}
push_main() {
  git push -q origin HEAD:main || { note "STOP: push failed after $1 (retry the push by hand; do not rescore)"; exit 1; }
  git fetch -q origin
  note "pushed after $1: $(git rev-parse --short HEAD)"
}
commit_marker() {
  git add $ATT/replay-$1.json $LEDGER
  if ! git diff --cached --quiet; then git commit -q -m "operator: replay marker $1"; fi
  push_main "replay $1"
}
test "$(git rev-parse HEAD)" = "$(git rev-parse 'foul-spec-v1-freeze^{commit}')" || { note "STOP: HEAD is not the freeze tag commit"; exit 1; }
test -z "$(git status --porcelain=v1 --untracked-files=all)" || { note "STOP: checkout not clean"; exit 1; }
test ! -e $S5 && test ! -e $RO || { note "STOP: output directories already exist"; exit 1; }
mkdir -p $S5 $RO

precheck runner_2024_25
step runner_2024_25 $PY -m whistle_research.foul_runner --season 2024-25 --manifest $MAN --output $S5/2024-25 || { note "STOP: runner 2024-25 failed"; push_main "runner 2024-25 failure"; exit 1; }
push_main "runner 2024-25"
step replay_2024_25 $PY $RP --split final --season 2024-25 --cohort $COHORT --metadata $META --targets $TG --root . \
  --runner-results $S5/2024-25/primary/result.json --output $RO/2024-25 --workers 8
rc=$?; test -e $ATT/replay-2024-25.json && commit_marker 2024-25; test $rc = 0 || { note "STOP: replay 2024-25 failed"; exit 1; }

precheck runner_2025_26
step runner_2025_26 $PY -m whistle_research.foul_runner --season 2025-26 --manifest $MAN --output $S5/2025-26 || { note "STOP: runner 2025-26 failed"; push_main "runner 2025-26 failure"; exit 1; }
push_main "runner 2025-26"
step decide $PY -m whistle_research.foul_runner --decide --manifest $MAN --output $S5/decision || { note "STOP: decide failed"; exit 1; }
push_main "decide"
step replay_2025_26 $PY $RP --split final --season 2025-26 --cohort $COHORT --metadata $META --targets $TG --root . \
  --prior-receipt $RO/2024-25/replay_receipt.json --runner-results $S5/2025-26/primary/result.json \
  --runner-results $S5/decision/decision.json --output $RO/2025-26 --workers 8
rc=$?; test -e $ATT/replay-2025-26.json && commit_marker 2025-26; test $rc = 0 || { note "STOP: replay 2025-26 failed"; exit 1; }
step status_after $PY -m whistle_research.foul_runner --status
test -z "$(git status --porcelain=v1 --untracked-files=all)" || note "WARNING: checkout not clean after Stage 5"
note "Stage 5 complete"
