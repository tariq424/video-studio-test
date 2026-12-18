"""Owner 2026-12-03: the YouTube source is downloaded once in the background; clips are cut locally."""
from pathlib import Path
from studio import source_visuals as sv


def test_only_youtube_links_start_a_download(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(sv, "_run_downloader", lambda cmd, timeout=90: started.append(cmd) or "")
    sv.start_full_download(tmp_path / "a", "https://example.com/video.mp4", lambda m: None, {})
    sv.start_full_download(tmp_path / "b", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", lambda m: None, {"source_full_download": False})
    assert not started and not sv._FULL.get(str(tmp_path / "a"))


def test_the_download_lands_in_cache_not_src(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "src").mkdir(parents=True)
    def fake(cmd, timeout=90):
        out = Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "mp4")); out.write_bytes(b"x" * 2000); return f'"{out.as_posix()}"'
    monkeypatch.setattr(sv, "_run_downloader", fake)
    monkeypatch.setattr(sv.media, "dur", lambda p, tries=1: 3600.0)
    sv.start_full_download(job, "https://youtu.be/dQw4w9WgXcQ", lambda m: None, {})
    sv.wait_full_download(job, lambda m: None, 1)
    assert sv.full_path(job).is_file() and sv.full_path(job).parent.name == "cache"
    assert not list((job / "src").glob("*.mp4"))            # render._source_video must not take it for own footage


def test_a_failed_download_leaves_nothing(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "src").mkdir(parents=True)
    def boom(cmd, timeout=90): raise RuntimeError("HTTP 403")
    monkeypatch.setattr(sv, "_run_downloader", boom)
    logs = []
    sv.start_full_download(job, "https://youtu.be/dQw4w9WgXcQ", logs.append, {}); sv.wait_full_download(job, logs.append, 1)
    assert not sv.full_path(job).exists() and any("download failed" in l for l in logs)


def test_snapshot_and_pattern_come_before_any_drawn_floor():
    """Owner 2026-12-03: if no rung fires, don't force it - a still of the source, else an abstract STAGE pattern."""
    src = (Path(__file__).resolve().parents[1] / "app" / "studio" / "director.py").read_text(encoding="utf-8")
    assert 'names[at:at] = ["snapshot", "animated_still"]' in src
    assert "def still_of_source" in (Path(sv.__file__)).read_text(encoding="utf-8")
    assert sv.snapshot.__code__.co_varnames[:6] == ("cfg", "job", "workspace", "sec", "log", "source_item")   # the Short's own, untouched
