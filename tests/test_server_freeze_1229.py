"""Job 20261229_013352 (2026-12-29): Studio's port froze for five hours while the job worked on.

py-spy: the server's main thread sat in Thread.start -> Event.wait (socketserver ThreadingMixIn.process_request) for a request
thread that never started, so every connection was refused. The watchdog then read "Studio not answering" as "job orphaned"
and failed a job that finished fine."""
import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app")); sys.path.insert(0, str(ROOT / "scripts"))

import job_watchdog  # noqa: E402
from studio import pool_server  # noqa: E402


def _app(environ, start):
    start("200 OK", [("Content-Type", "text/plain")]); return [b"ok"]


def _get(port, timeout=5):
    return urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=timeout).read()


def test_pooled_server_answers_while_new_threads_cannot_start(monkeypatch):
    srv = pool_server.PoolWSGIServer("127.0.0.1", 0, _app, workers=4)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    assert _get(port) == b"ok"
    never = threading.Event()
    real = threading.Thread.start
    def hang(self):   # what job 20261229_013352 hit: a thread that never starts
        if threading.current_thread().name.startswith(("http-", "Thread")) or self.name.startswith("Thread"):
            never.wait(30)
        return real(self)
    monkeypatch.setattr(threading.Thread, "start", hang)
    try:
        for _ in range(10): assert _get(port) == b"ok"
    finally:
        monkeypatch.setattr(threading.Thread, "start", real); never.set(); srv.shutdown(); srv.server_close()


def test_pooled_server_grows_when_every_worker_is_busy():
    gate = threading.Event()
    def slow(environ, start):
        if environ["PATH_INFO"] == "/slow": gate.wait(10)
        start("200 OK", [("Content-Type", "text/plain")]); return [b"ok"]
    srv = pool_server.PoolWSGIServer("127.0.0.1", 0, slow, workers=2)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        hold = [threading.Thread(target=lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/slow", timeout=15).read(),
                                 daemon=True) for _ in range(2)]
        for h in hold: h.start()
        time.sleep(0.5)
        assert _get(port, timeout=5) == b"ok"   # both workers busy: the spawner added one
    finally:
        gate.set(); srv.shutdown(); srv.server_close()


def test_server_uses_the_pooled_server():
    src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    assert "pool_server.run(app" in src


def _job(root, name, st, quiet_min):
    d = root / name; d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps(st), encoding="utf-8"); (d / "log.txt").write_text("[x] y\n", encoding="utf-8")
    t = time.time() - quiet_min * 60
    for f in ("state.json", "log.txt"): os.utime(d / f, (t, t))
    return d


def test_watchdog_never_fails_a_job_because_studio_does_not_answer(tmp_path):
    """02:58: 12 quiet minutes, Studio not answering -> 'Failed' at conveyor; the job went on and finished at 07:32."""
    today = time.strftime("%Y%m%d")
    d = _job(tmp_path, f"{today}_000001", {"status": "running", "stage": "conveyor"}, 12)
    assert job_watchdog.scan(tmp_path, current=(False, None)) == []
    assert json.loads((d / "state.json").read_text(encoding="utf-8"))["status"] == "running"
    acts = job_watchdog.scan(tmp_path, now=time.time() + 25 * 60, current=(False, None))
    assert acts and acts[0][1] == "stalled"   # a long silence is still marked, as for the job Studio runs
    acts = job_watchdog.scan(tmp_path, now=time.time() + 160 * 60, current=(False, None))
    assert acts and acts[0][1] == "failed" and "hard limit" in acts[0][2]
