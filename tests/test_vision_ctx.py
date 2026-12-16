"""2026-12-16: every local vision call bounds Ollama's context (the 65536 default took 9.3 GB and starved the narration voice)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import footage, conveyor, config  # noqa: E402


class _R:
    status_code = 200
    def json(self): return {"message": {"content": "ok"}}


class VisionCtx(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.img = Path(self.tmp.name) / "a.jpg"; self.img.write_bytes(b"\xff\xd8x")

    def tearDown(self):
        self.tmp.cleanup()

    def _sent(self, call):
        with patch("requests.post", return_value=_R()) as post, \
                patch("studio.gpu_lock.local_model_or_defer", return_value=None):
            call()
        return post.call_args.kwargs["json"]["options"]

    def test_default_is_bounded(self):
        self.assertEqual(config.DEFAULTS["vet_num_ctx"], 8192)

    def test_footage_vision_sends_num_ctx(self):
        opts = self._sent(lambda: footage._vision({"vet_num_ctx": 4096}, self.img, "p"))
        self.assertEqual(opts["num_ctx"], 4096)

    def test_conveyor_vision_sends_num_ctx(self):
        opts = self._sent(lambda: conveyor._vision({}, self.img, "p", 30))
        self.assertEqual(opts["num_ctx"], 8192)


if __name__ == "__main__":
    unittest.main()
