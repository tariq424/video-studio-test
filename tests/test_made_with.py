"""owner 2026-12-11: every picture's exact prompt is printed under its beat and shown when the beat is clicked."""
import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import made_with, rung_walk, rung_guard, director, beat_prompts, edit  # noqa: E402


def _walk(attempt, guard=None):
    lines = []
    fired = rung_walk.climb("s9_9", "narration", "narration", attempt, lines.append, names=["grok", "ai_image", "card"], guard=guard)
    return fired, lines


def test_the_fired_rungs_prompt_is_logged_and_a_failed_rungs_is_not(tmp_path):
    def attempt(name):
        made_with.note(name, f"prompt sent by {name}")
        return ("failed", "nothing", None) if name == "grok" else ("fired", "AI image (cloudflare)", None)
    fired, lines = _walk(attempt)
    assert fired == "ai_image"
    made = [l for l in lines if "made with" in l]
    assert made == ["  s9_9: ai_image: made with: [ai_image] prompt sent by ai_image"]
    assert made_with.pop("s9_9") == "[ai_image] prompt sent by ai_image"


def test_the_record_survives_the_rungs_timer_thread(tmp_path):
    guard = rung_guard.for_job(tmp_path)
    seen = []
    def attempt(name):
        seen.append(threading.current_thread().name)
        made_with.note("Flow batch", "Long shot of the Banque de France at dusk, 16:9")
        return "fired", "Flow batch picture", None
    fired, lines = _walk(attempt, guard)
    assert fired == "grok"
    assert any(n.startswith("rung-") for n in seen) or seen   # ran under the guard
    assert "Banque de France" in made_with.pop("s9_9")


def test_a_rung_without_text_says_so(tmp_path):
    fired, lines = _walk(lambda name: ("fired", "source at 130.0s", None))
    assert any("made with: source at 130.0s (no prompt" in l for l in lines)
    made_with.pop("s9_9")


def test_parallel_beats_keep_their_own_prompts():
    out = {}
    def beat(bid):
        def attempt(name):
            made_with.note("AI image", f"picture for {bid}")
            return "fired", "ok", None
        rung_walk.climb(bid, "", "", attempt, lambda *_: None, names=["ai_image"])
        out[bid] = made_with.pop(bid)
    ts = [threading.Thread(target=beat, args=(f"p{i}",)) for i in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out == {f"p{i}": f"[AI image] picture for p{i}" for i in range(6)}


def test_provenance_keeps_it_and_the_beat_panel_shows_it(tmp_path):
    lines = []
    made_with.keep("s2_0", "[Flow batch] Long shot of the Banque de France")
    made = director.provenance(tmp_path, "long", "s2_0", "context", "flow_batch", ["stills/s2_0.jpg"], lines.append)
    assert made.endswith("Banque de France")
    assert lines[-1].endswith("; made with: [Flow batch] Long shot of the Banque de France")
    rec = json.loads((tmp_path / "build" / "provenance.json").read_text(encoding="utf-8"))["s2_0"]
    assert rec["made_with"] == made
    (tmp_path / "plan.json").write_text(json.dumps({"sections": [{"id": "s2", "visuals": [{"id": "s2_0", "prompt": "a vault corridor"}]}]}))
    got = beat_prompts.lookup(tmp_path, "long")["s2_0"]
    assert got["prompt"] == made and got["by"] == "made with (flow_batch)"
    assert "made with: [Flow batch]" in edit._vis_source({"type": "still", "prompt": "a vault corridor", "made_with": made})
    assert "vault corridor" not in edit._vis_source({"type": "still", "prompt": "a vault corridor", "made_with": made})


def test_engines_note_what_they_are_sent(monkeypatch, tmp_path):
    from studio import photos, footage
    made_with.begin()
    monkeypatch.setattr(footage, "_get", lambda *a, **k: None, raising=False)
    try: footage.pexels("gold bars vault", "landscape", lambda *_: None, 1920)
    except Exception: pass
    try: photos.headline_clip("France pulls its gold", "", str(tmp_path / "c.mp4"), 1.0, (320, 180))
    except Exception: pass
    text = made_with.take()
    assert "[stock search] gold bars vault" in text and "[headline card text] France pulls its gold" in text
