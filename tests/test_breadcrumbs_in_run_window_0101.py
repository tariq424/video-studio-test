"""Owner 2027-01-01: the breadcrumbs (every beat's attempts, their media, provider and prompt) show in the job's run window,
served by Studio (/api/jobs/<id>/breadcrumbs + /breadcrumbs), not a separate port."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


def test_the_run_window_gets_live_breadcrumbs(tmp_path, monkeypatch):
    import server
    from studio import breadcrumbs
    (tmp_path / "log.txt").write_text(
        "[10:00:00] == conveyor ==\n"
        "[10:00:05]   s1_0: stockfinder: failed (2s): Stock Finder found no downloadable clip: no match (no_verified_match; 0 lead(s) left for review)\n"
        "[10:00:20]   s1_0: animated_still: fired (14s): animated still (crane) from imagebot [x.jpg]\n", encoding="utf-8")
    (tmp_path / "state.json").write_text(json.dumps({"status": "running", "stage": "conveyor"}), encoding="utf-8")
    monkeypatch.setattr(server.studio, "job", lambda jid: type("J", (), {"dir": tmp_path})())
    breadcrumbs._CACHE.clear()
    c = server.app.test_client()
    d = c.get("/api/jobs/J/breadcrumbs").get_json()
    b = next(x for x in d["beats"] if x["beat"] == "s1_0")
    assert [a["verdict"] for a in b["attempts"]] == ["FAIL", "PASS"] and "ImageBot" in b["attempts"][1]["provider"]
    with open(tmp_path / "log.txt", "a", encoding="utf-8") as f:   # a live job: only the new lines are read
        f.write("[10:01:00] == premake ==\n")
    d2 = c.get("/api/jobs/J/breadcrumbs").get_json()
    assert any("STAGE premake" in l for l in d2["lines"])
    page = c.get("/breadcrumbs?job=J").get_data(as_text=True)
    assert "/api/jobs/" in page and "/files/" in page


def test_the_job_page_opens_it_in_its_own_window():
    # owner 2027-01-02: "this breadcrumbs should be in another pop up window upon demand" (was an iframe in the job page)
    s = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-testid="breadcrumbs-open"' in s and "window.open('/breadcrumbs?job='" in s and 'src="/breadcrumbs?job=' not in s and 'data-testid="breadcrumbs-open-finished"' in s
