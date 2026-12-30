"""Owner 2026-12-30: a console window popped up on the desktop after Studio's 09:10 restart. watchdog_proc.ensure() launched
the venv's python.exe (a launcher that starts the real Python as a child) with DETACHED_PROCESS, so the child had no console
to inherit and Windows opened a visible one. Background Python helpers launch with pythonw.exe and CREATE_NO_WINDOW only."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import watchdog_proc, winhide  # noqa: E402


def test_the_watchdog_launches_windowless(tmp_path, monkeypatch):
    (tmp_path / "scripts").mkdir(); (tmp_path / "scripts" / "job_watchdog.py").write_text("", encoding="utf-8")
    seen = {}

    class P:
        pid = 4242

    def fake_popen(args, **kw):
        seen["args"], seen["kw"] = args, kw
        return P()
    monkeypatch.setattr(watchdog_proc.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(watchdog_proc, "alive", lambda pid: False)
    assert watchdog_proc.ensure(tmp_path, log=lambda m: None)
    assert Path(seen["args"][0]).name.lower() in ("pythonw.exe", "pythonw") or not Path(sys.executable).with_name("pythonw.exe").is_file()
    if sys.platform == "win32":
        fl = seen["kw"]["creationflags"]
        assert fl & subprocess.CREATE_NO_WINDOW
        assert not fl & getattr(subprocess, "DETACHED_PROCESS", 0), "DETACHED_PROCESS makes the venv launcher's child open a console"


def test_hidden_python_prefers_pythonw():
    exe = Path(winhide.hidden_python())
    if Path(sys.executable).with_name("pythonw.exe").is_file():
        assert exe.name.lower() == "pythonw.exe"
    assert exe.is_file()


def test_no_background_python_launch_uses_detached_process():
    root = Path(__file__).resolve().parents[1] / "app" / "studio"
    for name in ("watchdog_proc.py", "flow_web.py"):
        src = (root / name).read_text(encoding="utf-8")
        assert "[sys.executable, str(script)]" not in src and "[sys.executable, str(root" not in src, name
