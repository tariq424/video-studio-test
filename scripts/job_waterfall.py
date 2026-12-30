"""Print (and with --write save output/waterfall.json) a job's waterfall: lanes, rung tries, GPU wait/hold, top sinks.
Usage: python scripts/job_waterfall.py <job dir> [<job dir> ...] [--write] [--json]"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import waterfall  # noqa: E402

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    for j in args:
        a = waterfall.write(j) if "--write" in sys.argv else waterfall.analyse(j)
        print(json.dumps(a, indent=1) if "--json" in sys.argv else waterfall.text(a)); print()
