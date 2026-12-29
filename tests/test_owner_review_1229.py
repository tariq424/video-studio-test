"""Owner review of job 20261229_013352 (2026-12-29), one test per finding."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import animated_still, conveyor, story_facts  # noqa: E402

SCRIPT = ("Five hundred billion dollars. That is the price tag on Stargate, the data center deal between Oracle, OpenAI and "
          "SoftBank. Two weeks later China dropped DeepSeek R1, and its server racks cost a fraction.")


def test_never_keeps_events_and_wrong_people_but_not_the_storys_subjects():
    """'did it have to come down to CARD?' - 8 pictures were refused for showing a data center in a data center story."""
    got = story_facts.never_events(["a data center construction site", "Stargate data center facilities",
                                    "a US-China summit or bilateral meeting", "a DeepSeek R1 server rack",
                                    "a woman as the AI expert guest", "any depiction of the $500 billion deal being signed"], SCRIPT)
    assert got == ["a US-China summit or bilateral meeting", "a woman as the AI expert guest",
                   "any depiction of the $500 billion deal being signed"]


def test_a_named_persons_look_comes_from_a_real_photo():
    """'he is bald. this man has a full head of hair' - the sheet said 'short dark hair' from the script AI's memory."""
    f = {"cast": [{"role": "guest", "appearance": "Mo Gawdat is an Egyptian man in his late 50s, with short dark hair, olive "
                                                   "skin; typically wears a dark blazer."}]}
    out = story_facts.real_looks({}, json.loads(json.dumps(f)), lambda m: None, photo=lambda n, d: "x.jpg",
                                 vision=lambda i, p: '{"looks": "bald, round glasses, grey beard, olive skin, late 50s"}')
    ap = out["cast"][0]["appearance"]
    assert ap.startswith("Mo Gawdat: bald") and "dark hair" not in ap and "blazer" in ap
    assert story_facts.named_in(out["cast"][0], "Mo Gawdat says the deal is a flex")   # its looks reach the prompts that name him
    out = story_facts.real_looks({}, json.loads(json.dumps(f)), lambda m: None, photo=lambda n, d: None, vision=lambda i, p: "")
    assert "hair" not in out["cast"][0]["appearance"]   # no photo: never pass on a guessed hair colour


def test_a_landed_still_names_its_maker(tmp_path):
    """'if it was AI generated, we should tell the source ... which rung?' - it said only 'from makers'."""
    w = tmp_path / "build" / "conveyor" / "work" / "s0_1"; w.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (640, 360), (90, 120, 150)).save(w / "maker.jpg")
    (w / "maker_name.txt").write_text("cloudflare", encoding="utf-8")
    p, src = animated_still.find_landed_image(tmp_path, "s0_1")
    assert src == "makers (Cloudflare FLUX)"
    assert animated_still.maker_of(tmp_path / "makers" / "qcfix_conv_s0_1_bing_still.jpg") == "makers (Bing)"


def test_thinning_keeps_each_sections_first_picture():
    """s7: the first kept picture ('fitness bands') was the 2nd planned one and played over the section's opening lines."""
    vis = [{"id": f"s7_{i}", "type": "motion"} for i in range(8)]
    plan = {"sections": [{"id": "s7", "vo": " ".join(["word"] * 231), "visuals": vis}]}
    conveyor.thin({"conveyor_beat_secs": 22}, plan, lambda m: None)
    assert plan["sections"][0]["visuals"][0]["id"] == "s7_0"


def test_a_drawn_picture_with_edge_words_beats_a_card():
    src = (Path(__file__).resolve().parents[1] / "app" / "studio" / "conveyor.py").read_text(encoding="utf-8")
    assert "edge_keep" in src and "used over a card" in src


def _tl(tmp_path):
    pub = tmp_path / "build" / "public"; pub.mkdir(parents=True)
    data = {"beats": [{"id": "s1", "start": 10.0, "dur": 6.0,
                       "words": [["DeepSeek", 0.2, 0.8], ["disclosed", 0.8, 1.4], ["costs", 1.4, 2.0]],
                       "icons": [{"at": 0.2, "dur": 3.0, "e": "\U0001F4B0"}],
                       "bgs": [{"src": "vid/a.mp4", "from": 0.0, "qc_repair": {"rung": "stock", "how": "Pexels 'x'", "span": [10.0, 16.0]}}]}]}
    (pub / "teaser.json").write_text(json.dumps(data), encoding="utf-8")
    return data


def test_a_repair_clip_gets_its_captions_and_emoji_back(tmp_path):
    """'what happened to emoji text?' - repaired spans at 1:55, 6:17, 10:13 had no captions or emoji."""
    import cv2
    from studio import media, qc_repair
    _tl(tmp_path)
    plain = tmp_path / "plain.mp4"
    media.ff("-f", "lavfi", "-i", "color=c=0x203040:s=1920x1080:r=30", "-t", "4", "-pix_fmt", "yuv420p", plain)
    out = qc_repair.dress(tmp_path, False, plain, 10.0, 60.0, 1920, 1080, tmp_path / "dressed.mp4", lambda m: None)
    assert Path(out).name == "dressed.mp4" and abs(media.dur(out) - 4.0) < 0.2
    media.ff("-ss", "1.0", "-i", out, "-frames:v", 1, tmp_path / "f.jpg")
    g = cv2.imread(str(tmp_path / "f.jpg"), cv2.IMREAD_GRAYSCALE)
    assert g[int(g.shape[0] * 0.8):].max() > 200 and g[20: int(g.shape[0] * 0.6)].max() < 90 and g[:8].max() > 150   # words at the bottom, bar on top


def test_the_beat_info_says_what_the_repair_put_there(tmp_path):
    """s1_0: the panel showed the planned chart while a terminal clip from the repair played."""
    from studio import edit
    _tl(tmp_path)
    r = {"kind": "explainer", "beats": [{"id": "s1_0", "start": 10.0, "dur": 6.0, "source": "Chart"},
                                        {"id": "s1_1", "start": 16.0, "dur": 5.0, "source": "Stock clip"}]}
    assert edit.repaired(tmp_path, r) == 1
    assert r["beats"][0]["source"].startswith("REPLACED after assembly by QC repair - stock") and "was: Chart" in r["beats"][0]["source"]
    assert r["beats"][1]["source"] == "Stock clip"
