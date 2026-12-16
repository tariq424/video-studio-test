"""Koda video inspector (shadow): Factory #41 rules ported - D561's scraped ChatGPT page is no verdict, stock first, three
fails turn it off, nothing changes the job. Never reaches claude-exchange (asker/pending injected)."""
import json
from pathlib import Path

from app.studio import video_qc as vq

D561 = ("REJECT Show more Copy message Share prompt Edit message <one-line reason>. ChatGPT can make mistakes. "
        "Latest response Add files and more Ask ChatGPT")


def _job(tmp_path, rungs=None):
    job = tmp_path / "20261216_000000"; cv = job / "build" / "conveyor"; (cv / "clips").mkdir(parents=True)
    rungs = rungs or {"b1": "cloud", "b2": "stock", "b3": "source", "b4": "card", "b5": "grok"}
    state = {}
    for bid, rung in rungs.items():
        f = None
        if rung not in ("card",):
            f = f"build/conveyor/clips/{bid}.mp4" if rung != "source" else "source/a.mp4"
            p = job / f; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x")
        state[bid] = {"rung": rung, "file": f, "done": True}
    (cv / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (cv / "pool.json").write_text(json.dumps({b: {"shot": f"shot of {b}"} for b in rungs}), encoding="utf-8")
    return job


def test_d561_scraped_page_is_no_reason():
    v, why = vq.verdict_of({"schema": vq.RESULT, "status": "delivered", "verdict": "REJECT", "reason": D561})
    assert v == "REJECT"
    clean, missing = vq.clean_reason(why)
    assert missing and clean == "(no reason given)"
    assert vq.clean_reason("the car is red, prompt asks for blue. Show more")[0] == "the car is red, prompt asks for blue"


def test_summary_leaves_reasonless_verdicts_out():
    recs = [{"verdict": "PASS"}, {"verdict": "REJECT", "reason_missing": True}, {"verdict": None}, {"verdict": "REJECT"}]
    s = vq.summary(recs)
    assert "1 PASS, 1 REJECT, 1 no verdict" in s and "1 verdict(s) without a reason" in s


def test_modes_default_shadow():
    assert vq.mode_of({}) == "shadow" and vq.mode_of({"video_qc_mode": "OFF"}) == "off"
    assert vq.mode_of({"video_qc_mode": "bogus"}) == "off"


def test_targets_skip_source_and_cards_flagged_first(tmp_path):
    job = _job(tmp_path)
    t = vq.targets(job, flagged=["b5"])
    assert [x["bid"] for x in t] == ["b5", "b1", "b2"]
    assert t[0]["flagged"] and t[0]["prompt"] == "shot of b5"
    assert {x["bid"]: x["real"] for x in t} == {"b5": False, "b1": False, "b2": True}


def test_ai_clip_rejects_named_people_real_clip_allows_them():
    ai = vq.request("r", "c.mp4", "p", people=["Jane Doe"], real=False)["ask"]
    real = vq.request("r", "c.mp4", "p", people=["Jane Doe"], real=True)["ask"]
    assert "AI-made" in ai and "Jane Doe included" in ai
    assert "famous person in it is fine" in real and "different person shown is a wrong person" in real
    assert "PROMPT CORRECTNESS" in ai and "near enough is a PASS" in ai


def test_shadow_run_logs_and_changes_nothing(tmp_path):
    job = _job(tmp_path); before = (job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8")
    answers = iter([("PASS", "fits", 3.0), ("REJECT", D561, 4.0), ("REJECT", "a dog, the prompt asks for a cat", 5.0)])
    recs = vq.run({}, job, log=lambda *_: None, asker=lambda rid, it, t, stop: next(answers), pending=lambda: [])
    assert [r["verdict"] for r in recs] == ["PASS", "REJECT", "REJECT"]
    assert recs[1]["reason_missing"] and not recs[2]["reason_missing"]
    assert (job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8") == before
    assert len(json.loads((job / "build" / "video_qc.json").read_text(encoding="utf-8"))) == 3


def test_three_fails_turn_it_off(tmp_path):
    job = _job(tmp_path, {f"b{i}": "cloud" for i in range(1, 6)})
    asked = []
    def asker(rid, it, t, stop):
        asked.append(rid); return None, "timeout after 180 s", 180.0
    recs = vq.run({}, job, log=lambda *_: None, asker=asker, pending=lambda: [])
    assert len(asked) == 3 and len(recs) == 5
    assert all("inspector off" in r["reason"] for r in recs[3:])


def test_waits_behind_open_stock_asks(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"}); slept = []; queue = [["s1"], ["s1"], []]
    recs = vq.run({}, job, log=lambda *_: None, asker=lambda *a: ("PASS", "ok fine", 1.0),
                  pending=lambda: queue.pop(0) if queue else [], sleep=slept.append)
    assert len(slept) == 2 and recs[0]["verdict"] == "PASS"


def test_off_sends_nothing(tmp_path):
    job = _job(tmp_path)
    assert vq.run({"video_qc_mode": "off"}, job, asker=lambda *a: 1 / 0, pending=lambda: []) == []
    assert vq.start({"video_qc_mode": "off"}, job) is None


def test_stock_open_ignores_qc_and_answered(tmp_path):
    rq = tmp_path / "stock_requests"; rs = tmp_path / "stock_results"; rq.mkdir(); rs.mkdir()
    (rq / "j1.json").write_text(json.dumps({"requests": [{"request_id": "a"}, {"request_id": "b"},
                                                         {"request_id": "q", "kind": "video_qc"}]}), encoding="utf-8")
    (rq / "qc_x.json").write_text(json.dumps({"requests": [{"request_id": "x"}]}), encoding="utf-8")
    (rs / "a.json").write_text("{}", encoding="utf-8")
    assert vq.stock_open(tmp_path) == ["b"]


def test_koda_generated_is_ai_stock_is_real():
    assert vq._real({"rung": "stock", "why": "Koda clip (pexels, CC0): fits"})
    assert not vq._real({"rung": "koda", "why": "Koda's generated picture"})
    assert not vq._real({"rung": "makers", "why": "cloud"})


def test_shadow_timeout_is_factory_720():
    seen = []
    import tempfile
    assert vq.mode_of({}) == "shadow"
    with tempfile.TemporaryDirectory(dir="G:/claude_work/tmp") as d:
        job = _job(Path(d), {"b1": "cloud"})
        vq.run({}, job, log=lambda *_: None, asker=lambda rid, it, t, stop: seen.append(t) or ("PASS", "ok fine", 1.0),
               pending=lambda: [])
    assert seen == [720]


def test_process_exit_logs_unchecked(tmp_path):
    job = _job(tmp_path, {"b1": "cloud", "b2": "cloud"}); lines = []
    vq._QUEUE[str(job)] = {"left": ["b2"], "records": [{"bid": "b1", "verdict": "PASS"}]}
    vq._left(str(job), lines.append)
    recs = json.loads((job / "build" / "video_qc.json").read_text(encoding="utf-8"))
    assert recs[-1]["reason"] == "not checked - process exited" and "b2" in lines[0]
    assert str(job) not in vq._QUEUE


def test_origin_stamp_wins_and_conveyor_stamps_it():
    from app.studio import conveyor
    assert conveyor.origin_of("stock", "Koda clip (pexels, CC0)") == "real"
    assert conveyor.origin_of("koda", "Koda's generated picture") == "ai"
    assert conveyor.origin_of("makers", "cloud") == "ai" and conveyor.origin_of("card") is None
    assert not vq._real({"rung": "stock", "origin": "ai"}) and vq._real({"rung": "makers", "origin": "real"})


def test_killed_run_is_swept_next_time(tmp_path):
    job = _job(tmp_path, {"b1": "cloud", "b2": "cloud"})
    (job / "build" / "video_qc.json").write_text(json.dumps([{"bid": "b1", "verdict": "PASS"}]), encoding="utf-8")
    (job / "build" / "video_qc_queue.json").write_text(json.dumps({"left": ["b1", "b2"]}), encoding="utf-8")
    assert vq.sweep(tmp_path, log=lambda *_: None) == 1
    recs = json.loads((job / "build" / "video_qc.json").read_text(encoding="utf-8"))
    assert recs[-1] == {"job": job.name, "bid": "b2", "verdict": None, "reason": "not checked - process killed",
                        "mode": "shadow", "secs": 0.0}
    assert not (job / "build" / "video_qc_queue.json").exists()


def test_finished_run_leaves_no_queue_file(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"})
    vq.run({}, job, log=lambda *_: None, asker=lambda *a: ("PASS", "ok fine", 1.0), pending=lambda: [])
    assert not (job / "build" / "video_qc_queue.json").exists()
