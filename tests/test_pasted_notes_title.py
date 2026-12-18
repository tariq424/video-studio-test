"""Display-time titles for pasted-text jobs (owner studio-012): show script topic, not 'Pasted notes'."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import pipeline  # noqa: E402


def _job(tmp_path, jid, state, **files):
    d = tmp_path / jid
    d.mkdir()
    (d / "state.json").write_text(json.dumps(state), encoding="utf-8")
    for rel, text in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return pipeline.Job(d)


def test_running_job_uses_long_plan_title(tmp_path):
    j = _job(
        tmp_path,
        "run1",
        {"status": "running", "title": "Pasted notes"},
        **{
            "plan.json": json.dumps({"title": "How AI Agents Change Work", "sections": []}),
            "src/pasted.txt": "Here is the unified narrative about agents.\n\nReal topic line.",
        },
    )
    assert pipeline.display_title(j) == "How AI Agents Change Work"
    assert json.loads((tmp_path / "run1" / "state.json").read_text(encoding="utf-8"))["title"] == "Pasted notes"


def test_finished_job_uses_long_plan_title(tmp_path):
    j = _job(
        tmp_path,
        "fin1",
        {"status": "finished", "title": "Pasted notes"},
        **{"plan.json": json.dumps({"title": "Seismic Risk in Istanbul", "sections": []})},
    )
    assert pipeline.display_title(j) == "Seismic Risk in Istanbul"


def test_short_plan_title_when_no_long_plan(tmp_path):
    j = _job(
        tmp_path,
        "short1",
        {"status": "running", "title": "Pasted notes", "mode": "short"},
        **{"short/plan.json": json.dumps({"title": "Three Facts About Magnets", "sections": []})},
    )
    assert pipeline.display_title(j) == "Three Facts About Magnets"


def test_pasted_notes_topic_fallback(tmp_path):
    j = _job(
        tmp_path,
        "paste1",
        {"status": "queued", "title": "Pasted notes"},
        **{
            "src/pasted.txt": "Here is the unified narrative for the video.\n\n"
            "Magnesium alloys are transforming how we build lighter aircraft frames for regional routes."
        },
    )
    t = pipeline.display_title(j)
    assert t.startswith("Magnesium alloys")
    assert "…" not in t or len(t) <= 83


def test_real_title_unchanged(tmp_path):
    j = _job(tmp_path, "yt1", {"status": "finished", "title": "YouTube video dQw4w9WgXcQ"})
    assert pipeline.display_title(j) == "YouTube video dQw4w9WgXcQ"
    j2 = _job(tmp_path, "user1", {"status": "finished", "title": "My Custom Episode Title"})
    assert pipeline.display_title(j2) == "My Custom Episode Title"


def test_list_api_injects_display_title(tmp_path):
    _job(tmp_path, "a", {"status": "running", "title": "Pasted notes", "created": 2}, **{
        "plan.json": json.dumps({"title": "List Card Topic", "sections": []}),
    })
    st = object.__new__(pipeline.Studio)
    st.jobs_dir = lambda: tmp_path
    st.current = None
    rows = {r["id"]: r for r in st.list()}
    assert rows["a"]["title"] == "List Card Topic"