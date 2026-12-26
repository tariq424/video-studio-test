"""Owner 2026-12-26: "no rungs ... should be turned off, unless a knock on its door shows closed. then we ignore it for the rest
of the job. maybe mark it for postmortem later in downtime." """
import json

from studio import rung_guard


def test_closed_door_is_off_for_the_job_at_the_first_knock(tmp_path):
    job = tmp_path / "jobs" / "20261226_1"; job.mkdir(parents=True)
    g = rung_guard.Guard(); g.job_dir = str(job)
    line = g.record("grok", False, "Grok Bot is not reachable on its debug port 9333; not restarting it", 3.0)
    assert line and "RUNG CLOSED: grok" in line and g.blocked("grok")
    rows = [json.loads(l) for l in (tmp_path / "rung_postmortem.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows == [{**rows[0], "job": "20261226_1", "rung": "grok"}] and "debug port" in rows[0]["why"]


def test_switched_off_and_quota_are_closed_doors():
    for why in ("cloud stills off", "the Grok rung is off (grok_rung_on)", "HTTP 429 quota exceeded", "401 Unauthorized",
                "ImageBot offline: Grok Bot is not answering on its debug port 9333"):
        g = rung_guard.Guard()
        assert g.record("x", False, why, 1.0) and g.blocked("x"), why


def test_an_ordinary_miss_keeps_the_door_open():
    g = rung_guard.Guard()
    for _ in range(3):
        assert g.record("ai_image", False, "picture rejected: does not show the harbour", 15.0) is None
    assert not g.blocked("ai_image")
    assert g.record("imagebot", False, "ImageBot batch picture is not here yet", 0.1) is None and not g.blocked("imagebot")


def test_the_floor_rungs_are_never_closed():
    g = rung_guard.Guard()
    g.record("stock", False, "Pexels 401 Unauthorized", 1.0)
    assert not g.blocked("stock")


def test_each_job_knocks_again(tmp_path):
    a = rung_guard.for_job(tmp_path / "a"); a.record("grok", False, "not reachable", 1.0)
    assert a.blocked("grok") and not rung_guard.for_job(tmp_path / "b").blocked("grok")
