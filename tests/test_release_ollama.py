"""Job 20261210_010852: the vision judge (keep_alive 5 m) held ~10 GB VRAM when the explainer render began; the first pieces
timed out. Every Remotion render first unloads what Ollama still holds."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import llm  # noqa: E402


class _R:
    def __init__(self, data=None): self.data = data or {}
    def json(self): return self.data


def test_every_loaded_model_is_unloaded(monkeypatch):
    posts = []
    monkeypatch.setattr(llm.requests, "get", lambda url, timeout=0: _R({"models": [{"name": "qwen2.5vl:7b"}, {"name": "qwen3:14b"}]}))
    monkeypatch.setattr(llm.requests, "post", lambda url, json=None, timeout=0: posts.append(json) or _R())
    assert llm.release_ollama({}, lambda *_: None) == ["qwen2.5vl:7b", "qwen3:14b"]
    assert all(p["keep_alive"] == 0 for p in posts)


def test_no_ollama_is_fine(monkeypatch):
    def down(*a, **k): raise OSError("refused")
    monkeypatch.setattr(llm.requests, "get", down)
    assert llm.release_ollama({}, lambda *_: None) == []


def test_the_render_paths_release_first():
    src = (ROOT / "app" / "studio" / "explainer.py").read_text(encoding="utf-8")
    body = src[src.index("def _render_chunked"):]
    assert body.index("release_ollama") < body.index("remotion")


def test_every_piece_gets_the_two_minute_timeout():
    from studio import explainer
    assert "--timeout=120000" in explainer.piece_flags(["--concurrency=4"], {}, 3)
    assert explainer.piece_flags(["--timeout=5000"], {}, 3).count("--timeout=5000") == 1   # an explicit one is kept
