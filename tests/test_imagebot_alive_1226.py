"""2026-12-26 (owner: ImageBot had no request all week): Grok Bot restarted after an update without its debug port 9333;
every job tried ImageBot 4 times, failed and switched it off. Now the port is probed: offline -> skipped at once, with the
reason; answering -> used; a relaunch mid-run is picked up at the next probe."""
import http.server, socket, threading
import pytest
from studio import imagebot_rung as ib


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"Browser": "Chrome"}')
    def log_message(self, *a): pass


@pytest.fixture(autouse=True)
def _reset():
    ib._ALIVE.update(t=0.0, up=None); yield; ib._ALIVE.update(t=0.0, up=None)


def test_offline_is_skipped_at_once_with_the_reason(tmp_path, monkeypatch):
    port = _free_port(); cfg = {"imagebot_port": port, "imagebot_probe_in_tests": True, "imagebot_port_on": True}
    monkeypatch.setattr(ib, "request", lambda *a, **k: pytest.fail("the CLI must not be called while Grok Bot is offline"))
    logs = []
    out, why = ib.make(cfg, tmp_path, "b1", "A container ship at dawn in a busy port", tmp_path / "w", logs.append)
    assert out is None and "debug port" in why and str(port) in why
    assert any("OFFLINE" in m for m in logs)


def test_answering_port_is_online_and_a_relaunch_is_picked_up(monkeypatch):
    port = _free_port(); cfg = {"imagebot_port": port, "imagebot_probe_in_tests": True, "imagebot_probe_s": 120, "imagebot_port_on": True}
    logs = []
    assert ib.alive(cfg, logs.append, now=1000.0)[0] is False
    srv = http.server.HTTPServer(("127.0.0.1", port), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert ib.alive(cfg, logs.append, now=1060.0)[0] is False      # cached: no probe inside 120 s
        assert ib.alive(cfg, logs.append, now=1130.0)[0] is True       # re-probed: Grok Bot was relaunched
        assert any("online" in m for m in logs) and any("OFFLINE" in m for m in logs)
    finally:
        srv.shutdown()


def test_offline_imagebot_is_closed_for_this_job_and_knocked_again_next_job(tmp_path):
    """Owner 12-26 rule: a knock that finds the door closed skips the rung for the rest of the job; the next job knocks again."""
    from studio import rung_guard
    g = rung_guard.for_job(tmp_path / "jobs" / "a")
    assert "RUNG CLOSED" in g.record("imagebot", False, "ImageBot offline: Grok Bot is not answering on its debug port 9333", 0.0)
    assert g.blocked("imagebot") and not rung_guard.for_job(tmp_path / "jobs" / "b").blocked("imagebot")
