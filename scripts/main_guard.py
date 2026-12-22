"""Harness rule 1 (Tariq 2026-12-22): main only receives merges of a branch that passed the real 2-beat canary.

  python scripts/main_guard.py check            -> exit 1 (and say so) when the current branch is main: never edit main
  python scripts/main_guard.py pre-commit       -> git hook: refuse a plain commit on main (a merge commit is checked below)
  python scripts/main_guard.py ref-update       -> git reference-transaction hook: refuse moving refs/heads/main to a commit
                                                   that has no passed canary record (canary_runs/<sha>.json, "pass": true)

A commit is cleared for main when: it has a passed canary record; or it is a merge whose merged-in parent has one; or it is
already on origin/main (a pull of what is already published). Records are written by scripts/canary.py."""
import json
import subprocess
import sys
from pathlib import Path

ZERO = "0" * 40


def git(*a, cwd=None):
    r = subprocess.run(["git", *a], capture_output=True, text=True, cwd=cwd)
    return r.returncode, (r.stdout or "").strip()


def top(cwd=None):
    return Path(git("rev-parse", "--show-toplevel", cwd=cwd)[1] or ".")


def runs_dir(cwd=None):
    """Canary records live in the MAIN checkout (shared by every worktree): <common git dir>/../canary_runs."""
    rc, common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd)
    return (Path(common).parent if rc == 0 and common else top(cwd)) / "canary_runs"


def passed(sha, cwd=None):
    f = runs_dir(cwd) / f"{sha}.json"
    try: return bool(json.loads(f.read_text(encoding="utf-8")).get("pass"))
    except (OSError, ValueError): return False


def cleared(sha, cwd=None):
    """-> (ok, why) for moving main to `sha`."""
    if passed(sha, cwd): return True, "canary passed for this commit"
    rc, parents = git("rev-list", "--parents", "-n", "1", sha, cwd=cwd)
    ps = parents.split()[1:]
    if len(ps) >= 2 and any(passed(p, cwd) for p in ps[1:]): return True, "merge of a branch whose canary passed"
    if git("merge-base", "--is-ancestor", sha, "refs/remotes/origin/main", cwd=cwd)[0] == 0: return True, "already on origin/main"
    return False, (f"main may only move to a commit whose branch passed the 2-beat canary; no passed record for {sha[:10]} "
                   f"in {runs_dir(cwd)} (run scripts/canary.py on the branch first)")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "check"
    branch = git("branch", "--show-current")[1]
    if cmd == "check":
        print(f"branch: {branch or '(detached)'}")
        print(git("status", "--short")[1] or "(clean)")
        if branch == "main":
            print("REFUSED: on main. Work on a branch claude/<task>; main only takes canary-passed merges.", file=sys.stderr)
            return 1
        return 0
    if cmd == "pre-commit":
        merging = git("rev-parse", "-q", "--verify", "MERGE_HEAD")[0] == 0
        if branch == "main" and not merging:
            print("REFUSED (harness rule 1): no direct commits on main. Commit on claude/<task>, pass the canary, then merge.",
                  file=sys.stderr)
            return 1
        return 0
    if cmd == "ref-update":
        state = argv[2] if len(argv) > 2 else ""
        if state != "prepared": return 0
        for line in sys.stdin.read().splitlines():
            parts = line.split()
            if len(parts) != 3: continue
            old, new, ref = parts
            if ref != "refs/heads/main" or new == ZERO or new == old: continue
            ok, why = cleared(new)
            if not ok:
                print(f"REFUSED (harness rule 2): {why}", file=sys.stderr)
                return 1
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
