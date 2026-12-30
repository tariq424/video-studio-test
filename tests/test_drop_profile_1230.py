"""2026-12-30 (job 20261230_031429): Chrome was stopped mid-save, the publisher profile lost "Local State" (two complete *.tmp
copies were left behind) and every Unlisted drop failed with "Shared Chrome profile not found". Harness rule 9: before every job,
and before every drop try, the profile is checked and repaired."""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import drop_profile  # noqa: E402

STATE = {"os_crypt": {"encrypted_key": "RFBBUEk="}, "browser": {}}


def _profile(tmp_path, local_state=True, signed_in=True):
    pub = tmp_path / "pub"; prof = pub / "profiles" / "main"; (prof / "Default" / "Network").mkdir(parents=True)
    (pub / "config.json").write_text(json.dumps({"chrome_profile": str(prof)}), encoding="utf-8")
    (prof / "Default" / "Preferences").write_text("{}", encoding="utf-8")
    if local_state: (prof / "Local State").write_text(json.dumps(STATE), encoding="utf-8")
    con = sqlite3.connect(prof / "Default" / "Network" / "Cookies")
    con.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, expires_utc INTEGER, encrypted_value BLOB)")
    future = int((time.time() + 86400 * 30 + 11644473600) * 1e6)
    if signed_in: con.execute("INSERT INTO cookies VALUES ('.google.com', 'SAPISID', ?, x'00')", (future,))
    con.execute("INSERT INTO cookies VALUES ('.youtube.com', 'PREF', ?, x'00')", (future,))
    con.commit(); con.close()
    return {"publisher_dir": str(pub), "publisher_url": "http://127.0.0.1:9"}, prof


def test_a_lost_local_state_is_restored_from_chromes_temp_copy(tmp_path, monkeypatch):
    cfg, prof = _profile(tmp_path, local_state=False)
    (prof / "Local State177facef.tmp").write_text(json.dumps(STATE), encoding="utf-8")
    (prof / "half.tmp").write_text('{"os_crypt": {', encoding="utf-8")            # a cut-off copy is never used
    monkeypatch.setattr(drop_profile, "publisher_up", lambda cfg, timeout=10: True)
    ok, detail, fixed = drop_profile.check(cfg)
    assert ok, detail
    assert fixed is not None and fixed.name == "Local State177facef.tmp"
    assert json.loads((prof / "Local State").read_text(encoding="utf-8"))["os_crypt"]["encrypted_key"]
    assert (prof / "Local State177facef.tmp").is_file(), "Chrome's leftovers are copied, never deleted"
    assert drop_profile.backup_path(prof).is_file(), "a good Local State is backed up after an OK check"


def test_no_copy_to_restore_is_a_logged_problem_not_a_crash(tmp_path, monkeypatch):
    cfg, prof = _profile(tmp_path, local_state=False)
    monkeypatch.setattr(drop_profile, "publisher_up", lambda cfg, timeout=10: True)
    lines = []
    assert drop_profile.preflight(cfg, lines.append) is False
    assert "PROBLEM" in lines[0] and "Local State" in lines[0] and "job runs on" in lines[0]


def test_the_backup_restores_when_chrome_left_nothing(tmp_path, monkeypatch):
    cfg, prof = _profile(tmp_path)
    monkeypatch.setattr(drop_profile, "publisher_up", lambda cfg, timeout=10: True)
    assert drop_profile.check(cfg)[0]                     # writes the backup
    (prof / "Local State").unlink()
    ok, detail, fixed = drop_profile.check(cfg)
    assert ok and fixed == drop_profile.backup_path(prof)


def test_signed_out_and_publisher_down_fail(tmp_path):
    cfg, prof = _profile(tmp_path, signed_in=False)
    ok, detail, _ = drop_profile.check(cfg)
    assert not ok and "signed out" in detail and "publisher not answering" in detail


def test_tests_never_touch_the_real_profile(monkeypatch):
    called = []
    monkeypatch.setattr(drop_profile, "check", lambda *a, **k: called.append(1) or (True, "", None))
    assert drop_profile.preflight({}, lambda s: None) is True and not called


def test_a_drop_try_repairs_the_profile_first(tmp_path, monkeypatch):
    from studio import youtube_main
    cfg, prof = _profile(tmp_path, local_state=False)
    (prof / "x.tmp").write_text(json.dumps(STATE), encoding="utf-8")
    jd = tmp_path / "job"; (jd / "output").mkdir(parents=True)
    v = jd / "output" / "a.mp4"; v.write_bytes(b"x" * 10)
    (jd / "state.json").write_text(json.dumps({"status": "finished", "output": str(v)}), encoding="utf-8")
    lines = []
    youtube_main.process(dict(cfg, youtube_main_on=True), jd, lines.append)
    assert (prof / "Local State").is_file()
    assert any("Local State restored" in ln for ln in lines)


def test_the_canary_fails_without_a_verified_drop_profile(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import canary
    (tmp_path / "log.txt").write_text("[01:00:00] YouTube drop profile PROBLEM: signed out (the job runs on; its drop will retry)\n"
                                      "[01:10:00] Finished.\n", encoding="utf-8")
    ok, checks, _ = canary.judge(tmp_path, {"status": "finished", "stage": "done", "canary": True})
    row = next(c for c in checks if c[0] == "drop profile verified before the job")
    assert row[1] is False and "signed out" in row[2]
    (tmp_path / "log.txt").write_text("[01:00:00] YouTube drop profile: OK: Local State good\n[01:10:00] Finished.\n", encoding="utf-8")
    ok, checks, _ = canary.judge(tmp_path, {"status": "finished", "stage": "done", "canary": True})
    assert next(c for c in checks if c[0] == "drop profile verified before the job")[1] is True


def test_a_cookie_store_locked_by_a_running_drop_uses_the_last_verified_sign_in(tmp_path, monkeypatch):
    """Canary 20261230_082859: the publisher's Chrome was dropping the smoke video and held Cookies open, so the copy hit
    PermissionError and the pre-job check called a healthy profile a PROBLEM. A locked store means Chrome has the profile
    open; the last sign-in read (under 24 h old) stands in; with no recent read it stays a problem."""
    cfg, prof = _profile(tmp_path)
    monkeypatch.setattr(drop_profile, "publisher_up", lambda cfg, timeout=10: True)
    real_copy = drop_profile.shutil.copy2

    def locked(src, dst, *a, **k):
        if Path(src).name == "Cookies": raise PermissionError(32, "in use by another process")
        return real_copy(src, dst, *a, **k)
    monkeypatch.setattr(drop_profile.shutil, "copy2", locked)
    ok, detail, _ = drop_profile.check(cfg)
    assert not ok and "unreadable" in detail, "no earlier sign-in read: still a problem"
    monkeypatch.setattr(drop_profile.shutil, "copy2", real_copy)
    assert drop_profile.check(cfg)[0]                                    # a readable store records the sign-in
    monkeypatch.setattr(drop_profile.shutil, "copy2", locked)
    ok, detail, _ = drop_profile.check(cfg)
    assert ok, detail
    assert "in use" in detail and "signed in" in detail
    stamp = drop_profile.signin_stamp_path(prof)
    data = json.loads(stamp.read_text(encoding="utf-8")); data["when"] -= 25 * 3600
    stamp.write_text(json.dumps(data), encoding="utf-8")
    assert not drop_profile.check(cfg)[0], "a sign-in read over 24 h old does not stand in"
