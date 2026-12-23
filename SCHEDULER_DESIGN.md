# Pipeline scheduler (W-010): design

Koda's "RTOS-like pipeline scheduler" spec (2026-12-21), built on the shared GPU semaphore (`F:\code\gpu.lock`,
`app/studio/gpu_lock.py`). Branch `claude/pipeline-scheduler-5091bd`. Opt-in: `scheduler_on` (default **false**), so
the live pipeline behaves exactly as today until the owner turns it on.

## What already exists (and is reused, not rewritten)

| Need | Existing piece |
|---|---|
| Machine-wide single GPU writer | `gpu_lock` byte-range lock; the OS frees it when the holder dies |
| Safe checkpoint | `pause_req` -> `debug.Paused` raised by `Debugger.manual()` before every stage and after every beat; never inside a render or a generation |
| Resume with zero redo | `state.json["done"]` stages are skipped; conveyor `state.json` keeps every locked beat; render keeps `build/sec_*.mp4` segments |
| Pend and come back | conveyor `_pend()` parks a beat while Koda works; `come_back()` collects it before assembly |
| Watchdog | `stall_guard.Guard` (log-based: spinning / hung / too long) |
| Crash resume | `Studio._worker` snapshots and retries a crashed stage 3 times |

The scheduler adds the missing parts: priority classes across processes, preemption at those safe points, aging,
soft deadlines, heartbeat watchdog with one retry from checkpoint, admission (GPU single writer + bounded CPU pool +
VRAM check), and a metrics log.

## Pieces

### 1. `studio/scheduler.py`: the kernel (pure Python, injectable clock)
* `Task`: id, base priority (P0..P3), `heavy` (needs the GPU), `vram_gb`, optional soft `deadline`, state
  (`READY / RUNNING / BLOCKED / STALLED / DONE / FAILED`), blocked reason + since, heartbeat, checkpoint, retries.
* Ready order: `(effective priority, deadline or +inf, enqueue time)`: EDF within a priority class.
* **Aging**: P2/P3 effective priority rises one class per `aging_step_s` (default 600 s) of waiting, floored at P1.
  It changes the order of waiting tasks only; **preemption compares base priorities**, so aged work never preempts
  and P0 always does.
* **Admission**: heavy tasks are single-writer (one GPU slot, held through `gpu_lock` for cross-process safety) and are
  admitted only when the VRAM probe reports enough free memory; light (CPU / network) tasks run in parallel up to
  `cpu_slots` (default 3).
* **Preemption**: `should_yield(task)` is true when a ready heavy task (or a want on the cross-process board, below)
  has a strictly higher base priority. The running task checks at its own safe points (`TaskContext.safe_point()`),
  saves its checkpoint, releases the GPU and goes back to READY: no kill, never mid-write.
* **Blocking**: `ctx.block(reason)` marks the task BLOCKED (reason + timestamp), frees its slot, the next ready task is
  dispatched; `deliver(task_id)` makes it READY and it resumes from its checkpoint.
* **Watchdog**: tasks heartbeat (`ctx.heartbeat()`); the dispatcher waits on a condition whose timeout is the earliest
  heartbeat expiry (event-driven, no polling loop). A stale task is marked STALLED, its log tail captured, its slot
  released, and it is retried once from its checkpoint; a second stall is FAILED with a report.
* **Soft deadlines**: a task finishing (or still waiting) past its deadline logs a `deadline_miss`; it is never dropped.
* **Metrics**: JSONL (`scheduler_metrics.jsonl`): per task wait time, preemptions, checkpoint + resume cost, blocked
  reasons/durations, deadline misses; `summary()` gives throughput (tasks/hour, GPU busy share).

### 2. Cross-process priority: the GPU want board (`gpu_lock`)
`gpu.lock.wants.json` beside the lock: each waiting process posts `{pid, prio, desc, t}`
(`post_want` / `clear_want`). Dead pids and entries older than `want_ttl_s` are ignored.
* `acquire(..., prio=N)` does not take a free lock while another live process posts a strictly higher priority want
  (so the preempted holder's release goes to the urgent waiter, not back to whoever polls first).
* `higher_want_elsewhere(prio)` is what a holder's safe point checks.
Calls without `prio` behave exactly as before, so the Video Factory (42078, own repo) keeps working unchanged. The
Factory joins the protocol by posting P2 wants and checking `higher_want_elsewhere(2)` at its own scene boundaries
(a small change in its repo; not done here).

### 3. Studio integration (`pipeline.py`, only when `scheduler_on`)
* Class mapping: Newsroom / `priority: urgent` = P0; editor-owned and hand jobs (the owner waits on them) = P1;
  maintenance (revisits, backups) = P3; the Factory = P2.
* Before every stage (the existing `dbg.manual(st)` safe point) a job that holds the GPU checks
  `higher_want_elsewhere(its prio)`; if so it raises `debug.Paused(kind="preempt")`. `_run` treats that as a context
  switch: GPU released, `status: queued`, a `preempted` record (stage, time) saved, a heartbeat-free want posted, and the
  job re-enqueued; on resume every finished stage / locked beat / rendered segment is reused (existing resume path).
* While a Studio job waits for the GPU it posts its want, so the Factory (once it checks the board) and other Studio
  copies yield to it.

## Status

**Ready to merge** (safe with `scheduler_on` off; the live pipeline is unchanged):
* `studio/scheduler.py` kernel and its tests.
* `gpu_lock` want board: new functions, plus `acquire(prio=, owner=)`. Calls without `prio` (every current caller,
  the Factory's own `interlock.py` copy included) behave exactly as before.
* `pipeline.py` hooks: class/deadline queue order, preemption at stage boundaries and the `preempt` context switch.
  All of them run only when `scheduler_on` is true.

**Part 2 (2026-12-23): Studio runs on the kernel** when `scheduler_on` is true:
* `Studio._make_kernel()` replaces the worker thread. Each job is a kernel task in the exclusive `job` slot (one video at a
  time, as before), with its class, soft deadline and aging. The old per-job body is `_run_one()`, shared by both paths,
  so crash snapshots and the 3-try crash retry are unchanged.
* Preemption: a more urgent job waiting for the slot makes the running job yield before its next stage, even outside a
  GPU stage. The preempted job goes back to READY and resumes with nothing redone.
* Pend and come back: the conveyor's Koda come-back raises `Paused(kind=blocked)` when another job waits. The job is
  saved as `status: blocked` (reason, since) and gives up the slot. A timer checks `conveyor.come_back_ready()` every
  `koda_pend_poll_secs` and makes it ready when a parked beat can be collected. Stop video / Abort / Resume reach a
  blocked job. With nothing else waiting, it still waits in place, as before.
* Watchdog: every job log line, and every GPU-lock wait poll, is a heartbeat. With no line for `scheduler_stale_min`
  (90), the job is STALLED: the log tail goes to `scheduler_stall.txt` and the job stops at its next safe point (a hard
  stop after `stall_kill_minutes`, aimed only at that run). Only after that run has ended does the kernel retry it once
  from where it stopped. A second stall marks it failed, with a revisit flag (`stall_twice`).
* VRAM admission: a GPU stage waits up to `scheduler_vram_wait_s` (120) for `scheduler_vram_min_gb` (6) of free VRAM,
  then goes on anyway.
* API: `GET /api/scheduler` (tasks, metrics summary, GPU lock, want board); `POST /api/jobs/<id>/priority`
  `{priority: urgent|normal|background|maintenance, deadline_min}`. The job page shows "Waiting for koda stock — other
  jobs run meanwhile".
* A copy from this branch runs on port 42050 with `G:\claude_work\start-studio-sched.ps1`. Its settings.json sandboxes
  everything outward: its own jobs dir, no YouTube drop, no Koda asks.

**Not ready / not done:**
* `stall_guard` is not started for the scheduler copy, because it runs only on live 42020. On 42020 with the scheduler on,
  both would watch: stall_guard catches spinning (the same failure over and over), the kernel catches silence.
* The Factory does not read or post on the want board yet (its `interlock.py` is its own copy). Until then a Studio job
  can never preempt a Factory render; it only gets the GPU first when both are waiting.
* The want board's read-modify-write is guarded within one process only. A write lost to a racing process heals on the
  next 10 s refresh.
* `scheduler_on` has not been tried on a live job.

## Not in scope / follow-ups
* Factory-side checks of the want board (separate repo, never merged into Studio).
* Preempting *inside* a stage (between beats of one stage): the beat-level `Debugger.point()` safe point is there, but
  this first step preempts only between stages, which is where a GPU-heavy stage boundary is.
* Turning `scheduler_on` on live: the owner's call after a supervised run.

## Tests (`tests/test_scheduler.py`)
Factory + Studio concurrent on one GPU slot; P0 preempts P2 mid-render at a checkpoint and resumes with no redo of
finished segments; a Koda-stock-blocked beat does not stall other beats; starvation aging; EDF; watchdog retry once
then fail; VRAM admission; bounded CPU pool; cross-process want board; metrics show no throughput loss versus FIFO.
