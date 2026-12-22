"""The open-media credits must keep the YouTube description under 5000 characters (job 20261221_173541: 36 credits =
7553 characters; the drop was refused twice)."""
import json

from studio import open_fill, youtube_main


def _row(i):
    return (f'"Some long picture title number {i} about data centers" by Author{i}, CC BY-SA 4.0 (modified: cropped, '
            f'reframed), via Wikimedia Commons - https://commons.wikimedia.org/wiki/File:Some_long_picture_title_{i}.jpg')


def _job(tmp_path, n):
    (tmp_path / "open_fill_credits.json").write_text(json.dumps([_row(i) for i in range(n)]), encoding="utf-8")
    return tmp_path


def test_small_list_unchanged(tmp_path):
    j = _job(tmp_path, 3)
    assert open_fill.description_block(j, budget=4000) == open_fill.description_block(j)
    assert "https://commons.wikimedia.org" in open_fill.description_block(j, budget=4000)


def test_long_list_fits_and_names_everyone(tmp_path):
    j = _job(tmp_path, 36)
    assert len(open_fill.description_block(j)) > 5000
    b = open_fill.description_block(j, budget=4200)
    assert len(b) <= 4200
    assert all(f"Author{i}," in b for i in range(36))   # every credit named, links dropped first
    assert "cropped/reframed" in b and "Wikimedia Commons" in b


def test_huge_list_cut_with_more_line(tmp_path):
    j = _job(tmp_path, 200)
    b = open_fill.description_block(j, budget=3000)
    assert len(b) <= 3000 and "more (list kept" in b


def test_rules_version_reopens_failed_drop(tmp_path, monkeypatch):
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "youtube_description.txt").write_text("hello", encoding="utf-8")
    a = youtube_main._desc_sig(tmp_path, ("long",))
    monkeypatch.setattr(youtube_main, "DESC_RULES", b"desc-rules-next")
    assert youtube_main._desc_sig(tmp_path, ("long",)) != a
