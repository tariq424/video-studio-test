"""Owner 2026-12-12: a drop's Short went up as '...Pause AI Only If China Does | EP#3 #shorts' (job headline cut mid-word)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import youtube_main as ym  # noqa: E402

HEAD = "Tesla-SpaceX Deal Dies, OpenAI Stalls at $50B, & Dario: Pause AI Only If China Does | EP#320"


def test_long_headline_is_cut_at_a_boundary_not_mid_word():
    t = ym.short_title(HEAD)
    assert t == HEAD + " #shorts" and len(t) <= 100   # fits whole (the old code cut it at 90 characters)


def test_over_limit_cuts_whole_parts():
    t = ym.short_title(HEAD + " extra words that push it over the limit")
    assert len(t) <= 100 and t.endswith(" #shorts") and not t.replace(" #shorts", "").endswith(("EP#3", "EP#32"))


def test_short_keeps_its_own_title_from_the_publisher(monkeypatch, tmp_path):
    monkeypatch.setattr(ym, "_http", lambda cfg, path, **k: {"data": {"title": "Tesla & SpaceX Called It Off: What Really Happened",
                                                                       "description": "d", "thumbnail": "t.jpg"}})
    d = ym._draft({}, "j", "short", "ch", HEAD, 160, None)
    assert d["title"] == "Tesla & SpaceX Called It Off: What Really Happened #shorts"
