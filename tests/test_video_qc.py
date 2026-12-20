"""Koda video inspector: enforce gate, account failover, absent QC never passes, judge copy sanitization."""
import json
from pathlib import Path

from app.studio import video_qc as vq

D561 = ("REJECT Show more Copy message Share prompt Edit message <one-line reason>. ChatGPT can make mistakes. "
        "Latest response Add files and more Ask ChatGPT")


def _job(tmp_path, rungs=None):
    job = tmp_path / "20261216_000000"
    cv = job / "build" / "conveyor"
    (cv / "clips").mkdir(parents=True)
    (job / "state.json").write_text("{}", encoding="utf-8")
    rungs = rungs or {"b1": "cloud", "b2": "stock", "b3": "source", "b4": "card", "b5": "grok"}
    state = {}
    for bid, rung in rungs.items():
        f = None
        if rung not in ("card",):
            f = f"build/conveyor/clips/{bid}.mp4" if rung != "source" else "source/a.mp4"
            p = job / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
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


def test_modes_default_enforce():
    assert vq.mode_of({}) == "enforce" and vq.mode_of({"video_qc_mode": "OFF"}) == "off"
    assert vq.mode_of({"video_qc_mode": "bogus"}) == "off"
    assert vq.mode_of({"video_qc_mode": "shadow"}) == "shadow"


def test_accounts_koda_only_no_chatgpt():
    """Phase A 2026-12-19 (owner): QC is asked of Koda directly - the ChatGPT accounts are retired, even if configured."""
    assert vq.accounts_of({}) == ["koda"]
    assert vq.accounts_of({"video_qc_accounts": ["primary", "yahoo_shadow"]}) == ["koda"]
    ask = vq.request("r1", "c.mp4", "a hummingbird", account="koda")["ask"]
    assert "ChatGPT" not in ask.split("no ChatGPT login is needed")[0] and "final" in ask


def test_targets_skip_source_and_cards_flagged_first(tmp_path):
    job = _job(tmp_path)
    t = vq.targets(job, flagged=["b5"])
    assert [x["bid"] for x in t] == ["b5", "b1", "b2"]
    assert t[0]["flagged"] and t[0]["prompt"] == "shot of b5"
    assert {x["bid"]: x["real"] for x in t} == {"b5": False, "b1": False, "b2": True}


def test_sanitize_stock_subject_only_pipeline_untouched():
    raw = "A photorealistic 4K cinematic harbour at dawn, no text, no diagram"
    judge = vq.sanitize_judge_prompt(raw, real=True)
    assert "photorealistic" not in judge.lower() and "4k" not in judge.lower()
    assert "SUBJECT ONLY" in judge and "harbour" in judge
    ai = vq.sanitize_judge_prompt(raw, real=False)
    assert "no text" in ai.lower() or "no diagram" in ai.lower()


def test_request_includes_account_and_sanitized_prompt():
    r = vq.request("rid", "c.mp4", "photorealistic jet", account="yahoo_shadow", real=True)
    assert r["account"] == "yahoo_shadow"
    assert "photorealistic" not in r["prompt"].lower()


def test_ai_clip_rejects_named_people_real_clip_allows_them():
    ai = vq.request("r", "c.mp4", "p", people=["Jane Doe"], real=False)["ask"]
    real = vq.request("r", "c.mp4", "p", people=["Jane Doe"], real=True)["ask"]
    assert "AI-made" in ai and "Jane Doe included" in ai
    assert "famous person in it is fine" in real and "different person shown is a wrong person" in real


def test_shadow_run_logs_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(vq, "accounts_of", lambda cfg: ["primary"])
    job = _job(tmp_path)
    before = (job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8")
    answers = iter([("PASS", "fits", 3.0), ("REJECT", D561, 4.0), ("REJECT", "a dog, the prompt asks for a cat", 5.0)])

    def asker(rid, it, t, stop):
        return next(answers)

    recs = vq.run({"video_qc_mode": "shadow"}, job, log=lambda *_: None, asker=asker, pending=lambda: [])
    assert [r["verdict"] for r in recs] == ["PASS", "REJECT", "REJECT"]
    assert recs[1]["reason_missing"] and not recs[2]["reason_missing"]
    assert (job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8") == before
    store = vq.load_store(job)
    assert len(store["records"]) == 3


def test_absent_qc_all_accounts_fail_never_pass_disables_and_revisit(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"})
    tried = []

    def asker(rid, it, t, stop):
        tried.append(it.get("account"))
        return None, "D733 UIA gate signed out", 2.0

    vq.run({"video_qc_mode": "shadow"}, job, log=lambda *_: None, asker=asker, pending=lambda: [])
    assert tried == ["koda"]   # Phase A: one judge, asked directly
    store = vq.load_store(job)
    assert store["disabled"] is True
    assert store["accounts_tried"] == ["koda"]
    assert store["records"][0]["verdict"] is None
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert st.get("video_qc_disabled") and st.get("revisit_queue")
    assert st["revisit_queue"][-1]["rung"] == "video_qc"


def test_waits_behind_open_stock_asks(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"})
    slept = []
    queue = [["s1"], ["s1"], []]

    def asker(rid, it, t, stop):
        return ("PASS", "ok fine", 1.0)

    recs = vq.run({"video_qc_mode": "shadow"}, job, log=lambda *_: None, asker=asker,
                  pending=lambda: queue.pop(0) if queue else [], sleep=slept.append)
    assert len(slept) == 2 and recs[0]["verdict"] == "PASS"


def test_off_sends_nothing(tmp_path):
    job = _job(tmp_path)
    assert vq.run({"video_qc_mode": "off"}, job, asker=lambda *a: 1 / 0, pending=lambda: []) == []
    assert vq.start({"video_qc_mode": "off"}, job) is None
    assert vq.start({"video_qc_mode": "enforce"}, job) is None


def test_stock_open_ignores_qc_and_answered(tmp_path):
    rq = tmp_path / "stock_requests"
    rs = tmp_path / "stock_results"
    rq.mkdir()
    rs.mkdir()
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
    with tempfile.TemporaryDirectory(dir="G:/claude_work/tmp") as d:
        job = _job(Path(d), {"b1": "cloud"})

        def asker(rid, it, t, stop):
            seen.append(t)
            return ("PASS", "ok fine", 1.0)

        vq.run({"video_qc_mode": "shadow"}, job, log=lambda *_: None, asker=asker, pending=lambda: [])
    assert seen == [720]


def test_process_exit_logs_unchecked(tmp_path):
    job = _job(tmp_path, {"b1": "cloud", "b2": "cloud"})
    lines = []
    vq._QUEUE[str(job)] = {"left": ["b2"], "records": [{"bid": "b1", "verdict": "PASS"}], "mode": "shadow"}
    vq._left(str(job), lines.append)
    store = vq.load_store(job)
    assert store["records"][-1]["reason"] == "not checked - process exited" and "b2" in lines[0]
    assert str(job) not in vq._QUEUE


def test_origin_stamp_wins_and_conveyor_stamps_it():
    from app.studio import conveyor
    assert conveyor.origin_of("stock", "Koda clip (pexels, CC0)") == "real"
    assert conveyor.origin_of("koda", "Koda's generated picture") == "ai"
    assert not vq._real({"rung": "stock", "origin": "ai"}) and vq._real({"rung": "makers", "origin": "real"})


def test_killed_run_is_swept_next_time(tmp_path):
    job = _job(tmp_path, {"b1": "cloud", "b2": "cloud"})
    vq.save_store(job, {"disabled": False, "records": [{"bid": "b1", "verdict": "PASS"}]})
    (job / "build" / "video_qc_queue.json").write_text(json.dumps({"left": ["b1", "b2"]}), encoding="utf-8")
    assert vq.sweep(tmp_path, log=lambda *_: None) == 1
    store = vq.load_store(job)
    assert store["records"][-1]["bid"] == "b2" and store["records"][-1]["verdict"] is None
    assert not (job / "build" / "video_qc_queue.json").exists()


def test_finished_run_leaves_no_queue_file(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"})
    vq.run({"video_qc_mode": "shadow"}, job, log=lambda *_: None, asker=lambda *a: ("PASS", "ok fine", 1.0),
           pending=lambda: [])
    assert not (job / "build" / "video_qc_queue.json").exists()


def test_gate_beat_copy_failure_plants_revisit(tmp_path, monkeypatch):
    job = _job(tmp_path, {"b1": "cloud"})
    clip = job / "build" / "conveyor" / "clips" / "b1.mp4"

    def boom(a, b):
        raise OSError(13, "permission denied")

    monkeypatch.setattr(vq.shutil, "copyfile", boom)
    act, rec = vq.gate_beat({"video_qc_mode": "enforce"}, job, bid="b1", clip=clip, prompt="harbour", vo="harbour",
                            real=True, people=(), rung="stock", more_rungs=["cloud"], log=lambda *_: None,
                            asker=lambda *a: ("PASS", "ok", 1.0), pending=lambda: [])
    assert act == "absent" and "clip not copied" in rec["reason"]
    rq = json.loads((job / "state.json").read_text(encoding="utf-8")).get("revisit_queue") or []
    assert any(e.get("id") == "b1" and e.get("rung") == "video_qc" and e.get("class") == "service_absent" for e in rq)


def test_gate_beat_pass_and_reject_soft(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"})
    clip = job / "build" / "conveyor" / "clips" / "b1.mp4"

    def pass_ask(rid, it, t, stop):
        return "PASS", "fits well enough", 1.0

    act, _ = vq.gate_beat({"video_qc_mode": "enforce"}, job, bid="s6_1", clip=clip, prompt="a harbour", vo="harbour",
                          real=True, people=(), rung="stock", more_rungs=["cloud"], log=lambda *_: None, asker=pass_ask,
                          pending=lambda: [])
    assert act == "allow"

    def reject_ask(rid, it, t, stop):
        return "REJECT", "wrong subject: shows a car not a harbour", 1.0

    act2, rec2 = vq.gate_beat({"video_qc_mode": "enforce"}, job, bid="s6_1", clip=clip, prompt="a harbour", vo="harbour",
                              real=True, people=(), rung="stock", more_rungs=["cloud"], log=lambda *_: None, asker=reject_ask,
                              pending=lambda: [])
    assert act2 == "floor"
    assert rec2["verdict"] == "REJECT"


def test_hard_reject_floors_even_with_more_rungs(tmp_path):
    job = _job(tmp_path, {"b1": "cloud"})
    clip = job / "build" / "conveyor" / "clips" / "b1.mp4"

    def reject_ask(rid, it, t, stop):
        return "REJECT", "wrong person: shows a dog instead of the harbour", 1.0

    act, _ = vq.gate_beat({"video_qc_mode": "enforce"}, job, bid="b1", clip=clip, prompt="a harbour", vo="harbour",
                          real=True, people=(), rung="stock", more_rungs=["cloud", "grok"], log=lambda *_: None,
                          asker=reject_ask, pending=lambda: [])
    assert act == "floor"


def test_multi_beat_absent_qc_never_silent_pass(tmp_path):
    job = _job(tmp_path, {"b1": "cloud", "b2": "stock"})
    clip1 = job / "build" / "conveyor" / "clips" / "b1.mp4"
    clip2 = job / "build" / "conveyor" / "clips" / "b2.mp4"
    calls = []

    def absent_ask(rid, it, t, stop):
        calls.append(it.get("bid", rid))
        return None, "D733 signed out", 1.0

    cfg = {"video_qc_mode": "enforce"}
    act1, _ = vq.gate_beat(cfg, job, bid="b1", clip=clip1, prompt="p1", vo="v1", real=True, people=(), rung="stock",
                           more_rungs=["cloud"], log=lambda *_: None, asker=absent_ask, pending=lambda: [])
    assert act1 == "absent"
    assert vq.job_disabled(job)
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert st.get("video_qc_disabled") and st.get("video_qc_alert")
    rq = st.get("revisit_queue") or []
    assert any(e.get("id") == "b1" for e in rq)

    n_before = len(calls)
    act2, rec2 = vq.gate_beat(cfg, job, bid="b2", clip=clip2, prompt="p2", vo="v2", real=True, people=(), rung="stock",
                              more_rungs=["cloud"], log=lambda *_: None, asker=absent_ask, pending=lambda: [])
    assert act2 == "absent"
    assert rec2.get("reason") == "video QC disabled for this job"
    assert len(calls) == n_before
    st2 = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert any(e.get("id") == "b2" for e in (st2.get("revisit_queue") or []))


def test_conveyor_soft_reject_one_retry_then_flagged_continue(tmp_path, monkeypatch):
    from app.studio import conveyor
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    order = []

    def stock_ok(c):
        Path(c["out"]).write_bytes(b"\0" * 20000)
        order.append("stock")
        return c["out"], "stock clip"

    def cloud_ok(c):
        Path(c["out"]).write_bytes(b"\0" * 20000)
        order.append("cloud")
        return c["out"], "cloud clip"

    monkeypatch.setattr(conveyor, "RUNGS", {"stock": stock_ok, "cloud": cloud_ok, "grok": lambda c: (None, "none")})
    n_ask = [0]

    def gate(cfg, job, *, bid, clip, prompt, vo, real, people, rung, more_rungs, log, stop=lambda: False, **kw):
        n_ask[0] += 1
        if rung == "stock":
            return "reject_soft", {"verdict": "REJECT", "reason": "slightly off"}
        return "reject_soft", {"verdict": "REJECT", "reason": "still off"}

    monkeypatch.setattr(vq, "gate_beat", gate)

    job = tmp_path
    (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    v = {"id": "s1_0", "type": "motion", "prompt": "harbour"}
    s = {"id": "s1", "vo": "harbour", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["stock", "cloud", "grok"], "video_qc_mode": "enforce"}, job, {"sections": [s]}, s, v,
                        6.0, {}, 0, {}, lambda *_: None, lambda: False)
    assert order == ["stock", "cloud"]
    assert rec["rung"] == "cloud"
    assert n_ask[0] == 2
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert any("soft reject on retry" in (e.get("reason") or "") for e in (st.get("revisit_queue") or []))


def test_enforce_conveyor_keeps_landed_clip_on_absent_qc(tmp_path, monkeypatch):
    """Tariq 2026-12-19: a landed clip is never discarded only because QC was absent - kept, flagged for QC before assembly."""
    _absent_case(tmp_path, monkeypatch, {}, "stock")


def test_enforce_conveyor_drops_on_absent_qc(tmp_path, monkeypatch):
    _absent_case(tmp_path, monkeypatch, {"qc_absent_keeps_clip": False}, "card")


def _absent_case(tmp_path, monkeypatch, extra, want):
    from app.studio import conveyor
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)

    def good(c):
        Path(c["out"]).write_bytes(b"\0" * 20000)
        return c["out"], "stock clip"

    monkeypatch.setattr(conveyor, "RUNGS", {"stock": good, "cloud": lambda c: (None, "none")})

    def absent(rid, it, t, stop):
        return None, "all signed out", 1.0

    monkeypatch.setattr(vq, "ask_accounts", lambda *a, **k: (None, "all QC accounts failed", 1.0, [{"account": "primary"},
                                                                                                     {"account": "yahoo_shadow"}], ""))

    job = tmp_path
    (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    v = {"id": "s1_0", "type": "motion", "prompt": "harbour"}
    s = {"id": "s1", "vo": "harbour", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["stock", "cloud"], "video_qc_mode": "enforce", **extra}, job, {"sections": [s]}, s, v,
                        6.0, {}, 0, {}, print, lambda: False)
    assert rec["rung"] == want
    store = vq.load_store(job)
    assert store.get("disabled")
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert st.get("revisit_queue")