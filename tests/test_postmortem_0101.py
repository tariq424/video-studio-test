"""Owner 2027-01-01 postmortem of job 20270101_063244 (nickel). Small mocked tests, one per fix; no live services."""
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from app.studio import footage, story_facts, youtube_main, rung_guard, beat_smoke, writer, revoice, tts
from app.studio import stock_exchange as sx
from app.studio import explainer

FF = shutil.which("ffmpeg")


def test_never_items_from_another_kind_of_story_are_dropped():
    nickel = "Indonesia holds the most nickel reserves; laterite mining in Sulawesi feeds battery makers."
    got = story_facts.never_events(["an aircraft or airline livery", "a plane crash or wreckage", "a named pilot or crew member",
                                    "nickel being mined in a country not listed in the ranking"], nickel)
    assert got == ["nickel being mined in a country not listed in the ranking"]
    plane = "The flydubai plane landed safely at Tabuk; both pilots were men."
    assert story_facts.never_events(["plane crash", "a woman pilot", "fire"], plane) == ["plane crash", "a woman pilot", "fire"]


def test_a_sentence_word_or_a_country_is_never_a_persons_name():
    got = footage._people_from_prose("So Indonesia basically controls it. But Donald Trump said so. Meanwhile Brazil grows.")
    assert got == ["Donald Trump"]


def test_a_drop_queued_outside_the_server_is_handed_over_or_marked(tmp_path, monkeypatch):
    job = tmp_path / "20270101_063244"; (job / "output").mkdir(parents=True)
    monkeypatch.setattr(youtube_main, "SERVER", False)
    assert youtube_main.queue(job, delay=600) == "test"          # under pytest: never a live call
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    import requests
    def down(*a, **k): raise requests.ConnectionError("server down")
    monkeypatch.setattr(requests, "post", down)
    assert youtube_main.queue(job, delay=600) == "marked"
    assert youtube_main._ledger(job)[1].get("drop_requested")
    calls = []
    class R:
        ok = True
        def json(self): return {"ok": True}
    monkeypatch.setattr(requests, "post", lambda url, json=None, timeout=None: calls.append((url, json)) or R())
    assert youtube_main.queue(job, delay=600) == "server"
    assert calls[0][0].endswith("/api/jobs/20270101_063244/main_drop") and calls[0][1] == {"delay": 600}


@pytest.mark.skipif(not FF, reason="ffmpeg")
def test_a_clip_that_repeats_its_frames_is_measured_and_smoothed(tmp_path):
    src = tmp_path / "low.mp4"
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=3", "-vf", "fps=30",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True)
    assert sx.true_fps(src, 3) < sx.LOW_FPS
    out = tmp_path / "smooth.mp4"
    subprocess.run([FF, "-v", "error", "-y", "-i", str(src), "-vf", sx.SMOOTH, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
                   check=True)
    assert sx.true_fps(out, 3) > 24


def test_quick_stock_finder_no_matches_do_not_switch_it_off_but_a_broken_rung_still_goes_off():
    g = rung_guard.Guard()
    why = "Stock Finder found no downloadable clip: no match (no_verified_match; 0 lead(s) left for review)"
    assert g.record("stockfinder", False, why, 3.0) is None and g.record("stockfinder", False, why, 3.0) is None
    assert "stockfinder" not in g.off
    g.record("stage", False, "mostly text", 3.0); msg = g.record("stage", False, "mostly text", 3.0)
    assert msg and "stage" in g.off


def test_a_finished_job_is_never_re_asked(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "build").mkdir(parents=True)
    (job / "state.json").write_text('{"status": "finished"}', encoding="utf-8")
    led = {"requests": {"r1": {"beat": "s1_0", "kind": "explainer", "batch": "b1", "sent_at": 1.0}}, "sent": True}
    (job / "build" / "stock_exchange.json").write_text(json.dumps(led), encoding="utf-8")
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "repo")
    sent = []
    out = sx.reconcile({"koda_leases_on": True}, job, log=lambda m: None, now=10 ** 10, resend=lambda: sent.append(1))
    assert out["reasked"] == [] and out["exhausted"] == [] and not sent
    (job / "state.json").write_text('{"status": "running"}', encoding="utf-8")
    out2 = sx.reconcile({"koda_leases_on": True}, job, log=lambda m: None, now=10 ** 10, resend=lambda: sent.append(1))
    assert out2["reasked"]


def test_koda_clip_landing_after_the_walk_replaces_our_made_picture(tmp_path, monkeypatch):
    from app.studio import conveyor
    job = tmp_path / "job"; (job / "build" / "conveyor" / "clips").mkdir(parents=True)
    clip = job / "build" / "conveyor" / "clips" / "s1_0.mp4"; clip.write_bytes(b"x")
    plan = {"sections": [{"id": "s1", "visuals": [{"id": "s1_0", "stock": "build/conveyor/clips/s1_0.mp4", "director_rung": "conveyor"},
                                                  {"id": "s1_1", "stock": "build/conveyor/clips/s1_0.mp4", "director_rung": "conveyor"}]}]}
    st = {"s1_0": {"rung": "animated_still"}, "s1_1": {"rung": "stock"}}
    monkeypatch.setattr(conveyor, "_dir", lambda j, *p: Path(j, "build", "conveyor", *p))
    (job / "build" / "conveyor" / "state.json").write_text(json.dumps(st), encoding="utf-8")
    monkeypatch.setattr(conveyor, "media_dur", lambda p: 8.0)
    tried = []
    monkeypatch.setattr(conveyor, "_r_koda", lambda c: tried.append(c["bid"]) or (str(c["out"]), "Koda clip (coverr)"))
    monkeypatch.setattr(conveyor, "_lock", lambda c, rung, res, why: "build/conveyor/clips/s1_0.mp4")
    assert conveyor.koda_swap({}, job, plan, log=lambda m: None) == 1
    assert tried == ["s1_0"]                                    # a real-footage lock (stock) is kept
    got = json.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    assert got["s1_0"]["rung"] == "koda" and got["s1_0"]["replaced"] == "animated_still" and got["s1_1"]["rung"] == "stock"


def test_deleting_a_bundle_never_touches_the_jobs_media(tmp_path):
    pub = tmp_path / "public"; pub.mkdir(); (pub / "keep.mp4").write_bytes(b"media")
    bundle = tmp_path / "bundle"; bundle.mkdir(); (bundle / "public").mkdir(); (bundle / "public" / "old.txt").write_text("x")
    explainer.link_public(bundle, pub)
    assert (bundle / "public" / "keep.mp4").read_bytes() == b"media"
    explainer.drop_bundle(bundle)
    assert not bundle.exists() and (pub / "keep.mp4").read_bytes() == b"media"


def test_a_chart_held_still_is_not_a_camera_hold_but_a_frozen_picture_is():
    diffs = [0.0] * 300; lumas = [120.0] * 300
    chart = {"type": "image", "fit": "still", "src": "charts/_lit_s0_3.jpg"}
    assert not [p for p in beat_smoke.measure(diffs, lumas, 0, 300, chart) if p[0] == "camera-hold"]
    pic = {"type": "image", "fit": "still", "src": "img/s0_3.jpg"}
    assert [p for p in beat_smoke.measure(diffs, lumas, 0, 300, pic) if p[0] == "camera-hold"]


class _LLM:
    def __init__(self, answers): self.answers = list(answers); self.asked = []
    def trace(self, name): return self
    def chat_json(self, system, prompt, max_tokens=0, check=None):
        self.asked.append(prompt); j = self.answers.pop(0)
        if check: check(j)
        return j


def test_added_takes_are_checked_after_the_fact_check():
    plan = {"sections": [
        {"id": "s1", "vo": "Indonesia mines most nickel. It holds the world's oldest smelter, built in 1890.",
         "take": "It holds the world's oldest smelter, built in 1890.", "commentary_research": "- Indonesia's output grew."},
        {"id": "s2", "vo": "Brazil is third. Which tells you reserves are not output.", "take": "Which tells you reserves are not output."},
        {"id": "s3", "vo": "Plain section."}]}
    llm = _LLM([{"supported": False, "line": "", "why": "1890 smelter not in research"},
                {"supported": True, "line": "Which tells you reserves are not output.", "why": "opinion"}])
    logs = []
    n = writer.check_added_lines(llm, plan, "Indonesia mines most nickel and Brazil is third", logs.append)
    assert n["checked"] == 2 and n["dropped"] == 1
    assert plan["sections"][0]["vo"] == "Indonesia mines most nickel." and "take" not in plan["sections"][0]
    assert plan["sections"][1]["vo"] == "Brazil is third. Which tells you reserves are not output."
    assert "Indonesia's output grew" in llm.asked[0]
    assert any(l.startswith("Added-line check: 2 line(s) checked") for l in logs)


def test_re_voice_reads_every_line_in_one_narrator_batch(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "short" / "voice").mkdir(parents=True); (job / "state.json").write_text("{}")
    calls = []
    def fake(cfg, items, log, tag, stop, job_dir=None):
        calls.append(len(items))
        for _, o in items: Path(o).write_bytes(b"RIFF")
        return True
    monkeypatch.setattr(tts, "try_narration", fake)
    monkeypatch.setattr(revoice.media, "ok", lambda p, *a: Path(p).is_file())
    speak = revoice.read_all(job, {"b0": "One.", "b3": "Two.", "b9": "Three."}, {}, lambda m: None)
    out = tmp_path / "x.wav"; speak("Two.", out)
    assert calls == [3] and out.read_bytes() == b"RIFF"


def test_the_voice_model_is_kept_for_the_next_cut_then_unloaded(monkeypatch):
    done = []
    monkeypatch.setattr(tts, "_vs_unload", lambda cfg, log: done.append(1))
    tts._vs_unload_later({}, lambda m: None, 0.2)
    tts._vs_cancel_later()                       # the next narration came: no unload from the timer
    time.sleep(0.4); assert done == []
    tts._vs_unload_later({}, lambda m: None, 0.1)
    time.sleep(0.4); assert done == [1]          # it never came: unloaded


def test_narrator_fixed_pins_one_voice_when_set(tmp_path):
    # 2027-01-01 the owner pinned Newsroom Anchor F; 2027-01-02 reversed ("no need for voice studio anymore"): the per-subject
    # Kokoro pick is back (test_canned_voices_0102), and narrator_fixed still pins one voice when it is set
    from app.studio import pipeline
    class J:
        state = {}
        def save(self, **k): self.state.update(k)
    j = J(); cfg = {"narrator_fixed": "af_heart"}
    pipeline._pick_voice(j, cfg, {"title": "Ancient war history"}, "a grave epic story", lambda m: None)
    assert cfg["kokoro_voice"] == "af_heart" and j.state["kokoro_voice"] == "af_heart"


def test_voicestudio_is_closed_only_when_studio_opened_it(monkeypatch):
    ran = []
    monkeypatch.setattr(tts.subprocess, "run", lambda *a, **k: ran.append(a))
    tts._VS_OPENED.pop("by_us", None)
    tts._vs_close(lambda m: None); assert ran == []          # the owner's own VoiceStudio is left alone
    tts._VS_OPENED["by_us"] = True
    tts._vs_close(lambda m: None); assert len(ran) == 1 and "by_us" not in tts._VS_OPENED
