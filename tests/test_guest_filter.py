"""2026-12-16 (job 20261215_232549): the source video's own guest was photo-searched and asked of Koda,
and "Paolo Di Lazzaro" was cut to "Paolo Di"."""
import json

from studio import footage, media_plan


def _job(tmp_path, cast, title):
    (tmp_path / "story_facts.json").write_text(json.dumps({"cast": cast}), encoding="utf-8")
    (tmp_path / "state.json").write_text(json.dumps({"title": title}), encoding="utf-8")
    return tmp_path


def test_particle_keeps_surname():
    got = footage._people_from_prose("Paolo Di Lazzaro tested it; Ludwig Van Beethoven did not.")
    assert "Paolo Di Lazzaro" in got and "Paolo Di" not in got
    assert "Ludwig Van Beethoven" in got


def test_plain_bigram_still_found():
    assert "Simon Gathercole" in footage._people_from_prose("Simon Gathercole agrees.")


def test_guest_and_title_names_are_source_speakers(tmp_path):
    job = _job(tmp_path, [{"appearance": "Jeremiah Johnston: scholar", "role": "guest scholar"},
                          {"appearance": "Steven Bartlett", "role": "host"},
                          {"appearance": "Simon Gathercole", "role": "cited scholar"}],
               "They're Lying About Jesus | Dr Jeremiah Johnston")
    sp = media_plan.source_speakers(job)
    assert {"Jeremiah Johnston", "Steven Bartlett"} <= sp
    assert "Simon Gathercole" not in sp


def test_cast_names_drops_source_speakers(tmp_path):
    job = _job(tmp_path, [{"appearance": "Jeremiah Johnston", "role": "guest"}], "Talk | Dr Jeremiah Johnston")
    names = media_plan.cast_names(job, [{"vo": "Jeremiah Johnston says Simon Gathercole and Paolo Di Lazzaro agree."}])
    assert "Jeremiah Johnston" not in names
    assert "Simon Gathercole" in names and "Paolo Di Lazzaro" in names


def test_is_source_speaker_by_surname():
    assert media_plan.is_source_speaker("Dr. Jeremiah Johnston", {"Jeremiah Johnston"})
    assert not media_plan.is_source_speaker("Simon Gathercole", {"Jeremiah Johnston"})
    assert not media_plan.is_source_speaker("", {"Jeremiah Johnston"})


def test_missing_files_mean_no_speakers(tmp_path):
    assert media_plan.source_speakers(tmp_path) == set()


def test_lowercase_and_double_particles():
    got = footage._people_from_prose("Vincent van Gogh met Charles de Gaulle and Johannes van der Waals.")
    assert {"Vincent van Gogh", "Charles de Gaulle", "Johannes van der Waals"} <= set(got)


def test_namesake_scholar_kept_bare_surname_dropped():
    sp = {"Jeremiah Johnston"}
    assert not media_plan.is_source_speaker("Robert Johnston", sp)
    assert media_plan.is_source_speaker("Jeremy Johnston", sp)
    assert media_plan.is_source_speaker("Johnston", sp)


def test_title_keeps_hyphenated_names(tmp_path):
    job = _job(tmp_path, [], "Big Talk - Jean-Luc Picard | Anna Smith-Jones")
    sp = media_plan.source_speakers(job)
    assert "Jean-Luc Picard" in sp
    assert not any(n in ("Smith", "Jones", "Luc Picard") for n in sp)


def test_cited_keynote_speaker_is_not_a_source_speaker(tmp_path):
    job = _job(tmp_path, [{"appearance": "Klaus Schwab", "role": "keynote speaker at Davos"},
                          {"appearance": "Ann Lee", "role": "presenter of this video"}], "Talk")
    sp = media_plan.source_speakers(job)
    assert "Klaus Schwab" not in sp and "Ann Lee" in sp


def test_hyphenated_names_in_prose():
    got = footage._people_from_prose("Jean-Luc Picard met Anna Smith-Jones.")
    assert "Jean-Luc Picard" in got and "Anna Smith-Jones" in got
