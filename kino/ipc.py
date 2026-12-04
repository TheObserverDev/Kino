from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .state import default_state_dir


def ipc_info_path() -> Path:
    return default_state_dir() / "ipc.json"


class KinoIpcServer:
    """Lightweight localhost JSON-line IPC server so CLI/MCP calls control the live Kino window."""

    def __init__(self, handler: Callable[[str, dict[str, Any]], dict[str, Any]]) -> None:
        self._handler = handler
        self._token = secrets.token_hex(16)
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.port = 0

    def start(self) -> int:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        srv.settimeout(0.4)
        self._sock = srv
        self.port = int(srv.getsockname()[1])
        info_p = ipc_info_path()
        tmp_p = info_p.with_suffix(".json.tmp")
        tmp_p.write_text(
            json.dumps({"host": "127.0.0.1", "port": self.port, "token": self._token, "pid": os.getpid()}),
            encoding="utf-8",
        )
        tmp_p.replace(info_p)
        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()
        return self.port

    def _serve_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(65.0)
            chunks: list[bytes] = []
            total_bytes = 0
            max_bytes = 4 * 1024 * 1024
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                chunks.append(data)
                total_bytes += len(data)
                if b"\n" in data or total_bytes > max_bytes:
                    break
            if total_bytes > max_bytes:
                conn.sendall((json.dumps({"ok": False, "error": "request too large"}) + "\n").encode("utf-8"))
                return
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            if not raw:
                return
            req = json.loads(raw)
            req_tok = str(req.get("token") or "") if isinstance(req, dict) else ""
            if not isinstance(req, dict) or not secrets.compare_digest(req_tok, self._token):
                resp = {"ok": False, "error": "unauthorized"}
            else:
                cmd = str(req.get("cmd") or "")
                params = req.get("params") if isinstance(req.get("params"), dict) else {}
                try:
                    result = self._handler(cmd, params)
                    resp = {"ok": True, "result": result}
                except Exception as exc:
                    resp = {"ok": False, "error": str(exc)}
            conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        try:
            p = ipc_info_path()
            if p.is_file():
                info = json.loads(p.read_text(encoding="utf-8"))
                if info.get("pid") == os.getpid():
                    p.unlink()
        except Exception:
            pass


def send_ipc_command(cmd: str, params: dict[str, Any] | None = None, timeout: float = 4.0) -> dict[str, Any]:
    """Send a JSON command to the currently running Kino desktop window."""
    p = ipc_info_path()
    if not p.is_file():
        raise ConnectionError("Kino desktop player is not running")
    info = json.loads(p.read_text(encoding="utf-8"))
    host = str(info.get("host", "127.0.0.1"))
    port = int(info.get("port", 0))
    token = str(info.get("token", ""))
    if port <= 0:
        raise ConnectionError("Invalid Kino IPC port")

    payload = json.dumps({"token": token, "cmd": cmd, "params": params or {}}, ensure_ascii=False) + "\n"
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload.encode("utf-8"))
        buf: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf.append(chunk)
            if b"\n" in chunk:
                break
    raw = b"".join(buf).decode("utf-8", errors="replace").strip()
    if not raw:
        raise ConnectionError("Empty response from Kino IPC server")
    resp = json.loads(raw)
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error") or "Kino IPC command failed")
    return resp.get("result") or {}


def is_player_running() -> bool:
    try:
        send_ipc_command("ping", timeout=0.6)
        return True
    except Exception:
        return False


def ensure_player_running(wait_seconds: float = 8.0) -> bool:
    """Ensure a live Kino GUI window is running; auto-launch if not."""
    if is_player_running():
        return True
    if getattr(sys, "frozen", False):
        exe_p = Path(sys.executable)
        gui_exe = exe_p.with_name("Kino.exe")
        cmd = [str(gui_exe if gui_exe.is_file() else exe_p)]
    else:
        launcher = Path(__file__).resolve().parent.parent / "launcher.py"
        py = Path(sys.executable)
        if sys.platform == "win32" and py.name.lower() == "python.exe":
            pyw = py.with_name("pythonw.exe")
            if pyw.is_file():
                py = pyw
        cmd = [str(py), str(launcher)]
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_player_running():
            return True
        time.sleep(0.2)
    return False
