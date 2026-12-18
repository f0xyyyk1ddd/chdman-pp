"""Utilities for locating and verifying the chdman binary across macOS and Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def _binary_names() -> list[str]:
    return ["chdman.exe", "chdman"] if _is_windows() else ["chdman"]


def _app_base_dirs() -> list[Path]:
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass))
        dirs.append(Path(sys.executable).resolve().parent)
    dirs.append(Path(__file__).resolve().parent.parent)
    dirs.append(Path.cwd())
    return dirs


def find_chdman(custom_path: str | Path | None = None) -> Path | None:
    """Locate a working chdman executable, checking custom path, bundle dirs, and PATH."""
    if custom_path:
        candidate = Path(custom_path).expanduser()
        if candidate.is_file():
            return candidate

    names = _binary_names()

    for base in _app_base_dirs():
        for name in names:
            for sub in (base / name, base / "bin" / name, base / "tools" / name):
                if sub.is_file():
                    return sub

    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)

    extra_dirs = (
        [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "MAME",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "MAME",
            Path.home() / "scoop" / "shims",
            Path("C:/mame"),
        ]
        if _is_windows()
        else [
            Path("/opt/homebrew/bin"),
            Path("/usr/local/bin"),
            Path.home() / ".local" / "bin",
        ]
    )

    for folder in extra_dirs:
        for name in names:
            candidate = folder / name
            if candidate.is_file():
                return candidate

    return None


def get_chdman_version(chdman_path: Path) -> str | None:
    """Return short chdman version string or None if execution fails."""
    try:
        kwargs: dict = {
            "capture_output": True,
            "text": True,
            "timeout": 5,
        }
        if _is_windows():
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        proc = subprocess.run([str(chdman_path)], **kwargs)
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        for line in output.splitlines():
            line = line.strip()
            if "chdman" in line.lower() and any(ch.isdigit() for ch in line):
                return line
        return "chdman (ready)"
    except Exception:
        return None
