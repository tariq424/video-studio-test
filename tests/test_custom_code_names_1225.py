"""2026-12-25: the drawn scene's own variable named top/parent/self/open/frames is renamed, not refused; access stays banned."""
from studio import custom_code as cc

VO = "Prices rose fast"


def test_own_variable_named_top_is_renamed_and_passes():
    code = "const top = H * 0.1;\nconst parent = W / 2;\nctx.textBaseline = 'top';\nctx.fillRect(parent, top, 10, 10);"
    out = cc.rename_names(code)
    assert "const _top" in out and "_parent, _top" in out and "'top'" in out   # the string keeps its value
    assert cc.validate(code, VO) is not None and cc.validate(out, VO) is None


def test_property_access_and_globals_stay_refused():
    for code in ("ctx.fillRect(0, this.top.x, 1, 1);", "ctx.fillRect(0,0,1,1); window.open('x');",
                 "ctx.fillRect(0,0,1,1); document.title;", "ctx.fillRect(0,0,1,1); fetch('/x');"):
        assert cc.validate(cc.rename_names(code), VO) is not None, code


def test_names_inside_longer_words_and_strings_untouched():
    code = "const topEdge = 1; const s = `open ${topEdge}`; ctx.fillText('self', topEdge, 2);"
    assert cc.rename_names(code) == code


def test_make_renames_before_it_validates(tmp_path):
    writer = lambda cfg, shot, vo, d, log: "const top = H*0.2;\nctx.fillRect(0, top, W, H*0.5);"
    seen = {}
    def renderer(js, out, timeout, log, slot):
        seen["js"] = js; out.write_bytes(b"0" * 3000); return True, ""
    mp4, why = cc.make({"custom_code_cache": str(tmp_path / "c")}, "shot", VO, tmp_path / "o.mp4", 5, log=lambda m: None,
                       writer=writer, renderer=renderer)
    assert mp4 and "_top" in seen["js"], why
