"""Owner 2027-01-01 ("where is time optimization"): the nickel Short's 66 s of drawn pieces took 51 min (60 frames/min); the same
pieces draw at 470 frames/min on an idle PC. A lone piece got half the workers, and the slow render never said what else was
using the PC. Now a lone piece gets every worker, and a render under render_slow_fpm names the busiest processes."""
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


def test_one_piece_gets_all_the_workers():
    from studio import explainer
    assert explainer.split_workers(4, 1, free_gb=13) == (1, 4)
    assert explainer.split_workers(4, 2, free_gb=13) == (2, 2)
    src = (Path(explainer.__file__)).read_text(encoding="utf-8")
    assert "split_workers(_concurrency(cmd) or 4, min(k, max(1, n_todo)))" in src


def test_a_slow_render_names_what_else_is_busy(monkeypatch):
    from studio import explainer
    monkeypatch.setattr(explainer, "busiest", lambda n=5: "chrome.exe 300%, python.exe 90%; GPU 97% busy")
    lines = []; explainer._SLOW.update(got=0, t=0.0, said=0.0)
    t = [1000.0]; monkeypatch.setattr(explainer.time, "time", lambda: t[0])
    assert explainer.slow_probe(0, {"p": 1}, {}, lines.append) is None          # first minute: nothing to compare yet
    t[0] += 60; assert round(explainer.slow_probe(60, {"p": 1}, {}, lines.append)) == 60
    assert "SLOW RENDER: 60 frames/min" in lines[-1] and "chrome.exe 300%" in lines[-1]
    t[0] += 60; assert explainer.slow_probe(120, {"p": 1}, {}, lines.append) is None   # at most every 5 min
    t[0] += 60; assert explainer.slow_probe(1000, {"p": 1}, {}, lines.append) is None  # fast again: quiet
    assert len(lines) == 1


def test_busiest_reads_the_real_process_list():
    from studio import explainer
    out = explainer.busiest(3)
    assert isinstance(out, str) and out
