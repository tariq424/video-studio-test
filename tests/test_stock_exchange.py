"""Muse stock requests through claude-exchange (owner 2026-12-10): beats stock could not fill are noted, ONE batch per job is
pushed, a delivered + verified clip re-splices only its beat with provenance; not_found / bad files keep the fallback."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from studio import stock_exchange as sx, director


def _git(*a, cwd=None):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture
def exch(tmp_path):
    """A clone of a local bare remote standing in for tariq424/claude-exchange."""
    bare = tmp_path / "remote.git"; _git("init", "--bare", "-b", "main", str(bare))
    rp = tmp_path / "claude-exchange"; _git("clone", str(bare), str(rp))
    for a in (("config", "user.email", "t@example.invalid"), ("config", "user.name", "t")):
        _git(*a, cwd=rp)
    (rp / "stock_requests").mkdir(); (rp / "stock_results").mkdir()
    (rp / "README.md").write_text("portal", encoding="utf-8")
    _git("add", "-A", cwd=rp); _git("commit", "-m", "seed", cwd=rp); _git("push", "-u", "origin", "main", cwd=rp)
    # conveyor_beat_secs 0: these plans predate folding (Grok spec 12-16 asks Koda only for picture beats - tested apart)
    return {"stock_exchange": True, "claude_exchange_dir": str(rp), "conveyor_beat_secs": 0}, rp, bare


def _job(tmp_path, name="20261210_120000"):
    job = tmp_path / "jobs" / name; (job / "assets").mkdir(parents=True); (job / "build").mkdir()
    (job / "state.json").write_text(json.dumps({"status": "finished"}), encoding="utf-8")
    plan = {"sections": [{"visuals": [
        {"id": "s1_4", "prompt": "A tired woman holds her head at a kitchen table, 16:9, photorealistic, cinematic lighting",
         "director": {"vo": "Many people get headaches after long screen days."}},
        {"id": "s2_1", "prompt": "Rain on a city street at night, photorealistic", "director": {"vo": "The storm rolled in."}},
        {"id": "s3_2", "prompt": "A man speaking at a podium", "director": {"vo": "Joe Kent told reporters he would resign."}},
        {"id": "s4_1", "prompt": "a chart", "director": {"vo": "Prices rose 40 percent in 2024."}}]}]}
    (job / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return job


def test_note_only_unfilled_beats_and_no_stand_in(tmp_path, exch):
    cfg, _, _ = exch; job = _job(tmp_path)
    assert sx.note(job, "long", "s1_4", "card", cfg=cfg)
    assert not sx.note(job, "long", "s1_5", "flow_batch", cfg=cfg)      # a local picture that worked: Koda is not asked
    assert not sx.note(job, "long", "s2_1", "stock", cfg=cfg)           # stock already filled it
    assert sx.note(job, "long", "s3_2", "card", cfg=cfg)          # Phase A: asked, naming the person + context
    led = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))
    e = led["requests"][f"{job.name}_s1_4"]
    assert e["query"].startswith("A tired woman holds her head") and "photorealistic" not in e["query"]
    assert e["people_allowed"] is True and e["fallback_used"] == "card" and e["orient"] == "landscape"
    assert e["target_path"] == str(job / "assets" / "s1_4_stock.mp4")
    assert list(led["requests"]) == [f"{job.name}_s1_4", f"{job.name}_s3_2"]
    k = led["requests"][f"{job.name}_s3_2"]
    assert "Joe Kent" in k["people_named"] and "Joe Kent" in k["ask"] and k["provenance"] and k["context"]


def test_provenance_hook_notes(tmp_path, exch, monkeypatch):
    cfg, _, _ = exch; job = _job(tmp_path)
    from studio import config
    monkeypatch.setattr(config, "load", lambda: cfg)
    director.provenance(job, "long", "s1_4", "context", "card", ["x.jpg"], lambda m: None)
    director.provenance(job, "long", "s2_1", "context", "stock", ["y.mp4"], lambda m: None)
    led = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))
    assert list(led["requests"]) == [f"{job.name}_s1_4"]


def test_one_batch_per_job_pushed(tmp_path, exch):
    cfg, rp, bare = exch; job = _job(tmp_path)
    sx.note(job, "long", "s1_4", "card", cfg=cfg)
    out = sx.send(cfg, job, log=lambda m: None)
    assert out and out.parent.name == "stock_requests"
    assert sx.send(cfg, job, log=lambda m: None) is None                 # nothing new: no second batch
    # owner 2026-12-10: a beat whose local picture fails later still reaches Muse, in the job's late batch (same cap)
    b = json.loads(out.read_text(encoding="utf-8"))
    assert b["schema"] == sx.BATCH and b["job_id"] == job.name and len(b["requests"]) == 1
    # pushed: the remote has exactly one request file
    files = subprocess.run(["git", "--git-dir", str(bare), "ls-tree", "-r", "--name-only", "main"],
                           capture_output=True, text=True).stdout.split()
    assert [f for f in files if f.startswith("stock_requests/")] == [f"stock_requests/{out.name}"]
    assert json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["sent"]["pushed"] is True
    assert sx.note(job, "long", "s2_1", "card", cfg=cfg)
    late = sx.send(cfg, job, log=lambda m: None)
    assert late and [r["beat"] for r in json.loads(late.read_text(encoding="utf-8"))["requests"]] == ["s2_1"]


def test_no_requests_no_batch(tmp_path, exch):
    cfg, rp, _ = exch; job = _job(tmp_path)
    assert sx.send(cfg, job, log=lambda m: None) is None
    assert not list((rp / "stock_requests").glob("*.json"))


def _deliver(rp, entry, status="delivered", body=b"\x00fakevideo" * 100, sha=None):
    p = Path(entry["target_path"])
    if status == "delivered": p.write_bytes(body)
    res = {"schema": sx.RESULT, "request_id": entry["request_id"], "status": status, "target_path": entry["target_path"],
           "source": "pexels", "page_url": "https://www.pexels.com/video/x-7297963/", "licence": "Pexels License",
           "bytes": len(body), "sha256": sha or hashlib.sha256(body).hexdigest(), "people_check": "stand-in ok"}
    (rp / "stock_results" / f"{entry['request_id']}.json").write_text(json.dumps(res), encoding="utf-8")
    _git("add", "-A", cwd=rp); _git("commit", "-m", "result", cwd=rp); _git("push", cwd=rp)


def _sent_job(tmp_path, cfg, beats=("s1_4",)):
    job = _job(tmp_path)
    for b in beats: sx.note(job, "long", b, "card", cfg=cfg)
    sx.send(cfg, job, log=lambda m: None)
    return job, json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"]


def test_delivered_splices_only_that_beat_with_provenance(tmp_path, exch, monkeypatch):
    cfg, rp, _ = exch
    job, reqs = _sent_job(tmp_path, cfg, ("s1_4", "s2_1x"))
    e = reqs[f"{job.name}_s1_4"]
    calls = []
    from studio import edit, review, gpu_lock, media
    import contextlib
    monkeypatch.setattr(media, "ok", lambda p, *a, **k: Path(p).is_file())
    monkeypatch.setattr(edit, "kind", lambda j: "explainer")
    monkeypatch.setattr(edit, "workspace", lambda j, k=None: Path(j) / "longedit")
    monkeypatch.setattr(edit, "open_beat", lambda j, b, c, l: calls.append(("open", b)))
    monkeypatch.setattr(review, "supply", lambda ws, b, src, tag, c, l, **k: calls.append(("supply", b, src, tag)) or "c9")
    monkeypatch.setattr(edit, "apply_batch", lambda j, items, c, l: calls.append(("apply", [(b, cids) for b, cids, _ in items])))
    monkeypatch.setattr(edit, "slot_for", lambda j, b, k=None: b)   # 01-01: shot id -> editor slot (identity here)
    monkeypatch.setattr(gpu_lock, "holder", lambda **k: contextlib.nullcontext())
    _deliver(rp, e)
    assert sx.poll(cfg, job.parent, log=lambda m: None, busy=lambda: True) == 0 and not calls   # never during a job
    assert sx.poll(cfg, job.parent, log=lambda m: None) == 1
    assert calls == [("open", "s1_4"), ("supply", "s1_4", e["target_path"], "STOCK · Pexels"), ("apply", [("s1_4", ["c9"])])]
    prov = json.loads((job / "build" / "provenance.json").read_text(encoding="utf-8"))
    assert prov["s1_4"]["rung"] == "stock_exchange" and prov["s1_4"]["assets"] == ["assets/s1_4_stock.mp4"]
    led = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))
    assert led["requests"][e["request_id"]]["closed"]["spliced"] is True
    from studio.pipeline import Job
    assert Job(job).state.get("edit_target") == "short"      # restored
    assert sx.poll(cfg, job.parent, log=lambda m: None) == 0  # closed: never spliced twice


def test_bad_file_and_not_found_keep_fallback(tmp_path, exch, monkeypatch):
    cfg, rp, _ = exch
    job, reqs = _sent_job(tmp_path, cfg, ("s1_4",))
    e = reqs[f"{job.name}_s1_4"]
    from studio import media
    monkeypatch.setattr(media, "ok", lambda p, *a, **k: True)
    monkeypatch.setattr(sx, "apply_one", lambda *a, **k: pytest.fail("must not splice"))
    _deliver(rp, e, sha="0" * 64)
    assert sx.poll(cfg, job.parent, log=lambda m: None) == 0
    # DOTRECOVERY 01-01: a delivered file that does not match is not closed for good - it stays open and reconcile re-asks it
    ent = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][e["request_id"]]
    assert not ent.get("closed") and not sx.verify(ent, json.loads((rp / "stock_results" / f"{e['request_id']}.json").read_text(encoding="utf-8")))[0]

    job2 = _job(tmp_path, "20261210_130000"); sx.note(job2, "long", "s1_4", "card", cfg=cfg); sx.send(cfg, job2, log=lambda m: None)
    e2 = json.loads((job2 / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][f"{job2.name}_s1_4"]
    _deliver(rp, e2, status="not_found")
    assert sx.poll(cfg, job2.parent, log=lambda m: None) == 0
    assert json.loads((job2 / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][e2["request_id"]]["closed"]["status"] == "not_found"


def test_missing_repo_never_raises(tmp_path):
    cfg = {"stock_exchange": True, "claude_exchange_dir": str(tmp_path / "nope")}
    job = _job(tmp_path); sx.note(job, "long", "s1_4", "card", cfg=cfg)
    assert sx.send(cfg, job, log=lambda m: None) is None
    assert not json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8")).get("sent")


def test_stock_faces_are_open():
    from studio import short_variety as sv
    assert sv._open({"tag": "STOCK · Pexels", "src": "x.mp4"})
    assert not sv._open({"tag": "GENERATED · FLOW", "src": "x.jpg"})


def test_low_res_is_asked_for_and_upscaled_not_refused(tmp_path, exch, monkeypatch):
    """owner 2026-12-10: never demand 1080p; a 480p archive clip beats a fallback picture - Real-ESRGAN, whole over a blur."""
    cfg, _, _ = exch; job = _job(tmp_path)
    sx.note(job, "long", "s1_4", "card", cfg=cfg)
    e = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][f"{job.name}_s1_4"]
    assert e["min_height"] <= 480 and e["low_res_ok"] is True and e["prefer_height"] == 1080
    assert "sites" not in e and e["ask"] == f"Find a free stock video of {e['query']} that allows commercial use."
    from studio import grok_rung, media
    src = Path(e["target_path"]); src.write_bytes(b"x")
    seen = {}
    monkeypatch.setattr(grok_rung, "_dims", lambda p: (654, 480, 30.0))
    monkeypatch.setattr(media, "ff", lambda *a, **k: Path(a[-1]).write_bytes(b"cut"))
    monkeypatch.setattr(grok_rung, "upscale", lambda c, p, w, l, W, H, job=None: seen.setdefault("up", (W, H)) and Path(p).with_name("up.mp4"))
    monkeypatch.setattr(grok_rung, "fit_frame", lambda s, o, l, W, H: seen.setdefault("fit", Path(s).name) and Path(o))
    out = sx._fit(cfg, job, "long", e, 7.5, lambda m: None, "Public domain")
    assert out.name == "fit.mp4" and seen == {"up": (1920, 1080), "fit": "up.mp4"}
    monkeypatch.setattr(grok_rung, "_dims", lambda p: (1920, 1080, 30.0))
    assert sx._fit(cfg, job, "long", e, 7.5, lambda m: None, "Pexels License") == src      # full size: used as it is


def test_upscale_only_when_the_licence_allows_changes(tmp_path, exch, monkeypatch):
    """owner 2026-12-10: upscaling may break a licence - ND / SA / unknown: shown as it is in a framed window; NC refused."""
    for lic, ok in [("Public domain (U.S. federal government work)", True), ("CC BY 4.0", True), ("Pexels License", True),
                    ("CC0 1.0", True), ("CC BY-SA 4.0", False), ("CC BY-ND 3.0", False), ("", False), ("CC BY-NC 2.0", False)]:
        assert sx.may_modify(lic) is ok, lic
    cfg, _, _ = exch; job = _job(tmp_path)
    sx.note(job, "long", "s1_4", "card", cfg=cfg)
    e = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][f"{job.name}_s1_4"]
    from studio import grok_rung, media
    Path(e["target_path"]).write_bytes(b"x")
    monkeypatch.setattr(grok_rung, "_dims", lambda p: (654, 480, 30.0))
    monkeypatch.setattr(media, "ff", lambda *a, **k: Path(a[-1]).write_bytes(b"f" * 6000))
    monkeypatch.setattr(grok_rung, "upscale", lambda *a, **k: pytest.fail("must not upscale"))
    assert sx._fit(cfg, job, "long", e, 7.5, lambda m: None, "CC BY-SA 4.0").name == "framed.mp4"
    res = {"schema": sx.RESULT, "target_path": e["target_path"], "licence": "CC BY-NC 2.0"}
    assert sx.verify(e, res)[0] is False


def _with_short(job):
    (job / "short").mkdir(exist_ok=True)
    (job / "short" / "plan.json").write_text(json.dumps({"sections": [
        {"id": "b1", "vo": "Your phone knows more than you think.", "queries": ["person scrolling phone at night"],
         "template_prompt": "A person scrolling a phone in bed at night"},
        {"id": "b2", "vo": "Here is what he said.", "source_visual": {"start": 3}},
        {"id": "cta", "vo": "Follow", "cta": True}]}), encoding="utf-8")
    return job


def test_plan_batch_has_every_picture_beat_once(tmp_path, exch):
    """owner 2026-12-10 ("your first job is planning"): one batch at the end of planning, the Short's and explainer's beats."""
    cfg, rp, bare = exch; job = _with_short(_job(tmp_path))
    out = sx.send_plan(cfg, job, log=lambda m: None)
    b = json.loads(out.read_text(encoding="utf-8"))
    ids = [r["request_id"] for r in b["requests"]]
    assert f"{job.name}_short_b1" in ids and f"{job.name}_s1_4" in ids and f"{job.name}_s2_1" in ids
    assert f"{job.name}_short_b2" not in ids                 # the source moment itself
    assert f"{job.name}_s3_2" in ids                         # Phase A: named person is asked
    assert f"{job.name}_s4_1" not in ids                     # figures beat
    assert sx.send_plan(cfg, job, log=lambda m: None) is None and sx.send(cfg, job, log=lambda m: None) is None
    assert not sx.note(job, "long", "s1_4", "card", cfg=cfg)
    # a beat the build filled with real footage: its request closes, a late clip would replace nothing
    sx.note(job, "long", "s2_1", "stock", cfg=cfg)
    led = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))
    assert led["requests"][f"{job.name}_s2_1"]["closed"]["status"] == "filled_in_build"


def test_clip_back_in_time_is_used_in_the_build(tmp_path, exch, monkeypatch):
    cfg, rp, _ = exch; job = _job(tmp_path)
    sx.send_plan(cfg, job, log=lambda m: None)
    e = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][f"{job.name}_s1_4"]
    from studio import media
    monkeypatch.setattr(media, "ok", lambda p, *a, **k: Path(p).is_file())
    assert sx.ready(cfg, job, "long", "s1_4") is None        # nothing back yet: the ladder never waits
    _deliver(rp, e); sx._pulled["t"] = 0
    got = sx.ready(cfg, job, "long", "s1_4", log=lambda m: None)
    assert got and str(got[0]) == e["target_path"] and got[1]["source"] == "pexels"
    c = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"][e["request_id"]]["closed"]
    assert c["in_build"] is True
    monkeypatch.setattr(sx, "apply_job", lambda *a, **k: pytest.fail("used in the build: never spliced after"))
    assert sx.poll(cfg, job.parent, log=lambda m: None) == 0


def test_late_clips_go_in_one_edit(tmp_path, exch, monkeypatch):
    """owner 2026-12-10 ("why one beat at a time?"): all late clips of a video -> ONE apply_batch."""
    cfg, rp, _ = exch; job = _job(tmp_path)
    sx.send_plan(cfg, job, log=lambda m: None)
    reqs = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"]
    for b in ("s1_4", "s2_1"): _deliver(rp, reqs[f"{job.name}_{b}"], body=f"clip {b}".encode() * 50)
    from studio import media
    monkeypatch.setattr(media, "ok", lambda p, *a, **k: True)
    calls = []
    monkeypatch.setattr(sx, "apply_job", lambda c, j, items, log=None: calls.append(sorted(e["beat"] for e, _ in items)) or len(items))
    assert sx.poll(cfg, job.parent, log=lambda m: None) == 2
    assert calls == [["s1_4", "s2_1"]]


def test_muse_gets_a_capped_count_in_small_batches(tmp_path, monkeypatch):
    rp = tmp_path / "exch"; (rp / ".git").mkdir(parents=True)
    job = tmp_path / "jobs" / "20261210_130000"; (job / "build").mkdir(parents=True)
    reqs = {f"r{i}": {"request_id": f"r{i}", "kind": "short" if i < 3 else "explainer", "query": f"scene {i}"} for i in range(40)}
    reqs["r39"]["query"] = "scene 5"                                   # one search term is asked once
    (job / "build" / sx.LEDGER).write_text(json.dumps({"requests": reqs}), encoding="utf-8")
    git = []
    class P: returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sx, "_git", lambda rp_, *a: git.append(a) or P())
    monkeypatch.setattr(sx, "repo", lambda cfg: rp)
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    sx.send({"koda_stock_max": 12, "koda_batch_size": 6, "koda_rolling_batches": False}, job, log=lambda m: None)   # a cap still works when one is set (default: none, 2026-12-16)
    files = sorted((rp / "stock_requests").glob("*.json"))
    sent = [r for f in files for r in json.loads(f.read_text(encoding="utf-8"))["requests"]]
    assert len(files) == 2 and len(sent) == 12 and all(len(json.loads(f.read_text())["requests"]) <= 6 for f in files)
    ids = [r["request_id"] for r in sent]
    assert ids[:3] == ["r0", "r1", "r2"] and "r39" not in ids and "r3" in ids and "r38" in ids   # Short first, spread to the end
    led = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))
    assert sum(1 for e in led["requests"].values() if (e.get("closed") or {}).get("status") == "not_asked") == 28
    assert sum(1 for a in git if a[0] == "push") == 1


def test_a_known_persons_clip_is_never_changed_and_is_not_re_judged(tmp_path, monkeypatch):
    from studio import grok_rung
    src = tmp_path / "s1_stock.mp4"; src.write_bytes(b"x")
    entry = {"beat": "s1", "target_path": str(src), "person": "Jimmy Carter", "unmodified": True}
    monkeypatch.setattr(grok_rung, "_dims", lambda p: (654, 480, 10))
    framed = []
    monkeypatch.setattr(sx, "_framed", lambda s_, out, W, H, keep: framed.append(out) or out)
    monkeypatch.setattr(grok_rung, "upscale", lambda *a, **k: pytest.fail("a known person's clip was upscaled"))
    sx._fit({}, tmp_path, "long", entry, 6, lambda m: None, licence="Public domain")   # PD would allow it; the person rule wins
    assert framed
    monkeypatch.setattr(sx, "_shows_face", lambda p: False)
    from studio import media
    monkeypatch.setattr(media, "ok", lambda p, *a: True)
    ok, why = sx.verify(entry, {"schema": sx.RESULT, "status": "delivered", "target_path": str(src), "licence": "Public domain"})
    assert ok, why   # harness rule 5 (12-22): a delivered clip is used as delivered - no face re-judge of ours


def test_a_failed_job_that_may_be_resumed_is_never_spliced(tmp_path, exch, monkeypatch):
    """2026-12-26 job 20261226_133645: the watchdog marked it "error" at assemble; Studio, idle, spliced 3 late Koda clips
    into it under the GPU lock while the job was resumed, and the resumed assemble waited on that lock for 35 min. Only a
    finished job is spliced."""
    cfg, rp, _ = exch
    job, reqs = _sent_job(tmp_path, cfg, ("s1_4",))
    from studio import media
    monkeypatch.setattr(media, "ok", lambda p, *a, **k: Path(p).is_file())
    spliced = []
    monkeypatch.setattr(sx, "apply_job", lambda c, j, items, log=print: spliced.append(j) or len(items))
    _deliver(rp, reqs[f"{job.name}_s1_4"])
    for st in ("error", "stopped", "paused"):
        (job / "state.json").write_text(json.dumps({"status": st}), encoding="utf-8")
        assert sx.poll(cfg, job.parent, log=lambda m: None) == 0 and not spliced, st
    (job / "state.json").write_text(json.dumps({"status": "finished"}), encoding="utf-8")
    assert sx.poll(cfg, job.parent, log=lambda m: None) == 1 and spliced
