"""Owner 2026-12-31 ("when you make non-stock media, do you make them serially? ... knock on different rungs and if the door
is open make them in parallel"): job 20261231_155900 walked 44 made beats one at a time (~1.9 min each, 82 min). The rung
loop now walks conveyor_workers beats at once; each rung ("door") serves DOORS[rung] beats at a time (default one)."""
import threading
import time

from studio import conveyor
from test_two_loops_1224 import _fake, _job


def test_made_beats_are_walked_side_by_side(tmp_path, monkeypatch):
    job, plan = _job(tmp_path, monkeypatch, n=6)
    calls = []
    monkeypatch.setattr(conveyor, "beat", _fake(calls, fails={f"s0_{i}" for i in range(6)}, b_secs=0.6))
    t0 = time.monotonic()
    state = conveyor.run({"conveyor_workers": 3}, job, plan, lambda m: None)
    took = time.monotonic() - t0
    b = [c for c in calls if c[0] == "B"]
    assert sorted(c[1] for c in b) == [f"s0_{i}" for i in range(6)]
    assert len({c[4] for c in b}) >= 2                      # more than one worker thread walked them
    assert took < 6 * 0.6 - 1.0, took                      # well under the serial 3.6 s
    assert all(state[f"s0_{i}"]["rung"] == "flow" for i in range(6))


def test_one_worker_is_the_old_serial_walk(tmp_path, monkeypatch):
    job, plan = _job(tmp_path, monkeypatch, n=3)
    calls = []
    monkeypatch.setattr(conveyor, "beat", _fake(calls, fails={"s0_0", "s0_1", "s0_2"}, b_secs=0.05))
    conveyor.run({"conveyor_workers": 1}, job, plan, lambda m: None)
    assert len({c[4] for c in calls if c[0] == "B"}) == 1


def test_a_door_serves_one_beat_at_a_time_unless_it_allows_more():
    live, peak, lk = {"makers": 0, "stage": 0}, {"makers": 0, "stage": 0}, threading.Lock()

    def knock(rung):
        with conveyor._door({}, rung):
            with lk: live[rung] += 1; peak[rung] = max(peak[rung], live[rung])
            time.sleep(0.15)
            with lk: live[rung] -= 1

    ts = [threading.Thread(target=knock, args=(r,)) for r in ["makers"] * 3 + ["stage"] * 3]
    for t in ts: t.start()
    for t in ts: t.join()
    assert peak["makers"] == 1          # one signed-in browser / one ImageBot+Cloudflare walk at a time
    assert peak["stage"] == 2           # STAGE renders two at once (its own stage_parallel)
