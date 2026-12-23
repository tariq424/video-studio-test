"""Owner 2026-12-23: a two-beat rung smoke - every rung with the same prompt per beat, all stitched in order (duplicates ok)."""
import json
from pathlib import Path

from studio import rung_smoke as R


def test_two_beats_walk_every_rung_with_each_beats_prompt_and_stitch_in_order(tmp_path, monkeypatch):
    names = ["stock", "cloud", "card"]
    monkeypatch.setattr(R, "ladder_names", lambda: list(names))
    asked = []

    def attempt(name, work, result, log, subject=R.SUBJECT):
        asked.append((name, subject)); return {"name": name, "ok": name != "cloud", "why": "", "clip": "x.mp4"}

    def segment(row, i, total, seg, log):
        Path(seg).parent.mkdir(parents=True, exist_ok=True); Path(seg).write_text(f"{i}/{total} {row['name']}"); return seg
    stitched = []
    monkeypatch.setattr(R, "_attempt_subprocess", attempt)
    monkeypatch.setattr(R, "_segment", segment)
    monkeypatch.setattr(R, "summary_card", lambda rows, out: Path(out).write_text("summary"))
    monkeypatch.setattr(R, "assemble", lambda parts, out: (stitched.extend(parts), Path(out).write_text("mp4")))
    out = R.run(tmp_path / "smoke", log=lambda m: None, subjects=[R.SUBJECT, R.SUBJECT_2])
    assert out.name == "ladder.mp4"
    assert asked == [(n, R.SUBJECT) for n in names] + [(n, R.SUBJECT_2) for n in names]
    texts = [Path(p).read_text() for p in stitched]
    assert texts == [f"{i}/6 {lab}" for i, lab in enumerate(["B1 stock", "B1 cloud", "B1 card", "B2 stock", "B2 cloud", "B2 card"], 1)] + ["summary"]
    res = json.loads((tmp_path / "smoke" / "results.json").read_text())
    assert res["passed"] == 4 and [r["beat"] for r in res["rows"]] == [1, 1, 1, 2, 2, 2]


def test_one_beat_run_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "ladder_names", lambda: ["stock"])
    monkeypatch.setattr(R, "_attempt_subprocess", lambda n, w, r, log, subject=R.SUBJECT: {"name": n, "ok": True, "clip": "x"})
    segs = []
    monkeypatch.setattr(R, "_segment", lambda row, i, t, seg, log: (segs.append(Path(seg).name), Path(seg).parent.mkdir(parents=True, exist_ok=True), Path(seg).write_text("s"))[0] and seg)
    monkeypatch.setattr(R, "summary_card", lambda rows, out: Path(out).write_text("summary"))
    monkeypatch.setattr(R, "assemble", lambda parts, out: Path(out).write_text("mp4"))
    R.run(tmp_path / "one", log=lambda m: None)
    assert segs == ["01_stock.mp4"]


def test_the_summary_card_fits_two_beats_of_rungs(tmp_path):
    rows = [{"name": f"B{b} rung{i}", "ok": i % 2 == 0, "why": "nope"} for b in (1, 2) for i in range(18)]
    out = R.summary_card(rows, tmp_path / "sum.mp4")
    assert Path(out).exists() or (tmp_path / "sum.png").exists()
