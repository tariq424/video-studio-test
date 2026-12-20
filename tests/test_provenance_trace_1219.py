"""Phase B (2026-12-19): every locked beat records its exact provider, page, author and licence."""
import json
from app.studio import conveyor as cv


def test_provenance_stock_koda_generated(tmp_path):
    c = {"prov": {"provider": "Pexels", "page": "https://www.pexels.com/video/x", "licence": "Pexels License", "author": "A"}}
    p = cv.provenance_of(c, "stock", "stock Pexels px1: adapted")
    assert p["provider"] == "Pexels" and p["rung"] == "stock" and p["licence"] == "Pexels License"
    g = cv.provenance_of({"ai": True, "shot": "a mule on a trail"}, "makers", "Grok picture")
    assert g["licence"] == "generated" and g["prompt"].startswith("a mule") and g["provider"] == "makers"
    a = cv.provenance_of({"ai": False, "animated_still_source": "stock"}, "animated_still", "animated still")
    assert a["animated_still_from"] == "stock" and a["licence"] == "own/source"
    logs = []
    cv._trace_provenance(tmp_path, "s1_2", p, logs.append)
    cv._trace_provenance(tmp_path, "s1_3", {"provider": "koda:coverr", "licence": "unknown", "rung": "stock"}, logs.append)
    d = json.loads((tmp_path / "build" / "provenance_trace.json").read_text(encoding="utf-8"))
    assert d["s1_2"]["page"].startswith("https://") and d["s1_3"]["provider"] == "koda:coverr"
    assert any("licence unknown" in l for l in logs)
