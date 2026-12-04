from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .ipc import ensure_player_running, send_ipc_command
from .media import (
    build_contact_sheet,
    export_audio,
    export_clip,
    export_gif,
    extract_frames,
    extract_subtitles,
    probe_media,
    transcribe_media,
)
from .state import KinoState

SERVER_INFO = {"name": "kino-mcp", "version": __version__}
PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "kino_probe_media",
        "description": "Headlessly inspect a local video/audio file via ffprobe: duration, resolution, codecs, chapters, audio/subtitle tracks, and multimodal context token estimates (est_tokens + recommended_strategy).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path to the media file"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "kino_search_subtitles",
        "description": "Headlessly extract and search embedded or sidecar subtitles (.srt/.ass/.vtt) so an agent can locate dialogue timestamps without watching the full video. Supports before/after context lines around each match (TraceLens parity).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path to the media file"},
                "query": {"type": "string", "default": "", "description": "Optional substring or regex search query"},
                "regex": {"type": "boolean", "default": False},
                "before": {"type": "integer", "default": 0, "description": "Optional number of subtitle cues immediately before each match (0-50)"},
                "after": {"type": "integer", "default": 0, "description": "Optional number of subtitle cues immediately after each match (0-50)"},
                "track_index": {"type": "integer", "description": "Optional ffprobe stream index of embedded subtitle track"},
                "subtitle_path": {"type": "string", "description": "Optional explicit external subtitle file path"},
                "limit": {"type": "integer", "default": 100},
            },
            "required": ["path"],
        },
    },
    {
        "name": "kino_contact_sheet",
        "description": "Headlessly generate a single timestamped keyframe grid image (e.g. 4x3 = 12 frames in 1 image) and return it inline as MCP ImageContent (2x faster browsing, 10x-30x token savings). Supports uniform sampling or mode='scenes' cut detection, with automatic hybrid exact seeking on zoomed ranges (<=60s).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "cols": {"type": "integer", "default": 4},
                "rows": {"type": "integer", "default": 3},
                "start_sec": {"type": "number", "default": 0.0},
                "end_sec": {"type": "number"},
                "tile_width": {"type": "integer", "default": 400},
                "mode": {"type": "string", "enum": ["uniform", "scenes"], "default": "uniform", "description": "uniform = evenly spaced frames; scenes = ffmpeg scene-change cut detection"},
                "scene_threshold": {"type": "number", "default": 0.3, "description": "Scene-change sensitivity for mode='scenes' (0.05-0.95, default 0.3)"},
                "inline_image": {"type": "boolean", "default": True, "description": "Return the grid JPEG inline as MCP ImageContent (default true, saves a read_file turn)"},
                "output_path": {"type": "string"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "kino_extract_frames",
        "description": "Headlessly extract exact video frames at specified timestamps (in seconds) as JPEG or PNG images.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "timestamps": {"type": "array", "items": {"type": "number"}, "description": "List of timestamps in seconds (up to 24)"},
                "width": {"type": "integer", "default": 960},
                "format": {"type": "string", "enum": ["jpg", "png"], "default": "jpg"},
                "exact": {"type": "boolean", "default": True, "description": "Use hybrid exact seeking so extracted frames match timestamps precisely"},
                "output_dir": {"type": "string"},
            },
            "required": ["path", "timestamps"],
        },
    },
    {
        "name": "kino_export_clip",
        "description": "Headlessly export a trimmed MP4 clip between start_sec and end_sec.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_sec": {"type": "number"},
                "end_sec": {"type": "number"},
                "reencode": {"type": "boolean", "default": False, "description": "False = instant stream copy; True = frame-accurate H.264/AAC re-encode"},
                "output_path": {"type": "string"},
            },
            "required": ["path", "start_sec", "end_sec"],
        },
    },
    {
        "name": "kino_export_gif",
        "description": "Headlessly create a high-quality two-pass palettegen/paletteuse animated GIF from [start_sec, end_sec] (optionally burning in subtitles).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_sec": {"type": "number"},
                "end_sec": {"type": "number"},
                "fps": {"type": "integer", "default": 15, "description": "Frames per second (5-30, default 15)"},
                "width": {"type": "integer", "default": 640, "description": "Output width in pixels (160-1280, default 640)"},
                "burn_subtitles": {"type": "boolean", "default": False},
                "subtitle_path": {"type": "string"},
                "output_path": {"type": "string"},
            },
            "required": ["path", "start_sec", "end_sec"],
        },
    },
    {
        "name": "kino_export_audio",
        "description": "Headlessly capture an audio-only snippet from [start_sec, end_sec] as mp3, wav, flac, or m4a.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_sec": {"type": "number"},
                "end_sec": {"type": "number"},
                "format": {"type": "string", "enum": ["mp3", "wav", "flac", "m4a"], "default": "mp3"},
                "output_path": {"type": "string"},
            },
            "required": ["path", "start_sec", "end_sec"],
        },
    },
    {
        "name": "kino_transcribe",
        "description": "Headlessly transcribe and search spoken dialogue using local Whisper (auto-accelerated via Vulkan GPU whisper.cpp, NVIDIA CUDA, or CPU int8), cached per file for instant repeat queries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path to the media file"},
                "query": {"type": "string", "default": "", "description": "Optional substring or regex search query"},
                "regex": {"type": "boolean", "default": False},
                "model_size": {"type": "string", "default": "base", "description": "ASR model (tiny, base, small, medium, large-v3-turbo-q5_0, large-v3-turbo-q8_0, kotoba-whisper-v2.0-q5_0, kotoba-whisper-v2.0, anime-whisper-q8_0, anime-whisper, parakeet-tdt-0.6b-v3)"},
                "language": {"type": "string", "description": "Optional ISO language code (e.g. en, ja); auto-detected if omitted"},
                "limit": {"type": "integer", "default": 200},
            },
            "required": ["path"],
        },
    },
    {
        "name": "kino_open_and_play",
        "description": "Show User mode: open (or focus) the live Kino desktop player at an exact timestamp, optionally paused so the user can hit spacebar to watch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path to the media file"},
                "timestamp_sec": {"type": "number", "default": 0.0, "description": "Optional start timestamp in seconds"},
                "paused": {"type": "boolean", "default": False, "description": "If true, park paused at timestamp_sec ready for the user"},
                "auto_queue_siblings": {"type": "boolean", "default": True},
                "note": {"type": "string", "default": "", "description": "Optional short note shown in the confirmation prompt if the user is already watching something"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "kino_player_status",
        "description": "Read the live Kino desktop player's current file, playback timestamp, duration, pause state, tracks, and playlist.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "kino_player_control",
        "description": "Control the live Kino desktop player: seek, pause, resume, toggle_pause, next, prev, set_speed, set_track, or set_ab_loop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["seek", "pause", "resume", "toggle_pause", "next", "prev", "set_speed", "set_track", "set_ab_loop", "show_window"],
                },
                "timestamp_sec": {"type": "number"},
                "speed": {"type": "number"},
                "audio_id": {"type": "string"},
                "sub_id": {"type": "string"},
                "loop_a": {"type": "number"},
                "loop_b": {"type": "number"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "kino_queue_playlist",
        "description": "Queue one or more media files into the live Kino desktop player's playlist (optionally clearing the existing playlist).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}},
                "clear": {"type": "boolean", "default": False},
                "play_index": {"type": "integer", "description": "Optional 0-based index to start playing immediately"},
            },
            "required": ["paths"],
        },
    },
    {
        "name": "kino_capture_current_frame",
        "description": "Capture what is currently on screen in the live Kino desktop player in one call (optionally including rendered ASS/SRT subtitles) and return it inline as MCP ImageContent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "with_subs": {"type": "boolean", "default": True, "description": "Include rendered on-screen subtitles (default true)"},
                "width": {"type": "integer", "default": 1280, "description": "Max output width in pixels (320-1920, default 1280)"},
                "inline_image": {"type": "boolean", "default": True, "description": "Return the captured JPEG inline as MCP ImageContent (default true)"},
            },
        },
    },
    {
        "name": "kino_list_history",
        "description": "Read Kino's local Continue Watching history (recent files, positions, durations) without needing the GUI open.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20, "description": "Max number of recent items to return (1-100)"},
            },
        },
    },
    {
        "name": "kino_get_playlist",
        "description": "Return the full current playlist queue and active index from the live Kino desktop player.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "kino_show_osd",
        "description": "Flash a subtle, non-intrusive libmpv OSD toast inside the live Kino window without interrupting playback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Short message to display on Kino's OSD"},
                "duration_sec": {"type": "number", "default": 3.0, "description": "Display duration in seconds (0.5-15.0, default 3.0)"},
            },
            "required": ["text"],
        },
    },
]


def handle_tool_call(name: str, args: dict[str, Any]) -> Any:
    if name == "kino_probe_media":
        return probe_media(args["path"])

    if name == "kino_search_subtitles":
        return extract_subtitles(
            args["path"],
            track_index=args.get("track_index"),
            subtitle_path=args.get("subtitle_path"),
            query=str(args.get("query") or args.get("search") or ""),
            regex=bool(args.get("regex", False)),
            before=int(args.get("before", 0)),
            after=int(args.get("after", 0)),
            limit=int(args.get("limit", 100)),
        )

    if name == "kino_contact_sheet":
        return build_contact_sheet(
            args["path"],
            cols=int(args.get("cols", 4)),
            rows=int(args.get("rows", 3)),
            start_sec=float(args.get("start_sec", 0.0)),
            end_sec=args.get("end_sec"),
            tile_width=int(args.get("tile_width", 400)),
            mode=str(args.get("mode", "uniform")),
            scene_threshold=float(args.get("scene_threshold", 0.3)),
            output_path=args.get("output_path"),
        )

    if name == "kino_extract_frames":
        return extract_frames(
            args["path"],
            [float(x) for x in args["timestamps"]],
            output_dir=args.get("output_dir"),
            width=int(args.get("width", 960)),
            fmt=str(args.get("format", "jpg")),
            exact=bool(args.get("exact", True)),
        )

    if name == "kino_export_clip":
        return export_clip(
            args["path"],
            float(args["start_sec"]),
            float(args["end_sec"]),
            output_path=args.get("output_path"),
            reencode=bool(args.get("reencode", False)),
        )

    if name == "kino_export_gif":
        return export_gif(
            args["path"],
            float(args["start_sec"]),
            float(args["end_sec"]),
            output_path=args.get("output_path"),
            fps=int(args.get("fps", 15)),
            width=int(args.get("width", 640)),
            burn_subtitles=bool(args.get("burn_subtitles", False)),
            subtitle_path=args.get("subtitle_path"),
        )

    if name == "kino_export_audio":
        return export_audio(
            args["path"],
            float(args["start_sec"]),
            float(args["end_sec"]),
            output_path=args.get("output_path"),
            fmt=str(args.get("format", "mp3")),
        )

    if name == "kino_transcribe":
        return transcribe_media(
            args["path"],
            query=str(args.get("query") or args.get("search") or ""),
            regex=bool(args.get("regex", False)),
            model_size=str(args.get("model_size", "base")),
            language=args.get("language"),
            limit=int(args.get("limit", 200)),
        )

    if name == "kino_open_and_play":
        if not ensure_player_running():
            raise RuntimeError("Could not launch or connect to the Kino desktop player")
        return send_ipc_command(
            "open_and_play",
            {
                "path": str(args["path"]),
                "timestamp_sec": float(args.get("timestamp_sec", 0.0)),
                "paused": bool(args.get("paused", False)),
                "auto_queue_siblings": bool(args.get("auto_queue_siblings", True)),
                "note": str(args.get("note", "")),
            },
            timeout=65.0,
        )

    if name == "kino_player_status":
        return send_ipc_command("get_status")

    if name == "kino_player_control":
        return send_ipc_command("control", args)

    if name == "kino_queue_playlist":
        if not ensure_player_running():
            raise RuntimeError("Could not launch or connect to the Kino desktop player")
        return send_ipc_command(
            "queue_playlist",
            {
                "paths": [str(x) for x in args["paths"]],
                "clear": bool(args.get("clear", False)),
                "play_index": args.get("play_index"),
            },
        )

    if name == "kino_capture_current_frame":
        return send_ipc_command(
            "capture_current_frame",
            {
                "with_subs": bool(args.get("with_subs", True)),
                "width": int(args.get("width", 1280)),
            },
            timeout=10.0,
        )

    if name == "kino_list_history":
        lim = min(100, max(1, int(args.get("limit", 20))))
        items = KinoState().list_recent(limit=lim)
        return {"count": len(items), "items": items}

    if name == "kino_get_playlist":
        return send_ipc_command("get_playlist")

    if name == "kino_show_osd":
        return send_ipc_command(
            "show_osd",
            {
                "text": str(args["text"]),
                "duration_sec": float(args.get("duration_sec", 3.0)),
            },
        )

    raise ValueError(f"Unknown tool: {name}")


def handle_rpc_request(req: Any) -> dict[str, Any] | None:
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    method = req.get("method")
    req_id = req.get("id")
    raw_params = req.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: expected object"}}
    params = raw_params or {}

    if method == "notifications/initialized" or ("id" not in req and isinstance(method, str) and method.startswith("notifications/")):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tname = params.get("name", "")
        targs = params.get("arguments")
        if targs is None:
            targs = {}
        if not isinstance(targs, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": "Error: tool arguments must be a JSON object"}],
                    "isError": True,
                },
            }
        try:
            data = handle_tool_call(tname, targs)
            content: list[dict[str, Any]] = [
                {"type": "text", "text": json.dumps(data, indent=2, ensure_ascii=False)}
            ]
            if (
                tname in {"kino_contact_sheet", "kino_capture_current_frame"}
                and bool(targs.get("inline_image", True))
                and isinstance(data, dict)
                and data.get("output_path")
            ):
                img_p = Path(str(data["output_path"]))
                if img_p.is_file():
                    b64 = base64.b64encode(img_p.read_bytes()).decode("ascii")
                    content.append({"type": "image", "data": b64, "mimeType": "image/jpeg"})
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": content,
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:  # pragma: no cover
    if hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    for raw_line in sys.stdin:
        line = raw_line.lstrip("\ufeff").strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        resp = handle_rpc_request(req)
        if resp is not None:
            payload = json.dumps(resp, ensure_ascii=False) + "\n"
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(payload.encode("utf-8"))
                sys.stdout.buffer.flush()
            else:
                sys.stdout.write(json.dumps(resp, ensure_ascii=True) + "\n")
                sys.stdout.flush()


if __name__ == "__main__":  # pragma: no cover
    main()
