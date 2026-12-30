"""Harness rule 9 (owner 2026-12-30): before every job, verify the YouTube drop profile exists and works, and repair it.

2026-12-30 (job 20261230_031429): Chrome was stopped while saving the publisher profile's "Local State" (it writes a temp file,
then renames it). The rename never happened, "Local State" was gone, and every Unlisted drop failed with "Shared Chrome profile
not found". The file holds the key that decrypts the profile's cookies, so without it the sign-in is lost too.

check(cfg) -> (ok, detail, repaired):
  - the publisher answers on publisher_url (/health);
  - its profile has a "Local State" that parses and carries os_crypt.encrypted_key; when it does not, the newest complete copy
    (Chrome's own "*.tmp" leftovers in the profile, or our last-good backup beside the profile) is copied back;
  - Default/Preferences parses;
  - the cookie store has an unexpired Google sign-in cookie (names and expiry only: values are never read).
A good "Local State" is backed up beside the profile (<profile>.LocalState.good.json) after every OK check.
Never fatal: a job runs on and its drop retries; the log says what is wrong."""
import json
import os
import shutil
import sqlite3
import tempfile
import time
import urllib.request
from pathlib import Path

SIGN_IN = ("SID", "__Secure-1PSID", "__Secure-3PSID", "SAPISID", "LOGIN_INFO")


def _live_ok(cfg):
    """Tests never reach the real profile or the live publisher (memory rule 12-15) unless they pass their own folder."""
    return not os.environ.get("PYTEST_CURRENT_TEST") or bool((cfg or {}).get("publisher_dir"))


def profile_dir(cfg):
    pub = Path(str(cfg.get("publisher_dir") or r"F:\youtube-publisher"))
    try: p = Path(json.loads((pub / "config.json").read_text(encoding="utf-8"))["chrome_profile"])
    except (OSError, ValueError, KeyError): p = pub / "profiles" / "main"
    return p if p.is_absolute() else pub / p


def _good_state(path):
    try: d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError): return False
    return bool(isinstance(d, dict) and (d.get("os_crypt") or {}).get("encrypted_key"))


def backup_path(prof):
    return Path(prof).parent / f"{Path(prof).name}.LocalState.good.json"


def repair_local_state(prof):
    """-> the file "Local State" was restored from, or None. Copies only; never deletes Chrome's leftovers."""
    prof = Path(prof); ls = prof / "Local State"
    if _good_state(ls): return None
    cands = [p for p in prof.glob("*.tmp") if p.is_file()] + [backup_path(prof)]
    cands = sorted((p for p in cands if p.is_file() and _good_state(p)), key=lambda p: p.stat().st_mtime, reverse=True)
    if not cands: return None
    shutil.copy2(cands[0], ls)
    return cands[0]


def signin_stamp_path(prof):
    prof = Path(prof); return prof.parent / f"{prof.name}.signin.json"


STAMP_MAX_AGE = 24 * 3600


def signed_in(prof, now=None):
    """-> (ok, detail): an unexpired Google / YouTube sign-in cookie exists (read from a copy; values never read)."""
    db = next((p for p in (Path(prof) / "Default" / "Network" / "Cookies", Path(prof) / "Default" / "Cookies") if p.is_file()), None)
    if db is None: return False, "no cookie store"
    tmp = Path(tempfile.mkdtemp(prefix="dropprof_")); c = tmp / "Cookies"
    try:
        shutil.copy2(db, c)
        con = sqlite3.connect(f"file:{c}?mode=ro", uri=True)
        try:
            marks = ",".join("?" * len(SIGN_IN))
            rows = con.execute("SELECT name, expires_utc FROM cookies WHERE (host_key LIKE ? OR host_key LIKE ?) AND name IN ("
                               + marks + ")", ("%google.com", "%youtube.com", *SIGN_IN)).fetchall()
        finally: con.close()
    except PermissionError:
        # Canary 20261230_082859: the publisher's Chrome (mid-drop) holds Cookies open. The profile is in use, so the last
        # sign-in read stands in while it is under 24 h old.
        try:
            st = json.loads(signin_stamp_path(prof).read_text(encoding="utf-8"))
            age = (now or time.time()) - float(st["when"])
            if 0 <= age < STAMP_MAX_AGE:
                return True, f"cookie store in use by the publisher; signed in at the last read {int(age // 60)} min ago"
        except (OSError, ValueError, KeyError, TypeError): pass
        return False, "cookie store unreadable (PermissionError: in use, and no sign-in read in the last 24 h)"
    except Exception as e:
        return False, f"cookie store unreadable ({type(e).__name__})"
    finally: shutil.rmtree(tmp, ignore_errors=True)
    now_ch = ((now or time.time()) + 11644473600) * 1e6          # Chrome time: microseconds since 1601
    live = sorted({n for n, exp in rows if not exp or exp > now_ch})
    if live:
        try: signin_stamp_path(prof).write_text(json.dumps({"when": now or time.time(), "cookies": len(live)}), encoding="utf-8")
        except OSError: pass
    return (bool(live), f"signed in ({len(live)} sign-in cookie(s))" if live else "signed out (no live sign-in cookie)")


def publisher_up(cfg, timeout=10):
    url = str(cfg.get("publisher_url") or "http://127.0.0.1:42030").rstrip("/") + "/health"
    try: urllib.request.urlopen(url, timeout=timeout).read(); return True
    except Exception: return False


def check(cfg, repair=True):
    prof = profile_dir(cfg); bad = []; repaired = None
    if not prof.is_dir(): return False, f"profile folder missing ({prof})", None
    if repair: repaired = repair_local_state(prof)
    if not _good_state(prof / "Local State"): bad.append("Local State missing or broken, no complete copy to restore")
    try: json.loads((prof / "Default" / "Preferences").read_text(encoding="utf-8"))
    except (OSError, ValueError): bad.append("Default/Preferences missing or broken")
    ok_in, why_in = signed_in(prof)
    if not ok_in: bad.append(why_in)
    if not publisher_up(cfg): bad.append("publisher not answering")
    if not bad:
        try: shutil.copy2(prof / "Local State", backup_path(prof))
        except OSError: pass
    detail = ("; ".join(bad) if bad else f"OK: Local State good, {why_in}, publisher answering")
    if repaired: detail += f" (Local State restored from {repaired.name})"
    return not bad, detail, repaired


def preflight(cfg, log):
    """Pre-job step: one log line; never raises."""
    if not cfg.get("youtube_main_on", True) or not cfg.get("drop_profile_check_on", True) or not _live_ok(cfg): return True
    try: ok, detail, _ = check(cfg)
    except Exception as e: ok, detail = False, f"check crashed: {type(e).__name__}: {str(e)[:120]}"
    log(f"YouTube drop profile: {detail}" if ok else f"YouTube drop profile PROBLEM: {detail} (the job runs on; its drop will retry)")
    return ok
