"""owner 2026-12-25: a video whose pictures mostly show only the mood goes to repair, not out as it is."""
from studio import storyqc


def _rep(fits, flagged=()):
    shots = [{"beat": f"b{i}", "a": float(i * 5), "b": float(i * 5 + 5), "fit": f} for i, f in enumerate(fits)]
    n = len(fits)
    return {"shots": shots, "flagged": [shots[i] for i in flagged],
            "coherence": {"n": n, "average": round(sum(fits) / n, 2), "shows_line": sum(f >= 3 for f in fits)}}


def test_a_mood_only_video_sends_its_weakest_shots_to_repair():
    """Dec 21's explainer: average fit 0.94/3 and nothing off-story - nothing was repaired."""
    rep = _rep([1] * 80 + [0] * 6 + [3] * 11 + [2] * 17)
    out = storyqc.mood_repairs(rep, {}, log=lambda m: None)
    assert len(out) == 12 and all(r["mood"] for r in out)
    assert [r["fit"] for r in out[:6]] == [0] * 6            # unrelated shots first
    assert all(r["fit"] <= 1 for r in out)


def test_a_good_video_repairs_nothing_extra():
    assert storyqc.mood_repairs(_rep([3, 3, 2, 3, 1, 3, 2]), {}, log=lambda m: None) == []


def test_never_on_the_verify_pass_and_never_twice_for_a_flagged_shot():
    rep = _rep([0, 1, 1, 1, 1, 1], flagged=(0,))
    assert storyqc.mood_repairs(rep, {}, only=[(0, 5)], log=lambda m: None) == []
    out = storyqc.mood_repairs(rep, {}, log=lambda m: None)
    assert (0.0, 5.0) not in {(r["a"], r["b"]) for r in out} and len(out) == 5


def test_settings_bound_it():
    rep = _rep([1] * 30)
    assert len(storyqc.mood_repairs(rep, {"story_qc_mood_max": 3}, log=lambda m: None)) == 3
    assert storyqc.mood_repairs(rep, {"story_qc_mood_max": 0}, log=lambda m: None) == []
    assert storyqc.mood_repairs(rep, {"story_qc_fit_min": 0.5}, log=lambda m: None) == []


def test_a_few_shot_recheck_is_left_alone():
    assert storyqc.mood_repairs(_rep([1, 1, 0]), {}, log=lambda m: None) == []


def test_marks_keep_mood_shots_as_repair_spans():
    rep = _rep([1] * 10)
    mk = storyqc.marks(storyqc.mood_repairs(rep, {"story_qc_mood_max": 2}, log=lambda m: None))
    assert mk == [(0.0, 10.0, ["off_story"])]
