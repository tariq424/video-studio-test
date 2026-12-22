"""A pasted markdown script must not put '# YouTube Script:' into the job headline (owner, 2026-12-21)."""
import pytest

from studio.pipeline import strip_markdown_line, topic_from_pasted_notes


@pytest.mark.parametrize("raw,want", [
    ("# YouTube Script: The AGI Race Is a Childish Fantasy", "The AGI Race Is a Childish Fantasy"),
    ("## Script \u2014 The Fall of X ##", "The Fall of X"),
    ("**Title:** Data centers are a hoax", "Data centers are a hoax"),
    ("> - [Big](http://example.com) news today", "Big news today"),
    ("1. `Video script:` Banks fund it", "Banks fund it"),
    ("Plain headline here", "Plain headline here"),
])
def test_strip_markdown_line(raw, want):
    assert strip_markdown_line(raw) == want


def test_topic_skips_rules_and_metadata(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "pasted.txt").write_text(
        "---\n**Tone:** Blunt, skeptical\n\n# YouTube Script: The AGI Race Is a Childish Fantasy\n\nBody text.\n",
        encoding="utf-8")
    assert topic_from_pasted_notes(tmp_path) == "The AGI Race Is a Childish Fantasy"
