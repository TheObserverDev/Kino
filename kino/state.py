from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

MEDIA_EXTS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".wmv", ".ts", ".m2ts", ".mpg", ".mpeg",
    ".mp3", ".flac", ".wav", ".ogg", ".opus", ".m4a", ".aac",
}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
_NAT_SPLIT_RE = re.compile(r"(\d+)")


def default_state_dir() -> Path:
    env = os.environ.get("KINO_STATE_DIR")
    if env:
        p = Path(env)
    else:
        p = Path.home() / ".kino"
    p.mkdir(parents=True, exist_ok=True)
    return p


def natural_sort_key(path_or_name: str | Path) -> list[Any]:
    name = Path(path_or_name).name.lower()
    return [int(tok) if tok.isdigit() else tok for tok in _NAT_SPLIT_RE.split(name)]


def is_media_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in MEDIA_EXTS


def is_subtitle_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUBTITLE_EXTS


def discover_sibling_media(path: str | Path) -> list[str]:
    """Return all media files in the same folder in natural episode order (Ep 2 before Ep 10)."""
    p = Path(path).resolve()
    parent = p.parent
    if not parent.is_dir():
        return [str(p)]
    items: list[str] = []
    try:
        for child in parent.iterdir():
            try:
                if child.is_file() and is_media_file(child):
                    items.append(str(child.resolve()))
            except OSError:
                continue
    except OSError:
        return [str(p)]
    items.sort(key=natural_sort_key)
    if str(p) not in items and p.is_file():
        items.insert(0, str(p))
    return items


def save_m3u_playlist(playlist_path: str | Path, items: list[str]) -> Path:
    out = Path(playlist_path)
    lines = ["#EXTM3U"]
    for item in items:
        lines.append(f"#EXTINF:-1,{Path(item).name}")
        lines.append(str(item))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def load_m3u_playlist(playlist_path: str | Path) -> list[str]:
    from urllib.parse import unquote, urlparse

    p = Path(playlist_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Playlist not found: {p}")
    items: list[str] = []
    text = p.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("file://"):
            parsed = urlparse(line)
            uri_path = unquote(parsed.path or "")
            if os.name == "nt" and len(uri_path) >= 3 and uri_path[0] == "/" and uri_path[2] == ":":
                uri_path = uri_path[1:]
            line = uri_path
        cand = Path(line)
        if not cand.is_absolute():
            cand = (p.parent / cand).resolve()
        items.append(str(cand))
    return items


class KinoState:
    """Local SQLite store for watch history, per-file resume state, and user preferences."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else (default_state_dir() / "state.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._settings_cache: dict[str, str] = {}
        self._init_db()
        self._load_settings_cache()

    def _load_settings_cache(self) -> None:
        con = self._connect()
        try:
            rows = con.execute("SELECT key, value FROM settings").fetchall()
            self._settings_cache = {str(k): str(v) for k, v in rows}
        finally:
            con.close()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=5.0)
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def _init_db(self) -> None:
        con = self._connect()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS history (
                    path TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    position_sec REAL NOT NULL DEFAULT 0.0,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
                    audio_track TEXT DEFAULT '',
                    sub_track TEXT DEFAULT '',
                    speed REAL NOT NULL DEFAULT 1.0,
                    last_played_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            con.commit()
        finally:
            con.close()

    def get_setting(self, key: str, default: str = "") -> str:
        return self._settings_cache.get(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        val_s = str(value)
        if self._settings_cache.get(key) == val_s:
            return
        con = self._connect()
        try:
            con.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, val_s),
            )
            con.commit()
            self._settings_cache[key] = val_s
        finally:
            con.close()

    def upsert_history(
        self,
        path: str | Path,
        *,
        position_sec: float = 0.0,
        duration_sec: float = 0.0,
        audio_track: str = "",
        sub_track: str = "",
        speed: float = 1.0,
    ) -> None:
        p = str(Path(path).resolve())
        title = Path(p).name
        con = self._connect()
        try:
            con.execute(
                """
                INSERT INTO history (path, title, position_sec, duration_sec, audio_track, sub_track, speed, last_played_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    title=excluded.title,
                    position_sec=excluded.position_sec,
                    duration_sec=CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE history.duration_sec END,
                    audio_track=CASE WHEN excluded.audio_track != '' THEN excluded.audio_track ELSE history.audio_track END,
                    sub_track=CASE WHEN excluded.sub_track != '' THEN excluded.sub_track ELSE history.sub_track END,
                    speed=excluded.speed,
                    last_played_at=excluded.last_played_at
                """,
                (p, title, max(0.0, float(position_sec)), max(0.0, float(duration_sec)), str(audio_track), str(sub_track), float(speed), time.time()),
            )
            con.commit()
        finally:
            con.close()

    def get_file_state(self, path: str | Path) -> dict[str, Any] | None:
        p = str(Path(path).resolve())
        con = self._connect()
        try:
            row = con.execute(
                "SELECT path, title, position_sec, duration_sec, audio_track, sub_track, speed, last_played_at FROM history WHERE path = ?",
                (p,),
            ).fetchone()
            if not row:
                return None
            return {
                "path": row[0],
                "title": row[1],
                "position_sec": row[2],
                "duration_sec": row[3],
                "audio_track": row[4],
                "sub_track": row[5],
                "speed": row[6],
                "last_played_at": row[7],
            }
        finally:
            con.close()

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT path, title, position_sec, duration_sec, audio_track, sub_track, speed, last_played_at FROM history ORDER BY last_played_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [
                {
                    "path": r[0],
                    "title": r[1],
                    "position_sec": r[2],
                    "duration_sec": r[3],
                    "audio_track": r[4],
                    "sub_track": r[5],
                    "speed": r[6],
                    "last_played_at": r[7],
                }
                for r in rows
            ]
        finally:
            con.close()

    def clear_history(self) -> int:
        con = self._connect()
        try:
            cur = con.execute("DELETE FROM history")
            con.commit()
            return int(cur.rowcount or 0)
        finally:
            con.close()
