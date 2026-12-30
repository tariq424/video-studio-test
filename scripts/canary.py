"""Harness rule 2 (Tariq 2026-12-22): the real 2-beat canary - the gate before any merge into main.

Run it on the branch that Studio (42020) is serving (checked out when idle, then the idle restart):

  python scripts/canary.py run  [--text canary.txt] [--wait-min 90]   start a mode=canary job and judge it
  python scripts/canary.py judge <job_id>                            judge a canary job that already ran

The job goes through the real queue, GPU lock, voice, assembly and the Unlisted drop. Passes only when ALL hold:
  - state status "finished" and stage "done" (never left "running")
  - the output MP4 exists, and its length matches the narration (voice.wav) within the title/end-card margin
  - no mostly-black frame anywhere in the MP4 (one frame a second)
  - the forced beat (v.canary_rung) locked on that rung (custom_code), proving the new rung ran end to end
  - the job log ends on an explicit finish, and the log carries the CANARY trim line
  - the YouTube drop profile was verified before the job ("YouTube drop profile: OK", harness rule 9)
The record goes to canary_runs/<branch head sha>.json with the last 200 log lines (canary_runs/<sha>.log); the main guard
(scripts/main_guard.py) lets main move only to a commit with a passed record. Exit 0 = pass, 1 = fail."""
import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import os
VS = os.environ.get("VS_URL", "http://127.0.0.1:42020").rstrip("/")   # VS_URL: a branch copy on another port
TERMINAL = ("finished", "error", "stopped", "paused", "awaiting_visuals", "awaiting_review")


def api(path, body=None, timeout=30):
    req = urllib.request.Request(VS + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def state_of(jid):
    d = api(f"/api/jobs/{jid}")
    return d.get("state") if isinstance(d.get("state"), dict) else d   # /api/jobs/<id> answers the state itself


def dur(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, timeout=60)
    try: return float((r.stdout or "").strip())
    except ValueError: return 0.0


def black_frames(mp4, tmp):
    """Seconds whose frame is mostly black (conveyor.near_black), one frame a second."""
    from studio import conveyor
    tmp.mkdir(parents=True, exist_ok=True)
    for f in tmp.glob("f_*.jpg"): f.unlink()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp4), "-vf", "fps=1,scale=480:-1", str(tmp / "f_%04d.jpg")],
                   capture_output=True, timeout=600)
    return [int(f.stem[2:]) for f in sorted(tmp.glob("f_*.jpg")) if conveyor.near_black(f)]


def judge(job_dir, state, log=print):
    """-> (pass, checks: list of (name, ok, detail))."""
    job_dir = Path(job_dir); checks = []
    add = lambda n, ok, d="": checks.append((n, bool(ok), str(d)))
    add("state finished/done", state.get("status") == "finished" and state.get("stage") == "done",
        f"status={state.get('status')} stage={state.get('stage')} error={str(state.get('error') or '')[:200]}")
    add("canary job", state.get("canary") is True, "")
    out = Path(state.get("output") or "")
    add("output MP4 exists", out.is_file() and out.stat().st_size > 10000, str(out))
    voice = job_dir / "build" / "public" / "voice.wav"
    if out.is_file() and voice.is_file():
        d, v = dur(out), dur(voice)
        add("duration matches narration", v > 0 and v - 0.5 <= d <= v + 25, f"video {d:.1f}s, narration {v:.1f}s")
    else:
        add("duration matches narration", False, f"missing {'video' if not out.is_file() else voice}")
    if out.is_file():
        bl = black_frames(out, job_dir / "canary_frames")
        add("no black frame", not bl, f"black at s {bl[:10]}" if bl else "none")
    try: plan = json.loads((job_dir / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): plan = {}
    try: cst = json.loads((job_dir / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): cst = {}
    forced = [(v["id"], v["canary_rung"]) for s in plan.get("sections") or [] for v in s.get("visuals") or [] if v.get("canary_rung")]
    nb = sum(1 for s in plan.get("sections") or [] for v in s.get("visuals") or [] if v.get("type") != "chart")
    add("2 beats", nb == 2, f"{nb} beat(s)")
    for bid, rung in forced or [("?", "custom_code")]:
        got = (cst.get(bid) or {}).get("rung")
        add(f"beat {bid} locked on {rung}", got == rung, f"locked on {got}: {str((cst.get(bid) or {}).get('why') or '')[:160]}")
    lines = (job_dir / "log.txt").read_text(encoding="utf-8", errors="replace").splitlines() if (job_dir / "log.txt").is_file() else []
    add("log has the CANARY trim line", any("CANARY: plan cut" in ln for ln in lines), "")
    # Harness rule 9 (owner 12-30): the YouTube drop profile was verified (and repaired if needed) before the job
    prof = [ln for ln in lines if "YouTube drop profile" in ln]
    add("drop profile verified before the job", any("YouTube drop profile: OK" in ln for ln in prof),
        (prof[0].split("] ", 1)[-1][:200] if prof else "no drop profile line in the log"))
    add("log ends on an explicit finish", any(ln.split("] ", 1)[-1].startswith("Finished.") for ln in lines[-60:]), lines[-1][:160] if lines else "")
    return all(ok for _, ok, _ in checks), checks, lines[-200:]


def record(job_id, ok, checks, tail):
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    sys.path.insert(0, str(ROOT / "scripts"))
    import main_guard
    d = main_guard.runs_dir(ROOT); d.mkdir(parents=True, exist_ok=True)
    rec = {"sha": sha, "branch": branch, "job": job_id, "pass": ok, "when": time.strftime("%Y-%m-%d %H:%M:%S"),
           "checks": [{"check": n, "ok": o, "detail": t} for n, o, t in checks]}
    (d / f"{sha}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    (d / f"{sha}.log").write_text("\n".join(tail) + "\n", encoding="utf-8")
    return d / f"{sha}.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "judge"]); ap.add_argument("job", nargs="?")
    ap.add_argument("--text", default=str(ROOT / "scripts" / "canary_text.txt")); ap.add_argument("--wait-min", type=float, default=90)
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):   # a redirected Windows console is cp1252; the job log carries any character
        try: s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError): pass
    if a.cmd == "run":
        body = {"mode": "canary", "transcript": Path(a.text).read_text(encoding="utf-8"), "src_title": "Canary", "auto_approve": True}
        jid = api("/api/jobs", body)["id"]; print("canary job", jid, flush=True)
        end = time.time() + a.wait_min * 60; st = {}
        while time.time() < end:
            try: st = state_of(jid)
            except OSError as e: print("status poll:", e, flush=True); time.sleep(30); continue   # a slow reply is not a failed canary
            if st.get("status") in TERMINAL: break
            time.sleep(30)
    else:
        jid = a.job; st = state_of(jid)
    jobs = Path(api("/api/settings").get("jobs_dir"))
    ok, checks, tail = judge(jobs / jid, st)
    for n, o, t in checks: print(("PASS " if o else "FAIL ") + n + (f" - {t}" if t else ""))
    print("\n".join(["--- last 200 log lines ---"] + tail))
    print(f"CANARY {'PASSED' if ok else 'FAILED'}: record {record(jid, ok, checks, tail)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
