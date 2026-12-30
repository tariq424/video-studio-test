"""Dot's spec C4 (2026-12-30): the conveyor walk had no per-job breaker. Replay of job 20261229_013352's own sequence: STAGE
fired, then timed out twice (03:09, 03:15) and was tried 14 more times (one more timeout at 03:48); makers_late timed out at
03:31, 03:43 and again at 04:19 (264 s). Two timeouts since the last success now switch the rung off for the job."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import conveyor  # noqa: E402

TO = "timed out after 120 s (its processes were stopped)"


def test_two_timeouts_since_the_last_success_switch_a_rung_off(tmp_path):
    job = tmp_path / "j1"; lines = []
    assert conveyor.tb_record(job, "stage", True, "fired", lines.append) is None
    assert conveyor.tb_record(job, "stage", False, TO, lines.append) is None
    assert conveyor.tb_record(job, "stage", False, "STAGE scene rejected: mostly text", lines.append) is None   # not a timeout
    assert conveyor.tb_record(job, "stage", False, TO, lines.append)
    assert conveyor.tb_off(job, "stage") and "RUNG OFF (conveyor): stage" in lines[-1]
    assert not conveyor.tb_off(tmp_path / "other_job", "stage"), "per job"


def test_a_success_resets_the_streak_and_exempt_rungs_never_switch_off(tmp_path):
    job = tmp_path / "j2"
    conveyor.tb_record(job, "makers_late", False, TO, print); conveyor.tb_record(job, "makers_late", True, "", print)
    conveyor.tb_record(job, "makers_late", False, TO, print)
    assert not conveyor.tb_off(job, "makers_late")
    for _ in range(5): conveyor.tb_record(job, "stock", False, TO, print)
    assert not conveyor.tb_off(job, "stock")


def test_replay_of_the_mo_gawdat_walk():
    log = Path(r"F:/videos_test/jobs/20261229_013352/log.txt")
    if not log.is_file(): pytest.skip("no saved job log here")
    tries = re.findall(r"^\[([\d:]+)\]   (s\d+_\d+): ([a-z_]+): (fired|failed) \((\d+)s\): (.*)$", log.read_text(encoding="utf-8", errors="replace"), re.M)
    job = "replay"; conveyor._TB.pop(job, None); saved = 0; skipped = []
    for t, bid, rung, res, secs, why in tries:
        if conveyor.tb_off(job, rung):
            saved += int(secs); skipped.append((t, rung, res)); continue
        conveyor.tb_record(job, rung, res == "fired", why, lambda m: None)
    assert conveyor.tb_off(job, "makers_late") and conveyor.tb_off(job, "stage")
    print(f"replay: {len(skipped)} tries skipped, {saved}s saved; fires lost: {[x for x in skipped if x[2] == 'fired']}")
    assert saved >= 600
