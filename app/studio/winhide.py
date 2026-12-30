"""Windowless launches for background Python helpers (owner 2026-12-30: nothing pops up or steals focus).

The venv's python.exe is a launcher that starts the real Python as a child. With DETACHED_PROCESS the child has no console
to inherit, so Windows opens a visible one. pythonw.exe has no console at all; CREATE_NO_WINDOW covers python.exe fallbacks."""
import os
import subprocess
import sys
from pathlib import Path


def hidden_python():
    w = Path(sys.executable).with_name("pythonw.exe")
    return str(w) if w.is_file() else sys.executable


def flags(new_group=True):
    if os.name != "nt": return 0
    f = subprocess.CREATE_NO_WINDOW
    if new_group: f |= subprocess.CREATE_NEW_PROCESS_GROUP
    return f
