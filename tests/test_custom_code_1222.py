"""custom_code rung (Tariq-approved spec via Koda, 2026-12-22; two attempts since 12-25): last before the card, cached, safe, exact words."""
from pathlib import Path

from app.studio import conveyor, custom_code as cc

VO = "Prices rose 12 percent in 2024"
GOOD = '''const k = Math.min(1, t / 3);
ctx.fillStyle = "#3b82f6"; ctx.fillRect(W * 0.2, H * 0.8 - H * 0.4 * k, W * 0.2, H * 0.4 * k);
ctx.fillStyle = "rgba(255,255,255,0.9)"; ctx.font = "bold 48px sans-serif"; ctx.textAlign = "center";
ctx.fillText("12 percent", W * 0.6, H * 0.3); ctx.fillText("Prices", W * 0.3, H * 0.9);'''


def test_good_code_passes():
    assert cc.validate(GOOD, VO) is None


def test_network_and_page_apis_refused():
    for bad in ('fetch("http://127.0.0.1:42020/api/jobs"); ctx.fillRect(0,0,1,1);',
                'const d = document.body; ctx.fillRect(0,0,1,1);',
                'ctx.canvas.ownerDocument; ctx.fillRect(0,0,1,1);',
                'eval("1"); ctx.fillRect(0,0,1,1);',
                'setTimeout(()=>0, 1); ctx.fillRect(0,0,1,1);'):
        assert cc.validate(bad, VO), bad


def test_banned_word_inside_a_string_or_comment_is_fine():
    code = '// fetch nothing here\nctx.textBaseline = "top"; ctx.fillText("Prices", 10, 10);'
    assert cc.validate(code, VO) is None


def test_invented_number_and_word_refused():
    assert "number" in cc.validate('ctx.fillText("15 percent", 1, 1);', VO)
    assert "word" in cc.validate('ctx.fillText("Inflation", 1, 1);', VO)


def test_size_cap_and_must_draw():
    assert "lines" in cc.validate("\n".join(["ctx.fillRect(0,0,1,1);"] * 160), VO)
    assert cc.validate("\n".join(["ctx.fillRect(0,0,1,1);"] * 70), VO) is None   # canary 3: a real scene runs 60-80 lines
    assert "too long" in cc.validate("ctx.fillRect(0,0,1,1);" * 300, VO)
    assert "draws nothing" in cc.validate("const a = 1;", VO)


def test_page_js_wraps_the_body():
    js = cc.page_js(GOOD, 5)
    assert js.count("window.CC = {") == 1 and "draw: function (ctx, t, W, H)" in js and "duration: 5.00" in js


def _fake_render(calls):
    def r(js, out, timeout, log, slot):
        calls.append(timeout); Path(out).write_bytes(b"x" * 4000); return True, "rendered"
    return r


def test_one_attempt_then_cache(tmp_path):
    cfg = {"custom_code_cache": str(tmp_path / "cache")}
    writes, renders = [], []
    def writer(*a): writes.append(1); return GOOD
    out, why = cc.make(cfg, "bar chart", VO, tmp_path / "a.mp4", 5, log=lambda *a: None, writer=writer, renderer=_fake_render(renders))
    assert out and Path(out).is_file() and writes == [1] and renders == [30]
    out2, why2 = cc.make(cfg, "bar chart", VO, tmp_path / "b.mp4", 5, log=lambda *a: None, writer=writer, renderer=_fake_render(renders))
    assert out2 and "cached render" in why2 and writes == [1] and len(renders) == 1   # the same prompt never pays twice


def test_failure_is_remembered_no_loop(tmp_path):
    cfg = {"custom_code_cache": str(tmp_path / "cache"), "custom_code_timeout_s": 7}
    writes = []
    def writer(*a): writes.append(1); return GOOD
    def bad(js, out, timeout, log, slot): assert timeout == 7; return False, "render timed out after 7s"
    out, why = cc.make(cfg, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None, writer=writer, renderer=bad)
    assert out is None and "timed out" in why
    out, why = cc.make(cfg, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None, writer=writer, renderer=bad)
    assert out is None and "already failed" in why and writes == [1]


def test_an_invented_number_is_dropped_before_it_renders(tmp_path):
    """12-25: an unsaid figure is removed from the scene (it never reaches the screen); the drawing itself still renders."""
    cfg = {"custom_code_cache": str(tmp_path / "cache")}
    renders = []
    out, why = cc.make(cfg, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None,
                       writer=lambda *a: 'ctx.fillRect(0,0,W,H); ctx.fillText("99 percent",1,1);', renderer=_fake_render(renders))
    assert out and len(renders) == 1


def test_tests_never_reach_the_model(tmp_path):
    out, why = cc.make({"custom_code_cache": str(tmp_path)}, "s", VO, tmp_path / "a.mp4", 5, log=lambda *a: None)
    assert out is None and "never reach" in why


def test_off_switch(tmp_path):
    out, why = cc.make({"custom_code_on": False, "custom_code_cache": str(tmp_path)}, "s", VO, tmp_path / "a.mp4", 5)
    assert out is None and "off" in why


def test_last_rung_before_card_in_both_chains():
    for look in ("made", "specific"):   # owner 12-26: fastest first - code-drawn before the slow makers, stylized last
        ch = conveyor.CHAINS[look]
        assert ch[-1] == "stylized" and ch.index("stage") < ch.index("custom_code") < ch.index("makers_late")
    assert "custom_code" in conveyor.chain({}, {"shot": "a chart", "vo": VO})
    assert "custom_code" in conveyor.RUNGS and conveyor.PROV["custom_code"] == "custom_code"
    assert "custom_code" in conveyor.TEXT_RUNGS and "custom_code" in conveyor.UPGRADE_FROM


def test_rung_labels_code_drawn(tmp_path, monkeypatch):
    raw = tmp_path / "raw.mp4"; raw.write_bytes(b"x")
    monkeypatch.setattr(cc, "make", lambda *a, **k: (raw, "code-drawn scene (new code, 4s)"))
    monkeypatch.setattr(conveyor, "_mid_frame", lambda clip, dest: dest)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "fits"))
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log=print: (out, "cropped"))
    c = {"cfg": {}, "shot": "bar chart", "vo": VO, "secs": 5.0, "tmp": tmp_path, "out": tmp_path / "o.mp4", "bid": "s1_1",
         "log": lambda *a: None, "deadline": 0}
    out, why = conveyor._r_custom_code(c)
    assert out == c["out"] and c["onscreen_label"] == "code-drawn" and c["prov"]["provider"] == "custom_code" and c["ai"]


def test_spelled_numbers_may_be_drawn_as_digits():
    vo = "Cast AI puts average enterprise GPU utilization at five percent, not fifty percent."
    assert cc.validate('ctx.fillText("5%", 1, 1); ctx.fillText("50%", 1, 1);', vo) is None
    assert "number" in cc.validate('ctx.fillText("15%", 1, 1);', vo)


def test_word_endings_may_change_but_not_the_word():
    vo = "Cast AI puts average enterprise GPU utilization at five percent."
    assert cc.validate('ctx.fillText("GPUs utilized: 5%", 1, 1);', vo) is None
    assert "word" in cc.validate('ctx.fillText("Wasted", 1, 1);', vo)


def test_code_from_fenced_block_json_or_bare():
    body = 'const k = t / 2;\nctx.fillText("12 percent", W * 0.5, H * 0.5);'
    assert cc.code_from("Here it is:\n```javascript\n" + body + "\n```\nDone.") == body
    assert cc.code_from('{"code": "ctx.fillRect(0,0,1,1);"}') == "ctx.fillRect(0,0,1,1);"
    assert cc.code_from("ctx.fillRect(0, 0, W, H);") == "ctx.fillRect(0, 0, W, H);"
    assert cc.code_from('{"code": "ctx.fillText(\\"unterminated') == ""   # the canary-1 failure: refused, never a crash


def test_a_page_of_narration_text_is_refused_before_it_renders():
    """Canary 3 (12-22): the scene drew the narration's sentences and its frame was rejected as 'mostly text' - refuse it unseen."""
    from studio import custom_code as cc
    vo = "Everyone is marketing their clusters. The only thing consistently utilized is the spin cycle on the press release."
    code = ('ctx.fillStyle = "#fff"; ctx.font = "48px sans-serif";\n'
            'ctx.fillText("Everyone is marketing their clusters", W*0.1, H*0.3);\n'
            'ctx.fillText("The only thing consistently utilized is the spin cycle", W*0.1, H*0.5);\n')
    why = cc.validate(code, vo)
    assert why and "words of text" in why
    short = 'ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, W*t, H*0.2); ctx.font = "48px sans-serif"; ctx.fillText("spin cycle", 10, 50);'
    assert cc.validate(short, vo) is None


def test_an_answer_cut_off_mid_code_is_named_not_run():
    """Canary 3 (12-22): the model hit its token cap mid-line; the unclosed fence went through as 'code'."""
    from studio import custom_code as cc
    code = cc.code_from("```javascript\nctx.fillStyle = '#fff';\nctx.fillRect(0, 0, W * Math.min(1, t / 7")
    assert "cut off" in cc.validate(code, "a line")


def test_a_whole_draw_function_is_called_not_left_empty():
    """Canary 3 (12-22): the answer was `function draw(ctx, t, W, H) {...}`, never called - every frame was empty."""
    from studio import custom_code as cc
    js = cc.page_js("function draw(ctx, t, W, H) {\n  ctx.fillRect(0, 0, W, H);\n}", 5)
    assert js.rstrip().splitlines()[-2].strip() == "draw(ctx, t, W, H);"
    arrow = cc.body_of("const draw = (ctx, t, W, H) => { ctx.fillRect(0, 0, W, H); };")
    assert arrow.endswith("draw(ctx, t, W, H);")
    plain = "ctx.fillRect(0, 0, W, H);"
    assert cc.body_of(plain) == plain
    called = "function draw(ctx, t, W, H) { ctx.fillRect(0,0,W,H); }\ndraw(ctx, t, W, H);"
    assert cc.body_of(called) == called


def test_a_hyphenated_label_of_narration_words_is_allowed():
    from studio import custom_code as cc
    vo = "They buy chips just in case demand returns."
    assert cc.validate('ctx.fillText("JUST-IN-CASE", 1, 1);', vo) is None
    assert "word" in cc.validate('ctx.fillText("JUST-IN-TIME", 1, 1);', vo)


def test_code_drawn_scene_is_judged_as_a_diagram_not_the_photo_shot(tmp_path, monkeypatch):
    """Canary 3 (12-22): judged against the photographic shot, a good diagram scored 0/3."""
    raw = tmp_path / "raw.mp4"; raw.write_bytes(b"x")
    monkeypatch.setattr(cc, "make", lambda *a, **k: (raw, "code-drawn scene (new code, 4s)"))
    monkeypatch.setattr(conveyor, "_mid_frame", lambda clip, dest: dest)
    seen = {}
    monkeypatch.setattr(conveyor, "check", lambda cfg, img, vo, shot, *a, **k: seen.update(shot=shot) or (True, "fits"))
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log=print: (out, "cropped"))
    c = {"cfg": {}, "shot": "Slow dolly push down a dark data center aisle, photorealistic", "vo": VO, "secs": 5.0, "tmp": tmp_path,
         "out": tmp_path / "o.mp4", "bid": "s1_1", "log": lambda *a: None, "deadline": 0}
    conveyor._r_custom_code(c)
    assert "diagram" in seen["shot"] and "dolly" not in seen["shot"]


def test_an_axis_zero_is_not_a_made_up_number():
    assert cc.validate('ctx.fillText("0", 1, 1); ctx.fillText("5%", 1, 1);', "utilization at five percent") is None
