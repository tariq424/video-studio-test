"""Owner 2027-01-02: 'there should be no such limits on text'. A 36-word description loads, is researched into a brief
(the owner's words kept first), and stays as it is when research fails. No live LLM: a fake is passed in."""
import json
from studio import sources

DESC = ("Visual notes: Use respectful, accurate imagery - synagogue and mosque architecture, Hebrew and Arabic script, "
        "menorah and crescent, prayer and study scenes, kosher and halal food, traditional headwear. Compare the two faiths.")


class _Fake:
    def __init__(self, reply): self.reply, self.calls = reply, []
    def trace(self, _label): return self
    def chat_json(self, system, user, max_tokens=4000, check=None, web=False):
        self.calls.append((user, web))
        if isinstance(self.reply, Exception): raise self.reply
        return self.reply


def _load(tmp_path):
    src = tmp_path / "src"; src.mkdir()
    (src / "pasted.txt").write_text(DESC, encoding="utf-8")
    return src, sources.load(src, None, "", "", lambda m: None)


def test_short_text_loads_without_a_word_limit(tmp_path):
    src, (meta, text) = _load(tmp_path)
    assert len(text.split()) < 150 and meta["source_kind"] == "text"


def test_short_text_is_researched_and_keeps_the_owners_words(tmp_path):
    src, (meta, text) = _load(tmp_path)
    fake = _Fake({"title": "Judaism and Islam", "notes": "fact " * 900})
    out = sources.research_brief({}, src, text, lambda m: None, llm=fake)
    assert fake.calls and fake.calls[0][1] is True and DESC in fake.calls[0][0]   # web search on, description in the prompt
    assert out.index(DESC) < out.index("fact") and len(out.split()) > 900
    assert (src / "transcript.txt").read_text(encoding="utf-8") == out
    assert json.loads((src / "meta.json").read_text(encoding="utf-8"))["title"] == "Judaism and Islam"


def test_failed_research_keeps_the_description(tmp_path):
    src, (meta, text) = _load(tmp_path)
    for reply in (RuntimeError("no credit"), {"notes": "too short"}):
        assert sources.research_brief({}, src, text, lambda m: None, llm=_Fake(reply)) == text
    assert (src / "transcript.txt").read_text(encoding="utf-8") == text


def test_long_text_is_left_alone(tmp_path):
    fake = _Fake({"notes": "x"})
    long = "word " * 200
    assert sources.research_brief({}, tmp_path, long, lambda m: None, llm=fake) == long and not fake.calls


def test_the_title_is_the_research_subject(tmp_path):   # 01-02 Religions job: notes were visual notes, subject only in the title
    src, (meta, text) = _load(tmp_path)
    fake = _Fake({"title": "Semitic languages", "notes": "fact " * 900})
    title = "Muslim Sharia Law and Traditions and Jewish Talmud Law are very similar"
    out = sources.research_brief({}, src, text, lambda m: None, llm=fake, title=title)
    prompt = fake.calls[0][0]
    assert f"research THIS): {title}" in prompt and DESC in prompt
    assert out.startswith(f"The subject of this video: {title}")
