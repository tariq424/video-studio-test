"""Profile 2026-12-03: the four biggest working-time sinks."""
from pathlib import Path

from studio import imagegen, config


def test_cloudflare_prompt_stays_under_its_limit_with_long_facts(monkeypatch):
    long_shot = "A wide shot of a server hall with long rows of racks under cold light, " * 60
    long_facts = " Stay true to these story facts: " + "Steve Eisman is a white man in his sixties; " * 80
    monkeypatch.setattr(imagegen, "_facts", lambda: long_facts)
    import studio.flow as flow
    monkeypatch.setattr(flow, "visual_prompt", lambda cfg, sec, log: long_shot)
    p = imagegen._text_prompt({}, {"vo": "x"}, lambda m: None, 2000)
    assert len(p) <= 2000
    assert "Stay true to these story facts" in p            # the facts survive, capped
    assert p.startswith("A wide shot of a server hall")     # the shot leads


def test_short_prompts_are_left_alone(monkeypatch):
    monkeypatch.setattr(imagegen, "_facts", lambda: " Facts.")
    import studio.flow as flow
    monkeypatch.setattr(flow, "visual_prompt", lambda cfg, sec, log: "A pigeon in flight.")
    p = imagegen._text_prompt({}, {"vo": "x"}, lambda m: None, 2000)
    assert p.startswith("A pigeon in flight.") and p.endswith(" Facts.")


def test_fast_providers_come_before_chatgpt():
    order = config.DEFAULTS["imagegen_providers"] if hasattr(config, "DEFAULTS") else None
    src = Path(config.__file__).read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if '"imagegen_providers"' in l)
    names = [n.strip(' "') for n in line.split("[", 1)[1].split("]", 1)[0].split(",")]
    assert names.index("cloudflare") < names.index("hf") < names.index("bing") < names.index("chatgpt")


def test_flow_batch_driver_stops_early_when_nothing_comes():
    src = (Path(__file__).resolve().parents[1] / "scripts" / "flow_batch_driver.py").read_text(encoding="utf-8")
    assert "first_wait_min" in src and "not waiting the rest" in src


def test_rendered_clip_is_never_replayed_over_itself():
    """2026-12-10 Joe Kent explainer 1:03: an untagged 8 s motion graphic in a 13.4 s slot was replayed twice, each replay
    dissolving over the clip still playing (the same animation twice at once). Footage (tagged) is still re-cut."""
    from studio import cutting
    data = {"beats": [{"id": "s0", "dur": 13.4, "bgs": [{"type": "video", "src": "vid/s0_2.mp4", "from": 0.0}]},
                      {"id": "s1", "dur": 13.4, "bgs": [{"type": "video", "src": "vid/x.mp4", "from": 0.0, "tag": "STOCK · Pexels"}]}]}
    cutting.split(data, 4.5, lambda src: 8.0, log=lambda m: None)
    one = data["beats"][0]["bgs"]
    assert len(one) == 1 and one[0]["rate"] == 1.0 and abs(one[0]["freezeAt"] - 7.88) < 0.01   # plays once, then holds
    assert len(data["beats"][1]["bgs"]) > 1
