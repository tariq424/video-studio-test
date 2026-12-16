"""2026-12-09: job 20261209_164758 crashed twice in b-roll - parallel beats wrote build/provenance.json at once
(Windows 'access denied' on the replace; concurrent saves could also drop each other's records)."""
import json, os, threading
from pathlib import Path
from studio import config, director


def test_parallel_provenance_keeps_every_record(tmp_path):
    n = 40
    def one(i):
        director.provenance(str(tmp_path), "long", f"s{i}", "context", "motion", [f"motion/s{i}.mp4"], lambda *_: None)
    ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in ts: t.start()
    for t in ts: t.join(30)
    recs = json.loads((tmp_path / "build" / "provenance.json").read_text(encoding="utf-8"))
    assert sorted(recs) == sorted(f"s{i}" for i in range(n))


def test_replace_retries_a_briefly_held_file(tmp_path, monkeypatch):
    real, calls = os.replace, {"n": 0}
    def flaky(a, b):
        if Path(b).name != "p.json": return real(a, b)   # another test's background thread writing its own file
        calls["n"] += 1
        if calls["n"] < 3: raise PermissionError(13, "Access is denied", None, 5)
        return real(a, b)
    monkeypatch.setattr(os, "replace", flaky)
    target = tmp_path / "p.json"
    config._atomic_write(target, '{"ok": 1}')
    assert json.loads(target.read_text()) == {"ok": 1} and calls["n"] == 3
    assert not list(tmp_path.glob("*.tmp"))


def test_replace_gives_up_after_bounded_tries(tmp_path, monkeypatch):
    def never(a, b): raise PermissionError(13, "Access is denied", None, 5)
    monkeypatch.setattr(os, "replace", never)
    monkeypatch.setattr(config, "_replace_retry",
                        lambda t, p, tries=3, wait=0.001, _r=config._replace_retry: _r(t, p, tries, wait))
    import pytest
    with pytest.raises(PermissionError):
        config._atomic_write(tmp_path / "p.json", "{}")
    assert not list(tmp_path.glob("*.tmp"))
