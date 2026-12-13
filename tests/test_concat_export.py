"""owner 2026-12-13: Export to Concat - a finished timeline laid out as a Concat project (headless MCP), timing read back."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import concat_export as CE  # noqa: E402


def _job(tmp_path, kind="long"):
    job = tmp_path / "20261213_000000"; pub = job / ("short" if kind == "short" else "build") / "public"
    (pub / "vid").mkdir(parents=True); (job / "output").mkdir()
    for n in ("a", "b", "c"): (pub / "vid" / f"{n}.mp4").write_bytes(b"x")
    (pub / "voice.wav").write_bytes(b"x")
    tl = {"audio": "voice.wav", "total": 20.0, "beats": [
        {"id": "s0", "start": 0.0, "dur": 12.0, "words": [["one", 0.4, 0.8], ["two", 0.9, 1.2], ["three", 1.3, 1.6], ["four", 1.7, 2.0],
                                                           ["five", 2.1, 2.6]],
         "bgs": [{"type": "video", "src": "vid/a.mp4", "from": 0.0}, {"type": "video", "src": "vid/b.mp4", "from": 4.5}]},
        {"id": "s1", "start": 12.0, "dur": 8.0, "words": [], "bgs": [{"type": "video", "src": "vid/c.mp4", "from": 0.0},
                                                                     {"type": "video", "src": "vid/missing.mp4", "from": 3.0}]}]}
    (pub / "teaser.json").write_text(json.dumps(tl), encoding="utf-8")
    bed = tmp_path / "bed.mp3"; bed.write_bytes(b"x")
    (job / "output" / f"x_{'short' if kind == 'short' else 'explainer_1080p'}_music.json").write_text(json.dumps({"bed": str(bed)}), encoding="utf-8")
    return job


class FakeConcat:
    """Concat's replies as the real headless server gives them: the whole project, the new item's id in createdId."""
    made = []

    def __init__(self, exe=None):
        self.clips, self.media, self.n, self.calls = [], {}, 0, []
        FakeConcat.made.append(self)

    def __enter__(self): return self

    def __exit__(self, *a): pass

    def _id(self, p):
        self.n += 1; return f"{p}{self.n}"

    def call(self, tool, **a):
        self.calls.append((tool, a))
        if tool == "track_add": return {"createdId": self._id("t")}
        if tool == "media_import":
            i = self._id("m"); self.media[i] = 30.0 if a["file"].endswith((".wav", ".mp3")) else 10.0
            return {"createdId": i, "media": [{"id": k, "duration": v} for k, v in self.media.items()]}
        if tool == "clip_add":
            c = {"id": self._id("c"), "track": a["trackId"], "start": a["start"], "end": a["start"] + self.media[a["mediaId"]]}
            if self.n % 3 == 0 and self.media[a["mediaId"]] == 10.0: c["track"] = self._id("t")   # Concat lifts some shots onto a lane of their own
            self.clips.append(c); return {"createdId": c["id"]}
        if tool == "clip_trim":
            c = next(x for x in self.clips if x["id"] == a["clipId"]); c["end"] += a["delta"]; return {}
        if tool == "clips_move":
            for m in a["moves"]:
                c = next(x for x in self.clips if x["id"] == m["clipId"]); c["start"], c["track"] = m["start"], m["trackId"]
            return {}
        if tool == "timeline_read": return {"timeline": {"clips": self.clips}}
        return {}


def test_long_export_places_every_shot_with_narration_music_and_captions(tmp_path):
    job = _job(tmp_path)
    res = CE.export(job, "long", {}, log=lambda m: None, root=tmp_path / "home", client=FakeConcat)
    c = FakeConcat.made[-1]
    assert res["shots"] == 3 and res["placed"] and res["timing_off"] <= 0.001       # the missing file is left out
    pics = [x for x in c.clips if x["track"] == "t1"]
    assert [(x["start"], round(x["end"], 2)) for x in pics] == [(0.0, 4.5), (4.5, 12.0), (12.0, 15.0)]   # c.mp4 trimmed to its slot
    assert res["narration"] and res["music"] and res["captions"] == 2
    upd = [a["patch"] for t, a in c.calls if t == "clip_update"]
    assert sum(1 for p in upd if p.get("muted")) == 3 and any(p.get("volume") == 0.12 for p in upd)
    assert Path(res["project"]).name == job.name + "_long"
    created = next(a for t, a in c.calls if t == "project_create")
    assert created["video"]["width"] == 1920 and Path(created["location"]) == tmp_path / "home"


def test_never_overwrites_and_short_is_vertical(tmp_path):
    job = _job(tmp_path, "short")
    (tmp_path / "home" / f"{job.name}_short").mkdir(parents=True)
    res = CE.export(job, "short", {}, log=lambda m: None, root=tmp_path / "home", client=FakeConcat)
    assert Path(res["project"]).name == f"{job.name}_short_2"
    assert next(a for t, a in FakeConcat.made[-1].calls if t == "project_create")["video"]["height"] == 1920


def test_captions_one_line_at_a_time():
    tl = {"beats": [{"start": 10.0, "dur": 2.0, "words": [["a", 0.0, 0.5], ["b", 0.5, 1.9], ["c", 1.0, 1.5], ["d", 1.6, 2.5], ["e", 1.8, 3.0]]}]}
    caps = CE.captions(tl, per=2)
    assert caps[0]["end"] <= caps[1]["start"] and caps[-1]["end"] <= 12.0


def test_no_timeline_is_a_clear_error(tmp_path):
    with pytest.raises(RuntimeError, match="no finished long timeline"):
        CE.export(tmp_path, "long", {}, root=tmp_path / "home", client=FakeConcat)
