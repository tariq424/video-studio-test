"""2026-12-11: Flow's agent asked about the Veo clip length and made nothing; the driver answers a question once."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import flow_web as fw  # noqa: E402

ASKED = ("Veo 3.1 - Lite only supports 8-second video clips, not 5-second clips. For S04 and S11, would you like to: "
         "1. Use Veo 3.1 - Lite at 8 seconds, or 2. Use Omni 1.2 Flash at 5 seconds? Once you confirm, I'll generate all 9 "
         "still images (with Nano Banana 3, 16:9) and the 2 video clips.")


class _Loc:
    def __init__(self, t): self.t = t
    def inner_text(self): return self.t


class _Frame:
    def __init__(self, t): self.t = t
    def locator(self, sel): return _Loc(self.t)


class _Page:
    def __init__(self, t): self.frames = [_Frame(t)]


def test_the_veo_length_question_is_seen():
    q = fw.agent_question(_Page("Scene 1 ... my batch ... " + ASKED), our_text="Scene 1 ... my batch ...")
    assert q and "would you like" in q


def test_our_own_message_and_a_working_page_are_not_questions():
    msg = "Scene 1: would you like to see a man at a desk?"   # our prompt text never counts as Flow's question
    assert fw.agent_question(_Page(msg + " Generating 3 of 11 images"), our_text=msg) is None
    assert fw.agent_question(_Page("Generating your images now. S01 S02 S03")) is None


def test_the_answer_is_sent_once_and_says_go_ahead(monkeypatch):
    sent = []
    monkeypatch.setattr(fw, "send", lambda page, text: sent.append(text))
    page = _Page(ASKED)
    assert fw.answer_question(page) and sent == [fw.ANSWER]
    assert "first option" in fw.ANSWER and "8 seconds" in fw.ANSWER and "don't ask again" in fw.ANSWER
    # after our answer the page holds both; the answer itself is never read back as a new question
    assert fw.agent_question(_Page(fw.ANSWER + " Generating 9 images")) is None


def test_veo_clips_are_asked_at_8_seconds_and_no_questions():
    from studio import flow_prompts as fp
    assert "8-second" in fp.VIDEO_NOTE and "5-second" not in fp.VIDEO_NOTE and "without asking" in fp.VIDEO_NOTE
    assert all("5 seconds" not in v for v in fp.ORBIT.values())
