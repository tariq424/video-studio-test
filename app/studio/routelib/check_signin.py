"""Is this route's own profile signed in?  python -m studio.routelib.check_signin <site>
Prints one JSON line {"site", "state", "evidence"}; state is signed_in, login_wall, unknown or error. Opens the profile
parked off-screen (the routes' own launcher), reads the home page, closes it. Nothing is typed or clicked."""
import json
import sys
import time

from . import routes as R

SETTLE_S = 100   # 2026-12-11 17:5x: grok.com/imagine showed its Library sidebar only after ~55 s (45 s was the edge); precheck allows 150 s


def main():
    site = sys.argv[1]
    pw = ctx = None
    try:
        pw, ctx, page, _ = R._browser(site)
        R._goto(page, R.HOME_URLS[site])
        page.wait_for_timeout(3000)
        state, evidence = R._signin_state(page, site)
        # 2026-12-11: since 2026-12-10 grok.com/imagine stays blank for 10+ s before its signed-in sidebar shows, so every job
        # skipped a signed-in Grok as "unknown"; keep looking (the Grok step itself waits <= 45 s) until the page answers
        t0 = time.time()
        while state == "unknown" and time.time() - t0 < SETTLE_S and "Cloudflare" not in evidence:
            page.wait_for_timeout(3000)
            state, evidence = R._signin_state(page, site)
        if state != "unknown" and time.time() - t0 > 1:
            evidence += f" (after {time.time() - t0 + 10:.0f}s)"
    except Exception as e:
        state, evidence = "error", f"{type(e).__name__}: {' '.join(str(e).split())[:200]}"
    finally:
        try:
            if ctx: ctx.close()
            if pw: pw.stop()
        except Exception:
            pass
    print(json.dumps({"site": site, "state": state, "evidence": evidence}), flush=True)


if __name__ == "__main__":
    main()
