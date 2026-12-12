"""Owner 2026-12-12 ("if grok takes 80 minutes then why not use flow? it makes it in 5 minutes"): Flow covers up to 60 beats a
video, as whole messages of 20 sent one after another (never prompt by prompt); a resumed job sends only beats never sent."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import flow_batch  # noqa: E402

FAKE = r'''
import json, sys
from pathlib import Path
b = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")); out = Path(sys.argv[2])
log = out / "messages.txt"
log.write_text((log.read_text() if log.exists() else "") + ",".join(x["id"] for x in b["beats"]) + "\n")
for x in b["beats"]:
    (out / f"{x['id']}.jpg").write_bytes(b"jpg")
(out / "result.json").write_text(json.dumps({"saved": [x["id"] for x in b["beats"]], "error": None}))
'''


def _setup(tmp_path, monkeypatch):
    drv = tmp_path / "drv.py"; drv.write_text(FAKE); monkeypatch.setattr(flow_batch, "DRIVER", drv)
    prof = tmp_path / "profile"; (prof / "Default").mkdir(parents=True)
    (tmp_path / "jobs").mkdir(); job = tmp_path / "jobs" / "j"; job.mkdir()
    return {"jobs_dir": str(tmp_path / "jobs"), "flow_profile_dir": str(prof), "flow_batch_python": sys.executable}, job


def _beats(ids):
    return [{"id": i, "prompt": f"shot {i}", "narration": "n"} for i in ids]


def test_45_beats_go_as_three_whole_messages(tmp_path, monkeypatch):
    cfg, job = _setup(tmp_path, monkeypatch)
    got = flow_batch.run(cfg, job, _beats([f"s{i}" for i in range(45)]), lambda m: None)
    msgs = (job / "build" / "flow_batch" / "messages.txt").read_text().split()
    assert len(got) == 45 and [len(m.split(",")) for m in msgs] == [20, 20, 5]


def test_cap_is_60_beats_a_video(tmp_path, monkeypatch):
    cfg, job = _setup(tmp_path, monkeypatch)
    got = flow_batch.run(cfg, job, _beats([f"s{i}" for i in range(80)]), lambda m: None)
    assert len(got) == 60


def test_a_resumed_job_sends_only_beats_never_sent(tmp_path, monkeypatch):
    cfg, job = _setup(tmp_path, monkeypatch)
    flow_batch.run(cfg, job, _beats(["a", "b", "c"]), lambda m: None)
    lines = []
    got = flow_batch.run(cfg, job, _beats(["a", "b", "c", "d", "e", "f"]), lines.append)
    msgs = (job / "build" / "flow_batch" / "messages.txt").read_text().split()
    assert msgs == ["a,b,c", "d,e,f"] and sorted(got) == list("abcdef")
    assert any("never sent before" in l for l in lines)


def test_a_beat_already_sent_is_never_sent_again(tmp_path, monkeypatch):
    cfg, job = _setup(tmp_path, monkeypatch)
    flow_batch.run(cfg, job, _beats(["a", "b", "c"]), lambda m: None)
    (job / "build" / "flow_batch" / "b.jpg").unlink()   # Flow did not make b
    lines = []
    got = flow_batch.run(cfg, job, _beats(["a", "b", "c"]), lines.append)
    assert sorted(got) == ["a", "c"] and any("already sent" in l for l in lines)
    assert len((job / "build" / "flow_batch" / "messages.txt").read_text().split()) == 1
