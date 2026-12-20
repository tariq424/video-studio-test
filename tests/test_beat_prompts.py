import json
from app.studio import beat_prompts


def test_prompt_from_imagegen_record_and_footage(tmp_path):
    j = tmp_path; (j / "build").mkdir(); (j / "imagegen").mkdir()
    (j / "build" / "provenance.json").write_text(json.dumps({
        "s5_11": {"rung": "ai_image", "assets": ["motion/s5_11.mp4"]},
        "s0_1": {"rung": "source", "assets": ["build/source_excerpts/x.mp4"]}}), encoding="utf-8")
    (j / "imagegen" / "qcfix_s5_11_cloudflare.prompt.txt").write_text("Two men in a marble hallway", encoding="utf-8")
    (j / "imagegen" / "qcfix_s5_1_cloudflare.prompt.txt").write_text("wrong beat", encoding="utf-8")
    (j / "plan.json").write_text(json.dumps({"sections": [{"id": "s2", "visuals": [{"id": "s2_3", "prompt": "A data center"}]}]}), encoding="utf-8")
    o = beat_prompts.lookup(j)
    assert o["s5_11"] == {"prompt": "Two men in a marble hallway", "by": "AI image"}
    # Tariq 2026-12-20: footage is never blank - with nothing recorded it says so plainly (no reconstructed query)
    assert o["s0_1"]["prompt"] == "[source] no search query or prompt was recorded for this beat" and o["s0_1"]["by"] == "source"
    assert o["s2_3"]["prompt"] == "A data center"
