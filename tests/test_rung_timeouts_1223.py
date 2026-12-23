"""Rung smoke 2026-12-23: the blender and wangp rungs timed out.
- blender: a PARTIAL scene (no model for the subject) rendered every Cycles frame (~2-3 min) and was then thrown away;
  Video Studio's call now asks the route to stop before the render, and remembers the partial beat.
- wangp: an on-demand start with ~5 GB free RAM swapped for minutes with the GPU idle; it is now skipped at once."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
for p in (str(APP), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from studio import mediaroutes, qc_repair, wangp  # noqa: E402


def _blender_setup(monkeypatch, tmp_path, note):
    seen = {}
    monkeypatch.setattr(mediaroutes, "available", lambda cfg, route=None: True)
    import studio.flow as flow
    monkeypatch.setattr(flow, "visual_prompt", lambda cfg, sec, log: "a plane over a desert")

    def fake_run(cfg, route, desc, aspect, out, log, image=None, timeout=None, env_extra=None):
        seen["env"] = env_extra
        mediaroutes.last_fail[route] = "blocked: " + note
        return None
    monkeypatch.setattr(mediaroutes, "run", fake_run)
    return seen


def test_blender_asks_for_complete_scenes_only_and_remembers_a_partial(monkeypatch, tmp_path):
    seen = _blender_setup(monkeypatch, tmp_path, "PARTIAL - no photoreal model for: Boeing 737 (stopped before the render)")
    lines = []
    assert mediaroutes.blender_rung({}, tmp_path, {"id": "b1", "vo": "x"}, "b1", lines.append) is None
    assert seen["env"] == {"VS_BLENDER_COMPLETE_ONLY": "1"}
    assert (tmp_path / "blender" / "b1.partial").exists()
    assert any("partial scene" in ln for ln in lines)
    # the same beat never plans the scene again
    seen.clear()
    assert mediaroutes.blender_rung({}, tmp_path, {"id": "b1", "vo": "x"}, "b1", lines.append) is None
    assert "env" not in seen


def test_blender_other_failure_is_not_marked_partial(monkeypatch, tmp_path):
    _blender_setup(monkeypatch, tmp_path, "Blender not installed")
    assert mediaroutes.blender_rung({}, tmp_path, {"id": "b2", "vo": "x"}, "b2", lambda m: None) is None
    assert not (tmp_path / "blender" / "b2.partial").exists()


def test_blender_pipeline_stops_before_render_when_a_model_is_missing():
    src = (APP / "studio" / "routelib" / "blender_mcp" / "pipeline.py").read_text(encoding="utf-8")
    i_stop = src.index('os.environ.get("VS_BLENDER_COMPLETE_ONLY") == "1"')
    assert i_stop < src.index('mcp.scene("render_setup"') and i_stop < src.index('mcp.scene("start_render")')


def test_wangp_low_memory(monkeypatch):
    monkeypatch.setattr(wangp, "free_ram_gb", lambda: 4.9)
    why = wangp.low_memory({"wangp_min_free_ram_gb": 16})
    assert "4.9 GB free" in why and "16 GB" in why
    monkeypatch.setattr(wangp, "free_ram_gb", lambda: 20.0)
    assert wangp.low_memory({}) == ""
    monkeypatch.setattr(wangp, "free_ram_gb", lambda: 1.0)
    assert wangp.low_memory({"wangp_min_free_ram_gb": 0}) == ""   # 0 turns the check off


def test_wangp_start_refuses_on_low_memory(monkeypatch):
    monkeypatch.setattr(wangp, "installed", lambda cfg: True)
    monkeypatch.setattr(wangp, "owned", lambda: False)
    monkeypatch.setattr(wangp, "_python", lambda cfg: "python")
    monkeypatch.setattr(wangp, "free_ram_gb", lambda: 3.0)
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not start")))
    try:
        wangp.start({"wangp_min_free_ram_gb": 16})
    except RuntimeError as e:
        assert "not enough free memory" in str(e)
    else:
        raise AssertionError("start should refuse")


def test_wangp_rung_skips_at_once_when_not_running_and_low_memory(monkeypatch, tmp_path):
    from studio import gpu_lock
    monkeypatch.setattr(gpu_lock, "light_skip", lambda what: False)
    monkeypatch.setattr(wangp.WanGP, "running", lambda self: False)
    monkeypatch.setattr(wangp, "free_ram_gb", lambda: 4.0)
    import studio.render as render
    monkeypatch.setattr(render, "_still", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not generate")))
    ctx = {"vo": "a ship", "cfg": {"wangp_min_free_ram_gb": 16}, "work": tmp_path, "key": "b1", "log": lambda m: None}
    clip, img, why = qc_repair._rung_wangp(ctx)
    assert clip is None and "not enough free memory" in why


def test_wangp_rung_uses_a_running_wangp_even_with_low_memory(monkeypatch, tmp_path):
    from studio import gpu_lock
    monkeypatch.setattr(gpu_lock, "light_skip", lambda what: False)
    monkeypatch.setattr(wangp.WanGP, "running", lambda self: True)
    monkeypatch.setattr(wangp, "free_ram_gb", lambda: 1.0)
    called = {}
    import studio.render as render
    monkeypatch.setattr(render, "_still", lambda *a, **k: called.setdefault("yes", True) and False)
    monkeypatch.setattr(qc_repair, "_prompt", lambda ctx: "p")
    ctx = {"vo": "a ship", "cfg": {}, "work": tmp_path, "key": "b1", "log": lambda m: None}
    qc_repair._rung_wangp(ctx)
    assert called.get("yes")
