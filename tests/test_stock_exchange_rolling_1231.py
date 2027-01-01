"""Owner 2026-12-31 (job 20261231_155900: 22 asks pushed to Koda at once, answered 33-50 min later, after every beat was
filled): batches of 11, ONE out at a time; the next goes the moment she answers (or after 15 min); polled, never a hard wait;
beats she has are hers (no rung walks them) and the Short walks its own beats first."""
import json
import time

from studio import director, stock_exchange as sx


def _setup(tmp_path, monkeypatch, n=22):
    rp = tmp_path / "exch"; (rp / ".git").mkdir(parents=True); (rp / "stock_results").mkdir()
    job = tmp_path / "jobs" / "20261231_155900"; (job / "build").mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    reqs = {}
    for i in range(n):
        kind = "short" if i >= n - 6 else "long"   # the Short's asks listed last: they must still go first
        rid = f"{job.name}_{'short_b' if kind == 'short' else 's'}{i}"
        reqs[rid] = {"request_id": rid, "kind": kind, "beat": f"b{i}" if kind == "short" else f"s{i}", "query": f"scene {i}"}
    (job / "build" / sx.LEDGER).write_text(json.dumps({"requests": reqs}), encoding="utf-8")
    git = []
    class P: returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sx, "_git", lambda rp_, *a, **k: git.append(a) or P())
    monkeypatch.setattr(sx, "repo", lambda cfg: rp)
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    return rp, job, git


def _sent(rp):
    return [r for f in sorted((rp / "stock_requests").glob("*.json")) for r in json.loads(f.read_text(encoding="utf-8"))["requests"]]


def _led(job):
    return json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))


def test_22_asks_go_out_as_one_batch_of_11_short_first_the_rest_queued(tmp_path, monkeypatch):
    rp, job, _ = _setup(tmp_path, monkeypatch)
    sx.send({}, job, log=lambda m: None)
    sent = _sent(rp)
    assert len(sent) == 11
    assert all(r["kind"] == "short" for r in sent[:6])
    led = _led(job)
    queued = [e for e in led["requests"].values() if e.get("queued_at") and not e.get("batch")]
    assert len(queued) == 11 and not any(e.get("closed") for e in queued)


def test_a_queued_ask_is_still_kodas(tmp_path, monkeypatch):
    rp, job, _ = _setup(tmp_path, monkeypatch)
    sx.send({}, job, log=lambda m: None)
    q = next(e for e in _led(job)["requests"].values() if e.get("queued_at") and not e.get("batch"))
    assert sx.pending({}, job, q["kind"], q["beat"]) == 0.0


def test_the_next_batch_waits_while_she_works_and_goes_when_she_answers(tmp_path, monkeypatch):
    rp, job, _ = _setup(tmp_path, monkeypatch)
    sx._pulled["t"] = time.time() + 999   # no real pull
    sx.send({}, job, log=lambda m: None)
    assert sx.roll({}, job, log=lambda m: None) is None            # batch 1 still out, under 15 min
    for r in _sent(rp):
        (rp / "stock_results" / f"{r['request_id']}.json").write_text("{}", encoding="utf-8")
    assert sx.roll({}, job, log=lambda m: None) is not None        # answered: batch 2 now
    assert len(_sent(rp)) == 22


def test_the_next_batch_goes_after_15_min_even_without_an_answer(tmp_path, monkeypatch):
    rp, job, _ = _setup(tmp_path, monkeypatch)
    sx._pulled["t"] = time.time() + 999
    sx.send({}, job, log=lambda m: None)
    assert sx.roll({}, job, log=lambda m: None, now=time.time() + 16 * 60) is not None


def test_the_short_walks_its_own_beats_first_and_koda_beats_last():
    secs = [{"id": f"b{i}"} for i in range(6)]
    order = [s["id"] for s in director.koda_last(secs, {"b0", "b3"})]
    assert order == ["b1", "b2", "b4", "b5", "b0", "b3"]
