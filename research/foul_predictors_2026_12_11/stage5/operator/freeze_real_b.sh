#!/bin/zsh
# Real freeze, part B (after the freeze PR's CI passed and it was merged with a merge commit): the merged tree must
# equal the freeze commit; fast-forward main; annotated tag foul-spec-v1-freeze on origin/main; push the tag
# (irreversible); verify --deep; runner --status. Run from the main checkout. Stops at the first failure.
set -u
R=/Users/ryankalfus_1/Downloads/codex-projects/nba-whistle-project
cd $R
L=$R/output/foul-study/stage4/freeze_real/logs
MAN=research/foul_predictors_2026_12_11/freeze/freeze_manifest.json
PY=$R/.venv/bin/python
export DYLD_FALLBACK_LIBRARY_PATH=$R/.venv/lib/python3.14/site-packages/sklearn/.dylibs
unset PYTHONPATH
note() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a $L/progress.log; }
step() {
  local name=$1; shift
  note "$name start"
  "$@" > $L/$name.log 2>&1
  local rc=$?
  note "$name exit=$rc"
  return $rc
}
FREEZE_COMMIT=$(cat $L/freeze_commit.txt)
git fetch -q origin || exit 1
git diff --quiet $FREEZE_COMMIT origin/main || { note "STOP: origin/main differs from the freeze commit; do not tag"; exit 1; }
git switch -q main && git merge -q --ff-only origin/main || exit 1
test -z "$(git status --porcelain=v1 --untracked-files=all)" || { note "main checkout not clean"; exit 1; }
test "$(shasum -a 256 $MAN | cut -c1-64)" = "$(cut -c1-64 $L/freeze_manifest.sha256)" || { note "manifest changed"; exit 1; }
test -z "$(git tag -l 'foul-spec*')" && test -z "$(git ls-remote --tags origin 'foul-spec*')" || { note "a freeze tag already exists"; exit 1; }
git tag -a foul-spec-v1-freeze -m "foul-predictor freeze: manifest $(cut -c1-64 $L/freeze_manifest.sha256)" origin/main || exit 1
git push -q origin refs/tags/foul-spec-v1-freeze || exit 1
note "tag foul-spec-v1-freeze -> $(git rev-parse 'foul-spec-v1-freeze^{commit}') pushed"
git ls-remote --tags origin 'foul-spec*' > $L/remote_tag.txt
step verify_deep $PY -m whistle_research.foul_freeze verify --deep || exit 1
step runner_status $PY -m whistle_research.foul_runner --status || exit 1
note "freeze complete"
