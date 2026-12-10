"""Owner 2026-12-07 eve: the two-step DeepSeek process - the script in ONE chat, then the visual prompts as the last
message of that chat in the owner's template, put on the plan's visuals (the narration is never sent back)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import llm as llm_mod, roadmap, template_prompts as tp  # noqa: E402

ANSWER = """## SECTION 1
Aerial view of Cape Canaveral launch pad at dawn, 16:9, photorealistic
NARRATION: The rocket stood ready.

Low angle of the Saturn V lifting off in a column of fire, 16:9, photorealistic
NARRATION: Then it rose.

## SECTION 2
Close-up of a mission control console glowing in a dark room, 16:9, photorealistic
NARRATION: Houston listened."""


def test_parse_reads_the_template_by_section():
    got = tp.parse(ANSWER)
    assert [len(got[1]), len(got[2])] == [2, 1]
    assert got[1][1][0].startswith("Low angle of the Saturn V") and got[2][0][1] == "Houston listened."


def test_the_chat_is_recorded_and_the_follow_up_carries_it(monkeypatch):
    sent = []
    def fake_chat(self, system, user, max_tokens, web=False, history=None):
        sent.append((user, list(history or [])))
        return ANSWER if user.startswith("Now, based on our entire chat") else '{"ok": 1}'
    monkeypatch.setattr(llm_mod.LLM, "_chat", fake_chat)
    llm = llm_mod.LLM({"script_provider": "deepseek", "deepseek_model": "m"}, print)
    llm.thread = []
    llm.chat_json("S", "outline please"); llm.chat_json("S", "section 1 please")
    thread, llm.thread = llm.thread, None
    llm.chat_json("S", "an edit pass section")   # not part of the script chat
    assert len(thread) == 4 and thread[0]["content"] == "outline please" and thread[1]["role"] == "assistant"
    plan = {"sections": [{"vo": "x", "visuals": [{"id": "a"}, {"id": "b"}]}, {"vo": "y", "visuals": [{"id": "c"}]}]}
    assert tp.fill(llm, "S", plan, thread, print) == 3
    user, history = sent[-1]
    assert user.startswith("Now, based on our entire chat, generate the visual prompts for every scene")
    assert "NARRATION:" in user and "Section 1: 2 scene(s)" in user   # the template is attached, the counts are given
    assert history == thread   # the same chat: every earlier message is sent with it, the narration is not re-sent
    assert plan["sections"][1]["visuals"][0]["template_prompt"].startswith("Close-up of a mission control console")


def test_flow_comes_before_the_archives_in_the_legal_chain():
    c = roadmap.chain("He sat with his mother.", has_source=True)
    assert c.index("flow_batch") < c.index("archive") < c.index("grok")


def test_a_short_gets_one_template_prompt_per_beat_from_the_same_chat(monkeypatch):
    sent = []
    def fake_chat(self, system, user, max_tokens, web=False, history=None):
        sent.append((user, list(history or [])))
        return ANSWER
    monkeypatch.setattr(llm_mod.LLM, "_chat", fake_chat)
    llm = llm_mod.LLM({"script_provider": "deepseek", "deepseek_model": "m"}, print)
    thread = [{"role": "user", "content": "write the Short"}, {"role": "assistant", "content": '{"beats": []}'}]
    plan = {"sections": [{"id": "b0", "vo": "a"}, {"id": "b1", "vo": "b"}, {"id": "b2", "vo": "c", "cta": True}]}
    assert tp.fill(llm, "S", plan, thread, print, per_beat=True) == 2
    user, history = sent[-1]
    assert "Section 1: 1 scene (beat 1)" in user and "Section 3" not in user and history == thread
    assert plan["sections"][0]["template_prompt"].startswith("Aerial view of Cape Canaveral")   # beat 1 = SECTION 1's first scene
    assert plan["sections"][1]["template_prompt"].startswith("Close-up of a mission control console")
    assert "template_prompt" not in plan["sections"][2]   # the call to action has no picture prompt


def test_text_surfaces_are_turned_away_in_the_prompt():
    """2026-12-09 (job 20261209_164758): 'code on screen, hands typing' -> every picture failed 'mostly big text, no scene'."""
    from studio import template_prompts as tp
    got = tp.parse("## SECTION 1\nA developer's desk at night, code on screen, hands typing, server room behind.\n"
                   "NARRATION: Claude writes the code.\n\nA rocky coast at dawn, waves on black stone.\nNARRATION: Then the sea.")
    (p1, _), (p2, _) = got[1]
    assert "no readable code or text" in p1 and p1.startswith("A developer's desk")
    assert "no readable" not in p2
    assert "readable text the subject" in tp.END_OF_CHAT
