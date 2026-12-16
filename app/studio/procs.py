"""Per-try timeouts that really end the try (owner 2026-12-16; Grok Bot review the same day).

subprocess.run(timeout=...) kills only the process it started. A Node / Remotion / headless-Chrome render leaves its children
running, and they keep the output pipes open, so run() then waits on them: job 20261215_232549's three.js rung ran 150 s past its
60 s cap. run_tree kills the WHOLE tree it started at the deadline, reads what is left for a few seconds at most and raises
subprocess.TimeoutExpired like run(). Only processes this call started are touched."""
import subprocess


def kill_tree(pid):
    """Kill a process this code started and every child of it. -> how many were killed."""
    n = 0
    try:
        import psutil
        p = psutil.Process(pid)
        for c in p.children(recursive=True) + [p]:
            try: c.kill(); n += 1
            except Exception: pass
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
    p = subprocess.Popen(cmd, **kw)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        try: out, err = p.communicate(timeout=5)
        except Exception: out, err = None, None
        raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
