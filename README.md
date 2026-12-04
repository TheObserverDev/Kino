<p align="center">
  <img src="build_scripts/kino_512.png" alt="Kino mascot" width="144" />
</p>

<h1 align="center">Kino</h1>

<p align="center">
  <strong>Offline <code>libmpv</code> desktop media player &amp; 16-tool dual-mode MCP server for AI agents.</strong><br/>
  Watch movies and listen to music locally with zero telemetry — and let your coding or chat agent inspect videos headlessly, find exact timestamps, generate GPU-accelerated subtitles, or open a scene right in front of you.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-1.0.0-58a6ff?style=flat-square" alt="Version 1.0.0" />
  <img src="https://img.shields.io/badge/license-MIT-3fb950?style=flat-square" alt="MIT License" />
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-16%20tools-d2a8ff?style=flat-square" alt="16 MCP Tools" />
  <img src="https://img.shields.io/badge/Whisper-Vulkan%20%7C%20CUDA%20%7C%20CPU-f78166?style=flat-square" alt="Multi-GPU Whisper" />
</p>

---

## Why Kino?

Most desktop players ignore AI workflows, and most AI video scripts dump gigabytes of raw frames into context. **Kino** bridges both in one clean, local-first package:

- **Daily-Driver Desktop Player (PySide6 + embedded `libmpv`):** Hardware-decoded playback (`gpu-next` / `d3d11va`), natural episode sorting (`Ep 2` before `Ep 10`), collapsible Playlist Drawer + `.m3u8` support (including BOM & `file:///` URIs), gapless Loop (`Off` / `One` / `All`), A-B Loop & Timecode Range Picker, live Start/Stop **Clip / GIF / Audio** recording toggles, frame-exact `PNG` capture, **System Tray background playback**, and **Global Windows hardware media keys** (`Play/Pause`, `Next`, `Previous`, `Stop`).
- **GPU-Accelerated Subtitles & Lyric Sync:** Auto-selects **Vulkan GPU (`whisper.cpp`) → NVIDIA CUDA → CPU `int8`** with cross-attention **DTW** (`-nfa -dtw`) centisecond word timestamps, one-click **Auto-Generate Subs**, global **Needleman-Wunsch DP Sync Lyrics** (paste lyrics → karaoke-tight `.srt` without chorus-skipping), fuzzy sidecar auto-loading, and **Export `.srt...`**. Built-in model presets include `large-v3-turbo-q5_0`/`q8_0`, Japanese/anime specialists **`kotoba-whisper-v2.0`** (`q5_0`/full) & **`anime-whisper`** (`q8_0`/full) over Vulkan GGML, plus optional **`parakeet-tdt-0.6b-v3`** via `onnx-asr` + DirectML/CUDA.
- **16-Tool Dual-Mode MCP Server:**
  - **9 Headless Tools** run with zero GUI imports (even when the desktop window is closed): probe tracks/chapters, search subtitles with `before`/`after` context lines, return `4×3` / `6×6` timestamped contact sheets inline as MCP `ImageContent`, extract exact frames, export MP4 clips / two-pass palette GIFs (with optional `-copyts` burned subtitles) / audio snippets, transcribe locally, and query Continue Watching history.
  - **7 Live "Show User" Tools** talk to the running desktop window over localhost token-authenticated TCP IPC: open & seek to an exact timestamp (with an optional confirmation dialog if playback is already active), capture the current on-screen frame with rendered ASS/SRT subtitles inline, inspect or control playback, query/queue the live playlist, and flash non-intrusive `libmpv` OSD toasts.

---

## Verified Local Whisper Vulkan Benchmark

Measured on a `02:55` (`175.21s`) music video (`large-v3-turbo-q5_0` quantized GGML model, `whisper.cpp` compiled with `-DGGML_VULKAN=ON` on AMD Radeon):

| Task | Wall Time | Speedup | Notes |
| --- | ---: | ---: | --- |
| Auto-Generate Subs (`-nfa -dtw -ml 52 -sow`) | `8.25s` | **21.2× real-time** | Centisecond DTW vocal-onset timestamps; skips instrumental intros/solos |
| Sync Pasted Lyrics (`-nfa -dtw` + global DP) | `6.38s` | **27.5× real-time** | `76` aligned cues, `401` merged words; repeat re-alignments take `0.07s` cached |

---

## 16 MCP Tools

| Tool | Mode | What It Does |
| --- | --- | --- |
| `kino_probe_media` | Headless | Inspect duration, resolution, codecs, chapters, audio & subtitle tracks via `ffprobe` |
| `kino_search_subtitles` | Headless | Extract & search embedded or sidecar `.srt`/`.ass`/`.vtt` with `before`/`after` context lines |
| `kino_contact_sheet` | Headless | Generate a timestamped keyframe grid (`uniform` or `scenes` cut detection) returned inline as JPEG `ImageContent` |
| `kino_extract_frames` | Headless | Extract up to 24 frames (`jpg` or `png`, hybrid exact seeking) at specified timestamps |
| `kino_export_clip` | Headless | Trim an MP4 clip (instant stream copy with automatic H.264/AAC fallback) |
| `kino_export_gif` | Headless | Two-pass `palettegen`/`paletteuse` animated GIF with optional timestamp-accurate burned subtitles |
| `kino_export_audio` | Headless | Extract audio snippet as `mp3`, `wav`, `flac`, or `m4a` |
| `kino_transcribe` | Headless | Local Whisper transcription & search (Vulkan → CUDA → CPU), cached per file |
| `kino_list_history` | Headless | Read Kino's SQLite Continue Watching history without opening the GUI |
| `kino_open_and_play` | Live IPC | Open (or auto-launch) Kino at an exact timestamp, optionally paused, with interrupt confirmation |
| `kino_capture_current_frame` | Live IPC | Capture the current on-screen frame (including rendered ASS/SRT subtitles) inline as JPEG `ImageContent` |
| `kino_player_status` | Live IPC | Read active file, position, duration, pause state, speed, and playlist index |
| `kino_player_control` | Live IPC | Control live playback (`seek`, `pause`, `resume`, `toggle_pause`, `next`, `prev`, `set_speed`, `set_track`, `set_ab_loop`, `show_window`) |
| `kino_get_playlist` | Live IPC | Return the live playlist queue and active index |
| `kino_queue_playlist` | Live IPC | Queue or replace files in the live Kino playlist |
| `kino_show_osd` | Live IPC | Flash a subtle non-intrusive `libmpv` OSD toast inside Kino without interrupting playback |

### MCP Client Configuration

Copy-paste straight from **Settings → Engine & MCP → Copy MCP Config JSON**, or configure manually:

```json
{
  "mcpServers": {
    "kino": {
      "command": "python",
      "args": ["/path/to/kino/launcher.py", "--mcp"]
    }
  }
}
```

If using the standalone Windows release (`Kino.exe` for the desktop GUI + `KinoMCP.exe` for stdio MCP):

```json
{
  "mcpServers": {
    "kino": {
      "command": "C:/path/to/Kino/KinoMCP.exe",
      "args": []
    }
  }
}
```

---

## Keyboard Shortcuts

| Key | Action | Key | Action |
| --- | --- | --- | --- |
| `Space` / Click video | Play / Pause | `C` | Start / Stop MP4 Clip capture |
| `Left` / `Right` | Seek ±5s (`Shift` for ±30s) | `G` | Start / Stop Animated GIF capture |
| `,` / `.` | Step back / forward 1 frame (muted) | `U` | Start / Stop Audio capture |
| `PgUp` / `PgDn` | Previous / Next chapter | `A` | A-B Loop & Timecode Range Picker |
| `F` / Double-click | Fullscreen (`Esc` exits) | `Ctrl+F` | Subtitles, Auto-Generate, Sync Lyrics & Export `.srt` |
| `H` / Right-click video | Hide / Restore UI chrome | `V` / `S` / `#` | Toggle subs / Cycle sub track / Cycle audio track |
| `L` / `R` / `M` / `P` | Playlist / Loop mode / Mute / Always-on-Top | `[` / `]` | Subtitle delay ±0.1s |
| `Ctrl+O` / `Ctrl+E` | Open file / Reveal last capture | Media Keys | Global Play/Pause, Next, Previous, Stop (even in tray) |

---

## Quick Start (From Source)

### Requirements (Windows, macOS & Linux)
- **Python 3.11+**
- **`ffmpeg` & `ffprobe`** in `PATH`
- **`libmpv`:**
  - **Windows:** `libmpv-2.dll` — auto-detected from `bin/`, `C:\Program Files\mpv`, Chocolatey, Scoop, or pick any DLL in **Settings → Engine & MCP**.
  - **macOS:** `brew install mpv ffmpeg` (auto-detected from `/opt/homebrew/lib` or `/usr/local/lib`, uses `videotoolbox` hardware decoding).
  - **Linux:** `sudo apt install libmpv2 ffmpeg` (Debian/Ubuntu) or `sudo pacman -S mpv ffmpeg` (Arch) — automatically prefers XWayland (`xcb`) on Wayland sessions so `libmpv` embeds cleanly.
- **Optional GPU Whisper (recommended on AMD/Intel/NVIDIA/Apple Silicon):** Place a `whisper-cli` build (from [`ggml-org/whisper.cpp`](https://github.com/ggml-org/whisper.cpp) with `-DGGML_VULKAN=ON` on Windows/Linux or default Metal on macOS) inside `bin/` or point to it in **Settings → Audio & Subs**. Without `whisper-cli`, Kino automatically falls back to `faster-whisper` (NVIDIA CUDA or CPU `int8`).

### Install & Run

```bash
git clone https://github.com/TheObserverDev/Kino.git
cd Kino
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate
pip install -r requirements.txt

# Launch desktop player (Windows: run_kino.bat | macOS/Linux: ./run_kino.sh):
python launcher.py

# Or run the headless MCP server on stdio:
python launcher.py --mcp
```

### Run Tests

```bash
pytest -v
```

---

## License

MIT — see [LICENSE](LICENSE).
