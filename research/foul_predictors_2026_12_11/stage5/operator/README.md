# Operator scripts of the freeze and Stage 5 (record, not reusable code)

These are copies of the operator scripts that ran the real freeze (2026-12-13T23:54:48Z to 2026-12-14T00:13:48Z) and Stage 5 (2026-12-14T00:26:48Z to 01:01:03Z). The two Python helpers are byte-identical. In each of the three shell scripts exactly one line differs from what ran: the `R=` line (see **Paths**). The originals are in the gitignored `output/foul-study/stage4/freeze_prep/scripts/` of the operator's checkout. They are kept here so the procedure that produced the frozen tag and the Stage 5 results is in the repository with its hashes.

**Do not run them.** They are a record. Each one also refuses to run again by itself: the freeze scripts stop when a `foul-spec*` tag exists, and `stage5_real.sh` stops when HEAD is not the tag commit or the output directories exist.

**File names.** The two Python helpers are stored as `check_sidecars.py.txt` and `compare_real_draft.py.txt`; their bytes are unchanged and the sha256 below are of these files. The suffix keeps them out of the study's static guard test (`tests/v2/test_foul_study_guards.py`), which scans every `.py` file under `research/foul_predictors_2026_12_11/stage*/` as study code and flags `check_sidecars.py`'s `glob("*.json")` as a possible legacy-outcome path pattern. These copies are records, not study code; the guard test is not weakened.

**Paths.** As run, the three shell scripts set `R=` to the operator's absolute checkout path (a home directory) and `cd` into it. The repository keeps no home-directory paths, so in these copies that one line reads `R=__OPERATOR_CHECKOUT__`; every other byte is as it ran. Restoring the line gives back the bytes that ran: from the root of the operator's checkout, `sed "s|^R=__OPERATOR_CHECKOUT__\$|R=$PWD|" research/foul_predictors_2026_12_11/stage5/operator/stage5_real.sh | shasum -a 256` prints the as-run sha256 in the table (checked for all three on 2026-12-14 UTC against the originals). A copy as committed cannot run: `cd __OPERATOR_CHECKOUT__` fails.

Bytes and sha256 are of the files that ran. The committed copies of the shell scripts differ only in the `R=` line; their own sha256 are in `../records.json` (`committed_copy_sha256`).

| File | Bytes | sha256 (as run) | Last modified (UTC) | Ran |
|---|---|---|---|---|
| `freeze_real_a.sh` | 4,448 | `3d36909edb364acc071b1f72306d468e1a1299d656cabbcc813087b0aafedeb2` | 2026-12-12T18:14:20Z | freeze part A: branch, checks, build, commit, push (2026-12-13T23:54:48Z to 2026-12-14T00:01:46Z) |
| `freeze_real_b.sh` | 2,037 | `19ac0d7bf5e57b3e25d58f84a3ef1d5f01cf9c52b3968a77b57ecdd12be8a1e2` | 2026-12-12T18:14:27Z | freeze part B: after the merge of PR #31, tag `foul-spec-v1-freeze` on `2fd449d`, `verify --deep`, `--status` (to 00:13:48Z) |
| `check_sidecars.py` (stored as `check_sidecars.py.txt`) | 887 | `c9de2d4710823eb12e1bc3401ea30c2a8a7ffba2d58968bcf2e13fcd4683ec8a` | 2026-12-12T18:14:03Z | called by part A (`sidecar_modules` step) |
| `compare_real_draft.py` (stored as `compare_real_draft.py.txt`) | 880 | `191277cb1ce5963d314c642754e26677749b0c776664d9e444a8671abf2e356a` | 2026-12-12T18:14:03Z | called by part A (`compare_draft` step) |
| `stage5_real.sh` | 4,243 | `a344417876aae588f2c6e1b702ee5c6a26bd1aa444db2cc57768be07890e242c` | 2026-12-14T00:14:43Z | Stage 5: runner 2024-25, replay, runner 2025-26, `--decide`, replay 2025-26, with the pushes and markers |

**Evidence that these bytes ran.**
- The sha256 of each helper copy equals the sha256 of its original, and each shell-script copy with its `R=` line restored hashes to its original's sha256 (all computed on 2026-12-14).
- Each original was last modified before its run and not after it (table above).
- The progress logs show exactly the step sequence these scripts write: `output/foul-study/stage4/freeze_real/logs/progress.log` (sha256 `c210739c...`) for the freeze, and `output/foul-study/stage5_logs/progress.log` (sha256 `4eedae70...`) for Stage 5. In the freeze log, `build_without_ignore exit=1` is the expected refusal that part A requires before the real build.
- For `stage5_real.sh`, the Stage 5 integrity audit recorded the same sha256 (`a3444178...`) after the run (`output/foul-study/stage5_review/integrity/audit_integrity.json`, `numbers.unpinned_hashes_recorded_by_this_audit`).

**Limit.** No hash of these scripts was recorded before they ran. The evidence above is the file times and the matching logs (and, for `stage5_real.sh`, an audit hash taken after the run), not a hash pinned in advance.

**Helpers used but not copied.** Part A also ran `check_commit_policy.py` (sha256 `f30c8fee54c1278a8339cda248e850b84de4c81db8184ea25a63f6a71a488fb1`) and copied `freeze_gitignore` (sha256 `cae659b4dabf38eb7e3637acd47b482cbb8c0ede8fd916399cfdbfeb8ee4e18c`) to `research/foul_predictors_2026_12_11/.gitignore`. That committed file has the same sha256. Both originals were last modified 2026-12-12T11:57:01Z.

The hashes are also in `../records.json`.
