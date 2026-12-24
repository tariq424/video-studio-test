"""Matched A/B gate for timing a branch Studio against main (owner, 2026-12-23: "no more conclusions from an unmatched run").

Before a timing job starts on either side this compares the two Studios' runtime setup and REFUSES to submit unless every
input that changes the work matches. It prints the precondition table every time, and that table goes in the report.

  python scripts/ab_check.py                       # the table only; exit 1 on any mismatch
  python scripts/ab_check.py --submit branch --script five_min.txt --minutes 5 --mode both
  python scripts/ab_check.py --submit main   --script five_min.txt --minutes 5 --mode both

Compared: every effective setting (config.load() run in each checkout, so defaults count) except those that are SUPPOSED to
differ (where jobs go, the scheduler switch itself); the .env key names (values are never read out); the voice installs;
and the job request itself (same script, length, length_flex, output type). It also refuses while either Studio is busy
or the GPU lock is held, so the two runs never share the GPU.
"""
import argparse, hashlib, json, os, subprocess, sys, urllib.request
from pathlib import Path

MAIN = Path(os.environ.get("AB_MAIN_ROOT", r"F:\code\video-studio-test"))
BRANCH = Path(os.environ.get("AB_BRANCH_ROOT", str(Path(__file__).resolve().parents[1])))
PORTS = {"main": int(os.environ.get("AB_MAIN_PORT", 42020)), "branch": int(os.environ.get("AB_BRANCH_PORT", 42050))}
PY = Path(os.environ.get("AB_PYTHON", str(MAIN / "app" / "env" / "Scripts" / "python.exe")))
MAY_DIFFER = {"jobs_dir", "scheduler_on"}   # where jobs land, and the thing under test
MAY_DIFFER_PREFIX = ("scheduler_",)         # the scheduler's own knobs (off on main: unused there)
SECRETISH = ("key", "token", "secret", "password", "account_id")
VOICE_PATHS = ["app/kenv/Scripts/python.exe", "app/ovenv/Scripts/python.exe", "app/ovmodels", "app/openvoice_src"]

PROBE = r"""
import json, sys
from studio import config
c = config.load()
print(json.dumps({k: c[k] for k in c}, default=str))
"""


def side(root):
    out = subprocess.run([str(PY), "-c", PROBE], cwd=str(root / "app"), capture_output=True, text=True, timeout=120)
    if out.returncode: raise SystemExit(f"cannot read the settings of {root}: {out.stderr.strip()[-300:]}")
    cfg = json.loads(out.stdout.strip().splitlines()[-1])
    env = root / ".env"
    names = sorted(l.split("=", 1)[0].strip() for l in env.read_text(encoding="utf-8", errors="replace").splitlines()
                   if "=" in l and not l.lstrip().startswith("#")) if env.exists() else None
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(root), capture_output=True, text=True).stdout.strip()
    return {"cfg": cfg, "env": names, "voice": {p: (root / p).exists() for p in VOICE_PATHS}, "head": head}


def get(url):
    try: return json.loads(urllib.request.urlopen(url, timeout=10).read())
    except Exception as e: return {"_err": str(e)[:80]}


def busy(port):
    j = get(f"http://127.0.0.1:{port}/api/jobs")
    if not isinstance(j, list): return f"not answering ({j.get('_err')})"
    run = [x["id"] for x in j if isinstance(x, dict) and x.get("status") in ("running", "queued")]
    return ", ".join(run) if run else ""


def _same_file(mv, bv):
    """Both values are paths into their own checkout -> (main sha1, branch sha1) of the files ("-" when missing), else None."""
    if not (isinstance(mv, str) and isinstance(bv, str)): return None
    try: rm, rb = Path(mv).relative_to(MAIN), Path(bv).relative_to(BRANCH)
    except ValueError: return None
    if rm != rb: return None
    h = lambda p: hashlib.sha1(p.read_bytes()).hexdigest()[:10] if p.is_file() else "-"
    return h(Path(mv)), h(Path(bv))


def show(v, k):
    if any(s in k.lower() for s in SECRETISH): return "(set)" if v else "(empty)"
    s = json.dumps(v, default=str)
    return s if len(s) <= 48 else s[:45] + "..."


def table(req=None):
    m, b = side(MAIN), side(BRANCH)
    rows, bad = [], []
    def row(what, mv, bv, ok, note=""):
        rows.append((what, mv, bv, "ok" if ok else ("allowed" if ok is None else "MISMATCH"), note))
        if ok is False: bad.append(what)
    row("checkout", f"{MAIN} @ {m['head']}", f"{BRANCH.name} @ {b['head']}", None, "the code under test")
    row(".env present", m["env"] is not None, b["env"] is not None, (m["env"] is not None) == (b["env"] is not None))
    row(".env key names", ",".join(m["env"] or []) or "-", ",".join(b["env"] or []) or "-", m["env"] == b["env"], "values never read out")
    for p in VOICE_PATHS: row(f"voice: {p}", m["voice"][p], b["voice"][p], m["voice"][p] == b["voice"][p])
    mc, bc = m["cfg"], b["cfg"]
    for k in ("stock_exchange", "koda_pend_on", "own_stock_search", "claude_exchange_dir", "tts_engine", "kokoro_voice",
              "voice_by_subject", "length_flex", "long_renderer", "qc_on", "flow_on"):
        row(f"setting {k}", show(mc.get(k), k), show(bc.get(k), k), mc.get(k) == bc.get(k))
    # 24 Dec: with voice_by_subject on, an AI picks the narrator per job and rotates against THAT Studio's recent jobs - the
    # two sides drew different voices (cloned anchor vs Kokoro, 6.5 min apart). A timing A/B needs the voice pinned.
    pinned = not mc.get("voice_by_subject", True) and not bc.get("voice_by_subject", True)
    row("narrator voice pinned (no per-job AI pick)", not mc.get("voice_by_subject", True), not bc.get("voice_by_subject", True), pinned)
    others = [k for k in sorted(set(mc) | set(bc)) if mc.get(k) != bc.get(k) and k not in MAY_DIFFER
              and not k.startswith(MAY_DIFFER_PREFIX) and not any(r[0] == f"setting {k}" for r in rows)]
    for k in others:
        mv, bv = mc.get(k), bc.get(k)
        rel = _same_file(mv, bv)
        if rel is not None:   # a file inside each checkout (voice reference, presenter picture): same CONTENT is a match
            row(f"file {k}", rel[0], rel[1], rel[0] == rel[1], "content sha1 (missing = -)")
        elif k not in mc:     # a setting only the branch's code has: part of the change under test, shown, not hidden
            row(f"setting {k}", "(not in main's code)", show(bv, k), None, "new in the branch")
        else: row(f"setting {k}", show(mv, k), show(bv, k), False)
    for k in sorted(MAY_DIFFER): row(f"setting {k}", show(mc.get(k), k), show(bc.get(k), k), None, "expected to differ")
    # The jobs folder's PARENT holds runtime state the code finds by default: the signed-in browser profiles (flow_profile,
    # bing, chatgpt, gemini, m365), the music library, the image-service quota state. 23 Dec: a branch jobs folder elsewhere
    # had none of it (Flow login wall, no hook music) - so the jobs folders may differ, their parent may not.
    pm, pb = Path(str(mc.get("jobs_dir") or ".")).parent, Path(str(bc.get("jobs_dir") or ".")).parent
    row("jobs_dir parent (profiles, music, quotas)", str(pm), str(pb), pm == pb)
    for sub in ("flow_profile", "music", "bing_profile", "chatgpt_profile", "gemini_profile2", "m365_profile"):
        row(f"  {sub}", (pm / sub).exists(), (pb / sub).exists(), (pm / sub).exists() == (pb / sub).exists())
    if req:
        row("job: script", req["script_name"], req["script_name"], True, f"sha1 {req['sha']} ({req['words']} words)")
        for k in ("mode", "minutes", "short_secs", "length_flex"): row(f"job: {k}", req["body"][k], req["body"][k], True, "same request both sides")
        row("job: output", "long + Short" if req["body"]["mode"] == "both" else req["body"]["mode"] + " only", "", True)
    for name, port in PORTS.items():
        bz = busy(port); row(f"{name} Studio ({port}) idle", "-" if name == "branch" else (bz or "idle"),
                             "-" if name == "main" else (bz or "idle"), bz == "", bz)
    sys.path.insert(0, str(BRANCH / "app"))
    try:
        from studio import gpu_lock
        held = gpu_lock.status().get("held")
    except Exception as e: held = f"? {e}"[:60]
    row("GPU lock free", not held, not held, not held)
    w = [max(len(str(r[i])) for r in rows) for i in range(4)]
    print(f"{'precondition'.ljust(w[0])}  {'main'.ljust(w[1])}  {'branch'.ljust(w[2])}  result")
    for r in rows: print(f"{str(r[0]).ljust(w[0])}  {str(r[1]).ljust(w[1])}  {str(r[2]).ljust(w[2])}  {r[3]}" + (f"  ({r[4]})" if r[4] else ""))
    print(("REFUSED - mismatch: " + "; ".join(bad)) if bad else "MATCHED - every precondition holds")
    return not bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--submit", choices=sorted(PORTS)); ap.add_argument("--script")
    ap.add_argument("--minutes", type=float, default=5); ap.add_argument("--short-secs", type=float, default=165)
    ap.add_argument("--mode", choices=["long", "short", "both"], default="both")
    ap.add_argument("--length-flex", default="0"); ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()
    req = None
    if a.script:
        text = Path(a.script).read_text(encoding="utf-8")
        req = {"script_name": Path(a.script).name, "sha": hashlib.sha1(text.encode()).hexdigest()[:10], "words": len(text.split()),
               "body": {"transcript": text, "mode": a.mode, "minutes": a.minutes, "short_secs": a.short_secs,
                        "length_flex": a.length_flex, "auto_approve": True}}
    ok = table(req)
    if not ok: sys.exit(1)
    if a.submit and not a.check_only:
        if not req: sys.exit("--submit needs --script")
        r = urllib.request.Request(f"http://127.0.0.1:{PORTS[a.submit]}/api/jobs", data=json.dumps(req["body"]).encode(),
                                   headers={"Content-Type": "application/json"})
        print(f"submitted to {a.submit}:", urllib.request.urlopen(r, timeout=60).read().decode())


if __name__ == "__main__":
    main()
