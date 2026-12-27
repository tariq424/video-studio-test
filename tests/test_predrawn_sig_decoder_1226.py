"""2026-12-26 job 20261226_133645: during premake's drawing the native decoder failed on vid/s4_10.mp4, so
video_decoder.json sent it to Chrome's decoder; assembly's timeline then carried decoder: browser and 3 of 10 pre-drawn
pieces (every slice touching section s4) no longer matched their signature - cut without their drawings. The decoder is
how a clip is read, not what the slice shows: it is not part of the signature."""
import copy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import ffassembly as fa


def _data():
    return {"total": 60, "beats": [{"id": "s4", "start": 0, "dur": 30, "bgs": [{"type": "video", "src": "vid/s4_10.mp4", "freezeAt": 25.7}]},
                                   {"id": "s5", "start": 30, "dur": 30, "bgs": [{"type": "graphic", "g": {"kind": "chart"}}]}]}


def test_a_decoder_switch_keeps_the_pre_drawn_piece():
    a = _data(); b = copy.deepcopy(a); b["beats"][0]["bgs"][0]["decoder"] = "browser"
    assert fa._slice_sig(a, 0, 899) == fa._slice_sig(b, 0, 899)


def test_a_different_picture_still_changes_the_signature():
    a = _data(); b = copy.deepcopy(a); b["beats"][0]["bgs"][0]["src"] = "vid/s4_10_koda.mp4"
    assert fa._slice_sig(a, 0, 899) != fa._slice_sig(b, 0, 899)
