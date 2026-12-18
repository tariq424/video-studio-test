from studio import writer


def test_drop_cross_section_claims_removes_repeat_entity():
    plan = {"sections": [
        {"id": "s1", "vo": "Wilhelm Marr coined the term in 1879. He wrote a pamphlet."},
        {"id": "s2", "vo": "Wilhelm Marr coined the term in 1879. Years later politics shifted."},
    ]}
    n = writer.drop_cross_section_claims(plan, log=lambda m: None)
    assert n >= 1
    assert "1879" not in plan["sections"][1]["vo"] or plan["sections"][1]["vo"].count("1879") == 0


def test_strip_meta_phrasing():
    plan = {"sections": [{"id": "s1", "vo": "Here is the speaker, laying out the contradiction. The real fact follows."}]}
    assert writer.strip_meta_phrasing(plan) == 1
    assert "Here is the speaker" not in plan["sections"][0]["vo"]