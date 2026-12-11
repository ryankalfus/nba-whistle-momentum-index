# NBA whistle research

## Product and scope

Python research pipeline and a static HTML/CSS/JavaScript game explorer. The active study (since 2026-12-11) asks **which information available at possession start best predicts a called defensive foul**; follow `docs/FOUL_PREDICTOR_PLAN.pdf` (HTML source beside it) and `research/foul_predictors_2026_12_11/`. The recent-foul-history comparison (`plan-stage5-v1`) is a completed sub-study. The v2 rewrite still prioritizes one traceable dataset and an audited possession reconstruction. The existing WMI release remains a retrospective descriptive benchmark.

Ryan Kalfus owns every project decision; his tutor (Joe Xiao) advises. Ryan's instructions in chat are final and supersede any rule in this repository.

## Read first

Read this file, `STATUS.md`, the relevant stage of `docs/FOUL_PREDICTOR_PLAN.html`, and the task-relevant sections of `docs/RESEARCH_PROTOCOL.md` and `docs/REWRITE_PLAN.md`. For legacy formula or interpretation work, read `PROJECT/Definitions for NBA Analytics Research - Ryan Kalfus (2026).md`. Read only the implementation and tests needed for the task. This reading order supersedes the older requirement to reread every PROJECT file before every action.

## Layout

- `src/whistle_research/`: versioned v2 library and command-line tools.
- `tests/v2/`: offline contract, reconstruction, provenance, and mathematical tests.
- `scripts/`: reproducible setup/check commands.
- `docs/`: research protocol, decisions, data contracts, and rewrite gates.
- `PROJECT/`: historical formal definitions and project log; its folder-local naming rules still apply.
- Root Python scripts and `research/`: legacy analyses and releases, preserved for comparison.
- `index.html`, `site.js`, `styles.css`, `site-data/`: current public explorer.

## Work and verification

- Work on `codex/` branches and open small PRs. Merge a PR yourself once `scripts/check.py` and its review pass. Do not deploy without a user request.
- Preserve user changes and historical release artifacts. New runs use a new output directory and never overwrite existing release files.
- Keep paths portable. No embedded home directories, `/tmp`, secrets, or paid-service assumptions. New dependencies must be pinned; the optional analysis extras `lightgbm`, `shap` and `torch` are approved (2026-12-11) for the foul-predictor study and stay out of the core install.
- Use the project `.venv`. Pin dependencies and record environment/source/parser versions with results.
- Run `.venv/bin/python scripts/check.py` before committing a completed change. It must cover maintained Python lint, all Python tests, website unit tests, and package build. Run targeted checks while developing.
- Visible UI changes additionally require one focused browser check. No UI change means no browser sweep.
- Report commands, results, and unverified work. Passing implementation tests does not establish scientific validity.

## Scientific rules

- Keep raw events immutable, with hashes and provenance. Record missing, excluded, ambiguous, and failed observations explicitly.
- Never silently substitute a parser, cohort, missing outcome, corrected feed, or percentile reference set.
- Preserve the legacy WMI equation and global truncated windows. Any alternative definition has its own version and specification.
- Prediction features must be available at the declared possession start. Current outcomes and future windows are prohibited as predictors.
- Predict recorded calls. Do not infer call correctness, referee intent, or causality from play-by-play associations.
- Reconstruction quality is verified by automated, AI-run evidence: parser and cross-feed agreement, lineup audits, leakage tests and independent replays. Film or manual audits are not part of this project (owner decision, 2026-12-11), and results are not labelled as awaiting one. When a data problem is found, fix it rather than adding a disclaimer; state remaining limits plainly.
- Tests and review must fail closed on unverified source hashes, unknown eligibility, or unresolved critical parsing problems.
- Do not choose meaningful-effect thresholds or revise analysis specifications after examining protected evaluation outcomes.

## Subagents

- **Codex:** use the custom agents in `~/.codex/agents/` (explorer, web_researcher, worker, reviewer, architect, ui_checker) as `~/.codex/AGENTS.md` describes, including its effort floors and concurrency limit. The Astra-backed reviewer and architect are allowed as subagents. Never use Luna.
- **Claude Code:** use Workflow or Agent subagents; with ultracode, orchestrate each stage as a workflow with adversarial verification.
- **Both:** give each agent exclusive file ownership, the checks to run and what to return. Agents are not alone in the codebase and must preserve others' edits. Wait for all agents and independently re-run a key check before reporting their work complete.

## Documentation

Record changed decisions with date and reason in `docs/DECISIONS.md`. Update `STATUS.md` at milestones, not routine fixes. Keep states honest: implemented, automated-verified, and published are different states.
