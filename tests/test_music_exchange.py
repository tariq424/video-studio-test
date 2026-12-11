"""owner 2026-12-11: music is asked of Koda through the exchange (one batch per job), delivered tracks are mixed, and our own
Gemini browser is never tried."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import music, music_exchange as mx, stock_exchange as sx  # noqa: E402


def _git(d, *a):
    subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)


def _setup(tmp_path, monkeypatch):
    bare = tmp_path / "remote.git"; subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    rp = tmp_path / "exchange"; subprocess.run(["git", "clone", "-q", str(bare), str(rp)], check=True, capture_output=True)
    _git(rp, "config", "user.email", "t@t"); _git(rp, "config", "user.name", "t")
    (rp / "README.md").write_text("x"); _git(rp, "add", "."); _git(rp, "commit", "-qm", "init"); _git(rp, "push", "-q", "origin", "HEAD")
    job = tmp_path / "jobs" / "20261211_120000"; (job / "build").mkdir(parents=True); (job / "state.json").write_text("{}")
    cfg = {"claude_exchange_dir": str(rp), "music_dir": str(tmp_path / "music"), "music_wait_min": 0}
    monkeypatch.setattr(music, "moods_for", lambda cfg, text, log: ("tense", "somber"))
    return cfg, rp, job


def test_one_batch_per_job_with_a_hook_and_bed_per_video(tmp_path, monkeypatch):
    cfg, rp, job = _setup(tmp_path, monkeypatch)
    lines = []
    out = mx.send(cfg, job, {"long": "Gold Is Leaving New York: France pulled its gold", "short": "Gold: France"}, lines.append)
    b = json.loads(out.read_text(encoding="utf-8"))
    assert out.parent.name == "music_requests" and b["schema"] == "music-request-batch/1" and b["job_id"] == job.name
    ids = [r["request_id"] for r in b["requests"]]
    assert ids == [f"{job.name}_music_long_hook", f"{job.name}_music_long_bed", f"{job.name}_music_short_hook", f"{job.name}_music_short_bed"]
    r = b["requests"][1]
    assert "instrumental" in r["prompt"] and "no vocals" in r["prompt"] and "Gold Is Leaving New York" in r["prompt"]
    assert r["target_path"].endswith("music_long_bed.mp3") and r["duration_sec"] == 90
    assert any("made with: [Gemini via Koda]" in l for l in lines)
    assert "Short" in b["requests"][3]["prompt"] and "explainer" not in b["requests"][3]["prompt"]
    assert "explainer" in b["requests"][0]["prompt"]
    assert mx.send(cfg, job, {"long": "again"}, lines.append) is None   # each video asked once
    log = subprocess.run(["git", "-C", str(rp), "log", "--oneline"], capture_output=True, text=True).stdout
    assert "music requests" in log


def _deliver(rp, job, slot, status="delivered", body=b"ID3" + b"\0" * 4000, notes=""):
    t = mx._read(job)["tracks"][slot]
    f = Path(t["target_path"]); f.parent.mkdir(parents=True, exist_ok=True)
    if status == "delivered": f.write_bytes(body)
    res = {"request_id": t["request_id"], "status": status, "notes": notes,
           **({"sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)} if status == "delivered" else {})}
    d = rp / "music_results"; d.mkdir(exist_ok=True); (d / f"{t['request_id']}.json").write_text(json.dumps(res))


def test_a_delivered_track_is_used_and_joins_the_library(tmp_path, monkeypatch):
    cfg, rp, job = _setup(tmp_path, monkeypatch)
    mx.send(cfg, job, {"long": "Gold: France"}, print)
    _deliver(rp, job, "long_hook"); _deliver(rp, job, "long_bed", status="refused", notes="I can't make that")
    monkeypatch.setattr(sx, "_pull", lambda rp, every=30: None)
    from studio import media
    monkeypatch.setattr(media, "dur", lambda p: 20.0)
    lines = []
    h, b, hm, bm = music.from_koda(cfg, job / "output" / "x.mp4", "long", lines.append)
    assert h and h.parent.name == "hook" and "koda" in h.name and hm == "tense"
    assert b is None and any("refused" in l and "I can't make that" in l for l in lines)
    lib = music.library(cfg)
    assert [x["source"] for x in lib] == ["koda"] and "instrumental" in lib[0]["desc"]


def test_a_track_in_flight_falls_back_without_hanging(tmp_path, monkeypatch):
    cfg, rp, job = _setup(tmp_path, monkeypatch)
    mx.send(cfg, job, {"long": "Gold"}, print)
    lines = []
    assert mx.ready(cfg, job, "long_hook", lines.append, wait=0) is None
    assert any("still in flight" in l for l in lines)


def test_a_wrong_file_is_refused(tmp_path, monkeypatch):
    cfg, rp, job = _setup(tmp_path, monkeypatch)
    mx.send(cfg, job, {"long": "Gold"}, print)
    _deliver(rp, job, "long_hook")
    Path(mx._read(job)["tracks"]["long_hook"]["target_path"]).write_bytes(b"other")
    monkeypatch.setattr(sx, "_pull", lambda rp, every=30: None)
    assert mx.ready(cfg, job, "long_hook", print) is None


def test_our_own_gemini_browser_is_not_tried(tmp_path, monkeypatch):
    from studio import music_gen
    called = []
    monkeypatch.setattr(music_gen, "allowed", lambda cfg: True)
    monkeypatch.setattr(music_gen, "generate", lambda *a, **k: called.append(1))
    import random
    music.choose({"music_dir": str(tmp_path / "m")}, "hook", "tense", random.Random(1), print)
    assert called == []
