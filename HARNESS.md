# Harness rules and the merge precheck

The harness keeps main working. Each rule names the code that enforces it, and every rule is checked by a test that fails without it.

## Rules

| # | Rule | Enforced by |
|---|------|-------------|
| 1 | main only receives commits that passed the real canary | `scripts/main_guard.py` (git hooks) |
| 2 | the real 2-beat canary is the gate before any merge into main | `scripts/canary.py` |
| 3 | every beat done and assembly green but no log output for N minutes: the job is flipped to failed | `app/studio/stall_guard.py` |
| 4 | a job watchdog in its own process flips orphaned or stalled "running" jobs; a watchdog older than its code is replaced at boot | `scripts/job_watchdog.py`, `app/studio/watchdog_proc.py` |
| 5 | stock is an abstract rung (request a beat, get a file or nothing) | `app/studio/stock_exchange.py` |
| 6 | every log line is timestamped, tracebacks included | `app/studio/pipeline.py` |
| 8 | a bug is fixed only with a test that fails without the fix AND a canary log line that shows the fix ran | `KNOWN_BUGS.md` |
| 9 | the YouTube drop profile exists and works before every job and before every drop try; a "Local State" lost mid-save is restored from Chrome's complete temp copy or the last-good backup | `app/studio/drop_profile.py` (pre-job, after the rung precheck), `app/studio/youtube_main.py` (each drop try), canary check "drop profile verified before the job" |

Rule 9 checks, without reading any cookie value:
- the publisher answers on `publisher_url` (`/health`);
- the profile's "Local State" parses and carries the cookie key (`os_crypt.encrypted_key`);
- `Default/Preferences` parses;
- the cookie store holds an unexpired Google sign-in cookie (checked by name and expiry only).

The job log says `YouTube drop profile: OK ...` or `YouTube drop profile PROBLEM: ...`. A problem never stops the job: its drop retries every 10 minutes and repairs the profile first.

## Merge precheck (every fix and feature, in order)

1. Reproduce the bug in a test that fails on the old code.
2. Make the fix on a branch in its own worktree, never on main.
3. Run the full suite (`tests/`) on the branch. Rerun any failure on its own; a test that also fails alone blocks the merge.
4. Wait until Studio is idle, check the branch out in the serving checkout, and restart with `scripts/restart_when_idle.py`.
5. After the restart:
   - the health check's `watchdog code` passes: the running watchdog started after its code last changed;
   - the job log shows `YouTube drop profile: OK` (rule 9).
6. Smoke job: it finishes, story QC shows 0 off-story shots, and the log has the fix's own line.
7. Canary (`scripts/canary.py run`): passes, including "drop profile verified before the job". This writes `canary_runs/<sha>.json`.
8. Quick test job: it finishes, and its Unlisted drop completes.
9. Fast-forward main to the canary-passed commit and push to origin.
10. Run the health check; every check passes, or a failure is explained.
11. Tell the owner it is ready for another job.
