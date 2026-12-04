from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="kino",
        description="Kino — Offline libmpv desktop media player & dual-mode MCP server",
    )
    parser.add_argument("files", nargs="*", help="Optional media file(s) to open")
    parser.add_argument("--mcp", action="store_true", help="Run as a headless stdio JSON-RPC 2.0 MCP server (zero GUI imports)")
    parser.add_argument("--timestamp", type=float, default=0.0, help="Optional start timestamp in seconds")
    parser.add_argument("--paused", action="store_true", help="Start paused at timestamp")
    args = parser.parse_args()

    # Headless MCP mode: never import PySide6 or libmpv
    if args.mcp:
        from kino.mcp_server import main as mcp_main

        mcp_main()
        return

    # In windowed Windows builds (pythonw / PyInstaller console=False), sys.stdout/stderr are None;
    # redirect to devnull so third-party libraries (huggingface_hub/tqdm/onnxruntime) never crash on .write().
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    # Single-instance check: if Kino is already running and files were passed, forward via IPC
    if args.files:
        from kino.ipc import is_player_running, send_ipc_command

        if is_player_running():
            resolved = [str(Path(f).resolve()) for f in args.files]
            if len(resolved) == 1:
                send_ipc_command(
                    "open_and_play",
                    {
                        "path": resolved[0],
                        "timestamp_sec": args.timestamp,
                        "paused": args.paused,
                        "auto_queue_siblings": True,
                        "user_initiated": True,
                    },
                )
            else:
                send_ipc_command(
                    "queue_playlist",
                    {"paths": resolved, "clear": True, "play_index": 0, "show_window": True},
                )
            return

    from kino.player_ui import run_desktop_app

    run_desktop_app(
        initial_files=[str(Path(f).resolve()) for f in args.files],
        initial_timestamp=args.timestamp,
        start_paused=args.paused,
    )


if __name__ == "__main__":
    main()
