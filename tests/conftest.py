"""Tests never render real Atlas / STAGE clips (2026-12-07: the guard's Atlas passes rendered plates on the GPU during
test runs). A test that wants a render stubs stage_rung itself; its monkeypatch wins over this one."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

# owner 2026-12-21: test runs flashed hundreds of console windows (ffmpeg/python/node children). On Windows every child
# process a test starts gets CREATE_NO_WINDOW unless it asks for its own creation flags. Tests only; the app is unchanged.
if sys.platform == "win32":
    import subprocess as _sp

    class _QuietPopen(_sp.Popen):
        def __init__(self, *a, **k):
            if not k.get("creationflags"):
                k["creationflags"] = _sp.CREATE_NO_WINDOW
            super().__init__(*a, **k)

    _sp.Popen = _QuietPopen


# 2026-12-21: full runs were force-killed (bash + pytest gone, no output) about 3 min in. Something kills a remembered PID's
# tree after Windows reused that PID for the test run's own shell. During tests, a kill aimed at this process or one of its
# parents is refused and its stack written to G:/claude_work/tmp/killguard.log, so the run survives and names the caller.
def _kill_guard():
    import os, traceback
    try:
        import psutil
    except ImportError:
        return
    me = psutil.Process(os.getpid())
    keep = {me.pid} | {p.pid for p in me.parents()}

    def _note(what):
        try:
            with open("G:/claude_work/tmp/killguard.log", "a", encoding="utf-8") as f:
                f.write(f"--- refused {what}\n" + "".join(traceback.format_stack(limit=25)))
        except OSError:
            pass

    for name in ("kill", "terminate"):
        orig = getattr(psutil.Process, name)

        def guarded(self, _orig=orig, _name=name):
            if self.pid in keep:
                _note(f"psutil {_name} of pid {self.pid}"); return None
            return _orig(self)
        setattr(psutil.Process, name, guarded)

    orig_init = _sp.Popen.__init__

    def guarded_init(self, args, *a, **k):
        cmd = [str(x) for x in args] if isinstance(args, (list, tuple)) else str(args).split()
        if cmd and "taskkill" in cmd[0].lower() and "/PID" in [c.upper() for c in cmd]:
            i = [c.upper() for c in cmd].index("/PID")
            if i + 1 < len(cmd) and cmd[i + 1].isdigit() and int(cmd[i + 1]) in keep:
                _note("taskkill " + " ".join(cmd)); args = ["cmd", "/c", "exit", "0"]
        return orig_init(self, args, *a, **k)
    _sp.Popen.__init__ = guarded_init


if sys.platform == "win32":
    _kill_guard()


@pytest.fixture(autouse=True)
def _no_real_atlas(monkeypatch, request):
    try:
        from studio import stage_rung, legal_gate
    except Exception:
        yield; return
    for name in ("render_plate", "render_pattern"):
        if hasattr(stage_rung, name):
            monkeypatch.setattr(stage_rung, name, lambda *a, **k: None)
    # the guard's camera pass (legal_gate._framed) renders on the CPU; only tests about it do so for real
    if not any(w in request.node.name for w in ("atlas_stills", "gentle_moves", "rigid_render")):
        monkeypatch.setattr(legal_gate, "_framed", lambda *a, **k: (lambda cb, *x, **y: cb))
    # a stub model that cannot answer made the real client retry with 10-60 s sleeps: tests never sleep there
    # 2026-12-09: six test files import the code as `app.studio` (a second copy of every module); a real DeepSeek call from
    # that copy hung the suite for 25 min. Both copies are made hermetic.
    try:
        import types, time as _t
        from studio import llm as _llm
        mods = [_llm] + ([sys.modules["app.studio.llm"]] if "app.studio.llm" in sys.modules else [])
        _ns = {k: getattr(_t, k) for k in dir(_t) if not k.startswith("_")}; _ns["sleep"] = lambda *_: None
        for m in mods:
            monkeypatch.setattr(m, "time", types.SimpleNamespace(**_ns))
            if not any(w in str(request.node.fspath) for w in ("faster_broll", "llm_web_model", "out_of_credit", "template_prompts", "llm_deadlines")):
                def _no_model(*a, **k): raise ConnectionError("no real model calls in tests")
                monkeypatch.setattr(m.LLM, "_chat", _no_model)   # a test's own stub of LLM / chat still wins
    except Exception:
        pass
    # round 2 (open media) in the plan asks a model and the archives: only its own tests run it for real
    if not any(w in str(request.node.fspath) for w in ("open_fill", "planning_stage")):
        try:
            from studio import open_fill
            monkeypatch.setattr(open_fill, "prefetch", lambda *a, **k: 0)
        except Exception:
            pass
    # 2026-12-10: the private-window stock search opens a real browser; only its own tests touch web_stock
    if "web_stock" not in str(request.node.fspath):
        try:
            from studio import footage as _ft
            monkeypatch.setattr(_ft, "cfg_web_stock", lambda: False)
        except Exception:
            pass
    # 2026-12-10: stock right after the source (rung_walk.stock_early); the older ladder-order tests check the other rules
    if "stock_early" not in str(request.node.fspath):
        try:
            from studio import rung_walk as _rw
            monkeypatch.setattr(_rw, "stock_early", lambda names, text=None: list(names))
        except Exception:
            pass
    # 2026-12-12: the idle postmortem demotes rungs in the LIVE guidelines.json; ladder-order tests must not read it
    if "postmortem" not in str(request.node.fspath):
        try:
            from studio import postmortem as _pm
            monkeypatch.setattr(_pm, "demoted", lambda cfg=None: set())
        except Exception:
            pass
    # 2026-12-10: Muse stock requests (claude-exchange) are noted from director.provenance; only their own tests note any
    if "stock_exchange" not in str(request.node.fspath) and "exchange_lock_hang" not in str(request.node.fspath):
        try:
            from studio import stock_exchange as _sx
            monkeypatch.setattr(_sx, "note", lambda *a, **k: False)
            monkeypatch.setattr(_sx, "send", lambda *a, **k: None)
            monkeypatch.setattr(_sx, "send_plan", lambda *a, **k: None)
            monkeypatch.setattr(_sx, "ready", lambda *a, **k: None)
        except Exception:
            pass
    # 2026-12-10: the media plan (routing + one model call) runs in the plan stage; only its own tests run it
    if "media_plan" not in str(request.node.fspath):
        try:
            from studio import media_plan as _mp
            monkeypatch.setattr(_mp, "plan", lambda *a, **k: {})
        except Exception:
            pass
    yield
