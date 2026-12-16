"""Owner 2026-12-16: Koda's only limit is image GENERATION (koda_max_per_job 12); stock asks have no cap. (File name holds
"stock_exchange" so conftest leaves send() real.)"""
import json

import pytest

from studio import stock_exchange as sx


def _ledger(job, reqs):
    (job / "build").mkdir(parents=True, exist_ok=True)
    (job / "build" / sx.LEDGER).write_text(json.dumps({"requests": reqs}), encoding="utf-8")


def test_koda_generation_capped_at_twelve_action_first_and_stock_uncapped(tmp_path, monkeypatch):
    rp = tmp_path / "exch"; (rp / ".git").mkdir(parents=True)
    job = tmp_path / "jobs" / "20261216_090000"
    reqs = {f"s{i}": {"request_id": f"s{i}", "kind": "explainer", "query": f"scene {i}"} for i in range(30)}
    for i in range(20):
        reqs[f"g{i}"] = {"request_id": f"g{i}_gen", "kind": "explainer", "generate": True, "query": f"g {i}",
                         "shot": "soldiers marching through a crowd" if i >= 15 else "a quiet empty room"}
    _ledger(job, reqs)
    class P: returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sx, "_git", lambda rp_, *a, **k: P())
    monkeypatch.setattr(sx, "repo", lambda cfg: rp)
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    sx.send({"koda_max_per_job": 12, "koda_batch_size": 100}, job, log=lambda m: None)
    sent = [r for f in (rp / "stock_requests").glob("*.json") for r in json.loads(f.read_text(encoding="utf-8"))["requests"]]
    gen = [r for r in sent if r.get("generate")]
    assert len([r for r in sent if not r.get("generate")]) == 30          # stock asks: no cap
    assert len(gen) == 12 and sum("soldiers" in r["shot"] for r in gen) == 5   # figures / action beats first


def test_generated_picture_is_build_time_only(tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "20261216_090100"
    _ledger(job, {"x_gen": {"request_id": "x_gen", "kind": "explainer", "generate": True, "beat": "s1_1",
                            "target_path": str(job / "assets" / "s1_1_kodagen.jpg")}})
    led = json.loads((job / "build" / sx.LEDGER).read_text()); led["sent"] = {"batch_id": "b"}
    (job / "build" / sx.LEDGER).write_text(json.dumps(led))
    rp = tmp_path / "exch"; (rp / ".git").mkdir(parents=True)
    monkeypatch.setattr(sx, "repo", lambda cfg: rp); monkeypatch.setattr(sx, "on", lambda cfg: True)
    monkeypatch.setattr(sx, "_pull", lambda rp_, every=30: None)
    monkeypatch.setattr(sx, "apply_job", lambda *a, **k: pytest.fail("a generated picture must not be late-spliced"))
    assert sx.poll({}, tmp_path / "jobs", log=lambda m: None) == 0




def test_koda_generation_skips_beats_flow_covers_first(tmp_path, monkeypatch):
    rp = tmp_path / "exch"; (rp / ".git").mkdir(parents=True)
    job = tmp_path / "jobs" / "20261216_090200"
    reqs = {f"g{i}": {"request_id": f"g{i}_gen", "kind": "explainer", "generate": True, "beat": f"b{i}", "query": f"g {i}",
                      "shot": "soldiers marching through a crowd" if i < 4 else "a quiet empty room"} for i in range(8)}
    _ledger(job, reqs)
    led = json.loads((job / "build" / sx.LEDGER).read_text()); led["flow_ids"] = ["b0", "b1", "b2", "b3"]
    (job / "build" / sx.LEDGER).write_text(json.dumps(led))
    class P: returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sx, "_git", lambda rp_, *a, **k: P())
    monkeypatch.setattr(sx, "repo", lambda cfg: rp)
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    sx.send({"koda_max_per_job": 4, "koda_batch_size": 100}, job, log=lambda m: None)
    sent = [r for f in (rp / "stock_requests").glob("*.json") for r in json.loads(f.read_text(encoding="utf-8"))["requests"]]
    assert sorted(r["beat"] for r in sent if r.get("generate")) == ["b4", "b5", "b6", "b7"]   # Flow's beats wait
