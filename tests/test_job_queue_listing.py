"""Owner 2026-12-02: a job sent while another renders shows as waiting in the list, with its place in line, and runs after."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import pipeline  # noqa: E402


def _studio(tmp_path, jobs):
    for jid, st in jobs.items():
        d = tmp_path / jid; d.mkdir()
        (d / "state.json").write_text(json.dumps(st), encoding="utf-8")
    s = object.__new__(pipeline.Studio)
    s.jobs_dir = lambda: tmp_path
    s.current = "a_running"
    return s


def test_waiting_jobs_get_their_place_in_line_and_the_job_they_wait_for(tmp_path):
    s = _studio(tmp_path, {
        "a_running": {"status": "running", "title": "Eisman test", "created": 1},
        "b_hand": {"status": "queued", "created": 2},
        "c_news": {"status": "queued", "created": 3, "newsroom": True},
        "d_done": {"status": "done", "created": 0},
    })
    rows = {r["id"]: r for r in s.list()}
    assert rows["c_news"]["queue_pos"] == 1 and rows["b_hand"]["queue_pos"] == 2   # Newsroom jumps hand jobs, as the worker does
    assert rows["b_hand"]["waiting_for"] == {"id": "a_running", "title": "Eisman test"}
    assert "queue_pos" not in rows["a_running"] and "queue_pos" not in rows["d_done"]


def test_the_queue_runs_waiting_jobs_one_after_another(tmp_path):
    s = _studio(tmp_path, {"x": {"status": "queued", "created": 1}, "y": {"status": "queued", "created": 2}})
    q = pipeline._StudioQueue(s)
    q.put("x"); q.put("y")
    assert [q.get(), q.get()] == ["x", "y"]


def test_the_page_lets_you_add_a_job_while_one_runs():
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "if(RUNJOB||STARTING)return" not in html
    assert "Add to queue" in html and "waiting · " in html


def test_job_cards_use_status_colour_classes():
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "function stCls(x)" in html
    assert ".job.st-run" in html and ".job.st-ok" in html and ".job.st-bad" in html
    assert '${stCls(x)}' in html or " ${stCls(x)}" in html
