# Known bugs

Harness rule 8 (2026-12-22): a bug is **fixed** only with BOTH a test that fails without the fix AND a canary log line that
shows the fixed path running in a real job. Until both exist it stays open, whatever the commit says.

Status values: `open` (not fixed), `fixed-unproven` (code + test, no canary line yet), `fixed` (code + test + canary line).

| ID | Bug | Owner | Status |
|----|-----|-------|--------|
| KB-001 | Job queue had no `qsize()`/`empty()`; idle watchdog and late-clip watcher failed silently | Claude Studio | fixed-unproven |
| KB-002 | `assemble` green but the job stays `running` (no finalization heartbeat) | Claude Studio | fixed-unproven |
| KB-003 | Video QC (Koda ferry) session dies; beats wait on a verdict that never comes | Claude Studio + Koda | open |
| KB-004 | Koda's late stock clips missed (watcher relied on queue size) | Claude Studio | fixed-unproven |
| KB-005 | Work in nested sessions / branches diverged from what ran on main | Claude Studio | fixed-unproven |
| KB-006 | Koda's downloader gets Wikimedia HTTP 429 and reports `error` | Koda | open |

## KB-001 Job queue without qsize()/empty()
- Reproduction: `_StudioQueue(studio).qsize()` -> AttributeError (before 8cd72ec). Callers caught it and returned quietly:
  stall_guard idle watchdog, stock_exchange.watch idle(), pipeline._enqueue.
- Fix: 8cd72ec (main) adds qsize()/empty(); claude/custom-code-rung 7c7819d removes the silent catches (raise/log).
- Test: tests/test_studio_queue_qsize_1221.py, tests/test_rtos_rules_1222.py::test_idle_watchdog_raises_on_a_broken_queue.
- Required proof: canary log line showing the queue note / idle watchdog running without error.

## KB-002 Finalization deadlock
- Reproduction: a post-assembly stage or the upload hangs inside a call that never checks its budget; the job sat `running`
  until the 90-min stall limit, then ended `stopped`, not `failed`.
- Fix: post-stage overrun -> stall stop (7c7819d); stall stop ends `failed` (7c7819d); finalization deadline + watchdog
  process (claude/harness-rules).
- Test: tests/test_harness_1222.py (finalization deadlock, upload timeout).
- Required proof: canary log ends `Finished.` with state `finished`/`done`, and a watchdog log line for the canary.

## KB-003 Video QC session death
- Reproduction: not yet isolated. The QC ferry's verdicts stop arriving; beats wait on `video_qc` pending.
- Fix: none yet. Koda's delivered stock is no longer sent to our QC at all (7c7819d), which removes one source of waits.
- Required proof: a test that kills the QC answer source and asserts the beat moves on with a logged reason, + canary line.

## KB-004 Late stock clips missed
- Reproduction: stock_exchange.watch only spliced Koda's late clips when Studio looked idle, and "idle" came from
  `studio.q.qsize()`; with qsize missing it was never idle.
- Fix: explicit pending count of open Koda asks (claude/harness-rules); late clip re-queued for its beat.
- Test: tests/test_harness_1222.py::test_late_clip_is_requeued.
- Required proof: a canary or job log line `late Koda clip ... re-queued`.

## KB-005 Diverging sessions / branches
- Reproduction: the scheduler was built in a nested session on its own branch while main had KB-001.
- Fix: hooks refuse commits on main and refuse moving main to a commit without a passed canary (claude/harness-rules);
  one window, one branch per task.
- Test: tests/test_harness_1222.py (main guard).
- Required proof: canary record for the merged branch head in `canary_runs/`.

## KB-006 Koda downloader 429 (her side)
- Reproduction: request 20261221_231500_s0_6: her pick was right, her download got HTTP 429 from Wikimedia.
- Fix: hers (User-Agent + backoff). Studio-side self-fetch of `download_url` is a logged to-do.
- Required proof: a delivered result for a Wikimedia pick.
