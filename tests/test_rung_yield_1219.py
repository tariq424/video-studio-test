"""Spec 2026-12-19 rung-yield fixes: stock-first planner, source availability, absent QC keeps clips, lenient fit gate with
Koda as final judge, stuck-loop flags, provenance label, still -> own MP4, per-rung yield accounting."""
import json
import time
from pathlib import Path

from studio import conveyor, media_plan as mp, source_visuals as sv, stall_guard, video_qc as vq, plan_manifest as pm
from studio import edit


# item 1 ---------------------------------------------------------------------------------------------------------------
def test_planner_defaults_to_stock_and_short_terms():
    assert mp.rule("A container ship waits in a harbor at night") == "stock"
    assert mp.rule("The office tower stands empty downtown") == "stock"
    assert mp.rule("A symbolic scale of justice tipping") == "ai"
    assert mp.rule("Shares rose 40 percent in a week") == "animate"
    assert mp.short_query("a long row of cattle grazing on a kentucky farm") == "long row cattle grazing"
    assert "DEFAULT" in mp.SYSTEM and '"stock" (the DEFAULT' in mp.SYSTEM


def test_api_search_stays_offline_under_pytest(monkeypatch):
    from studio import footage, extra_footage
    monkeypatch.setattr(footage, "pexels", lambda *a, **k: [{"src": "Pexels", "id": 1}])
    monkeypatch.setattr(footage, "pixabay", lambda *a, **k: [{"src": "Pixabay", "id": 2}])
    monkeypatch.setattr(extra_footage, "commons", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network in tests")))
    monkeypatch.setattr(footage, "queries_for_stock", lambda qs, vo: qs)
    got = conveyor.api_search("harbour cranes", "x", print)
    assert {x["src"] for x in got} == {"Pexels", "Pixabay"}


# item 2 ---------------------------------------------------------------------------------------------------------------
def test_source_availability_text_job_is_off_and_says_why(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "meta.json").write_text(json.dumps({"title": "Pasted notes", "source_kind": "text"}), encoding="utf-8")
    ok, why = sv.availability(tmp_path)
    assert ok is False and "text source" in why


def test_source_availability_video_job_is_on(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "meta.json").write_text(json.dumps({"title": "A talk", "webpage_url": "https://youtu.be/x"}), encoding="utf-8")
    (tmp_path / "src" / "transcript.txt").write_text("hello", encoding="utf-8")
    assert sv.availability(tmp_path)[0] is True


def test_source_rung_off_is_logged_never_silent(tmp_path, monkeypatch):
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "meta.json").write_text(json.dumps({"source_kind": "text"}), encoding="utf-8")
    conveyor._SRC_AVAIL.pop(str(tmp_path), None)
    monkeypatch.setattr(conveyor, "RUNGS", {"source": lambda c: (_ for _ in ()).throw(AssertionError("ran")),
                                            "stock": lambda c: (Path(c["out"]).write_bytes(b"\0" * 20000) and None) or (c["out"], "stock clip")})
    logs = []
    v = {"id": "b", "type": "motion", "prompt": "x"}; s = {"id": "s", "vo": "x", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["source", "stock"]}, tmp_path, {"sections": [s]}, s, v, 6.0, {}, 0, {}, logs.append,
                        lambda: False)
    assert rec["rung"] == "stock" and any("rung off at planning" in m for m in logs)


# item 3 ---------------------------------------------------------------------------------------------------------------
def test_route_preflight_marks_qc_absent_up_front(tmp_path, monkeypatch):
    from studio import stock_exchange as sx
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "repo")
    job = tmp_path / "job"; (job / "build").mkdir(parents=True); (job / "state.json").write_text("{}", encoding="utf-8")
    r = vq.route_preflight({"video_qc_mode": "enforce"}, job, print, prober=lambda cfg, a: (False, "signed out"))
    assert r["ok"] is False and vq.job_disabled(job)
    job2 = tmp_path / "job2"; (job2 / "build").mkdir(parents=True); (job2 / "state.json").write_text("{}", encoding="utf-8")
    r2 = vq.route_preflight({"video_qc_mode": "enforce"}, job2, print, prober=lambda cfg, a: (True, "ok"))
    assert r2["ok"] is True and not vq.job_disabled(job2)


def test_pending_gate_only_when_qc_alive(tmp_path, monkeypatch):
    job = tmp_path; (job / "build").mkdir(); (job / "state.json").write_text("{}", encoding="utf-8")
    clip = job / "c.mp4"; clip.write_bytes(b"\0" * 100)
    vq.mark_pending(job, bid="b1", rung="stock", clip=clip, prompt="p", vo="v", real=True, people=())
    cfg = {"video_qc_mode": "enforce"}
    vq.save_store(job, {"disabled": True, "records": []})
    r = vq.pending_gate(cfg, job, print)
    assert r["skipped"] and r["left"] == 1          # QC absent: nothing checked, still flagged
    vq.save_store(job, {"disabled": False, "records": []})
    monkeypatch.setattr(vq, "gate_beat", lambda *a, **k: ("allow", {"verdict": "PASS"}))
    r = vq.pending_gate(cfg, job, print)
    assert r["checked"] == 1 and r["left"] == 0 and vq.load_pending(job)["b1"]["verdict"] == "PASS"


# item 4 ---------------------------------------------------------------------------------------------------------------
def test_fit_check_ignores_cinematic_wording():
    assert "never a reason to lower the score" in conveyor.CHECK
    c = {"pool": {"subject": "Capitol building", "queries": ["capitol building dome"]},
         "shot": "The US Capitol at dusk, shot on an 85mm lens, shallow depth of field, golden hour, cinematic. More."}
    fs = conveyor.fit_shot(c)
    assert fs.startswith("Capitol building:") and "85mm" not in fs and "cinematic" not in fs.lower()


def test_borderline_subject_goes_to_koda_only_when_qc_alive(tmp_path, monkeypatch):
    job = tmp_path; (job / "build").mkdir()
    c = {"cfg": {"video_qc_mode": "enforce"}, "job": job, "meta": {"score": 2}}
    monkeypatch.setattr(vq, "enforce_on", lambda cfg: True)
    assert conveyor._koda_decides(c, "does not clearly show the Capitol (a dome)")
    assert not conveyor._koda_decides(c, "broken or watermarked (x)")
    assert not conveyor._koda_decides(dict(c, meta={"score": 1}), "fit 1/3, needs 2 (x)")
    vq.save_store(job, {"disabled": True, "records": []})
    assert not conveyor._koda_decides(c, "does not clearly show the Capitol (a dome)")


# item 5 ---------------------------------------------------------------------------------------------------------------
def test_stranded_jobs_are_found(tmp_path):
    now = time.time()
    day = time.strftime("%Y%m%d", time.localtime(now))
    for jid, st in ((f"{day}_000001", {"status": "queued"}), (f"{day}_000002", {"status": "error", "auto_retries": 3}),
                    (f"{day}_000003", {"status": "done"}), (f"{day}_000004", {"status": "error", "auto_retries": 3, "crash_resumed": True})):
        (tmp_path / jid).mkdir(); f = tmp_path / jid / "state.json"; f.write_text(json.dumps(st), encoding="utf-8")
        import os; os.utime(f, (now - 3600, now - 3600))
    got = {j: k for j, _, k in stall_guard.stranded(tmp_path, now)}
    assert got == {f"{day}_000001": "queued", f"{day}_000002": "crash_loop"}


def test_quiet_job_is_flagged_before_the_hang_limit(tmp_path):
    class J:
        dir = tmp_path; state = {"status": "running", "stage": "conveyor"}; lines = []
        def log(self, m): self.lines.append(m)
        def save(self, **k): self.state.update(k)
    j = J(); (tmp_path / "log.txt").write_text("x", encoding="utf-8"); (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    old = time.time() - 25 * 60
    import os; os.utime(tmp_path / "log.txt", (old, old))
    class S:
        current = "j1"
        def job(self, jid): return j
    g = stall_guard.Guard.__new__(stall_guard.Guard)
    g.studio = S(); g.watch = {}; g.flagged = {}; g.warned = {}; g.idle_since = None; g.last_scan = 0.0
    g.tick({"stall_guard": True})
    assert any("STALL WARNING" in m for m in j.lines) and "j1" not in g.flagged


# item 6 ---------------------------------------------------------------------------------------------------------------
def test_provenance_label_names_rung_and_provider():
    lab, rec = edit.provenance_label({"b": {"rung": "stock", "provider": "Pexels", "licence": "Pexels License", "id": 7}},
                                     {}, "b")
    assert lab == "Made by: rung stock · provider Pexels · licence Pexels License · id 7" and rec["provider"] == "Pexels"
    lab2, _ = edit.provenance_label({}, {"c": {"rung": "ai_image", "made_with": "[AI image (cloudflare)] a man"}}, "c")
    assert "rung ai_image" in lab2 and "AI image (cloudflare)" in lab2


# item 7 ---------------------------------------------------------------------------------------------------------------
def test_still_gets_its_own_labelled_mp4(tmp_path):
    from studio import media
    img = tmp_path / "p.jpg"
    media.ff("-f", "lavfi", "-i", "testsrc=size=640x360:rate=1", "-frames:v", "1", str(img), timeout=60)
    rel = pm.still_mp4(tmp_path, "s0_1", img, 2.0, "a quiet harbour", "makers", "cloudflare")
    out = tmp_path / rel
    assert out.is_file() and abs((media.dur(out) or 0) - 2.0) < 0.2
    import subprocess
    tags = subprocess.run([media._bin("ffprobe"), "-v", "error", "-show_entries", "format_tags=comment", "-of", "csv=p=0", str(out)],
                          capture_output=True, text=True, timeout=30).stdout
    assert "beat=s0_1" in tags and "rung=makers" in tags


# item 8 ---------------------------------------------------------------------------------------------------------------
def test_rung_yield_splits_reject_reasons(tmp_path, monkeypatch):
    d = tmp_path / "build" / "conveyor"; d.mkdir(parents=True)
    st = {"b1": {"rung": "stock", "tries": [{"rung": "source", "ok": False, "secs": 0, "why": "not primary-source evidence (role context)"},
                                            {"rung": "stock", "ok": True, "secs": 4.0, "why": "ok", "provider": "Pexels",
                                             "rejects": ["faces", "subject"]}]},
          "b2": {"rung": "card", "tries": [{"rung": "stock", "ok": False, "secs": 2.0, "why": "video QC absent - next rung"},
                                           {"rung": "koda", "ok": False, "secs": 1.0, "why": "Koda clip rejected: fit 1/3, needs 2 (x)"},
                                           {"rung": "flow", "ok": False, "secs": 0, "why": "not in this video's Flow batch"}]}}
    (d / "state.json").write_text(json.dumps(st), encoding="utf-8")
    monkeypatch.setattr(conveyor, "_dir", lambda job, *sub: d)
    y = conveyor.rung_yield(tmp_path)
    assert y["stock"]["attempts"] == 2 and y["stock"]["fired"] == 1 and y["stock"]["yield_pct"] == 50.0
    assert y["stock"]["rejects"]["faces"] == 1 and y["stock"]["rejects"]["subject"] == 1 and y["stock"]["rejects"]["qc_absent"] == 1
    assert y["source"]["rejects"]["licence"] == 1 and y["koda"]["rejects"]["subject"] == 1
    assert y["flow"]["rejects"]["not_applicable"] == 1 and y["stock"]["providers"] == {"Pexels": 1}


def test_stock_breaker_ignores_fit_rejections(tmp_path, monkeypatch):
    conveyor._STOCK_MISSES.clear()
    monkeypatch.setattr(conveyor, "_r_koda", lambda c: (None, "no Koda clip"))
    monkeypatch.setattr(conveyor, "_stock_try", lambda c, cands, strict, label: (None, "stock: none of 3 candidate(s) passed"))
    monkeypatch.setattr(conveyor, "_read", lambda p, default: {"b": [{"id": 1}]})
    c = {"job": tmp_path, "cfg": {"stock_breaker_misses": 2}, "bid": "b", "log": print, "pool": {}, "shot": "", "vo": ""}
    for _ in range(5):
        out, why = conveyor._r_stock(dict(c))
    assert "stock off" not in why and conveyor._STOCK_MISSES.get(str(tmp_path), 0) == 0


def test_preflight_runs_every_check_even_if_one_probe_breaks(tmp_path, monkeypatch):
    """Job 20261220_093402: wangp.quick_available called a missing urls() -> NameError killed the whole preflight."""
    from studio import wangp, flow_batch, rung_guard, revisit
    assert wangp.urls({"wangp_mcp": "http://x/mcp"})[0] == "http://x/mcp"
    monkeypatch.setattr(wangp, "installed", lambda cfg: True)
    monkeypatch.setattr(wangp, "quick_available", lambda cfg: (_ for _ in ()).throw(NameError("urls")))
    monkeypatch.setattr(flow_batch, "enabled", lambda cfg: (True, ""))
    monkeypatch.setattr(vq, "route_preflight", lambda cfg, job, log=print: {"ok": True, "why": "answering"})
    job = tmp_path / "j"; (job / "build").mkdir(parents=True); (job / "state.json").write_text("{}", encoding="utf-8")
    (job / "src").mkdir(); (job / "src" / "meta.json").write_text(json.dumps({"source_kind": "text"}), encoding="utf-8")
    logs = []
    pf = pm.preflight_services({"video_qc_mode": "enforce"}, job, logs.append, mode="short")
    assert pf["services"]["source"]["ok"] is False and pf["qc_accounts"]["koda"]["ok"] is True
    assert any("WanGP check failed" in m for m in logs) and any("RUNG OFF: source" in m for m in logs)
