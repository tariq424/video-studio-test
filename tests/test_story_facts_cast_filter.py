"""2026-12-10 Nvidia job: the whole cast (with names and looks) went into every picture prompt, so FLUX drew a Jensen Huang
and Donald Trump look-alike into a beat about a LinkedIn inbox. A picture prompt names only the cast its line names, never
their looks."""
from studio import story_facts as sf

F = {"cast": [{"role": "Nvidia CEO", "sex": "man", "look": "signature black leather jacket",
               "appearance": "Jensen Huang: Asian man in his early 60s, glasses"},
              {"role": "US President", "sex": "man", "look": "dark suit and long red tie",
               "appearance": "Donald Trump: white man in his late 70s, blond hair"}],
     "looks": "Jensen Huang is an Asian man in his early 60s; Donald Trump is a white man in his late 70s",
     "count_people": "two central figures: Jensen Huang and Donald Trump",
     "places": ["Nvidia headquarters"], "outcome": "Jensen Huang resigned, then was reinstated",
     "never": ["a woman as Nvidia CEO"]}


def test_unrelated_beat_gets_no_people():
    s = sf.line_of(F, vo="So now your LinkedIn inbox is either a job offer or a spy operation")
    assert "Jensen" not in s and "Trump" not in s and "People" not in s and "Asian" not in s
    assert "Never show: a woman as Nvidia CEO" in s


def test_named_beat_gets_its_person_without_looks():
    s = sf.line_of(F, vo="Jensen Huang told Congress the chips are safe")
    assert "Nvidia CEO: man, signature black leather jacket" in s and "US President" not in s
    assert "Asian" not in s and "early 60s" not in s and "looks like" not in s


def test_role_word_counts_as_named():
    assert "Nvidia CEO" in sf.line_of(F, vo="The Nvidia CEO stepped down")


def test_full_line_keeps_the_cast_but_no_looks():
    s = sf.line_of(F)
    assert "two central figures" in s and "Asian" not in s and "looks like" not in s
