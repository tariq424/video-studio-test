"""HOOK-DEFECT-AMAZON-MAMDANI-20261220 (Tariq): every Short and long opens strong - the hook line first (never a mid-reel
commentary aside), a drum/brass hook cue with a full-level sting, a cold open on the long video even when it is stock-first;
a weak open is flagged (HOOK GATE FAIL), never silent."""
import json
from pathlib import Path

from app.studio import hook_gate as hg, writer, cold_open, music

# the real opener of job 20261220_014200 (long s0), as the voice recorded it
COM = ("Interestingly, the license requirement applies only to operators of certain warehouses\u2014not Amazon itself directly. "
       "Our take: that loophole means Amazon can pressure subcontractors to absorb the fee, so enforcement on paper may not "
       "change conditions on the street.")
HOOK = "New York City just became the first in the nation to license and regulate Amazon's last-mile delivery."
REST = "Forty-one to eight, zero abstentions."


def test_place_commentary_keeps_the_hook_first_on_the_opener():
    plan = {"sections": [{"id": "s0", "vo": f"{HOOK} {REST}", "commentary": COM},
                         {"id": "s1", "vo": "Later beat body.", "commentary": "Our take: a later comment."}]}
    writer.place_commentary_before_the_joke(plan)
    assert plan["sections"][0]["vo"].startswith(HOOK)              # the opener: hook first, comment after it
    assert COM.split()[0] in plan["sections"][0]["vo"] and REST in plan["sections"][0]["vo"]
    assert plan["sections"][1]["vo"].startswith("Our take: a later comment.")   # every other beat: comment first (unchanged)
    words = lambda t: sorted(t.split())
    assert words(plan["sections"][0]["vo"]) == words(f"{COM} {HOOK} {REST}")    # no word added or lost


def test_gate_fails_the_real_weak_opener_and_passes_after_hook_first():
    plan = {"sections": [{"id": "s0", "vo": f"{COM} {HOOK} {REST}", "commentary": COM}]}
    lines = []
    r = hg.check(plan, "long", lines.append)
    assert not r["ok"] and "commentary aside" in r["fails"][0] and lines[0].startswith("HOOK GATE FAIL")
    assert hg.hook_first(plan) == 1
    assert hg.check(plan, "long", lines.append)["ok"] and plan["sections"][0]["vo"].startswith(HOOK)


def test_short_split_commentary_beat_is_flagged():
    sp = {"sections": [{"id": "b0", "parent_beat": "b0", "vo": "Our take: this is less about packages and more about forcing Amazon to own its worst jobs.",
                        "commentary": "Our take: this is less about packages and more about forcing Amazon to own its worst jobs."},
                       {"id": "b1", "parent_beat": "b0", "vo": "New York City just voted to make Amazon get a license to deliver packages."}]}
    assert not hg.check(sp, "short", lambda *_: None)["ok"]


def test_post_gate_checks_music_and_cold_open(tmp_path, monkeypatch):
    from app.studio import revisit
    planted = []; monkeypatch.setattr(revisit, "plant", lambda j, **kw: planted.append(kw))
    plan = {"sections": [{"id": "s0", "vo": f"{HOOK} {REST}"}]}
    r = hg.check(plan, "long", lambda *_: None, music={"hook": "x.mp3", "moods": ["tense", "somber"]}, cold_open=False, job=tmp_path, stage="post")
    assert not r["ok"] and any("tense" in f for f in r["fails"]) and any("cold open" in f for f in r["fails"])
    assert planted and planted[-1]["failure_class"] == "weak_hook"
    assert hg.check(plan, "long", lambda *_: None, music={"hook": "x.mp3", "moods": ["dramatic", "calm"]}, cold_open=True, stage="post")["ok"]


def test_hook_mood_is_strong():
    assert hg.strong_mood("tense") == "dramatic" and hg.strong_mood("playful") == "dramatic" and hg.strong_mood("epic") == "epic"
    assert hg.strong_mood("tense", {"music_hook_strong": False}) == "tense"
    assert music.moods_for({}, "", print)[0] == "dramatic"


def test_cold_open_uses_licensed_stock_clips_on_a_stock_first_job(tmp_path, monkeypatch):
    job = tmp_path; (job / "build" / "conveyor" / "clips").mkdir(parents=True)
    st = {}
    vis = []
    for i in range(8):
        f = job / "build" / "conveyor" / "clips" / f"s{i}_0.mp4"; f.write_bytes(b"\0" * 100)
        st[f"s{i}_0"] = {"rung": "stock" if i % 2 else "stock_exchange", "file": f"build/conveyor/clips/s{i}_0.mp4"}
    st["s7_0"]["rung"] = "source"   # someone else's footage never goes in the open
    (job / "build" / "conveyor" / "state.json").write_text(json.dumps(st), encoding="utf-8")
    plan = {"sections": [{"id": f"s{i}", "vo": "word " * 60, "visuals": [{"id": f"s{i}_0"}]} for i in range(8)]}
    monkeypatch.setattr(cold_open.media, "dur", lambda p: 10.0)
    out = cold_open.shots(job, plan, {}, 1920, 1080, lambda *_: None)
    assert len(out) >= 2 and all(x[2] == "STOCK" for x in out)
    assert not any("s7_0" in str(x[0]) for x in out)


def test_music_sting_in_mix_expression():
    src = Path(music.__file__).read_text(encoding="utf-8")
    assert 'expr = f"if(lt(t,{st_:.2f}),1,{expr})"' in src
