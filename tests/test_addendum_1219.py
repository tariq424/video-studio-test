"""Owner addendum 2026-12-19: meta_chain one failure = flag + move on (no retry); Koda-made not a rung; no explicit generate asks;
every landed still has its own MP4 (bare stills flagged)."""
import json
from app.studio import rung_guard, conveyor, config, plan_manifest as pm


def test_meta_chain_never_retried(monkeypatch):
    assert "meta_chain" in rung_guard.NO_RETRY
    assert "koda_image" not in conveyor.MAKERS_ORDER and "meta_chain" in conveyor.MAKERS_LATE_ORDER   # 12-26: a slow maker
    assert config.DEFAULTS.get("koda_generate_on") is False


def test_bare_still_flagged(tmp_path, monkeypatch):
    job = tmp_path / "j"; (job / "assets").mkdir(parents=True)
    img = job / "assets" / "b1.jpg"; img.write_bytes(b"x" * 2048)
    plan = {"sections": [{"id": "s0", "visuals": [{"id": "b1"}]}]}
    monkeypatch.setattr(pm, "_conv_state", lambda j: {"b1": {"rung": "flow", "file": "assets/b1.jpg"}})
    monkeypatch.setattr(pm, "_beat_ready", lambda j, v, c: True)
    planted = []
    from app.studio import revisit
    monkeypatch.setattr(revisit, "plant", lambda job, **kw: planted.append(kw))
    am = pm.build_manifest({"broll_acceptance": False}, job, plan, lambda *_: None)
    assert am["bare_stills"] == ["b1"] and planted[-1]["failure_class"] == "still_not_animated"
