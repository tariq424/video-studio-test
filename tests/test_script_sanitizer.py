from studio import writer
from studio.script_sanitizer import (
    sanitize_script, strip_podcast_framing, _replace_spoken_numbers, sentences_redundant, _sent_sig,
)


def test_numbers_one_thousand_three_hundred_matches_1300():
    a = _replace_spoken_numbers("They remove one thousand three hundred birds monthly.")
    b = _replace_spoken_numbers("More than 1,300 feral chickens a month are culled.")
    assert "1300" in a and "1300" in b
    assert sentences_redundant(
        "More than one thousand three hundred feral chickens a month are removed.",
        [_sent_sig("Officials cull over 1,300 chickens every month.")],
    )


def test_year_twenty_twenty_six_matches_2026():
    a = _replace_spoken_numbers("A twenty twenty-six study in Poultry Science.")
    b = _replace_spoken_numbers("A 2026 study in Poultry Science said the same.")
    assert "2026" in a and "2026" in b
    plan = {"sections": [
        {"id": "s1", "vo": "A twenty twenty-six study in Poultry Science found a large population."},
        {"id": "s2", "vo": "A 2026 study in Poultry Science confirmed the population is self-sustaining."},
    ]}
    n = sanitize_script(plan, log=lambda m: None)
    assert n >= 1
    assert "2026" not in plan["sections"][1]["vo"]


def test_crop_list_stripped_from_second_section():
    crops = "Broccoli, lettuce, beans, bananas, strawberries, corn and tomatoes suffer heavy losses."
    plan = {"sections": [
        {"id": "s1", "vo": f"Farmers report crop damage: {crops} Food prices keep rising."},
        {"id": "s2", "vo": f"The same crops are hit again: broccoli, lettuce, beans, bananas, strawberries, corn, tomatoes. Garbage piles up."},
    ]}
    n = sanitize_script(plan, log=lambda m: None)
    assert n >= 1
    assert "broccoli" not in plan["sections"][1]["vo"].lower()


def test_commentary_repeating_section_stat_dropped():
    plan = {"sections": [{
        "id": "s1",
        "vo": "Bermuda removes over 1,300 feral chickens a month. Our take: removing thirteen hundred birds a month still is not enough.",
    }]}
    n = sanitize_script(plan, log=lambda m: None)
    assert n >= 1
    assert plan["sections"][0]["vo"].lower().count("1300") + plan["sections"][0]["vo"].lower().count("thirteen hundred") <= 1


def test_short_predator_paraphrase_deduped():
    plan = {"sections": [{
        "id": "b2",
        "vo": "The island has almost no natural predators for chickens. "
              "Zero natural checks mean the population explodes unchecked.",
    }]}
    n = sanitize_script(plan, log=lambda m: None)
    assert n >= 1
    assert len(plan["sections"][0]["vo"].split(".")) <= 2


def test_pasted_text_brief_no_podcast_framing():
    meta = {"title": "Feral chickens", "channel": "", "webpage_url": ""}
    plan = {"sections": [{"id": "s1", "vo": "The podcast lays out the strange history of the birds."}],
            "source_spoken": "summarized from the podcast"}
    strip_podcast_framing(plan, meta, log=lambda m: None)
    assert "podcast" not in plan["sections"][0]["vo"].lower()
    assert "podcast" not in plan["source_spoken"].lower()


def test_sanitize_idempotent():
    plan = {"sections": [
        {"id": "s1", "vo": "Wilhelm Marr coined the term in 1879. He wrote a pamphlet."},
        {"id": "s2", "vo": "Wilhelm Marr coined the term in 1879. Years later politics shifted."},
    ]}
    n1 = writer.drop_cross_section_claims(plan, log=lambda m: None)
    n2 = sanitize_script(plan, log=lambda m: None)
    assert n1 >= 1
    assert n2 == 0