from pathlib import Path
from unittest import mock

from studio import tts


def test_try_narration_falls_back_to_piper(monkeypatch, tmp_path):
    cfg = {"tts_engine": "kokoro", "tts_fallback": True, "kokoro_voice": "am_michael"}
    items = [("Hello world.", tmp_path / "a.wav")]

    monkeypatch.setattr(tts, "kokoro_batch", mock.Mock(side_effect=RuntimeError("kokoro down")))
    monkeypatch.setattr(tts, "piper_batch", mock.Mock())
    monkeypatch.setattr(tts, "edge_tts_batch", mock.Mock(side_effect=RuntimeError("no edge")))

    assert tts.try_narration(cfg, items, lambda m: None, "tag", lambda: False, job_dir=tmp_path) is True
    tts.piper_batch.assert_called_once()


def test_try_narration_plants_revisit_when_all_fail(monkeypatch, tmp_path):
    cfg = {"tts_engine": "kokoro", "tts_fallback": True, "kokoro_voice": "am_michael"}
    items = [("Hello.", tmp_path / "b.wav")]
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(tts, "kokoro_batch", mock.Mock(side_effect=RuntimeError("kokoro down")))
    monkeypatch.setattr(tts, "piper_batch", mock.Mock(side_effect=RuntimeError("no piper")))
    monkeypatch.setattr(tts, "edge_tts_batch", mock.Mock(side_effect=RuntimeError("no edge")))

    assert tts.try_narration(cfg, items, lambda m: None, "tag", lambda: False, job_dir=tmp_path) is False
    import json
    q = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["revisit_queue"]
    assert q and q[-1]["stage"] == "voice"


def test_wangp_tts_engine_uses_local_chain_never_wangp(monkeypatch, tmp_path):
    cfg = {"tts_engine": "wanGP", "tts_fallback": True, "kokoro_voice": "am_michael"}
    items = [("Hello world.", tmp_path / "a.wav")]
    assert tts.engine(cfg) == "kokoro"
    monkeypatch.setattr(tts, "kokoro_batch", mock.Mock())
    assert tts.try_narration(cfg, items, lambda m: None, "tag", lambda: False) is True
    tts.kokoro_batch.assert_called_once()