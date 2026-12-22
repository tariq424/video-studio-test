"""Owner 2026-12-12: the free stock APIs (seconds) go first; the browser search (web_stock, ~2.5 min) only when they found too
little. Our own stock search is on again in the plan."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import config, footage  # noqa: E402


def _clips(src, n): return [{"id": f"{src}{i}", "src": src} for i in range(n)]


def _patch(monkeypatch, api_n, calls):
    monkeypatch.setattr(footage, "cfg_web_stock", lambda: True)
    monkeypatch.setattr(footage, "pexels", lambda q, o, log, w: _clips("px", api_n))
    monkeypatch.setattr(footage, "pixabay", lambda q, o, log, w: [])
    monkeypatch.setattr(footage, "_extra_sources", lambda: {})
    from studio import archive, web_stock
    monkeypatch.setattr(archive, "videos", lambda *a, **k: [])
    monkeypatch.setattr(web_stock, "find", lambda *a, **k: calls.append(1) or _clips("web", 2))


def test_enough_api_clips_skip_the_browser(monkeypatch):
    calls = []; _patch(monkeypatch, 5, calls)
    out = footage.search_slot(["factory floor robots"], "landscape", "a factory floor", lambda m: None, 1920, {})
    assert not calls and out and all(c["src"] == "px" for c in out)


def test_too_few_api_clips_ask_the_browser_first_in_the_list(monkeypatch):
    calls = []; _patch(monkeypatch, 1, calls)
    out = footage.search_slot(["factory floor robots"], "landscape", "a factory floor", lambda m: None, 1920, {})
    assert calls and out[0]["src"] == "web"


def test_all_stock_goes_to_koda_by_default():
    # Tariq 2026-12-21: all stock requests go to Koda (was True 12-12); every picture beat is asked of her
    assert config.DEFAULTS["own_stock_search"] is False and config.DEFAULTS["koda_stock_first"] is True


def test_voice_reads_with_10_steps(monkeypatch):
    """Owner 2026-12-12: VoiceStudio narration at 10 steps (was its default 16, ~2x slower)."""
    from studio import tts
    assert config.DEFAULTS["voicestudio_num_step"] == 10
    sent = []
    monkeypatch.setattr(tts, "cloned_ready", lambda cfg, start=True: "")
    monkeypatch.setattr(tts, "wait_for_memory", lambda *a, **k: None)
    monkeypatch.setattr(tts, "_vs_unload", lambda cfg, log: None)
    monkeypatch.setattr(tts, "_vs_post", lambda cfg, path, body=None, timeout=600: sent.append(body) or b"RIFF\0\0\0\0WAVE")
    monkeypatch.setattr(tts.media, "ok", lambda *a, **k: False)
    monkeypatch.setattr(tts.media, "ff", lambda *a, **k: None)
    import tempfile, pathlib
    out = pathlib.Path(tempfile.mkdtemp(dir="G:/claude_work/tmp")) / "p.wav"
    try: tts.cloned_batch(dict(config.DEFAULTS, tts_engine="my_original"), [("Hello there.", out)], lambda m: None)
    except RuntimeError: pass   # the fake WAV is no real audio; only the request matters here
    assert sent and sent[0]["num_step"] == 10
