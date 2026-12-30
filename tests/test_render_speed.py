"""Render speed (owner, 2026-11-19): long videos render in parallel pieces, finished pieces survive a resume, temp copies are
cleaned up, and slow jobs are reported.
Owner 2026-11-29: a finished piece is never thrown away; a failed or stuck piece is retried on its own; only a piece that keeps
failing stops the job, and Resume then renders just what is missing."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import explainer, media, short  # noqa: E402

FAKE = r'''
import json, os, subprocess, sys, time
from pathlib import Path
args = sys.argv[1:]
here = Path(__file__).parent
plan = json.loads((here / "plan.json").read_text())
if args[0] == "bundle":
    out = Path(next(a.split("=", 1)[1] for a in args if a.startswith("--out-dir=")))
    out.mkdir(parents=True, exist_ok=True); (out / "index.html").write_text("x")
    with open(here / "calls.txt", "a") as f: f.write("bundle\n")
    sys.exit(0)
out = args[3]
a, b = map(int, next(x.split("=", 1)[1] for x in args if x.startswith("--frames=")).split("-"))
wav = next(x.split("=", 1)[1] for x in args if x.startswith("--separate-audio-to="))
key = f"{a}-{b}"
with open(here / "calls.txt", "a") as f: f.write(key + "\n")
n = sum(1 for l in (here / "calls.txt").read_text().splitlines() if l == key)
mode = plan.get(key, [])
mode = mode[n - 1] if n - 1 < len(mode) else "ok"
print(f"Rendered 1/{b - a + 1}", flush=True)
if mode == "crash":
    print("Error: Target closed (page crashed)", flush=True); print("    at ik (node_modules/react-dom/x.js:1)", flush=True); sys.exit(1)
if mode == "hang":
    time.sleep(120); sys.exit(1)
secs = (b - a + 1) / 30
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x204060:s=64x36:r=30:d={secs}", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", out], check=True)
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={secs}",
                "-ac", "2", "-c:a", "pcm_s16le", wav], check=True)
print(f"Rendered {b - a + 1}/{b - a + 1}", flush=True)
'''


def test_only_long_videos_are_split():
    assert explainer.parallel_parts({"render_parallel": 3}, 600) == 3
    assert explainer.parallel_parts({}, 600) == 3                      # on by default
    assert explainer.parallel_parts({"render_parallel": 3}, 100) == 1  # a Short-length video: bundling would cost more
    assert explainer.parallel_parts({"render_parallel": 1}, 3000) == 1


def test_pieces_are_short_so_a_crash_costs_little():
    parts = explainer.segments(34757, 3)                                # the 19-min Bait explainer
    assert parts[0][0] == 0 and parts[-1][1] == 34756
    assert all(b2 == a1 - 1 for (_, b2), (a1, _) in zip(parts, parts[1:]))      # no gap, no overlap
    assert max(b - a + 1 for a, b in parts) <= explainer.SEG_SECS * explainer.FPS
    assert len(explainer.segments(300, 3)) == 3                         # never fewer than the parallel count


def test_a_changed_beat_only_invalidates_the_pieces_that_show_it():
    beats = [{"id": f"b{i}", "start": i * 2.0, "dur": 2.0, "bgs": [{"type": "video", "src": f"v{i}.mp4"}]} for i in range(6)]
    data = {"total": 12.0, "beats": beats}
    parts = explainer.segments(360, 3, seg_frames=60)
    before = explainer.segment_sigs(data, "a", parts)
    changed = json.loads(json.dumps(data)); changed["beats"][4]["bgs"][0] = {"type": "graphic", "g": {"kind": "headline"}}
    after = explainer.segment_sigs(changed, "a", parts)
    hit = [p for p in parts if before[p] != after[p]]
    assert (240, 299) in hit and set(hit) <= {(180, 239), (240, 299), (300, 359)}   # its piece + the dissolves into its neighbours
    decoded = json.loads(json.dumps(data))
    for bt in decoded["beats"]: bt["bgs"][0]["decoder"] = "browser"  # how a frame is decoded, not what it shows
    assert explainer.segment_sigs(decoded, "a", parts) == before


def test_first_error_is_the_message_not_the_stack():
    tail = ["Rendered 10/100", "Error: Target closed", "    at ik (node_modules/react-dom/cjs/x.js:259)", "at Pk (node_modules/x.js:1)"]
    assert explainer.first_error(tail) == "Error: Target closed"


def _job(tmp_path, monkeypatch, plan, total=12.0):
    job = tmp_path / "job"; pub = job / "build" / "public"; pub.mkdir(parents=True)
    beats = [{"id": f"b{i}", "start": i * 2.0, "dur": 2.0, "bgs": []} for i in range(int(total // 2))]
    (pub / "teaser.json").write_text(json.dumps({"total": total, "beats": beats}), encoding="utf-8")
    props = pub / "teaser.json"
    rdir = tmp_path / "rdir"; rdir.mkdir()
    (rdir / "remotion").write_text(FAKE, encoding="utf-8")
    (rdir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(short, "_npx", lambda: sys.executable)
    monkeypatch.setattr(explainer, "SEG_SECS", 2)                      # 6 pieces of 60 frames
    out = job / "out.mp4"
    cmd = [sys.executable, "remotion", "render", "src/Root.tsx", "Teaser", str(out), f"--public-dir={pub}", f"--props={props}",
           "--concurrency=1"]
    return job, rdir, out, cmd


def _calls(rdir):
    p = rdir / "calls.txt"
    return [l for l in p.read_text().splitlines() if l != "bundle"] if p.exists() else []


def test_a_crashed_piece_is_retried_alone_and_nothing_finished_is_redone(tmp_path, monkeypatch):
    job, rdir, out, cmd = _job(tmp_path, monkeypatch, {"120-179": ["crash"]})
    monkeypatch.setattr(explainer, "_free_gb", lambda: 64.0)   # RAM is not the limit here (12-30: workers are one budget of 4)
    cmd = [a if not a.startswith("--concurrency=") else "--concurrency=4" for a in cmd]   # a budget of 4: 2 pieces x 2 workers
    logs = []
    explainer._render_chunked(job, {}, logs.append, lambda: False, rdir, out, 12.0, 3, cmd)
    assert abs(media.dur(out) - 12.0) < 0.15
    calls = _calls(rdir)
    assert calls.count("120-179") == 2                                   # the crashed piece, once more
    assert all(calls.count(k) == 1 for k in set(calls) if k != "120-179")   # every other piece rendered exactly once
    assert any("piece 120-179 failed (Error: Target closed" in m and "now 1 at a time" in m for m in logs)
    ch = job / "build" / "_chunks"                                       # owner 2026-12-08: the beat clips stay for repairs,
    assert not (ch / "bundle").exists() and len(list(ch.glob("p*.mp4"))) == 6   # the bundle (a media copy) goes


def test_a_stuck_piece_is_killed_and_retried(tmp_path, monkeypatch):
    job, rdir, out, cmd = _job(tmp_path, monkeypatch, {"60-119": ["hang"]})
    monkeypatch.setattr(explainer, "SEG_STALL_SECS", 3)
    logs = []
    explainer._render_chunked(job, {}, logs.append, lambda: False, rdir, out, 12.0, 3, cmd)
    assert abs(media.dur(out) - 12.0) < 0.15
    assert any("piece 60-119: no new frame" in m for m in logs)
    assert _calls(rdir).count("60-119") == 2


def test_a_piece_that_keeps_failing_stops_the_job_and_resume_keeps_the_rest(tmp_path, monkeypatch):
    job, rdir, out, cmd = _job(tmp_path, monkeypatch, {"180-239": ["crash", "crash", "crash"]})
    with pytest.raises(RuntimeError, match="frames 180-239 failed 3 times: Error: Target closed"):
        explainer._render_chunked(job, {}, lambda m: None, lambda: False, rdir, out, 12.0, 3, cmd)
    first = _calls(rdir)
    finished = {k for k in first if k != "180-239"}
    logs = []
    explainer._render_chunked(job, {}, logs.append, lambda: False, rdir, out, 12.0, 3, cmd)    # Resume
    again = _calls(rdir)[len(first):]
    assert "180-239" in again
    assert not (set(again) & finished)                                   # nothing that had finished is rendered again
    assert any("already rendered (kept)" in m for m in logs)
    assert abs(media.dur(out) - 12.0) < 0.15


def test_remotion_temp_copies_are_removed(tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    old = tmp_path / "remotion-webpack-bundle-old"; old.mkdir(); (old / "a.bin").write_bytes(b"x" * 10)
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    new = tmp_path / "remotion-webpack-bundle-new"; new.mkdir(); (new / "a.bin").write_bytes(b"x" * 10)
    other = tmp_path / "something-else"; other.mkdir()
    explainer.cleanup_remotion_temp(time.time() - 600, lambda m: None)
    assert old.exists() and not new.exists() and other.exists()         # only this render's copies, nothing else


def test_the_frame_cache_is_one_budget_split_across_running_pieces():
    flags = ["--concurrency=4", "--offthreadvideo-cache-size-in-bytes=2147483648", "--crf=16"]
    three = explainer.piece_flags(flags, {}, 3)
    assert "--concurrency=1" in three and "--crf=16" in three   # Dot's spec #2 (12-30): one worker budget of 4 split over 3 pieces
    assert [a for a in three if "cache" in a] == [f"--offthreadvideo-cache-size-in-bytes={int(2 / 3 * 2**30)}"]
    assert explainer.piece_flags(flags, {}, 1)[-1].endswith(str(2 * 2**30))
    assert explainer.piece_flags(flags, {"render_frame_cache_gb": 1}, 4)[-1].endswith(str(int(0.5 * 2**30)))   # floor 0.5 GB


def test_low_ram_runs_one_piece_at_a_time_instead_of_crashing(tmp_path, monkeypatch):
    job, rdir, out, cmd = _job(tmp_path, monkeypatch, {})
    monkeypatch.setattr(explainer, "_free_gb", lambda: 1.0)
    peak = {"n": 0}
    real = explainer.subprocess.Popen
    live = []
    def popen(*a, **k):
        p = real(*a, **k); live.append(p)
        peak["n"] = max(peak["n"], sum(1 for x in live if x.poll() is None)); return p
    monkeypatch.setattr(explainer.subprocess, "Popen", popen)
    logs = []
    explainer._render_chunked(job, {}, logs.append, lambda: False, rdir, out, 12.0, 3, cmd)
    assert peak["n"] == 1 and abs(media.dur(out) - 12.0) < 0.15
    assert any("GB RAM free: waiting" in m or "1 piece(s) at a time" in m for m in logs)


def test_beat_clips_are_cut_only_where_a_shot_starts():
    """Owner 2026-12-08: each piece is whole shots (a finished beat clip), never cut mid-shot; long shots split evenly."""
    beats = [{"id": "s0", "start": 0.0, "dur": 30.0, "bgs": [{"from": 0}, {"from": 3.0}, {"from": 12.0}, {"from": 20.5}]},
             {"id": "s1", "start": 30.0, "dur": 300.0, "bgs": [{"from": 0}]}]
    parts = explainer.shot_segments({"beats": beats}, 330 * 30, 3)
    starts = {0, 90, 360, 615, 900}
    assert parts[0][0] == 0 and parts[-1][1] == 330 * 30 - 1
    assert all(b2 == a1 - 1 for (_, b2), (a1, _) in zip(parts, parts[1:]))
    assert (0, 359) in parts and (360, 614) in parts and (615, 899) in parts      # 3 s shot joins the next; >= 8 s pieces
    assert all(b - a + 1 <= explainer.SEG_SECS * 30 for a, b in parts)             # the 300 s shot is split evenly
    assert all(a in starts or a > 900 for a, _ in parts)


def test_a_changed_shot_only_invalidates_its_own_beat_clip():
    beats = [{"id": "s0", "start": 0.0, "dur": 40.0, "words": [["hi", 1.0, 1.4], ["there", 30.0, 30.4]],
              "bgs": [{"type": "image", "src": "a.jpg", "from": 0}, {"type": "image", "src": "b.jpg", "from": 10.0},
                      {"type": "image", "src": "c.jpg", "from": 20.0}, {"type": "image", "src": "d.jpg", "from": 30.0}], "graphics": []}]
    data = {"total": 40.0, "beats": beats}
    parts = explainer.shot_segments(data, 1200, 3)
    assert parts == [(0, 299), (300, 599), (600, 899), (900, 1199)]
    before = explainer.segment_sigs(data, "a", parts)
    changed = json.loads(json.dumps(data)); changed["beats"][0]["bgs"][3]["src"] = "e.jpg"
    after = explainer.segment_sigs(changed, "a", parts)
    assert [p for p in parts if before[p] != after[p]] == [(600, 899), (900, 1199)]   # its clip + the one its dissolve touches


def test_worst_case_card_is_drawn_over_a_picture(tmp_path, monkeypatch):
    """owner 2026-12-08: the card's words over a picture of the section, never a black card with an emoji."""
    from PIL import Image
    from studio import explainer, config
    job = tmp_path / "job"; pub = job / "build" / "public"; pub.mkdir(parents=True)
    pic = job / "img" / "s1_1.jpg"; pic.parent.mkdir(parents=True); Image.new("RGB", (640, 360), (200, 40, 40)).save(pic)
    monkeypatch.setattr(config, "load", lambda: {"card_over_picture": True, "legal_sources": True})
    monkeypatch.setattr(explainer, "slot_media", lambda j, v: pic if v["id"] == "s1_1" else None)
    card = {"id": "s1_0", "g": {"kind": "headline", "kicker": "", "text": "The temple door faces north", "sub": ""}}
    s = {"vo": "x", "visuals": [card, {"id": "s1_1"}]}
    bg = explainer._visual_bg(job, pub, card, 5.0, s, print)
    assert bg["type"] == "image" and bg["tag"] == "CARD" and (job / "charts" / "_card_s1_0.jpg").is_file()
    # no picture anywhere (owner 2026-12-09 "Cards must never have a pitch-black background"): the words go over a lit
    # abstract background, never the drawn card on black
    from studio import stage_rung
    from PIL import ImageStat
    monkeypatch.setattr(explainer, "slot_media", lambda j, v: None)
    monkeypatch.setattr(stage_rung, "render_pattern", lambda *a, **k: None)
    (job / "charts" / "_card_s1_0.jpg").unlink()
    bg = explainer._visual_bg(job, pub, card, 5.0, s, print)
    assert bg["type"] == "image" and bg["tag"] == "CARD"
    assert ImageStat.Stat(Image.open(pub / bg["src"]).convert("L")).mean[0] > 30
