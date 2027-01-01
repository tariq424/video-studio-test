"""Owner 2027-01-01 (job 20261231_213933: 42 of 123 min were checks after the videos were built): the drop is queued right after
the smoke repair, before the picture-vs-narration check and the frame QC."""
import inspect

from app.studio import config, pipeline


def test_the_drop_is_queued_before_the_picture_checks():
    src = inspect.getsource(pipeline)
    i_rep = src.index('PostStage(j, "smoke_repair"'); i_drop = src.index("drop_before_checks")
    i_mm = src.index('PostStage(j, "mismatch"'); i_qc = src.index('PostStage(j, "qc"')
    assert i_rep < i_drop < i_mm < i_qc


def test_an_unchanged_video_is_not_uploaded_twice():
    from app.studio import youtube_main
    src = inspect.getsource(youtube_main.process)
    assert 'drops[-1].get("sig") == sig' in src   # the final queue after the checks only relinks
    assert config.DEFAULTS.get("drop_before_checks", True) is True
