"""2026-12-10: a restart cut job 20261210_010852's YouTube upload 16 min in - the restart guard read an existing ledger
as a finished drop, but the drop writes "pending_drop" into it when the upload starts. The sweep also queued that job
behind ~60 finished ones."""
import importlib.util
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import youtube_main  # noqa: E402


def _job(root, name, ledger=None, finished=None):
    d = root / name; (d / "output").mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"status": "finished", "finished_at": finished or time.time() - 1200}))
    if ledger is not None: (d / "output" / "youtube_main.json").write_text(json.dumps(ledger))
    return d


def test_restart_guard_waits_for_an_upload_under_way(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("rwi", ROOT / "scripts" / "restart_when_idle.py")
    rwi = importlib.util.module_from_spec(spec); spec.loader.exec_module(rwi)
    monkeypatch.setattr(rwi, "JOBS", tmp_path)
    _job(tmp_path, "a_uploading", {"pending_drop": {"n": 1}}, finished=time.time() - 2 * 3600)
    _job(tmp_path, "b_done", {"drops": [{"n": 1}]})
    _job(tmp_path, "c_not_started")
    assert sorted(rwi.drop_pending()) == ["a_uploading", "c_not_started"]


def test_sweep_queues_an_interrupted_drop_first(tmp_path, monkeypatch):
    _job(tmp_path, "20261201_000000", {"drops": [{"n": 1}]})
    _job(tmp_path, "20261210_000000", {"pending_drop": {"n": 1}})
    got = []
    monkeypatch.setattr(youtube_main, "outputs", lambda d: {"long": "x"})
    monkeypatch.setattr(youtube_main, "finished_time", lambda d: youtube_main.SINCE + 1)
    monkeypatch.setattr(youtube_main, "queue", lambda d, delay=0: got.append((Path(d).name, delay)))
    assert youtube_main.sweep(tmp_path) == 2
    assert got[0] == ("20261210_000000", 180)
