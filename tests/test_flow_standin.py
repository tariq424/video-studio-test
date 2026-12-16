"""Owner 2026-12-14: "if flow fails to deliver, do local render that does it with .js like atlas/stage or three.js. minimize
processing time. don't pend." - STAGE stand-ins drawn while Flow works; an undelivered Flow shot takes one at once."""
import threading
import time
from pathlib import Path

from studio import conveyor


def _st(ids, done=False):
    st = {"flow_ids": set(ids), "flow_done": threading.Event(), "standin_done": threading.Event(),
          "standin_stop": threading.Event()}
    if done: st["flow_done"].set()
    return st


def _job(tmp_path):
    d = tmp_path / "job"; (d / "build" / "conveyor_flow").mkdir(parents=True); (d / "build" / "conveyor_standin").mkdir()
    return d


def _ctx(d, tmp_path, bid="b1"):
    tmp = tmp_path / "tmp"; tmp.mkdir(exist_ok=True)
    return {"job": d, "bid": bid, "cfg": {}, "vo": "the ship sank", "shot": "a ship", "deadline": time.time() + 100,
            "log": lambda *a: None, "secs": 5.0, "out": tmp_path / "o.mp4", "tmp": tmp, "idx": 0}


def _fake_media(monkeypatch, ok=True):
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (ok, "fits" if ok else "wrong subject"))
    monkeypatch.setattr(conveyor, "_mid_frame", lambda p, out: out)
    def adapt(src, secs, out, log):
        Path(out).write_bytes(Path(src).read_bytes()); return out, "trimmed"
    monkeypatch.setattr(conveyor, "adapt_clip", adapt)


def test_undelivered_flow_shot_takes_its_standin(tmp_path, monkeypatch):
    d = _job(tmp_path); (d / "build" / "conveyor_standin" / "b1.mp4").write_bytes(b"x" * 5000)
    monkeypatch.setitem(conveyor._RUN, str(d), _st({"b1"}))   # Flow still running
    _fake_media(monkeypatch)
    t0 = time.time()
    c = _ctx(d, tmp_path); c["cfg"] = dict(c["cfg"], flow_standins=True)   # 2026-12-16: stand-ins only when switched on
    out, why = conveyor._r_flow(c)
    assert out and "STAGE stand-in" in why and time.time() - t0 < 2, "no wait for Flow once the stand-in is ready"


def test_no_standin_draws_stage_now_once(tmp_path, monkeypatch):
    d = _job(tmp_path)
    monkeypatch.setitem(conveyor._RUN, str(d), _st({"b1"}, done=True))   # Flow finished without this shot
    _fake_media(monkeypatch)
    calls = []
    from studio import stage_rung
    def render(cfg, shot, vo, out, *a, **k):
        calls.append(1); Path(out).write_bytes(b"y" * 5000); return out
    monkeypatch.setattr(stage_rung, "render", render)
    c = _ctx(d, tmp_path); c["cfg"] = dict(c["cfg"], flow_standins=True)
    out, why = conveyor._r_flow(c)
    assert out and "STAGE atlas scene" in why and calls == [1]
    out2, why2 = conveyor._r_stage(c)   # the chain's own STAGE rung later: not drawn twice
    assert out2 is None and "already tried" in why2 and calls == [1]


def test_rejected_flow_picture_falls_to_standin(tmp_path, monkeypatch):
    d = _job(tmp_path)
    (d / "build" / "conveyor_flow" / "b1.jpg").write_bytes(b"j")
    (d / "build" / "conveyor_standin" / "b1.mp4").write_bytes(b"x" * 5000)
    monkeypatch.setitem(conveyor._RUN, str(d), _st({"b1"}, done=True))
    from studio import flow_batch
    monkeypatch.setattr(flow_batch, "clip_for", lambda p: None)
    seen = []
    def check(cfg, pic, *a, **k):
        seen.append(Path(pic).name); return (len(seen) > 1, "x")   # Flow picture rejected, stand-in accepted
    monkeypatch.setattr(conveyor, "check", check)
    monkeypatch.setattr(conveyor, "_mid_frame", lambda p, out: out)
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log: (out, "trimmed"))
    out, why = conveyor._r_flow(_ctx(d, tmp_path))
    assert out and "stand-in" in why and "rejected" in why


def test_standins_cover(tmp_path):
    d = _job(tmp_path)
    st = _st({"a", "b", "a__g0"})
    assert not conveyor.standins_cover(d, st)
    (d / "build" / "conveyor_flow" / "a.jpg").write_bytes(b"j")
    (d / "build" / "conveyor_standin" / "b.mp4").write_bytes(b"x" * 5000)
    assert conveyor.standins_cover(d, st), "gallery variants are not waited for"


def test_standin_thread_draws_missing_skips_delivered_and_retries_busy(tmp_path, monkeypatch):
    d = _job(tmp_path)
    (d / "build" / "conveyor_flow" / "a.jpg").write_bytes(b"j")
    st = _st({"a", "b", "c"})
    from studio import stage_rung, gpu_lock
    busy = {"c": 1}
    drawn = []
    def render(cfg, prompt, vo, out, *a, **k):
        bid = Path(out).stem
        if busy.get(bid):
            busy[bid] -= 1; raise gpu_lock.GpuBusy("busy")
        drawn.append(bid); Path(out).write_bytes(b"x" * 5000); return out
    monkeypatch.setattr(stage_rung, "render", render)
    monkeypatch.setattr(conveyor.time, "sleep", lambda s: None)
    fb = [{"id": i, "prompt": "p", "narration": "n"} for i in ("a", "b", "c", "b__g0")]
    conveyor._standin_thread({}, d, fb, lambda *a: None, lambda: False, st)
    assert drawn == ["b", "c"] and st["standin_done"].is_set()


def test_standin_thread_stops_when_told(tmp_path, monkeypatch):
    d = _job(tmp_path); st = _st({"a", "b"}); st["standin_stop"].set()
    from studio import stage_rung
    monkeypatch.setattr(stage_rung, "render", lambda *a, **k: (_ for _ in ()).throw(AssertionError("drew after stop")))
    conveyor._standin_thread({}, d, [{"id": "a", "prompt": "p"}, {"id": "b", "prompt": "p"}], lambda *a: None, lambda: False, st)
    assert st["standin_done"].is_set()


def test_short_js_rungs_after_flow_miss():
    from studio import director
    names = ["source", "flow_batch", "archive", "grok", "ai_image", "stock", "blender", "threejs", "card"]
    assert director.js_after_flow(names) == ["source", "blender", "threejs", "flow_batch", "archive", "grok", "ai_image", "stock", "card"]
    assert director.js_after_flow(["grok", "card"]) == ["grok", "card"]
