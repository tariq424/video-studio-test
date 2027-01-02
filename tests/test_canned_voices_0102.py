"""Owner 2027-01-02: "those voices are fine and can be used as canned voices as appropriate. no need for voice studio anymore."
Narration uses the ready-made Kokoro voices (picked by subject); a VoiceStudio narrator is read by its Kokoro stand-in."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


def test_voicestudio_is_never_started(monkeypatch):
    from studio import tts
    calls = []
    monkeypatch.setattr(tts, "studio_voice_batch", lambda *a, **k: calls.append("studio"))
    monkeypatch.setattr(tts, "cloned_batch", lambda *a, **k: calls.append("cloned"))
    monkeypatch.setattr(tts, "kokoro_batch", lambda cfg, *a, **k: calls.append("kokoro:" + str(cfg.get("kokoro_voice"))))
    assert tts.try_narration({"kokoro_voice": "vs_anchor_f"}, [], print, "t", lambda: False)
    assert tts.try_narration({"tts_engine": "my_original", "kokoro_voice": "af_heart"}, [], print, "t", lambda: False)
    assert calls == ["kokoro:vs_anchor_f", "kokoro:af_heart"]          # kokoro_batch maps vs_anchor_f to af_heart
    assert tts.engine({"tts_engine": "my_original"}) == "kokoro"
    assert tts.engine({"tts_engine": "my_original", "voicestudio_off": False}) == "my_original"


def test_the_pick_offers_only_canned_voices(monkeypatch):
    from studio import tts, llm
    seen = {}

    class Fake:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, sys_, prompt, **k): seen["p"] = prompt; return {"voice": "af_bella", "why": "calm"}
    monkeypatch.setattr(llm, "LLM", Fake)
    assert tts.pick_voice({}, "Nickel", "text", print) == "af_bella"
    assert "vs_anchor" not in seen["p"] and "af_heart" in seen["p"]


def test_no_fixed_narrator_by_default():
    s = (Path(__file__).resolve().parents[1] / "app" / "studio" / "pipeline.py").read_text(encoding="utf-8")
    assert 'cfg.get("narrator_fixed") or tts.pick_voice(' in s and '"narrator_fixed", "vs_anchor_f"' not in s
