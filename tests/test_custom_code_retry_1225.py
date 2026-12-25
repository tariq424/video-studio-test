"""2026-12-25: the code-drawn rung gets a second attempt, told why the first was refused (one attempt failed 4 of 6 canaries)."""
from pathlib import Path

from app.studio import conveyor, custom_code as cc

VO = "Prices rose 12 percent in 2024"
GOOD = 'ctx.fillStyle = "#3b82f6"; ctx.fillRect(W * 0.2, H * 0.4, W * 0.3, H * 0.4); ctx.fillText("12 percent", W * 0.6, H * 0.2);'
BAD = 'ctx.fillRect(0, 0, W, H); fetch("/x");'   # a refusal no pruning can fix (a network call)


def _render(calls):
    def r(js, out, timeout, log, slot):
        calls.append(js); Path(out).write_bytes(b"x" * 4000); return True, "rendered"
    return r


def test_a_refused_answer_is_asked_again_with_the_reason(tmp_path):
    got = []
    def writer(*a):
        got.append(a[5] if len(a) > 5 else ""); return BAD if len(got) == 1 else GOOD
    renders = []
    out, why = cc.make({"custom_code_cache": str(tmp_path / "c")}, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None,
                       writer=writer, renderer=_render(renders))
    assert out and "second attempt" in why and len(renders) == 1
    assert got[0] == "" and "fetch" in got[1]           # the second call is told exactly what was wrong


def test_two_refusals_end_in_the_card_and_are_remembered(tmp_path):
    n = []
    def writer(*a): n.append(1); return BAD
    cfg = {"custom_code_cache": str(tmp_path / "c")}
    out, why = cc.make(cfg, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None, writer=writer, renderer=_render([]))
    assert out is None and "refused" in why and len(n) == 2
    out, why = cc.make(cfg, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None, writer=writer, renderer=_render([]))
    assert "already failed" in why and len(n) == 2       # never a loop: the same prompt does not ask again


def test_one_attempt_when_set():
    n = []
    def writer(*a): n.append(1); return BAD
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        cc.make({"custom_code_cache": d, "custom_code_attempts": 1}, "s", VO, Path(d) / "a.mp4", 5, log=lambda *a: None,
                writer=writer, renderer=_render([]))
    assert len(n) == 1


def test_a_picture_check_rejection_gets_one_more_drawn_scene(tmp_path, monkeypatch):
    raw = tmp_path / "raw.mp4"; raw.write_bytes(b"x")
    hints = []
    def make(*a, **k):
        hints.append(k.get("hint", "")); return raw, "code-drawn scene (new code, 4s)"
    verdicts = iter([(False, "a collage (a grid of labels)"), (True, "fits")])
    monkeypatch.setattr(cc, "make", make)
    monkeypatch.setattr(conveyor, "_mid_frame", lambda clip, dest: dest)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: next(verdicts))
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log=print: (out, "cropped"))
    c = {"cfg": {}, "shot": "bar chart", "vo": VO, "secs": 5.0, "tmp": tmp_path, "out": tmp_path / "o.mp4", "bid": "s1_1",
         "log": lambda *a: None, "deadline": 0}
    out, why = conveyor._r_custom_code(c)
    assert out == c["out"] and hints[0] == "" and "collage" in hints[1]


def test_a_second_rejection_is_the_card(tmp_path, monkeypatch):
    raw = tmp_path / "raw.mp4"; raw.write_bytes(b"x")
    monkeypatch.setattr(cc, "make", lambda *a, **k: (raw, "code-drawn scene"))
    monkeypatch.setattr(conveyor, "_mid_frame", lambda clip, dest: dest)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (False, "mostly text"))
    c = {"cfg": {}, "shot": "s", "vo": VO, "secs": 5.0, "tmp": tmp_path, "out": tmp_path / "o.mp4", "bid": "s1_1",
         "log": lambda *a: None, "deadline": 0}
    out, why = conveyor._r_custom_code(c)
    assert out is None and "rejected" in why


def test_an_unsaid_label_is_dropped_and_the_drawing_kept():
    """Canaries 12-25: 'TIME', 'IDLE' - the scene was refused for one label."""
    code = 'ctx.fillStyle = "#3b82f6"; ctx.fillRect(0, 0, W*0.5, H*0.5); ctx.fillText("TIME", 10, 20); ctx.fillText("12 percent", 10, 60);'
    out = cc.prune_text(code, VO)
    assert '"TIME"' not in out and '"12 percent"' in out and '"#3b82f6"' in out and cc.validate(out, VO) is None


def test_too_many_words_drop_the_longest_labels_first():
    vo = "Prices rose twelve percent as rents and wages and fuel and food all climbed in every city this year"
    code = ('ctx.fillRect(0,0,W,H); ctx.fillText("Prices rose as rents and wages and fuel all climbed", 1, 1);'
            ' ctx.fillText("Prices", 1, 2); ctx.fillText("rents climbed", 1, 3);')
    assert "words of text" in cc.validate(code, vo)
    out = cc.prune_text(code, vo)
    assert '"Prices"' in out and '"rents climbed"' in out and "wages and fuel" not in out and cc.validate(out, vo) is None


def test_a_scene_within_the_rules_is_untouched():
    assert cc.prune_text(GOOD, VO) == GOOD
