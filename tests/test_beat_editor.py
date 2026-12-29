"""Beat editor (owner, 2026-11-19): rungs, camera shots for a still, and never interfering with a video being made."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import beat_editor, media  # noqa: E402


class _Job:
    def __init__(self, state): self.state = state


class _Studio:
    def __init__(self, cur=None): self.current = cur
    def job(self, jid): return _Job({"title": "Robots", "stage": "assemble"})


def test_nothing_running_means_no_wait():
    assert beat_editor.pipeline_busy(_Studio()) == ""


def test_a_running_job_makes_heavy_work_wait_with_a_reason():
    m = beat_editor.pipeline_busy(_Studio("20261119_061158"), "20261117_075804")
    assert "Robots" in m and "assemble" in m and "wait" in m.lower() and "the video you are editing" not in m
    assert "the video you are editing" in beat_editor.pipeline_busy(_Studio("x"), "x")


def test_rung_menu_offers_every_rung_and_your_file():
    ids = [r for r, _, _ in beat_editor.RUNGS]
    for r in ("stock", "photo", "imagegen", "storyboard", "animate", "wangp", "headline", "all", "own"):
        assert r in ids
    assert {"wangp", "animate", "all", "shots"} <= beat_editor.HEAVY and "stock" not in beat_editor.HEAVY
    shot_ids = [s for s, _ in beat_editor.SHOTS]
    for s in ("auto", "spin", "dolly", "pan-lr", "push", "pull", "none"):     # overhead, dolly, pan, zoom ...
        assert s in shot_ids
    assert set(beat_editor.ACTIONS) == {"photo", "imagegen", "wangp", "shots", "ladder"}   # ladder: any ladder rung (2026-12-14)


@pytest.mark.parametrize("move", ["auto", "dolly", "none"])
def test_a_still_becomes_camera_shots_that_fill_the_beat(tmp_path, move):
    from PIL import Image
    pic = tmp_path / "still.jpg"
    Image.new("RGB", (1600, 900), (40, 90, 160)).save(pic)
    out = beat_editor._render_still_shots(pic, 9.6, move, tmp_path / f"shot_{move}.mp4", (640, 360))
    assert abs(media.dur(out) - 9.6) < 0.15
    assert not list(tmp_path.glob("shot_auto_m*.mp4"))        # mixed-shot pieces are cleaned up


def test_server_refuses_heavy_beat_work_while_a_video_is_being_made(monkeypatch):
    import server
    monkeypatch.setattr(server.studio, "current", "20261119_061158")
    monkeypatch.setattr(server.studio, "job", lambda jid: _Job({"title": "Robots", "stage": "assemble"}) if jid == "20261119_061158"
                        else type("J", (), {"dir": Path("."), "state": {}, "log": staticmethod(print)})())
    c = server.app.test_client()
    for action, body in (("preview", {"cands": ["c1"]}), ("splice", {"cands": ["c1"]}), ("shots", {"cid": "c1"}),
                         ("rung", {"rung": "wangp"})):
        r = c.post(f"/api/jobs/20261117_075804/beat/s0_5/{action}?space=long", json=body)
        assert r.status_code == 409 and r.get_json()["busy"] is True, action
    assert c.get("/beat/20261117_075804/s0_5").status_code == 200


def test_ladder_menu_lists_every_shared_rung_for_a_beat(tmp_path):
    """Owner 2026-12-14: the rung dropdown has every rung that can apply to the beat (STAGE/three.js, Grok, stock ...)."""
    from studio.rungs import SHARED_RUNG_NAMES
    opts = beat_editor.ladder_options(tmp_path, "short", "b1", cfg={"grok_rung_on": True})
    ids = {o["id"] for o in opts}
    for n in SHARED_RUNG_NAMES:
        if n == "card": continue   # the headline card is its own option
        assert "ladder:" + {"wangp": "wangp_ladder", "stock": "stock_ladder"}.get(n, n) in ids
    assert not any(i.startswith("ladder:c_") for i in ids), "conveyor rungs only for an explainer made by the conveyor"
    heavy = {o["id"] for o in opts if o["heavy"]}
    assert "ladder:blender" in heavy and "ladder:threejs" in heavy and "ladder:grok" not in heavy
    from studio import config   # owner 12-29: grok.com is off by default - the menu never offers it
    off = {o["id"] for o in beat_editor.ladder_options(tmp_path, "short", "b1", cfg=dict(config.DEFAULTS))}
    assert "ladder:grok" not in off


def test_ladder_menu_respects_switched_off_rungs(tmp_path):
    ids = {o["id"] for o in beat_editor.ladder_options(tmp_path, "short", "b1", cfg={"grok_rung_on": False, "threejs_on": False})}
    assert "ladder:grok" not in ids and "ladder:threejs" not in ids and "ladder:blender" in ids


def test_segment_keeps_keyframes_on_inner_slot_boundaries(monkeypatch):
    """A spliced segment spanning two slots keeps a keyframe where the second starts (else the next edit re-encodes it all)."""
    from studio import edit
    monkeypatch.setattr(edit, "tl_frames", lambda job, k: ([("s0", 0, 100), ("s1", 100, 250), ("s2", 250, 400)], 400))
    assert edit._seg_kf("j", "explainer", 100, 400) == "0," + edit._kf_times([150])
    assert edit._seg_kf("j", "explainer", 100, 250) == "0"


def test_installed_chrome_fallback_never_doubles_the_timeout(monkeypatch):
    from studio import short
    monkeypatch.setattr(short, "chrome_browser_args", lambda cfg: ["--browser-executable=C:/chrome.exe", "--chrome-mode=chrome-for-testing", "--timeout=120000"])
    cmd = short.pin_installed_chrome(["npx", "remotion", "render", "--timeout=120000", "--gl=swangle", "--browser-executable=x"], {})
    assert sum(a.startswith("--timeout=") for a in cmd) == 1 and sum(a.startswith("--gl=") for a in cmd) == 1


def test_preview_serves_an_earlier_spliced_slot_from_the_timeline_folder(tmp_path):
    """A section beat's slot spliced earlier lives in the timeline folder; previewing its neighbour must not ask the editor
    workspace for it (404 -> 'render failed' in the beat window, 2026-12-14 smoke)."""
    import inspect
    from studio import edit
    src = inspect.getsource(edit._tl_props)
    assert "(Path(pub) / rel).exists()" in src and "(Path(sd) / rel).exists()" in src
