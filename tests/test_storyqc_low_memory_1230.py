"""Job 20261230_135821 (2026-12-30): story QC checked 5 minutes of a 65-shot Short, then one frame grab could not start
(OSError WinError 1455, the paging file was full) and the WHOLE check was dropped: 'story QC skipped', no verdict for
any shot. A failed frame grab must wait, retry once and, if it still fails, leave only that shot unchecked."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import storyqc  # noqa: E402

TL = {"beats": [{"id": f"s{i}", "start": i * 10.0, "dur": 10.0,
                 "words": [[f"crane{i}", i * 10.0 + 1, i * 10.0 + 2]],
                 "bgs": [{"type": "video", "src": f"vid/s{i}.mp4", "from": 0.0}]} for i in range(3)]}


def _run(tmp_path, monkeypatch, fail):
    from studio import footage, media
    import studio.llm as llm_mod
    calls = {"n": 0}
    def ff(*a, **k):
        calls["n"] += 1
        if fail(calls["n"], str(a[-1])):
            raise OSError(1455, "The paging file is too small for this operation to complete")
        Path(a[-1]).write_bytes(b"x")
    monkeypatch.setattr(storyqc, "_timeline", lambda *a: TL)
    monkeypatch.setattr(storyqc, "OOM_WAIT_S", 0)
    monkeypatch.setattr(media, "ff", ff)
    monkeypatch.setattr(footage, "_vision", lambda cfg, img, p: '{"shows": "a container crane at a port"}')
    monkeypatch.setattr(footage, "unload_vet_model", lambda cfg: None)
    class L:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, *a, **k): return {"contradicts": False, "fit": 3, "why": "shows the crane"}
    monkeypatch.setattr(llm_mod, "LLM", L)
    logs = []
    storyqc.check(tmp_path / "v.mp4", {}, tmp_path, logs.append)
    return json.loads((tmp_path / "qc" / "v.story.json").read_text(encoding="utf-8")), logs


def test_one_failed_frame_grab_is_retried_and_the_check_goes_on(tmp_path, monkeypatch):
    rep, logs = _run(tmp_path, monkeypatch, lambda n, img: n == 2)   # the 2nd grab fails once
    assert not any("story QC skipped" in m for m in logs)
    assert len(rep["shots"]) == 3 and all(r.get("fit") == 3 for r in rep["shots"])


def test_a_grab_that_keeps_failing_leaves_only_that_shot_unchecked(tmp_path, monkeypatch):
    rep, logs = _run(tmp_path, monkeypatch, lambda n, img: "_001_" in img)   # every grab of shot 2 fails, retries too
    assert not any("story QC skipped" in m for m in logs)
    assert len(rep["shots"]) == 3
    assert [r.get("fit") for r in rep["shots"]] == [3, None, 3]
    assert "memory" in rep["shots"][1]["why"]
    assert any("1 unchecked" in m for m in logs)
