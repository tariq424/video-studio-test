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
| KB-005 | Work in nested sessions / branches diverged from what ran on main | Claude Studio | fixed |
| KB-006 | Koda's downloader gets Wikimedia HTTP 429 and reports `error` | Koda | open |
| KB-007 | Canary folded to 1 beat (thinning) | Claude Studio | fixed |
| KB-008 | custom_code: model's code inside JSON broke (JSONDecodeError) in a live job | Claude Studio | fixed |
| KB-009 | Short video drop refused: fewer than 3 chapters | Claude Studio | fixed |
| KB-010 | A refused drop keeps `pending_drop`; idle restart waits up to 4 h | Claude Studio | fixed-unproven |
| KB-011 | Come-back held the job 90 min for Koda, silent | Claude Studio | fixed-unproven |
| KB-012 | Watchdog heartbeat reset by Studio's own stall warnings | Claude Studio | fixed-unproven |
| KB-013 | Koda stock query cut to two words ("A vast") | Claude Studio | fixed-unproven |
| KB-014 | custom_code never landed live (photo-shot judge, uncalled draw(), cut-off answers, line cap) | Claude Studio | fixed |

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

## KB-007..KB-010 Found by canary 1 (job 20261222_083733, commit 7c7819d)
- KB-007: log `Stock requests: 1 beat(s) not asked - folded into a neighbour's picture: s0_1 (folded into s0_2)`; the
  conveyor walked 1 beat. Fix: canary_trim marks the section thinned. Test: test_rtos_rules_1222 (thin() drops 0).
- KB-008: log `s0_2: custom_code: failed (15s): code-drawn scene failed (JSONDecodeError: Unterminated string ...)`. Fix: the
  code comes in a fenced block (custom_code.code_from). Test: test_code_from_fenced_block_json_or_bare.
- KB-009: log `main channel: not dropped (Chapters need at least 3 entries starting at 0:00.)`. Fix: clean_chapters.
  Test: test_short_video_chapters_are_left_out.
- KB-010: restart helper looped `waiting for the YouTube drop of 20261222_083733`. Fix: refusal pops pending_drop; a second
  identical refusal fails the job. Test: test_refused_drop_leaves_no_pending_upload.
- Required proof for all four: canary 2 passes (2 beats, s0_2 on custom_code, drop not refused).

## Proof lines (canary 4, job 20261222_123054, merged as 42ea618 on 2026-12-22)
- KB-005: canary record canary_runs/d7d23d1f8c36ddee5de3578205f829613b10143b.json; main 42ea618 is a merge of that head;
  core.hooksPath = .githooks (main_guard refuses plain commits on main).
- KB-007: `[12:39:17] Conveyor: 2 picture beat(s), 0 already locked; ...`
- KB-008, KB-014: `[12:42:31]   s1_0: custom_code: fired (29s): code-drawn scene (new code, 15s): 1280x720 clip, 12.0s ...`
  (canary 3 + 3 live samples before it: 3/3 landed after the d7d23d1 fixes).
- KB-009: canary 2 (job 20261222_094241): `drop 1 long: complete https://www.youtube.com/watch?v=Cd-3VmSkYgM` after the
  32 s video's chapters were left out.
- Still unproven (not exercised by canary 4): KB-001, KB-002, KB-004, KB-010, KB-011 (Koda was not asked: "over Koda's
  image-generation cap"), KB-012, KB-013. Each needs a canary or live job log line showing the path fire.

## KB-011..KB-013 Found by canary 2 (job 20261222_094241)
- KB-011: log `Conveyor: come-back - 1 beat(s) parked ...` at 09:50, next line 11:19. Fix 855f8dc: wait <= koda_pend_wait_min
  (10) with a heartbeat line every 5 min, then the ladder; a late Koda clip is spliced by the late queue.
  Test: test_behind_curtain_1220 (wait bounded, heartbeat).
- KB-012: no watchdog.json / STALLED line in 80 quiet minutes. Fix 855f8dc: heartbeat = last real log line.
  Test: test_harness_1222::test_watchdog_heartbeat_ignores_stall_warnings.
- KB-013: ledger query "A vast". Fix 855f8dc: stock_exchange.compact. Test: test_koda_query_is_not_cut_to_two_words.
