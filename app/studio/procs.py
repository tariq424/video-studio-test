"""Per-try timeouts that really end the try (owner 2026-12-16; Grok Bot review the same day).

subprocess.run(timeout=...) kills only the process it started. A Node / Remotion / headless-Chrome render leaves its children
running, and they keep the output pipes open, so run() then waits on them: job 20261215_232549's three.js rung ran 150 s past its
60 s cap. run_tree kills the WHOLE tree it started at the deadline, reads what is left for a few seconds at most and raises
subprocess.TimeoutExpired like run(). Only processes this call started are touched."""
import os
import subprocess


def kill_tree(pid):
    """Kill a process this code started and every child of it. -> how many were killed."""
    n = 0
    try:
        import psutil
        p = psutil.Process(pid)
        tree = p.children(recursive=True) + [p]
        for c in tree:
            try: c.kill(); n += 1
            except Exception: pass
        _, alive = psutil.wait_procs(tree, timeout=5)
        if alive and os.name == "nt":   # Grok 12-16: a stubborn or detached child -> the OS tree kill as a fallback
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
    except Exception:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)   # psutil missing
        except Exception:
            pass
    return n


def run_tree(cmd, timeout, **kw):
    """subprocess.run with the same arguments (capture_output, text, cwd, env, encoding ...) whose timeout kills the tree."""
    if kw.pop("capture_output", False):
        kw["stdout"] = subprocess.PIPE; kw["stderr"] = subprocess.PIPE
    kw.pop("check", None)
    if os.name == "nt":   # its own process group: Ctrl+C in our console never reaches it, and the tree is ours to kill
        kw["creationflags"] = kw.get("creationflags", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    p = subprocess.Popen(cmd, **kw)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        try: out, err = p.communicate(timeout=5)
        except Exception: out, err = None, None
        raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
