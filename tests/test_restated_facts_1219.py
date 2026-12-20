"""Phase B (2026-12-19): a fact restated in a later section is dropped (horses job: 64/62/63 chromosomes in five sections)."""
from app.studio import script_sanitizer as S


def _plan(*vos): return {"sections": [{"id": f"s{i}", "vo": v} for i, v in enumerate(vos)]}


def test_restated_number_fact_dropped_new_fact_kept():
    p = _plan("Horses carry sixty-four chromosomes and donkeys sixty-two, so mules get sixty-three.",
              "A horse carries sixty-four chromosomes, a donkey sixty-two. Mules were prized by Roman armies for hauling supplies.")
    assert S.drop_restated_facts(p, log=lambda *_: None) == 1
    assert "sixty-four" not in p["sections"][1]["vo"] and "Roman armies" in p["sections"][1]["vo"]


def test_section_never_emptied_and_first_section_kept():
    p = _plan("A mule is the hybrid offspring of a male donkey and a female horse.",
              "A mule is the hybrid offspring of a male donkey and a female horse.")
    S.drop_restated_facts(p, log=lambda *_: None)
    assert p["sections"][0]["vo"] and p["sections"][1]["vo"]


def test_different_facts_untouched():
    p = _plan("Donkeys evolved in the dry hills of North Africa.", "Horses were domesticated on the western Eurasian steppe.")
    assert S.drop_restated_facts(p, log=lambda *_: None) == 0
