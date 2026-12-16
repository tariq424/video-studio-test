"""Owner decisions 2026-12-16 (relayed by Grok Bot, confirmed "yes go"): rung order, Flow in the background, no count caps,
Koda image generation as the only Koda limit, per-try timeouts that kill the whole tree, STAGE 2-3 at a time."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from studio import conveyor, limits, procs, rungs, stage_rung, stock_exchange as sx, config


def test_no_cap_is_none_and_zero_still_means_none_allowed():
    assert limits.cap({}, "x") is None and limits.cap({"x": None}, "x") is None and limits.cap({"x": -1}, "x") is None
    assert limits.cap({"x": 0}, "x") == 0 and limits.cap({"x": 5}, "x") == 5 and limits.cap({"x": "junk"}, "x") is None
    assert limits.over({"x": 2}, "x", 2) and not limits.over({}, "x", 10 ** 6) and limits.over({"x": 0}, "x", 0)


def test_count_caps_are_off_by_default_and_koda_generation_keeps_twelve():
    d = config.DEFAULTS
    for k in ("grok_clips_max", "imagebot_max", "imagebot_clips_max", "smoke_repair_max", "cloud_max_per_job", "meta_chain_max_per_video",
              "meta_video_max_per_video", "grok_video_max_per_video", "asset_bible_max", "conveyor_bible_max", "conveyor_gallery_max",
              "story_qc_max_shots", "storyboard_max_shots", "open_fill_max", "open_sources_max_asks", "koda_stock_max"):
        assert d[k] is None, k
    assert d["koda_max_per_job"] == 12
    assert d["imagegen_max_per_video"] == 0   # its own meaning (0 = no cap since 2026-11-08) is untouched
    assert d["conveyor_flow_wait_secs"] == 0 and not d.get("flow_standins", False)


def test_made_chain_order():
    assert conveyor.CHAINS["made"] == ["source", "stock", "gallery", "makers", "stage", "flow", "stylized"]
    assert conveyor.CHAINS["specific"][:2] == ["source", "koda"]
    assert conveyor.MAKERS_ORDER == ("cloud", "imagebot", "koda_image", "grok", "chatgpt_chain", "meta_chain")
    assert "meta_chain" not in conveyor.MAKERS_SKIP


def _ctx(tmp_path, bid="b1"):
    tmp = tmp_path / "tmp"; tmp.mkdir(exist_ok=True)
    return {"job": tmp_path, "bid": bid, "cfg": {}, "vo": "the ship sank", "shot": "a ship", "deadline": time.time() + 100,
            "log": lambda *a: None, "secs": 5.0, "out": tmp_path / "o.mp4", "tmp": tmp, "idx": 0}


def test_flow_miss_is_no_standin_and_no_wait(tmp_path, monkeypatch):
    (tmp_path / "build" / "conveyor_standin").mkdir(parents=True)
    (tmp_path / "build" / "conveyor_standin" / "b1.mp4").write_bytes(b"x" * 5000)   # even a ready stand-in is not used
    import threading
    st = {"flow_ids": {"b1"}, "flow_done": threading.Event()}
    monkeypatch.setitem(conveyor._RUN, str(tmp_path), {**st, "thread": threading.current_thread()})
    t0 = time.time()
    out, why = conveyor._r_flow(_ctx(tmp_path))
    assert out is None and "background" in why and time.time() - t0 < 1


def test_flow_miss_walks_on_to_the_makers_cloud_first(tmp_path, monkeypatch):
    """Job 20261215_232549: the Flow step's STAGE stand-in took 33 min and Cloudflare never ran. Now a made beat whose Flow shot
    is missing reaches the makers, and Cloudflare is the first maker tried."""
    tried = []
    from studio import qc_repair
    def fake(name, ok=False):
        def fn(ctx):
            tried.append(name)
            if ok:
                p = Path(ctx["work"]) / f"{name}.mp4"; p.write_bytes(b"v" * 100); img = Path(ctx["work"]) / f"{name}.jpg"
                img.write_bytes(b"i"); return p, img, "made"
            return None, None, "nothing"
        return fn
    handlers = {n: fake(n) for n in rungs.PICTURE_RUNGS}; handlers["cloud"] = fake("cloud", ok=True)
    monkeypatch.setattr(qc_repair, "RUNGS", handlers)
    from studio import rung_guard
    monkeypatch.setattr(rung_guard, "run", lambda g, name, fn, ok, why, log, pre: (fn(), None))
    info = {}
    clip, name, why = rungs.picture_walk({}, "a ship", tmp_path / "w", tmp_path, 1920, 1080, 5, lambda *a: None,
                                         order=conveyor.MAKERS_ORDER, extra={"koda_image": fake("koda_image")}, info=info)
    assert tried == ["cloud"] and name == "cloud" and info["still"].name == "cloud.jpg"


def test_makers_order_is_followed(tmp_path, monkeypatch):
    tried = []
    from studio import qc_repair, rung_guard
    def fake(name):
        return lambda ctx: (tried.append(name), (None, None, "no"))[1]
    monkeypatch.setattr(qc_repair, "RUNGS", {n: fake(n) for n in rungs.PICTURE_RUNGS})
    monkeypatch.setattr(rung_guard, "run", lambda g, name, fn, ok, why, log, pre: (fn(), None))
    rungs.picture_walk({}, "x", tmp_path / "w", tmp_path, 1920, 1080, 5, lambda *a: None,
                       order=conveyor.MAKERS_ORDER, extra={"koda_image": fake("koda_image")})
    assert tried[:6] == list(conveyor.MAKERS_ORDER) and len(tried) == len(set(tried))


def test_run_tree_kills_a_child_that_overruns(tmp_path):
    """Grok review 12-16: a per-try timeout must end the whole tree (the three.js rung ran 150 s past its 60 s cap)."""
    marker = tmp_path / "child_alive.txt"
    child = f"import time; open(r'{marker}', 'w').write('x'); time.sleep(60)"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    t0 = time.time()
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run_tree([sys.executable, "-c", parent], timeout=3, capture_output=True, text=True)
    assert time.time() - t0 < 15
    import psutil
    left = [p for p in psutil.process_iter(["cmdline"]) if p.info["cmdline"] and str(marker) in " ".join(p.info["cmdline"])]
    assert not left, "the grandchild outlived the timeout"


def test_stage_slot_never_waits_long(monkeypatch):
    cfg = {"stage_parallel": 1, "stage_slot_wait_s": 0.2}
    with stage_rung._stage_slot(cfg):
        t0 = time.time()
        with pytest.raises(RuntimeError, match="STAGE busy"):
            with stage_rung._stage_slot(cfg): pass
        assert time.time() - t0 < 2
    with stage_rung._stage_slot(cfg): pass   # released


def test_makers_still_gets_a_scene_move(tmp_path, monkeypatch):
    from studio import rungs as r
    still = tmp_path / "pic.jpg"; still.write_bytes(b"i")
    clip = tmp_path / "clip.mp4"; clip.write_bytes(b"v")
    def walk(*a, **k):
        k["info"]["still"] = still; return clip, "cloud", "made"
    monkeypatch.setattr(r, "picture_walk", walk)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(conveyor, "_mid_frame", lambda p, out: out)
    from studio import imagebot_rung
    monkeypatch.setattr(imagebot_rung, "ready_clip", lambda job, bid: None)
    seen = {}
    monkeypatch.setattr(conveyor, "move_picture", lambda c, pic, label: (seen.update(share=c["cfg"]["conveyor_seed_scene_share"], pic=pic), (c["out"], f"{label}, Three.js"))[1])
    out, how = conveyor._r_makers(_ctx(tmp_path))
    assert seen == {"share": 1.0, "pic": still} and "Three.js" in how


def test_stock_rung_takes_kodas_clip_first(tmp_path, monkeypatch):
    """Grok review 12-16: made beats have no separate koda rung now - the stock rung asks Koda's delivered clip first."""
    calls = []
    monkeypatch.setattr(conveyor, "_r_koda", lambda c: (calls.append("koda"), (c["out"], "Koda clip"))[1])
    monkeypatch.setattr(conveyor, "wide_search", lambda *a, **k: pytest.fail("keyword stock must wait for Koda"))
    c = _ctx(tmp_path); c["pool"] = {}
    out, why = conveyor._r_stock(c)
    assert calls == ["koda"] and why == "Koda clip"


def test_stock_rung_does_not_ask_koda_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(conveyor, "_r_koda", lambda c: pytest.fail("Koda already tried by the specific chain"))
    monkeypatch.setattr(conveyor, "wide_search", lambda *a, **k: [])
    c = _ctx(tmp_path); c["pool"] = {}; c["koda_tried"] = True
    out, why = conveyor._r_stock(c)
    assert out is None and "no stock" in why


def test_flow_cap_is_off():
    assert config.DEFAULTS["flow_max_per_video"] is None
    assert config.DEFAULTS["graphics_claude_max_per_video"] == 3   # paid API: kept until the owner answers
