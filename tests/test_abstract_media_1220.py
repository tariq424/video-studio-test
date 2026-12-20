"""ABSTRACT-MEDIA-DELIVERY-20261220 (Tariq): no helper search, no QC ferry. Koda finds or makes media, QCs it herself and
delivers it finished; the pipeline never sends its own candidates to Koda for a verdict; a floor is flagged, never silent."""
import json
from pathlib import Path

from app.studio import video_qc as vq, conveyor, config


def test_no_qc_ferry_by_default():
    d = dict(config.DEFAULTS)
    assert d["koda_qc_ferry"] is False and d["koda_spot_check"] is False
    assert vq.mode_of(d) == "off" and not vq.enforce_on(d)
    assert vq.mode_of(dict(d, video_qc_mode="enforce")) == "off"           # a stale enforce setting does not bring it back
    assert vq.mode_of(dict(d, koda_qc_ferry=True, video_qc_mode="enforce")) == "enforce"   # only on purpose


def test_gate_allows_without_asking_when_ferry_off(tmp_path):
    asked = []
    action, rec = vq.gate_beat(dict(config.DEFAULTS, video_qc_mode="enforce"), tmp_path, bid="b1", clip=tmp_path / "c.mp4",
                               prompt="p", vo="v", real=True, people=(), rung="stock", more_rungs=[], log=lambda *_: None,
                               asker=lambda *a: asked.append(a) or ("REJECT", "x", 1), pending=lambda: False)
    assert action == "allow" and not asked


def test_rewalk_is_never_sent_through_the_ferry_again(tmp_path, monkeypatch):
    job = tmp_path / "20261220_000002"; conveyor._dir(job).mkdir(parents=True, exist_ok=True)
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s0_0": {"rung": "koda"}}), encoding="utf-8")
    monkeypatch.setattr(vq, "enforce_on", lambda c: True)
    monkeypatch.setattr(vq, "collect", lambda *a, **k: {"s0_0": "REJECT"})
    monkeypatch.setattr(vq, "load_pending", lambda j: {"s0_0": {"rung": "koda"}})
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s0_0": 6.0})
    seen = []
    def fake_beat(cfg, *a, **k):
        seen.append(cfg); return {"rung": "card"}
    monkeypatch.setattr(conveyor, "beat", fake_beat)
    plan = {"sections": [{"id": "s0", "vo": "x", "visuals": [{"id": "s0_0", "type": "motion"}]}]}
    assert conveyor.qc_come_back({"conveyor_rungs": ["koda", "makers"]}, job, plan, lambda *_: None) == 1
    assert seen and seen[0]["koda_qc_ferry"] is False and "koda" not in seen[0]["conveyor_rungs"]


def test_card_floor_is_flagged(tmp_path, monkeypatch):
    from app.studio import revisit
    planted = []; monkeypatch.setattr(revisit, "plant", lambda j, **kw: planted.append(kw))
    import app.studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "RUNGS", {"stock": lambda c: (None, "nothing suitable")})
    job = tmp_path / "j"; (job / "build" / "conveyor").mkdir(parents=True)
    v = {"id": "s1_0", "type": "motion", "prompt": "x"}; s = {"id": "s1", "vo": "x", "visuals": [v]}
    rec = conveyor.beat(dict(config.DEFAULTS, conveyor_rungs=["stock"], frame_check_on=False), job, {"sections": [s]}, s, v,
                        6.0, {}, 0, {}, lambda *_: None, lambda: False)
    assert rec["rung"] == "card" and any(p.get("failure_class") == "floor_awaiting_koda_media" for p in planted)
