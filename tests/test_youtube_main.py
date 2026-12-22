"""owner, 2026-11-12: every successfully finished video goes to the main channel; its Short links to it.
owner, 2026-11-24: as numbered DROPS - every changed render goes up again (not a published record), newest two kept."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import youtube_main as ym


def job(tmp_path, status="finished", long=True, short=True, title="Mr. Clinton Shows Bermuda"):
    d = tmp_path / "20261112_170000"; (d / "output").mkdir(parents=True)
    s = dict(status=status, title=title)
    for k, on in (("output", long), ("short_output", short)):
        if on:
            f = d / "output" / f"{k}.mp4"; f.write_bytes(b"x"); s[k] = str(f)
    (d / "state.json").write_text(json.dumps(s))
    return d


@pytest.fixture
def pub(monkeypatch):
    calls, records = [], []
    drops = []   # what the publisher holds as drop records for the job
    def http(cfg, path, data=None, form=None, timeout=60):
        calls.append((path, data, form))
        if path == "/api/published": return records
        if path.startswith("/api/drops?"): return drops
        if path == "/drops/prune": return {"deleted": [], "kept": [], "errors": []}
        if path.startswith("/api/defaults/"):
            kind = path.split("/")[4]
            return {"data": dict(kind=kind, title="very long file name", visibility="Public", thumbnail="", link_target="")}
        if path == "/api/thumbnail": return {"thumbnail": "t.jpg"}
        if path == "/publish/pair": return {"long_task": "L", "short_task": "S"}
        if path == "/publish": return {"task_id": "S"}
        if path.startswith("/publish/status/"):
            return {"status": "complete", "result": {"url": "u", "related_video_id": "LONGID"}}
        raise AssertionError(path)
    monkeypatch.setattr(ym, "_http", http)
    monkeypatch.setattr(ym.time, "sleep", lambda s: None)
    import studio.media as media
    monkeypatch.setattr(media, "dur", lambda p: 120.0)
    return calls, records


def test_a_finished_job_goes_up_private_as_a_linked_pair(tmp_path, pub):
    calls, _ = pub
    assert ym.process({}, job(tmp_path), log=None)
    pair = [c for c in calls if c[0] == "/publish/pair"]
    assert len(pair) == 1
    body = pair[0][1]
    assert body["long"]["visibility"] == body["short"]["visibility"] == "Unlisted"   # owner, 2026-11-20: Unlisted (was Private)
    assert body["long"]["channel"] == body["short"]["channel"] == "tariqhasnain"
    assert body["long"]["title"] == "Mr. Clinton Shows Bermuda"                       # the job's title, not the file name
    assert body["short"]["title"].endswith("#shorts")
    assert body["long"]["thumbnail"] == body["short"]["thumbnail"] == "t.jpg"        # a thumbnail for the Short too


def test_only_successful_new_videos_are_saved(tmp_path, pub):
    calls, records = pub
    assert ym.process({}, job(tmp_path, status="failed"), log=None) and not any(c[0].startswith("/publish") for c in calls)
    no_short_only = {"youtube_main_allow_short_only": False}   # a Short alone is saved by default since 2026-11-25
    assert ym.process(no_short_only, job(tmp_path / "b", long=False), log=None) and not any(c[0].startswith("/publish") for c in calls)
    d = job(tmp_path / "c")
    records += [dict(channel="tariqhasnain", job=d.name, kind="long", video_id="LONGID", url="https://youtu.be/LONGID"),
                dict(channel="tariqhasnain", job=d.name, kind="short", video_id="S1", url="x", related_video_id="LONGID")]
    assert ym.process({}, d, log=None) and not any(c[0].startswith("/publish") for c in calls)   # already there: no copy


def test_a_busy_publisher_is_retried_not_failed(tmp_path, pub, monkeypatch):
    calls, _ = pub
    real = ym._http
    def busy(cfg, path, **kw):
        if path == "/publish/pair": raise RuntimeError("Another publish is in progress.")
        return real(cfg, path, **kw)
    monkeypatch.setattr(ym, "_http", busy)
    assert ym.process({}, job(tmp_path), log=None) is False


def test_an_interview_job_brings_its_own_title_chapters_credits_and_ai_flag(tmp_path, monkeypatch):
    import studio.media as media
    monkeypatch.setattr(media, "dur", lambda p: 100.0)
    d = tmp_path / "j"; (d / "iedit").mkdir(parents=True); (d / "iwork" / "imagegen").mkdir(parents=True)
    parts = [dict(file="a.mp4", m={"type": "bite"}, chapter=c, credits=[[0, 1, cr]]) for c, cr in
             (("", "Pexels: A"), ("One", "Pexels: B"), ("Two", "Pexels: A"), ("Three", ""))]
    (d / "iedit" / "long.json").write_text(json.dumps(dict(title="A Real Title", parts=parts)))
    m = ym.manifest_meta(d, "long")
    assert m["title"] == "A Real Title" and [c["seconds"] for c in m["chapters"]] == [0, 100, 200, 300]
    assert m["chapters"][0]["title"] == "Coming up" and "Pexels: A\nPexels: B" in m["description"]
    assert m["altered_content"] is False
    (d / "iwork" / "imagegen" / "x.png").write_bytes(b"x")                 # the job generated pictures: disclose
    m = ym.manifest_meta(d, "long")
    assert m["altered_content"] is True and "AI-generated" in m["description"]


def test_every_changed_render_is_a_new_drop_and_the_newest_two_stay(tmp_path, pub):
    """owner, 2026-11-24: any video that completes goes to the main channel regardless, not recorded as published; an
    edited render is dropped again (drop 2, 3, ...) and the publisher is asked to keep only the newest two."""
    import os
    calls, _ = pub
    d = job(tmp_path)
    assert ym.process({}, d, log=None)
    pair = [c for c in calls if c[0] == "/publish/pair"]
    assert len(pair) == 1 and pair[0][1]["long"]["drop"] == pair[0][1]["short"]["drop"] == 1
    assert [c[1] for c in calls if c[0] == "/drops/prune"] == [{"channel": "tariqhasnain", "job": d.name, "keep": 2, "jobs": []}]
    calls.clear()
    assert ym.process({}, d, log=None) and not any(c[0].startswith("/publish") for c in calls)   # same render: nothing
    out = d / "output" / "output.mp4"; out.write_bytes(b"edited"); os.utime(out, (2e9, 2e9))      # an editor apply
    assert ym.process({}, d, log=None)
    pair = [c for c in calls if c[0] == "/publish/pair"]
    assert len(pair) == 1 and pair[0][1]["long"]["drop"] == 2
    led = json.loads((d / "output" / "youtube_main.json").read_text())
    assert [x["n"] for x in led["drops"]] == [1, 2] and "pending_drop" not in led


def test_a_job_saved_before_the_drop_rule_is_not_uploaded_again(tmp_path, pub):
    calls, records = pub
    d = job(tmp_path)
    records.append(dict(channel="tariqhasnain", job=d.name, kind="long", video_id="OLD", url="u"))
    assert ym.process({}, d, log=None) and not any(c[0].startswith("/publish") for c in calls)
    led = json.loads((d / "output" / "youtube_main.json").read_text())
    assert led["drops"][0]["legacy"] is True                                   # its files are the baseline


def test_a_failed_upload_resumes_under_the_same_drop_number(tmp_path, pub, monkeypatch):
    calls, _ = pub
    real = ym._http
    state = {"fail": True}
    def flaky(cfg, path, **kw):
        if path.startswith("/publish/status/") and state["fail"]:
            return {"status": "error", "error": "Studio hiccup"}
        return real(cfg, path, **kw)
    monkeypatch.setattr(ym, "_http", flaky)
    d = job(tmp_path)
    assert ym.process({}, d, log=None) is False
    state["fail"] = False
    assert ym.process({}, d, log=None)
    nums = [c[1]["long"]["drop"] for c in calls if c[0] == "/publish/pair"]
    assert nums == [1, 1]                                                       # retried as drop 1, not a new copy


def test_sweep_uses_the_real_finish_time_not_the_state_file_mtime(tmp_path, monkeypatch):
    import json as _json, os
    queued = []
    monkeypatch.setattr(ym, "queue", lambda d, log=None, delay=0: queued.append(Path(d).name))
    old, new = tmp_path / "20261019_000000", tmp_path / "20261126_000000"
    for d, fin in ((old, ym.SINCE - 86400 * 30), (new, ym.SINCE + 86400)):
        (d / "output").mkdir(parents=True)
        (d / "output" / "x_explainer_1080p.mp4").write_bytes(b"v")
        (d / "state.json").write_text(_json.dumps({"status": "finished", "finished_at": fin}))
    monkeypatch.setattr(ym, "outputs", lambda d: [("long", Path(d) / "output" / "x_explainer_1080p.mp4")])
    assert ym.sweep(tmp_path) == 1 and queued == [new.name]   # the old job's state.json was just rewritten: still old
    os.remove(old / "state.json"); (old / "state.json").write_text("{}")   # no finished_at: the video's own time
    t = ym.SINCE - 86400; os.utime(old / "output" / "x_explainer_1080p.mp4", (t, t))
    queued.clear(); assert ym.sweep(tmp_path) == 1 and queued == [new.name]


def test_link_retry_tells_the_publisher_the_unlisted_explainer(tmp_path, monkeypatch):
    """Owner 2026-12-04: the publisher refused every retry ("explainer not published yet") because it was never given the
    Unlisted explainer's URL. The retry passes it, and an Unlisted pair keeps retrying."""
    from studio import youtube_main as ym
    sent = []
    def http(cfg, path, data=None, **k):
        if path == "/publish": sent.append(data); return {"task_id": "t"}
        return {"status": "complete", "result": {"related_video_id": "L"}}
    monkeypatch.setattr(ym, "_http", http); monkeypatch.setattr(ym.time, "sleep", lambda *_: None)
    ok = ym._link_only({}, {"long": {"video_id": "L", "url": "https://www.youtube.com/watch?v=L"}, "short": {"metadata": {"x": 1}}}, lambda *_: None)
    assert ok is True and sent[0]["long_url"] == "https://www.youtube.com/watch?v=L" and sent[0]["link_target"] == "L"




def test_same_source_jobs_are_one_video(tmp_path):
    """Owner 2026-12-04: three jobs of one episode are ONE video for the keep-newest-2 rule."""
    import json
    from studio import youtube_main as ym
    def job(name, url, dropped=True):
        d = tmp_path / name; (d / "output").mkdir(parents=True)
        (d / "state.json").write_text(json.dumps({"url": url}), encoding="utf-8")
        if dropped: (d / "output" / "youtube_main.json").write_text("{}", encoding="utf-8")
        return d
    me = job("c", "https://youtu.be/AAAAAAAAAAA")
    job("a", "https://www.youtube.com/watch?v=AAAAAAAAAAA"); job("b", "https://www.youtube.com/watch?v=BBBBBBBBBBB")
    job("d", "https://youtu.be/AAAAAAAAAAA", dropped=False)
    assert ym.same_source(me) == ["a"]


def test_a_short_over_three_minutes_is_not_relinked(tmp_path, monkeypatch):
    """YouTube files a video over 3:00 as a regular video: no Related video field, so no reopen/retry loop."""
    monkeypatch.setattr(ym, "outputs", lambda job_dir: [("short", tmp_path / "s.mp4")])
    from studio import media
    monkeypatch.setattr(media, "dur", lambda p: 216.0)
    called = []
    monkeypatch.setattr(ym, "_link_only", lambda *a, **k: called.append(1) or True)
    last = {"n": 2, "long": {"video_id": "L"}, "short": {"video_id": "S", "metadata": {}}}
    assert ym._relink({}, tmp_path, "j", "c", last, print) is True and not called
    monkeypatch.setattr(media, "dur", lambda p: 170.0)
    assert ym._over_shorts_limit(tmp_path) == 0



def test_a_content_refusal_stops_after_two_and_resumes_on_a_new_description(tmp_path, pub, monkeypatch):
    """Grok 12-16 (job 20261216_141425): the publisher refused 'Existing source/credits must remain intact' every 10 min."""
    calls, _ = pub
    real = ym._http
    refuse = {"on": True}
    def picky(cfg, path, **kw):
        if path == "/publish/pair" and refuse["on"]: raise RuntimeError("Existing source/credits must remain intact: Source: \"x\" —")
        return real(cfg, path, **kw)
    monkeypatch.setattr(ym, "_http", picky)
    d = job(tmp_path); (d / "output" / "youtube_description.txt").write_text("a\n\nSource: \"x\" —\n", encoding="utf-8")
    assert ym.process({}, d, log=None) is False            # first refusal: retried
    assert ym.process({}, d, log=None) is True             # same refusal again: marked failed, no more spinning
    led = json.loads((d / "output" / "youtube_main.json").read_text())
    assert "must remain intact" in led["drop_failed"]["reason"] and "pending_drop" not in led
    n = sum(1 for c in calls if c[0] == "/publish/pair")
    assert ym.process({}, d, log=None) is True and sum(1 for c in calls if c[0] == "/publish/pair") == n   # not tried again
    (d / "output" / "youtube_description.txt").write_text("a\n", encoding="utf-8"); refuse["on"] = False
    assert ym.process({}, d, log=None) is True             # rebuilt description: dropped
    led = json.loads((d / "output" / "youtube_main.json").read_text())
    assert "drop_failed" not in led and led["drops"]
    st = json.loads((d / "state.json").read_text())   # failed loudly at upload, then finished once the drop went through
    assert st["status"] == "finished" and st["upload_status"] == "done"


def test_desc_sig_covers_only_the_dropped_kinds(tmp_path):
    d = tmp_path / "j"; (d / "output").mkdir(parents=True)
    (d / "output" / "youtube_description.txt").write_text("L", encoding="utf-8")
    (d / "output" / "youtube_short_description.txt").write_text("S", encoding="utf-8")
    a, pair = ym._desc_sig(d, ("long",)), ym._desc_sig(d, ("long", "short"))
    (d / "output" / "youtube_short_description.txt").write_text("S2", encoding="utf-8")
    assert ym._desc_sig(d, ("long",)) == a and ym._desc_sig(d, ("long", "short")) != pair
