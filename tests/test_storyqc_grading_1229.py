"""Job 20261229_013352 (2026-12-29): story QC graded the explainer 0.96/3 (3 of 71 shots 'show what is said') and the mood
repair swapped good pictures out. Three measuring faults, each reproduced from that job's timeline:
  - charts / lit cards were graded: the vision prompt ignores graphic cards, answered '{}', and the judge scored fit 0;
  - every shot was judged against the first 400 characters of its whole section, not the words under the shot;
  - an empty vision answer ('json {}') was graded as 'an empty frame' (fit 0) instead of left unchecked."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import storyqc  # noqa: E402

WORDS = ([["DeepSeek", 0.4, 1.3], ["disclosed", 1.3, 1.8], ["costs", 1.8, 2.3]]
         + [[f"filler{i}", 3 + i * 0.5, 3.4 + i * 0.5] for i in range(40)]
         + [["construction", 24.0, 24.6], ["cranes", 24.6, 25.0], ["Texas", 25.0, 25.5]])
TL = {"beats": [{"id": "s1", "start": 95.49, "dur": 45.0, "words": WORDS, "bgs": [
    {"type": "image", "src": "charts/_lit_s1_1.jpg", "from": 0.0, "tag": "ILLUSTRATIVE"},
    {"type": "video", "src": "vid/s1_2.mp4", "from": 22.92},
    {"type": "image", "src": "charts/_card_s1_5.jpg", "from": 35.0, "tag": "CARD"}]}]}


def test_drawn_pieces_are_not_graded():
    sh = storyqc.shots(TL)
    assert [s["src"] for s in sh] == ["vid/s1_2.mp4"]


def test_a_shot_is_judged_against_the_words_under_it():
    (s,) = storyqc.shots(TL)
    assert "construction" in s["vo"] and "Texas" in s["vo"] and "DeepSeek" not in s["vo"]


def test_empty_vision_answer_is_unchecked_not_fit_zero(tmp_path, monkeypatch):
    from studio import footage, media
    import studio.llm as llm_mod
    monkeypatch.setattr(storyqc, "_timeline", lambda *a: TL)
    monkeypatch.setattr(media, "ff", lambda *a, **k: Path(a[-1]).write_bytes(b"x"))
    monkeypatch.setattr(footage, "_vision", lambda cfg, img, p: '```json\n{\n  "shows": []\n}\n```')
    monkeypatch.setattr(footage, "unload_vet_model", lambda cfg: None)
    judged = []
    class L:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, *a, **k): judged.append(a); return {"contradicts": False, "fit": 0, "why": "frame is empty"}
    monkeypatch.setattr(llm_mod, "LLM", L)
    storyqc.check(tmp_path / "v.mp4", {}, tmp_path, lambda m: None)
    rep = json.loads((tmp_path / "qc" / "v.story.json").read_text(encoding="utf-8"))
    assert not judged and all("fit" not in r for r in rep["shots"]) and "coherence" not in rep
