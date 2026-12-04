from __future__ import annotations

import os
import sys
from pathlib import Path

_DLL_NAMES_WIN = ("libmpv-2.dll", "mpv-2.dll", "mpv-1.dll")
_LIB_NAMES_MAC = ("libmpv.2.dylib", "libmpv.1.dylib", "libmpv.dylib")
_LIB_NAMES_LINUX = ("libmpv.so.2", "libmpv.so.1", "libmpv.so")


def find_libmpv_dir(custom_path: str = "") -> Path | None:
    """Locate a directory containing libmpv on Windows, macOS, or Linux (or None for OS default)."""
    candidates: list[Path] = []
    if custom_path and custom_path.strip():
        cp = Path(custom_path.strip())
        candidates.append(cp.parent if cp.is_file() else cp)

    env_p = os.environ.get("KINO_LIBMPV_PATH", "").strip()
    if env_p:
        ep = Path(env_p)
        candidates.append(ep.parent if ep.is_file() else ep)

    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(getattr(sys, "_MEIPASS"))
        candidates.extend([meipass, meipass / "bin", Path(sys.executable).parent, Path(sys.executable).parent / "bin"])
    else:
        root = Path(__file__).resolve().parent.parent
        candidates.extend([root, root / "bin"])

    if sys.platform == "win32":
        lib_names = _DLL_NAMES_WIN
        # Common Windows paths where full libmpv-2.dll builds are frequently already installed
        # (Note: Plex's libmpv-2.dll is stripped of standard standalone decoders, so avoid preferring it)
        candidates.extend(
            [
                Path(r"C:\Program Files\mpv"),
                Path(r"C:\Program Files\Seanime Denshi\resources\native-builds\win32-x64"),
                Path(r"C:\ProgramData\chocolatey\lib\mpv.install\tools"),
                Path.home() / "scoop" / "apps" / "mpv" / "current",
            ]
        )
    elif sys.platform == "darwin":
        lib_names = _LIB_NAMES_MAC
        candidates.extend(
            [
                Path("/opt/homebrew/lib"),
                Path("/usr/local/lib"),
                Path("/opt/local/lib"),
            ]
        )
    else:
        lib_names = _LIB_NAMES_LINUX
        candidates.extend(
            [
                Path("/usr/lib/x86_64-linux-gnu"),
                Path("/usr/lib/aarch64-linux-gnu"),
                Path("/usr/lib64"),
                Path("/usr/lib"),
                Path("/usr/local/lib"),
            ]
        )

    for d in candidates:
        if not d.is_dir():
            continue
        for name in lib_names:
            if (d / name).is_file():
                return d
    return None


def prepare_libmpv_environment(custom_path: str = "") -> Path | None:
    """Ensure libmpv is discoverable by python-mpv before `import mpv` on Windows, macOS, or Linux."""
    d = find_libmpv_dir(custom_path=custom_path)
    if d is None:
        return None
    ds = str(d)
    if sys.platform == "win32":
        path_entries = [p.strip().lower() for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
        if ds.lower() not in path_entries:
            os.environ["PATH"] = ds + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(ds)
            except OSError:
                pass
    elif sys.platform == "darwin":
        cur = os.environ.get("DYLD_LIBRARY_PATH", "")
        if ds not in cur.split(os.pathsep):
            os.environ["DYLD_LIBRARY_PATH"] = f"{ds}{os.pathsep}{cur}" if cur else ds
    else:
        cur = os.environ.get("LD_LIBRARY_PATH", "")
        if ds not in cur.split(os.pathsep):
            os.environ["LD_LIBRARY_PATH"] = f"{ds}{os.pathsep}{cur}" if cur else ds
    return d
