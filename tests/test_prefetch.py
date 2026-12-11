"""Plan item 10: pre-production and pictures run beside the narration; the walk waits for them."""
import json, time
from app.studio import prefetch


def test_todo_skips_flow_source_and_made_beats(tmp_path):
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "media_plan.json").write_text(json.dumps({"long": {"a": {"use": "ai"}, "b": {"use": "source"}, "c": {"use": "ai"}}}), encoding="utf-8")
    (tmp_path / "build" / "provenance.json").write_text(json.dumps({"c": {"rung": "ai_image"}}), encoding="utf-8")
    plan = {"sections": [{"vo": "x", "visuals": [{"id": "a", "vo": "a line"}, {"id": "b"}, {"id": "c"}, {"id": "d", "type": "chart"}]}]}
    assert prefetch._todo(tmp_path, plan, 10) == [("a", "a line")]


def test_wait_joins_the_side_thread(tmp_path, monkeypatch):
    import threading
    st = {"stop": False, "done": 0, "made": 2}
    th = threading.Thread(target=lambda: time.sleep(0.2)); st["thread"] = th; th.start()
    prefetch._RUN[str(tmp_path)] = st
    assert prefetch.wait(tmp_path, lambda *a: None, 5) == 2 and str(tmp_path) not in prefetch._RUN
