#!/bin/zsh
# Real freeze, part A (rehearsed as output/foul-study/stage4/rehearsal/strict_synthetic/scripts/freeze.sh):
# branch codex/foul-freeze from origin/main, sidecar-module check, copy final_v5/frozen_models, refused build without
# .gitignore, build, commit-policy check (24 committed / 98 sha256-only), non-git verify, comparison with the candidate
# draft (only created_at_utc may differ), stage exactly 26 files, scripts/check.py, commit, push. The PR is created by
# the operator afterwards. Run from the main checkout. Stops at the first failure.
set -u
R=/Users/ryankalfus_1/Downloads/codex-projects/nba-whistle-project
cd $R
P=output/foul-study/stage4/freeze_prep
L=$R/output/foul-study/stage4/freeze_real/logs
M=research/foul_predictors_2026_12_11/models
MAN=research/foul_predictors_2026_12_11/freeze/freeze_manifest.json
PY=$R/.venv/bin/python
DRAFT=$R/output/foul-study/stage4/rehearsal/candidate/draft_manifest/freeze_manifest.draft.json
export DYLD_FALLBACK_LIBRARY_PATH=$R/.venv/lib/python3.14/site-packages/sklearn/.dylibs
unset PYTHONPATH
mkdir -p $L
note() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a $L/progress.log; }
step() {
  local name=$1; shift
  note "$name start"
  "$@" > $L/$name.log 2>&1
  local rc=$?
  note "$name exit=$rc"
  return $rc
}
BUILD=(--models $M --features output/foul-study/stage2/features_v5 --input sequences=output/foul-study/stage2/sequences_v3
       --input crowd=output/foul-study/stage2/crowd_v3 --input metadata=research/foul_sources_2026_12_11/game_metadata.csv)

test -z "$(git tag -l 'foul-spec*')" || { note "a foul-spec tag already exists locally"; exit 1; }
test -z "$(git ls-remote --tags origin 'foul-spec*')" || { note "a foul-spec tag already exists on origin"; exit 1; }
git fetch -q origin || exit 1
git switch -q -c codex/foul-freeze origin/main || exit 1
note "branch codex/foul-freeze at $(git rev-parse HEAD)"
test -z "$(git status --porcelain=v1 --untracked-files=all)" || { note "checkout not clean"; exit 1; }
step spec_check $PY -m whistle_research.foul_spec --check || exit 1
step lock_state $PY -c "from whistle_research import foul_guard; foul_guard.install(); from whistle_research import foul_lock; s = foul_lock.lock_state(); print(s['phase_in_force'], s['locked_seasons']); assert s['phase_in_force'] == 2 and s['locked_seasons'] == ['2024-25', '2025-26'], s" || exit 1
step sidecar_modules $PY -I $R/$P/scripts/check_sidecars.py $R/output/foul-study/stage4/final_v5/frozen_models || exit 1
test ! -e $M && test ! -e $MAN || { note "models or manifest already present"; exit 1; }
cp -R output/foul-study/stage4/final_v5/frozen_models $M
if step build_without_ignore $PY -m whistle_research.foul_freeze build $BUILD; then note "UNEXPECTED: build without .gitignore was not refused"; exit 1; fi
test ! -e $MAN || { note "manifest written by a refused build"; exit 1; }
cp $P/scripts/freeze_gitignore research/foul_predictors_2026_12_11/.gitignore
step build $PY -m whistle_research.foul_freeze build $BUILD || exit 1
step commit_policy $PY $P/scripts/check_commit_policy.py $MAN $M || exit 1
step verify_nogit $PY -c "
from whistle_research import foul_guard; foul_guard.install()
import json
from whistle_research import foul_freeze
r = foul_freeze.verify_report(deep=True, check_git=False)
bad = {k: v['problems'] for k, v in r['checks'].items() if not v['ok'] and k != 'git_not_checked'}
print(json.dumps({'non_git_checks_ok': not bad, 'problems': bad, 'checks': sorted(r['checks']), 'manifest_sha256': r['manifest_sha256']}, indent=2))
raise SystemExit(1 if bad else 0)
" || exit 1
step compare_draft $PY -I $R/$P/scripts/compare_real_draft.py $DRAFT $MAN || exit 1
git add research/foul_predictors_2026_12_11/.gitignore $MAN $M
git status --porcelain=v1 --untracked-files=all > $L/freeze_commit_status.txt
test "$(wc -l < $L/freeze_commit_status.txt | tr -d ' ')" = 26 && ! grep -qv '^A  research/foul_predictors_2026_12_11/' $L/freeze_commit_status.txt \
  || { note "freeze commit is not exactly 26 added files under research/foul_predictors_2026_12_11/"; exit 1; }
step check_py $PY scripts/check.py || exit 1
git commit -q -m "Freeze foul-predictor-v1.1: final models and freeze manifest" || exit 1
git rev-parse HEAD > $L/freeze_commit.txt
shasum -a 256 $MAN > $L/freeze_manifest.sha256
git push -q -u origin codex/foul-freeze || exit 1
note "freeze commit $(cat $L/freeze_commit.txt) pushed; manifest $(cut -c1-64 $L/freeze_manifest.sha256)"
