"""Run DAX on a local Power BI project while it is open in Power BI Desktop (Windows, called from WSL).

Desktop starts a local engine per open file and writes its port to msmdsrv.port.txt; desktop.ps1 finds it and
queries it with the client library Desktop ships. Read-only.
"""
import json
import shutil
import subprocess
from pathlib import Path

PS1 = Path(__file__).resolve().parent / "desktop.ps1"


def _ps(args, stdin=""):
    if not shutil.which("powershell.exe"):
        return None  # not on Windows/WSL: no Desktop to ask
    win = subprocess.run(["wslpath", "-w", str(PS1)], capture_output=True, text=True).stdout.strip()
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", win, *args],
                           input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=180)
        return json.loads(r.stdout) if r.stdout.strip() else None
    except (subprocess.TimeoutExpired, ValueError):
        return None


def _wsl(path):
    return subprocess.run(["wslpath", "-u", path], capture_output=True, text=True).stdout.strip() if path else ""


def engines():
    """[(file as a WSL path, port)] for every open Desktop window."""
    return [(_wsl(e["file"]), e["port"]) for e in _ps(["list"]) or []]


def query(port, dax):
    """(True, rows), (False, DAX error text), or (None, why) when Desktop did not answer."""
    r = _ps(["query", str(port)], dax)
    if r is None:
        return None, "no answer from Power BI Desktop"
    return (True, r["rows"]) if r["ok"] else (False, r["error"])


def port_for(pbip_path, tables):
    """The port of the Desktop window that has this project open, or None. Windows reports the file a window was
    started with, which File > Open does not update, so the engine's tables must match the project's too."""
    from pbir import report_dir
    rd = report_dir(str(Path(pbip_path).resolve()))
    name = rd.name[:-len(".Report")]
    twin = rd.parent.parent / rd.name if rd.parent.name == f"fl-{name}" else rd.parent / f"fl-{name}" / rd.name
    for file, port in engines():  # the fl-<Name> copy and its original share the model; the table check guards
        if file and report_dir(str(Path(file).resolve())) in (rd, twin):
            ok, rows = query(port, 'EVALUATE SELECTCOLUMNS(INFO.TABLES(), "n", [Name])')
            if ok and set(tables) <= {next(iter(r.values())) for r in rows}:
                return port
    return None
