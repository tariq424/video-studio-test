"""Open Video Studio's own Flow browser profile on screen so the owner can sign in to Google Flow once.

    python scripts/flow_signin.py

The window stays open until Flow shows its editor (up to 15 minutes), then closes. Nothing is typed for you: the sign-in,
password and any code are yours."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import config, flow_web as fw  # noqa: E402


def main():
    cfg = config.load()
    lock = fw.Lock(cfg)
    pw = ctx = None
    try:
        lock.acquire("Flow sign-in", wait_s=300)   # Grok 12-16: a stuck driver never holds the window back for ever
        pw, ctx, page = fw.open_browser(cfg, onscreen=True, signin=True)
        fw.goto(page, fw.FLOW_HOME)
        print(f"Profile: {fw.profile_dir(cfg)}. Sign in to Google Flow in the Chrome window ...", flush=True)
        fw.gate(page, wait_s=900)
        print("Signed in - Video Studio's Flow batch can use this profile now.", flush=True)
        return 0
    except fw.Blocker as e:
        print(f"Not signed in: {e}", flush=True); return 2
    finally:
        fw.close_browser(pw, ctx); lock.release()


if __name__ == "__main__":
    sys.exit(main())
