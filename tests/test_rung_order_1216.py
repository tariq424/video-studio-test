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
    # owner 12-26: fastest first - fast makers, then STAGE and code-drawn, then the slow makers, then Flow
    # owner 12-30: Stock Finder right after stock, for the beats stock left empty
    assert conveyor.CHAINS["made"] == ["source", "stock", "stockfinder", "animated_still", "gallery", "makers", "animated_still_late", "stage",
                                     "custom_code", "makers_late", "flow", "stylized"]
    assert conveyor.CHAINS["specific"][:2] == ["source", "koda"]
    assert conveyor.MAKERS_ORDER == ("imagebot", "ai_image")   # owner 12-26: the fast makers (Cloudflare via ai_image, 15 s)
    assert conveyor.MAKERS_LATE_ORDER[0] == "chatgpt_chain"
    for ch in conveyor.CHAINS.values():
        assert ch.index("makers") < ch.index("stage") < ch.index("custom_code") < ch.index("makers_late") < ch.index("flow")
    sp = conveyor.CHAINS["specific"]
    assert sp.index("makers") < sp.index("flow")   # owner 12-26: Flow below the makers (it times out so much)
    assert "koda_image" not in conveyor.MAKERS_ORDER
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
    handlers = {n: fake(n) for n in rungs.PICTURE_RUNGS}; handlers["ai_image"] = fake("ai_image", ok=True)
    monkeypatch.setattr(qc_repair, "RUNGS", handlers)
    from studio import rung_guard
    monkeypatch.setattr(rung_guard, "run", lambda g, name, fn, ok, why, log, pre: (fn(), None))
    info = {}
    clip, name, why = rungs.picture_walk({}, "a ship", tmp_path / "w", tmp_path, 1920, 1080, 5, lambda *a: None,
                                         order=conveyor.MAKERS_ORDER, extra={"koda_image": fake("koda_image")}, info=info)
    assert tried == ["imagebot", "ai_image"] and name == "ai_image" and info["still"].name == "ai_image.jpg"   # 12-26: ImageBot, then Cloudflare


def test_makers_order_is_followed(tmp_path, monkeypatch):
    tried = []
    from studio import qc_repair, rung_guard
    def fake(name):
        return lambda ctx: (tried.append(name), (None, None, "no"))[1]
    monkeypatch.setattr(qc_repair, "RUNGS", {n: fake(n) for n in rungs.PICTURE_RUNGS})
    monkeypatch.setattr(rung_guard, "run", lambda g, name, fn, ok, why, log, pre: (fn(), None))
    rungs.picture_walk({}, "x", tmp_path / "w", tmp_path, 1920, 1080, 5, lambda *a: None,
                       order=conveyor.MAKERS_ORDER, extra={"koda_image": fake("koda_image")})
    assert tried[:len(conveyor.MAKERS_ORDER)] == list(conveyor.MAKERS_ORDER) and len(tried) == len(set(tried))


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


def test_makers_still_defers_to_animated_still(tmp_path, monkeypatch):
    from studio import rungs as r
    still = tmp_path / "w" / "makers" / "cloud.jpg"
    still.parent.mkdir(parents=True, exist_ok=True)
    still.write_bytes(b"x" * 600)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"v" * 600)

    def walk(*a, **k):
        k["info"]["still"] = still
        return clip, "cloud", "made"

    monkeypatch.setattr(r, "picture_walk", walk)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(conveyor, "_mid_frame", lambda p, out: out)
    from studio import imagebot_rung
    monkeypatch.setattr(imagebot_rung, "ready_clip", lambda job, bid, *a: None)
    monkeypatch.setattr(conveyor, "move_picture", lambda *c, **k: pytest.fail("makers must not scene-move a still"))
    out, how = conveyor._r_makers(_ctx(tmp_path))
    assert out is None and "animated_still takes it" in how and still.is_file()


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
    c = _ctx(tmp_path); c["pool"] = {}; c["koda_tried"] = True; c["cfg"] = {"own_stock_search": True}
    out, why = conveyor._r_stock(c)
    assert out is None and "no stock" in why


def test_stock_rung_is_koda_only_by_default(tmp_path, monkeypatch):
    """Tariq 2026-12-21: all stock requests go to Koda - with no clip from her, the stock rung never searches on its own."""
    monkeypatch.setattr(conveyor, "wide_search", lambda *a, **k: pytest.fail("our own stock search ran"))
    monkeypatch.setattr(conveyor, "_r_koda", lambda c: (None, "no Koda clip delivered for this beat (yet)"))
    c = _ctx(tmp_path); c["pool"] = {}; c["cfg"] = dict(config.DEFAULTS)
    out, why = conveyor._r_stock(c)
    assert out is None and "Koda" in why


def test_flow_cap_is_off():
    assert config.DEFAULTS["flow_max_per_video"] is None
    assert config.DEFAULTS["graphics_claude_max_per_video"] is None   # Tariq 12-16: no cap, counted + logged


def test_run_tree_own_process_group_on_windows(monkeypatch):
    import os, subprocess
    from app.studio import procs
    seen = {}
    class P:
        pid, returncode = 1, 0
        def __init__(self, cmd, **kw): seen.update(kw)
        def communicate(self, timeout=None): return "", ""
    monkeypatch.setattr(procs.subprocess, "Popen", P)
    procs.run_tree(["x"], 5, creationflags=8)
    if os.name == "nt":
        assert seen["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP and seen["creationflags"] & 8


def test_one_num_ctx_per_ollama_model():
    from app.studio import llm, footage
    cfg = {"vet_model": "qwen2.5vl:7b", "vet_num_ctx": 8192, "llm_num_ctx": 16384}
    assert llm.num_ctx(cfg) == footage.vet_ctx(cfg) == llm.num_ctx(cfg, "qwen2.5vl:7b") == 8192
    assert llm.num_ctx(cfg, "qwen3:14b") == 16384


def test_gpu_holder_timeout_gives_up(monkeypatch, tmp_path):
    import threading
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))   # never the real lock the Factory shares
    from app.studio import gpu_lock
    held, done = threading.Event(), threading.Event()
    def other():
        with gpu_lock.holder(desc="test-other"):
            held.set(); done.wait(10)
    t = threading.Thread(target=other); t.start(); held.wait(5)
    try:
        import pytest
        with pytest.raises(gpu_lock.GpuBusy):
            with gpu_lock.holder(desc="test-me", timeout=0.3): pass
    finally:
        done.set(); t.join(5)


def _upgrade_job(tmp_path):
    import json
    job = tmp_path / "j"; (job / "build" / "conveyor").mkdir(parents=True); (job / "build" / "conveyor_flow").mkdir(parents=True)
    for b in ("b1", "b2", "b3"): (job / "build" / "conveyor_flow" / f"{b}.jpg").write_bytes(b"x")
    state = {"b1": {"rung": "stylized"}, "b2": {"rung": "makers"}, "b3": {"rung": "card"}, "b4": {"rung": "card"}}
    (job / "build" / "conveyor" / "state.json").write_text(json.dumps(state), encoding="utf-8")
    plan = {"sections": [{"vo": "x", "visuals": [{"id": b, "prompt": "p", "stock": f"old_{b}"} for b in ("b1", "b2", "b3", "b4")]}]}
    return job, plan


def test_late_flow_upgrade_only_below_flow(monkeypatch, tmp_path):
    import json
    from app.studio import conveyor
    job, plan = _upgrade_job(tmp_path)
    monkeypatch.setattr(conveyor, "beats", lambda p: [(p["sections"][0], v) for v in p["sections"][0]["visuals"]])
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {})
    from app.studio import story_facts
    monkeypatch.setattr(story_facts, "with_facts", lambda cfg, job, log: cfg)
    walked = []
    def fake_beat(cfg, job, plan, s, v, *a, **k):
        walked.append((v["id"], tuple(cfg["conveyor_rungs"])))
        if v["id"] == "b1": v["stock"] = "flow_b1"; return {"rung": "animated_still", "file": "x"}
        v.pop("stock", None); return {"rung": "card", "why": "Flow picture failed its check"}
    monkeypatch.setattr(conveyor, "beat", fake_beat)
    assert conveyor.flow_upgrade({}, job, plan, log=lambda *_: None) == 1
    assert walked == [("b1", ("flow",)), ("b3", ("flow",))]          # makers (above Flow) and b4 (no Flow shot) untouched
    vis = {v["id"]: v for v in plan["sections"][0]["visuals"]}
    assert vis["b1"]["stock"] == "flow_b1" and vis["b3"]["stock"] == "old_b3"   # failed try restores the plan entry
    st = json.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    assert st["b1"]["upgraded_from"] == "stylized" and st["b3"]["rung"] == "card"
    assert conveyor.flow_upgrade({"flow_late_upgrade": False}, job, plan) == 0


def test_fast_makers_never_fall_through_to_the_slow_ones(tmp_path, monkeypatch):
    """12-26: the fast makers rung tries ImageBot and Cloudflare only; ChatGPT waits for makers_late (after STAGE / code-drawn)."""
    from studio import rungs as r
    seen = {}
    def walk(*a, **k):
        seen["skip"], seen["order"] = k["skip"], k["order"]
        return None, None, "nothing"
    monkeypatch.setattr(r, "picture_walk", walk)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    from studio import imagebot_rung
    monkeypatch.setattr(imagebot_rung, "ready_clip", lambda job, bid, *a: None)
    conveyor._r_makers(_ctx(tmp_path))
    assert seen["order"] == conveyor.MAKERS_ORDER and "chatgpt_chain" in seen["skip"] and "ai_image" not in seen["skip"]
    conveyor._r_makers_late(_ctx(tmp_path))
    assert seen["order"][0] == "chatgpt_chain" and "ai_image" in seen["skip"] and "chatgpt_chain" not in seen["skip"]
