"""2026-12-30 (quick job 20261230_031429): the job watchdog started on 12-23 was still running on 12-30. Every Studio restart saw it
"alive" and kept it, so the 12-29 fix ("Studio not answering" is not "dead") never loaded, and the old code failed a job that was
rendering. ensure() must replace a watchdog that started before its script last changed."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import watchdog_proc  # noqa: E402


class _Proc:
    def __init__(self, started):
        self.started = started; self.killed = False

    def is_running(self): return not self.killed
    def cmdline(self): return ["python", "scripts/job_watchdog.py"]
    def create_time(self): return self.started
    def terminate(self): self.killed = True
    def wait(self, timeout=None): return 0


def _root(tmp_path, script_mtime):
    (tmp_path / "scripts").mkdir()
    s = tmp_path / "scripts" / "job_watchdog.py"; s.write_text("# stub\n", encoding="utf-8")
    os.utime(s, (script_mtime, script_mtime))
    (tmp_path / "job_watchdog.pid").write_text("4242", encoding="utf-8")
    return tmp_path


def _run(monkeypatch, root, proc):
    import psutil
    monkeypatch.setattr(psutil, "Process", lambda pid: proc)
    started = []

    class _P:
        pid = 777

    monkeypatch.setattr(watchdog_proc.subprocess, "Popen", lambda *a, **k: started.append(a) or _P())
    lines = []
    out = watchdog_proc.ensure(root, log=lines.append)
    return out, started, lines


def test_a_watchdog_older_than_its_script_is_replaced(tmp_path, monkeypatch):
    now = time.time()
    root = _root(tmp_path, script_mtime=now - 3600)          # script changed an hour ago
    proc = _Proc(started=now - 7 * 86400)                    # watchdog started a week ago
    out, started, lines = _run(monkeypatch, root, proc)
    assert proc.killed, "the stale watchdog was kept"
    assert out is True and len(started) == 1
    assert any("older than its code" in ln for ln in lines)


def test_a_current_watchdog_is_kept(tmp_path, monkeypatch):
    now = time.time()
    root = _root(tmp_path, script_mtime=now - 7 * 86400)
    proc = _Proc(started=now - 3600)
    out, started, lines = _run(monkeypatch, root, proc)
    assert not proc.killed and out is False and not started
