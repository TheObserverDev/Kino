from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .state import default_state_dir

_SRT_TIME_RE = re.compile(r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def format_hhmmss(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _find_sidecar_subtitle(media_path: Path) -> Path | None:
    """Locate a matching sidecar subtitle file next to media (exact first, then dotted variants)."""
    for suffix in (".srt", ".ass", ".vtt", ".lyrics.srt", ".kino.srt"):
        cand = media_path.with_name(f"{media_path.stem}{suffix}")
        if cand.is_file():
            return cand
    for ext in (".srt", ".ass", ".vtt"):
        matches = sorted(media_path.parent.glob(f"{media_path.stem}.*{ext}"))
        if matches:
            return matches[0]
    return None


def _require_bin(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise FileNotFoundError(f"{name} not found in PATH. Install ffmpeg/ffprobe to use Kino media tools.")
    return found


def _run_cmd(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[bytes]:
    kwargs: dict[str, Any] = {"capture_output": True, "timeout": timeout}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.run(args, **kwargs)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()[-600:]
        raise RuntimeError(f"Command failed ({args[0]}): {err}")
    return proc


def probe_media(path: str | Path) -> dict[str, Any]:
    """Probe duration, codecs, resolution, chapters, audio tracks, and subtitle tracks via ffprobe."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    ffprobe = _require_bin("ffprobe")
    proc = _run_cmd(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            str(p),
        ],
        timeout=30,
    )
    raw = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    fmt = raw.get("format", {})
    streams = raw.get("streams", [])
    chapters_raw = raw.get("chapters", [])

    video_tracks: list[dict[str, Any]] = []
    audio_tracks: list[dict[str, Any]] = []
    subtitle_tracks: list[dict[str, Any]] = []

    for st in streams:
        ctype = st.get("codec_type")
        tags = st.get("tags") or {}
        base = {
            "index": st.get("index"),
            "codec": st.get("codec_name", ""),
            "language": tags.get("language", ""),
            "title": tags.get("title", ""),
        }
        if ctype == "video":
            fps_raw = str(st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1")
            fps = 0.0
            if "/" in fps_raw:
                num, den = fps_raw.split("/", 1)
                try:
                    if float(den) > 0:
                        fps = round(float(num) / float(den), 3)
                except (ValueError, ZeroDivisionError):
                    fps = 0.0
            video_tracks.append(
                {
                    **base,
                    "width": int(st.get("width") or 0),
                    "height": int(st.get("height") or 0),
                    "fps": fps,
                }
            )
        elif ctype == "audio":
            audio_tracks.append(
                {
                    **base,
                    "channels": int(st.get("channels") or 0),
                    "sample_rate": int(st.get("sample_rate") or 0),
                }
            )
        elif ctype == "subtitle":
            subtitle_tracks.append(base)

    chapters = [
        {
            "id": i + 1,
            "title": (c.get("tags") or {}).get("title") or f"Chapter {i + 1}",
            "start_sec": round(float(c.get("start_time") or 0.0), 3),
            "end_sec": round(float(c.get("end_time") or 0.0), 3),
            "start_str": format_hhmmss(float(c.get("start_time") or 0.0)),
        }
        for i, c in enumerate(chapters_raw)
    ]

    duration = round(float(fmt.get("duration") or 0.0), 3)
    has_video = bool(video_tracks)
    has_audio = bool(audio_tracks)
    raw_video_toks = int(round(duration * ((258 if has_video else 0) + (32 if has_audio else 0))))
    raw_audio_toks = int(round(duration * 32)) if has_audio else 0
    sheet_toks = 1400 if has_video else 0
    srt_toks = max(50, int(round(duration * 3))) if (has_audio and duration > 0) else 0
    if not has_video:
        rec = "raw_audio_ok" if raw_audio_toks <= 12000 else "transcribe_or_slice"
    elif raw_video_toks <= 15000:
        rec = "raw_ok"
    elif raw_video_toks <= 90000:
        rec = "contact_sheet_then_zoom"
    else:
        rec = "contact_sheet_and_subs_only"

    return {
        "path": str(p),
        "file_name": p.name,
        "size_bytes": p.stat().st_size,
        "duration_sec": duration,
        "duration_str": format_hhmmss(duration),
        "format_name": fmt.get("format_name", ""),
        "video_tracks": video_tracks,
        "audio_tracks": audio_tracks,
        "subtitle_tracks": subtitle_tracks,
        "chapters": chapters,
        "est_tokens": {
            "raw_video_standard": raw_video_toks,
            "raw_audio_only": raw_audio_toks,
            "contact_sheet_4x3": sheet_toks,
            "transcript_srt_approx": srt_toks,
            "recommended_strategy": rec,
        },
    }


def _parse_srt_time(ts: str) -> float:
    m = _SRT_TIME_RE.search(ts)
    if not m:
        return 0.0
    h = int(m.group(1) or 0)
    mn, s, ms = int(m.group(2)), int(m.group(3)), int(m.group(4).ljust(3, "0")[:3])
    return round(h * 3600 + mn * 60 + s + ms / 1000.0, 3)


def parse_srt_text(srt_text: str) -> list[dict[str, Any]]:
    """Parse SRT/VTT text into clean [{start_sec, end_sec, start_str, text}] cues."""
    cues: list[dict[str, Any]] = []
    blocks = re.split(r"\r?\n\r?\n+", srt_text.lstrip("\ufeff").strip())
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        time_idx = -1
        for i, ln in enumerate(lines[:2]):
            if "-->" in ln:
                time_idx = i
                break
        if time_idx < 0:
            continue
        left, right = lines[time_idx].split("-->", 1)
        start_s = _parse_srt_time(left)
        end_s = _parse_srt_time(right)
        body = " ".join(lines[time_idx + 1 :])
        body = _ASS_TAG_RE.sub("", _HTML_TAG_RE.sub("", body)).replace("\\N", " ").strip()
        if not body:
            continue
        cues.append(
            {
                "start_sec": start_s,
                "end_sec": end_s,
                "start_str": format_hhmmss(start_s),
                "text": body,
            }
        )
    return cues


def extract_subtitles(
    path: str | Path,
    *,
    track_index: int | None = None,
    subtitle_path: str | Path | None = None,
    query: str = "",
    regex: bool = False,
    before: int = 0,
    after: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """Extract & optionally search embedded or sidecar subtitles as clean timestamped cues."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")

    source = ""
    srt_text = ""

    # 1. Explicit sidecar subtitle file
    if subtitle_path:
        sp = Path(subtitle_path).resolve()
        if not sp.is_file():
            raise FileNotFoundError(f"Subtitle file not found: {sp}")
        source = str(sp)
        if sp.suffix.lower() in {".srt", ".vtt"}:
            srt_text = sp.read_text(encoding="utf-8", errors="replace")
        else:
            ffmpeg = _require_bin("ffmpeg")
            proc = _run_cmd([ffmpeg, "-v", "error", "-i", str(sp), "-f", "srt", "pipe:1"], timeout=30)
            srt_text = proc.stdout.decode("utf-8", errors="replace")
    else:
        # 2. Check for matching sidecar .srt / .ass / .vtt (exact first, then dotted variants)
        sidecar = _find_sidecar_subtitle(p)
        if track_index is None and sidecar is not None:
            source = str(sidecar)
            if sidecar.suffix.lower() in {".srt", ".vtt"}:
                srt_text = sidecar.read_text(encoding="utf-8", errors="replace")
            else:
                ffmpeg = _require_bin("ffmpeg")
                proc = _run_cmd([ffmpeg, "-v", "error", "-i", str(sidecar), "-f", "srt", "pipe:1"], timeout=30)
                srt_text = proc.stdout.decode("utf-8", errors="replace")
        else:
            # 3. Extract embedded subtitle stream via ffmpeg
            ffmpeg = _require_bin("ffmpeg")
            map_spec = f"0:{int(track_index)}" if track_index is not None else "0:s:0"
            source = f"embedded:{map_spec}"
            proc = _run_cmd(
                [ffmpeg, "-v", "error", "-i", str(p), "-map", map_spec, "-f", "srt", "pipe:1"],
                timeout=60,
            )
            srt_text = proc.stdout.decode("utf-8", errors="replace")

    cues = parse_srt_text(srt_text)
    q = (query or "").strip()
    b_ctx = min(50, max(0, int(before or 0)))
    a_ctx = min(50, max(0, int(after or 0)))
    if q:
        if regex:
            rx = re.compile(q, re.IGNORECASE)
            hit_indices = [i for i, c in enumerate(cues) if rx.search(c["text"])]
        else:
            qf = q.casefold()
            hit_indices = [i for i, c in enumerate(cues) if qf in c["text"].casefold()]
        matched_count = len(hit_indices)
        if b_ctx > 0 or a_ctx > 0:
            hit_set = set(hit_indices)
            included: set[int] = set()
            n_c = len(cues)
            for idx in hit_indices:
                for k in range(max(0, idx - b_ctx), min(n_c, idx + a_ctx + 1)):
                    included.add(k)
            filtered = [{**cues[k], "is_match": (k in hit_set)} for k in sorted(included)]
        else:
            filtered = [cues[i] for i in hit_indices]
    else:
        matched_count = len(cues)
        filtered = cues

    cap = min(50000, max(1, int(limit)))
    return {
        "path": str(p),
        "source": source,
        "total_cues": len(cues),
        "matched_cues": matched_count,
        "cues": filtered[:cap],
    }


def extract_frames(
    path: str | Path,
    timestamps: list[float],
    *,
    output_dir: str | Path | None = None,
    width: int = 960,
    fmt: str = "jpg",
    exact: bool = False,
    max_frames: int = 24,
) -> dict[str, Any]:
    """Extract exact video frames at the requested timestamps (seconds) as jpg or png."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    if not timestamps:
        raise ValueError("timestamps must contain at least one timestamp in seconds")
    ffmpeg = _require_bin("ffmpeg")
    out_dir = Path(output_dir) if output_dir else (default_state_dir() / "frames")
    out_dir.mkdir(parents=True, exist_ok=True)
    w = min(3840, max(160, int(width)))
    ext = "png" if str(fmt).lower().lstrip(".") == "png" else "jpg"
    cap = min(64, max(1, int(max_frames)))
    results: list[dict[str, Any]] = []
    for idx_f, ts in enumerate(timestamps[:cap]):
        t = max(0.0, float(ts))
        out_file = out_dir / f"{p.stem}_{idx_f:02d}_{int(t * 1000)}ms.{ext}"
        if exact and t > 0.0:
            # Hybrid fast+exact seek: jump to keyframe ~2s before t, then decode exact residual
            pre = max(0.0, t - 2.0)
            rem = t - pre
            cmd = [ffmpeg, "-v", "error", "-y", "-ss", f"{pre:.3f}", "-i", str(p), "-ss", f"{rem:.3f}"]
        else:
            cmd = [ffmpeg, "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(p)]
        cmd.extend(["-frames:v", "1", "-vf", f"scale='min({w},iw)':-2"])
        if ext == "jpg":
            cmd.extend(["-q:v", "3"])
        cmd.append(str(out_file))
        _run_cmd(cmd, timeout=30)
        if not out_file.is_file():
            continue
        results.append(
            {
                "timestamp_sec": round(t, 3),
                "timestamp_str": format_hhmmss(t),
                "path": str(out_file),
                "size_bytes": out_file.stat().st_size,
            }
        )
    return {"source": str(p), "frames": results}


_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")


def _detect_scene_timestamps(
    path: Path,
    start_sec: float,
    end_sec: float,
    threshold: float,
    max_count: int,
) -> list[float]:
    ffmpeg = _require_bin("ffmpeg")
    thr = min(0.95, max(0.05, float(threshold)))
    dur = max(0.2, end_sec - start_sec)
    cmd = [
        ffmpeg,
        "-v",
        "info",
        "-ss",
        f"{start_sec:.3f}",
        "-t",
        f"{dur:.3f}",
        "-i",
        str(path),
        "-vf",
        f"select='gt(scene,{thr:.2f})',showinfo",
        "-vsync",
        "vfr",
        "-f",
        "null",
        "-",
    ]
    kwargs: dict[str, Any] = {"capture_output": True, "timeout": 90}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.run(cmd, **kwargs)
    stderr_txt = proc.stderr.decode("utf-8", errors="replace")
    found: list[float] = []
    for m in _PTS_TIME_RE.finditer(stderr_txt):
        ts = round(start_sec + float(m.group(1)), 3)
        if not found or (ts - found[-1]) >= 0.4:
            found.append(ts)
    if len(found) > max_count:
        # Downsample evenly across detected cuts to fit the grid
        step = len(found) / max_count
        found = [found[int(i * step)] for i in range(max_count)]
    return found


def build_contact_sheet(
    path: str | Path,
    *,
    cols: int = 4,
    rows: int = 3,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    tile_width: int = 400,
    mode: str = "uniform",
    scene_threshold: float = 0.3,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build a single timestamped keyframe grid image (uniform or scene-cut mode; hybrid exact seek on zoomed ranges)."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    info = probe_media(p)
    dur = float(info["duration_sec"] or 0.0)
    if dur <= 0:
        raise ValueError("Could not determine video duration for contact sheet")

    c = min(6, max(1, int(cols)))
    r = min(6, max(1, int(rows)))
    count = c * r
    s_t = max(0.0, float(start_sec))
    e_t = min(dur, float(end_sec)) if end_sec is not None else dur
    if e_t <= s_t:
        e_t = dur
        s_t = 0.0

    span = max(0.1, e_t - s_t)
    used_mode = "uniform"
    timestamps: list[float] = []
    if str(mode).lower() == "scenes":
        detected = _detect_scene_timestamps(p, s_t, e_t, scene_threshold, count)
        if len(detected) >= 2:
            timestamps = detected
            used_mode = "scenes"
    if not timestamps:
        # Sample evenly inside [s_t, e_t], avoiding dead black frame at exact 0.0 or EOF
        timestamps = [s_t + span * ((i + 0.5) / count) for i in range(count)]

    # Use hybrid fast+exact seeking on zoomed ranges (<= 60s) or scene cuts so stamped timestamps match libmpv frame-for-frame
    use_exact = (span <= 60.0) or (used_mode == "scenes")

    out_file = (
        Path(output_path)
        if output_path
        else (default_state_dir() / "sheets" / f"{p.stem}_sheet_{int(s_t)}_{int(e_t)}.jpg")
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)
    tw = min(800, max(160, int(tile_width)))

    with tempfile.TemporaryDirectory() as td:
        ext = extract_frames(p, timestamps, output_dir=td, width=tw, exact=use_exact, max_frames=count)
        tiles: list[tuple[Image.Image, str]] = []
        for fr in ext["frames"]:
            im = Image.open(fr["path"]).convert("RGB")
            tiles.append((im, fr["timestamp_str"]))
        if not tiles:
            raise RuntimeError("No frames extracted for contact sheet")
        tile_w, tile_h = tiles[0][0].size
        actual_rows = max(1, math.ceil(len(tiles) / c))
        pad = 4
        sheet_w = c * tile_w + (c + 1) * pad
        sheet_h = actual_rows * tile_h + (actual_rows + 1) * pad
        canvas = Image.new("RGB", (sheet_w, sheet_h), (13, 17, 23))
        draw = ImageDraw.Draw(canvas)

        for idx, (im, label) in enumerate(tiles):
            row_i = idx // c
            col_i = idx % c
            x = pad + col_i * (tile_w + pad)
            y = pad + row_i * (tile_h + pad)
            if im.size != (tile_w, tile_h):
                im = im.resize((tile_w, tile_h))
            canvas.paste(im, (x, y))
            box_w = max(44, len(label) * 7 + 10)
            box_h = 18
            bx = x + tile_w - box_w - 6
            by = y + tile_h - box_h - 6
            draw.rectangle([bx, by, bx + box_w, by + box_h], fill=(10, 12, 16))
            draw.text((bx + 5, by + 3), label, fill=(230, 237, 243))
            im.close()

        canvas.save(out_file, format="JPEG", quality=88)

    return {
        "source": str(p),
        "output_path": str(out_file),
        "size_bytes": out_file.stat().st_size,
        "grid": f"{c}x{actual_rows}",
        "mode": used_mode,
        "exact_seek": use_exact,
        "frames_count": len(tiles),
        "start_sec": round(s_t, 3),
        "end_sec": round(e_t, 3),
        "timestamps": [round(t, 2) for t in timestamps[: len(tiles)]],
    }


def export_clip(
    path: str | Path,
    start_sec: float,
    end_sec: float,
    *,
    output_path: str | Path | None = None,
    reencode: bool = False,
) -> dict[str, Any]:
    """Export a trimmed MP4 clip from [start_sec, end_sec]."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    s_t = max(0.0, float(start_sec))
    e_t = float(end_sec)
    if e_t <= s_t:
        raise ValueError("end_sec must be greater than start_sec")
    dur = e_t - s_t
    ffmpeg = _require_bin("ffmpeg")
    out_file = (
        Path(output_path)
        if output_path
        else (default_state_dir() / "clips" / f"{p.stem}_{int(s_t)}s_{int(e_t)}s.mp4")
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)
    base_cmd = [ffmpeg, "-v", "error", "-y", "-ss", f"{s_t:.3f}", "-i", str(p), "-t", f"{dur:.3f}", "-map", "0:v:0?", "-map", "0:a:0?"]
    reencode_cmd = [*base_cmd, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out_file)]
    if reencode:
        _run_cmd(reencode_cmd, timeout=180)
    else:
        try:
            _run_cmd([*base_cmd, "-c", "copy", "-movflags", "+faststart", str(out_file)], timeout=180)
        except RuntimeError:
            # Auto-fallback when source container codecs (e.g. WebM/MKV VP9+Opus) cannot stream-copy into MP4
            _run_cmd(reencode_cmd, timeout=180)
    return {
        "source": str(p),
        "output_path": str(out_file),
        "start_sec": round(s_t, 3),
        "end_sec": round(e_t, 3),
        "duration_sec": round(dur, 3),
        "size_bytes": out_file.stat().st_size,
    }


def export_gif(
    path: str | Path,
    start_sec: float,
    end_sec: float,
    *,
    output_path: str | Path | None = None,
    fps: int = 15,
    width: int = 640,
    burn_subtitles: bool = False,
    subtitle_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a crisp two-pass palettegen/paletteuse animated GIF from [start_sec, end_sec]."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    s_t = max(0.0, float(start_sec))
    e_t = float(end_sec)
    if e_t <= s_t:
        raise ValueError("end_sec must be greater than start_sec")
    dur = min(30.0, e_t - s_t)  # Cap GIFs at 30s to prevent runaway multi-hundred-MB files
    fps_val = min(30, max(5, int(fps)))
    w_val = min(1280, max(160, int(width)))
    ffmpeg = _require_bin("ffmpeg")

    out_file = (
        Path(output_path)
        if output_path
        else (default_state_dir() / "gifs" / f"{p.stem}_{int(s_t)}s_{int(s_t + dur)}s.gif")
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)

    pre_filters = [f"fps={fps_val}", f"scale={w_val}:-1:flags=lanczos"]
    use_copyts = False
    if burn_subtitles:
        sub_src = Path(subtitle_path).resolve() if subtitle_path else (_find_sidecar_subtitle(p) or p)
        escaped = (
            str(sub_src)
            .replace("\\", "/")
            .replace(":", "\\:")
            .replace("'", "\\'")
            .replace("[", "\\[")
            .replace("]", "\\]")
            .replace(",", "\\,")
            .replace(";", "\\;")
        )
        # Preserve source timestamps through -ss so subtitles match the real clip timecode, then reset PTS
        pre_filters.append(f"subtitles='{escaped}'")
        pre_filters.append("setpts=PTS-STARTPTS")
        use_copyts = True

    chain = ",".join(pre_filters)
    vf = f"{chain},split[s0][s1];[s0]palettegen=stats_mode=diff[pal];[s1][pal]paletteuse=dither=bayer:bayer_scale=3"

    cmd = [ffmpeg, "-v", "error", "-y"]
    if use_copyts:
        cmd.append("-copyts")
    cmd.extend(
        [
            "-ss",
            f"{s_t:.3f}",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(p),
            "-vf",
            vf,
            "-loop",
            "0",
            str(out_file),
        ]
    )
    _run_cmd(cmd, timeout=180)
    return {
        "source": str(p),
        "output_path": str(out_file),
        "start_sec": round(s_t, 3),
        "end_sec": round(s_t + dur, 3),
        "duration_sec": round(dur, 3),
        "fps": fps_val,
        "width": w_val,
        "size_bytes": out_file.stat().st_size,
    }


def export_audio(
    path: str | Path,
    start_sec: float,
    end_sec: float,
    *,
    output_path: str | Path | None = None,
    fmt: str = "mp3",
) -> dict[str, Any]:
    """Extract an audio-only snippet from [start_sec, end_sec] as mp3, wav, flac, or m4a."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    s_t = max(0.0, float(start_sec))
    e_t = float(end_sec)
    if e_t <= s_t:
        raise ValueError("end_sec must be greater than start_sec")
    dur = e_t - s_t
    ext = (fmt or "mp3").lower().lstrip(".")
    if ext not in {"mp3", "wav", "flac", "m4a"}:
        raise ValueError(f"Unsupported audio format: {fmt}. Use mp3, wav, flac, or m4a.")

    ffmpeg = _require_bin("ffmpeg")
    out_file = (
        Path(output_path)
        if output_path
        else (default_state_dir() / "audio" / f"{p.stem}_{int(s_t)}s_{int(e_t)}s.{ext}")
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)

    codec_args = {
        "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
        "wav": ["-c:a", "pcm_s16le"],
        "flac": ["-c:a", "flac"],
        "m4a": ["-c:a", "aac", "-b:a", "192k"],
    }[ext]

    cmd = [
        ffmpeg,
        "-v",
        "error",
        "-y",
        "-ss",
        f"{s_t:.3f}",
        "-t",
        f"{dur:.3f}",
        "-i",
        str(p),
        "-vn",
        *codec_args,
        str(out_file),
    ]
    _run_cmd(cmd, timeout=180)
    return {
        "source": str(p),
        "output_path": str(out_file),
        "format": ext,
        "start_sec": round(s_t, 3),
        "end_sec": round(e_t, 3),
        "duration_sec": round(dur, 3),
        "size_bytes": out_file.stat().st_size,
    }


def _transcript_cache_path(media_path: Path, model_size: str) -> Path:
    st = media_path.stat()
    cache_dir = default_state_dir() / "transcripts"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", media_path.stem)[:60]
    return cache_dir / f"{safe_stem}_{st.st_size}_{int(st.st_mtime)}_{model_size}_v2.json"


def find_whisper_cli(custom_path: str = "") -> Path | None:
    """Locate whisper-cli (whisper.cpp Vulkan/GPU binary) in custom path, kino/bin, or PATH."""
    import os
    import sys

    candidates: list[Path] = []
    if custom_path and custom_path.strip():
        candidates.append(Path(custom_path.strip()))
    env_p = os.environ.get("KINO_WHISPER_CLI", "").strip()
    if env_p:
        candidates.append(Path(env_p))
    root = Path(__file__).resolve().parent.parent
    exe_names = ("whisper-cli.exe", "whisper-cli", "whisper-cpp.exe", "whisper-cpp")
    for base in (root / "bin", default_state_dir() / "bin"):
        for nm in exe_names:
            candidates.append(base / nm)
    if getattr(sys, "frozen", False):
        for nm in exe_names:
            candidates.append(Path(sys.executable).parent / "bin" / nm)
            candidates.append(Path(sys.executable).parent / nm)
    for c in candidates:
        if c.is_file():
            return c.resolve()
    for nm in ("whisper-cli", "whisper-cpp"):
        w = shutil.which(nm)
        if w:
            return Path(w).resolve()
    return None


def detect_whisper_backend(preferred: str = "auto", whisper_cli_path: str = "") -> str:
    """Resolve effective Whisper backend: 'vulkan' (whisper.cpp), 'cuda' (faster-whisper), or 'cpu'."""
    pref = (preferred or "auto").strip().lower()
    if pref == "vulkan":
        return "vulkan" if find_whisper_cli(whisper_cli_path) is not None else "cpu"
    if pref == "cpu":
        return "cpu"
    if pref == "auto" and find_whisper_cli(whisper_cli_path) is not None:
        return "vulkan"
    if pref in {"auto", "cuda"}:
        try:
            import ctranslate2  # type: ignore[import-not-found]

            if ctranslate2.get_cuda_device_count() > 0:
                return "cuda"
        except Exception:
            pass
    return "cpu"


_GGML_MODEL_URLS: dict[str, str] = {
    "kotoba-whisper-v2.0": "https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0-ggml/resolve/main/ggml-kotoba-whisper-v2.0.bin",
    "kotoba-whisper-v2.0-q5_0": "https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0-ggml/resolve/main/ggml-kotoba-whisper-v2.0-q5_0.bin",
    "anime-whisper": "https://huggingface.co/Aratako/anime-whisper-ggml/resolve/main/ggml-anime-whisper.bin",
    "anime-whisper-q8_0": "https://huggingface.co/Aratako/anime-whisper-ggml/resolve/main/ggml-anime-whisper-q8_0.bin",
}


def _ggml_model_url(model_size: str) -> str:
    msize = (model_size or "base").strip().lower()
    if msize in _GGML_MODEL_URLS:
        return _GGML_MODEL_URLS[msize]
    return f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{msize}.bin"


def _is_parakeet_model(model_size: str) -> bool:
    ms = (model_size or "").strip().lower()
    return ms.startswith("parakeet-") or ms.startswith("nemo-parakeet-")


def _ensure_ggml_model(model_size: str) -> Path:
    import urllib.request

    msize = (model_size or "base").strip().lower()
    models_dir = default_state_dir() / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    target = models_dir / f"ggml-{msize}.bin"
    if target.is_file() and target.stat().st_size > 1_000_000:
        return target
    url = _ggml_model_url(msize)
    tmp = target.with_suffix(".bin.tmp")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(target)
    return target


def _parakeet_tokens_to_cues_and_words(
    tokens: list[str],
    timestamps: list[float],
    offset_sec: float = 0.0,
    max_cue_chars: int = 64,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert Parakeet TDT subword tokens + timestamps into clean subtitle cues and word tokens."""
    words_raw: list[tuple[str, float, float]] = []
    n = min(len(tokens), len(timestamps))
    for i in range(n):
        tok = str(tokens[i] or "")
        t0 = round(offset_sec + float(timestamps[i]), 3)
        t1 = round(offset_sec + float(timestamps[i + 1]), 3) if (i + 1) < n else round(t0 + 0.25, 3)
        t1 = max(t0 + 0.05, min(t1, t0 + 1.5))
        if not tok.strip():
            continue
        starts_new = (not words_raw) or tok.startswith((" ", "\u2581"))
        clean = tok.replace("\u2581", " ").strip()
        if not clean:
            continue
        if starts_new:
            words_raw.append((clean, t0, t1))
        else:
            pw, ps, pe = words_raw[-1]
            words_raw[-1] = (pw + clean, ps, max(pe, t1))

    words: list[dict[str, Any]] = []
    for w_txt, ws, we in words_raw:
        for norm in _tokenize_for_align(w_txt):
            words.append({"tok": norm, "start": ws, "end": we})

    cues: list[dict[str, Any]] = []
    buf: list[tuple[str, float, float]] = []
    buf_len = 0

    def _flush() -> None:
        nonlocal buf, buf_len
        if not buf:
            return
        text = " ".join(w[0] for w in buf).strip()
        s_s = buf[0][1]
        e_s = max(s_s + 0.25, buf[-1][2])
        cues.append({"start_sec": s_s, "end_sec": e_s, "start_str": format_hhmmss(s_s), "text": text})
        buf = []
        buf_len = 0

    for item in words_raw:
        w_txt, ws, we = item
        if buf:
            gap = ws - buf[-1][2]
            if gap > 0.85 or (buf_len + len(w_txt) + 1) > max_cue_chars or buf[-1][0].endswith((".", "!", "?", "。", "！", "？")):
                _flush()
        buf.append(item)
        buf_len += len(w_txt) + 1
    _flush()
    return cues, words


def _run_parakeet_onnx(
    path: Path,
    model_size: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, float]:
    """Run NVIDIA Parakeet TDT (e.g. parakeet-tdt-0.6b-v3) via onnx-asr + DirectML/CUDA/CPU ONNX Runtime."""
    import os

    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    try:
        import onnx_asr  # type: ignore[import-not-found]
        import onnxruntime as ort  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Optional dependency 'onnx-asr' is required for Parakeet TDT models. "
            "Install it with: pip install onnx-asr[hub] onnxruntime-directml"
        ) from exc

    ms = (model_size or "parakeet-tdt-0.6b-v3").strip().lower()
    repo_name = ms if ms.startswith("nemo-") else f"nemo-{ms}"

    avail = set(ort.get_available_providers())
    providers: list[str] = []
    for p_name in ("DmlExecutionProvider", "CoreMLExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"):
        if p_name in avail:
            providers.append(p_name)
    if not providers:
        providers = ["CPUExecutionProvider"]

    ffmpeg = _require_bin("ffmpeg")
    info = probe_media(path)
    dur = float(info.get("duration_sec") or 0.0)

    try:
        model = onnx_asr.load_model(repo_name, providers=providers)
    except TypeError:
        model = onnx_asr.load_model(repo_name)
    ts_model = model.with_timestamps() if hasattr(model, "with_timestamps") else model

    all_cues: list[dict[str, Any]] = []
    all_words: list[dict[str, Any]] = []
    chunk_sec = 45.0
    total_dur = max(dur, 1.0)

    with tempfile.TemporaryDirectory() as td:
        t_cur = 0.0
        idx_c = 0
        while t_cur < total_dur:
            wav_p = Path(td) / f"chunk_{idx_c:04d}.wav"
            _run_cmd(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-y",
                    "-ss",
                    f"{t_cur:.3f}",
                    "-t",
                    f"{chunk_sec:.3f}",
                    "-i",
                    str(path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(wav_p),
                ],
                timeout=180,
            )
            if wav_p.is_file() and wav_p.stat().st_size > 1000:
                res = ts_model.recognize(str(wav_p))
                if hasattr(res, "tokens") and hasattr(res, "timestamps") and res.tokens and res.timestamps:
                    c_part, w_part = _parakeet_tokens_to_cues_and_words(list(res.tokens), list(res.timestamps), offset_sec=t_cur)
                    all_cues.extend(c_part)
                    all_words.extend(w_part)
                else:
                    txt = str(getattr(res, "text", res) or "").strip()
                    if txt:
                        s_s = round(t_cur, 3)
                        e_s = round(min(total_dur, t_cur + chunk_sec), 3)
                        all_cues.append({"start_sec": s_s, "end_sec": e_s, "start_str": format_hhmmss(s_s), "text": txt})
                        toks = _tokenize_for_align(txt)
                        if toks:
                            span = max(0.2, e_s - s_s)
                            for k_i, tk in enumerate(toks):
                                all_words.append(
                                    {
                                        "tok": tk,
                                        "start": round(s_s + span * (k_i / len(toks)), 3),
                                        "end": round(s_s + span * ((k_i + 1) / len(toks)), 3),
                                    }
                                )
            t_cur += chunk_sec
            idx_c += 1

    return all_cues, all_words, "en", dur


def _dtw_preset_for_model(model_size: str) -> str | None:
    """Map a Kino/ggml model name to whisper-cli's --dtw preset name."""
    ms = (model_size or "").strip().lower()
    if ms.startswith("large-v3-turbo") or ms.startswith("large.v3.turbo"):
        return "large.v3.turbo"
    if ms.startswith("large-v3") or ms.startswith("large.v3"):
        return "large.v3"
    if ms.startswith("large-v2") or ms.startswith("large.v2"):
        return "large.v2"
    if ms.startswith("large-v1") or ms.startswith("large.v1"):
        return "large.v1"
    for base in ("tiny.en", "tiny", "base.en", "base", "small.en", "small", "medium.en", "medium"):
        if ms == base or ms.startswith(base + "-"):
            return base
    return None


def parse_whisper_cpp_json(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Parse whisper.cpp -ojf JSON output into (segment_cues, word_tokens, language), preferring t_dtw."""
    lang = str((data.get("result") or {}).get("language") or "")
    cues: list[dict[str, Any]] = []
    words: list[dict[str, Any]] = []
    for seg in data.get("transcription") or []:
        offs = seg.get("offsets") or {}
        s_sec = round(float(offs.get("from", 0)) / 1000.0, 3)
        e_sec = round(float(offs.get("to", 0)) / 1000.0, 3)
        txt = str(seg.get("text") or "").strip()

        # Merge whisper.cpp BPE subword pieces into whole words (leading space starts a new word)
        merged_pieces: list[tuple[str, float, float, bool]] = []
        has_dtw = False
        for tok_obj in seg.get("tokens") or []:
            raw_t = str(tok_obj.get("text") or "")
            if raw_t.startswith("[_") and raw_t.endswith("]"):
                continue
            if not raw_t.strip():
                continue
            t_offs = tok_obj.get("offsets") or {}
            ts0 = round(float(t_offs.get("from", offs.get("from", 0))) / 1000.0, 3)
            ts1 = round(float(t_offs.get("to", offs.get("to", 0))) / 1000.0, 3)
            t_dtw = tok_obj.get("t_dtw")
            piece_dtw = False
            if isinstance(t_dtw, (int, float)) and t_dtw >= 0:
                dtw_s = round(float(t_dtw) / 100.0, 3)
                ts0 = dtw_s
                ts1 = max(dtw_s + 0.08, ts1)
                has_dtw = True
                piece_dtw = True
            starts_new = (not merged_pieces) or raw_t[0].isspace()
            if starts_new:
                merged_pieces.append((raw_t.strip(), ts0, max(ts0 + 0.05, ts1), piece_dtw))
            else:
                prev_txt, prev_s, prev_e, prev_dtw = merged_pieces[-1]
                merged_pieces[-1] = (prev_txt + raw_t, prev_s, max(prev_e, ts1, ts0 + 0.05), prev_dtw or piece_dtw)

        raw_toks: list[tuple[list[str], float, float]] = []
        for piece_txt, ts0, ts1, _pd in merged_pieces:
            norms = _tokenize_for_align(piece_txt)
            if norms:
                raw_toks.append((norms, ts0, max(ts0 + 0.05, ts1)))

        # Clamp any stretched first-token gap across an instrumental intro/solo
        if len(raw_toks) >= 2 and (raw_toks[1][1] - raw_toks[0][1]) > 0.75:
            clamped = round(max(raw_toks[0][1], raw_toks[1][1] - 0.45), 3)
            raw_toks[0] = (raw_toks[0][0], clamped, max(clamped + 0.08, raw_toks[1][1]))

        seg_words: list[dict[str, Any]] = []
        for idx_r, (norms, ts0, ts1) in enumerate(raw_toks):
            next_s = raw_toks[idx_r + 1][1] if (idx_r + 1) < len(raw_toks) else max(ts1, e_sec)
            if has_dtw:
                end_t = round(max(ts0 + 0.06, min(next_s, ts0 + 1.5)), 3)
            else:
                end_t = round(max(ts0 + 0.05, ts1), 3)
            for norm in norms:
                w_item = {"tok": norm, "start": ts0, "end": end_t}
                seg_words.append(w_item)
                words.append(w_item)

        if txt:
            cue_s = seg_words[0]["start"] if (has_dtw and seg_words) else s_sec
            cue_e = max(cue_s + 0.25, e_sec, seg_words[-1]["end"] if seg_words else e_sec)
            cues.append(
                {
                    "start_sec": round(cue_s, 3),
                    "end_sec": round(cue_e, 3),
                    "start_str": format_hhmmss(cue_s),
                    "text": txt,
                }
            )
    return cues, words, lang


def _run_whisper_cpp(
    path: Path,
    model_size: str,
    language: str | None,
    whisper_cli_path: str = "",
    *,
    split_lines: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, float]:
    cli = find_whisper_cli(whisper_cli_path)
    if cli is None:
        raise FileNotFoundError("whisper-cli binary not found for Vulkan GPU acceleration")
    model_bin = _ensure_ggml_model(model_size)
    ffmpeg = _require_bin("ffmpeg")
    info = probe_media(path)
    dur = float(info.get("duration_sec") or 0.0)

    with tempfile.TemporaryDirectory() as td:
        wav_p = Path(td) / "audio.wav"
        out_prefix = Path(td) / "out"
        _run_cmd(
            [ffmpeg, "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_p)],
            timeout=180,
        )
        cmd = [str(cli), "-m", str(model_bin), "-f", str(wav_p), "-ojf", "-of", str(out_prefix)]
        dtw_preset = _dtw_preset_for_model(model_size)
        if dtw_preset:
            cmd.extend(["-nfa", "-dtw", dtw_preset])
        if split_lines:
            cmd.extend(["-ml", "52", "-sow"])
        if language:
            cmd.extend(["-l", str(language)])
        elif (model_size or "").strip().lower().startswith(("kotoba-whisper", "anime-whisper")):
            cmd.extend(["-l", "ja"])
        else:
            cmd.extend(["-l", "auto"])
        _run_cmd(cmd, timeout=300)
        json_p = Path(f"{out_prefix}.json")
        raw = json.loads(json_p.read_text(encoding="utf-8", errors="replace"))
        cues, words, lang = parse_whisper_cpp_json(raw)
    return cues, words, lang, dur


def transcribe_media(
    path: str | Path,
    *,
    query: str = "",
    regex: bool = False,
    model_size: str = "base",
    language: str | None = None,
    backend: str = "auto",
    whisper_cli_path: str = "",
    limit: int = 200,
) -> dict[str, Any]:
    """Locally transcribe speech via Vulkan whisper.cpp, NVIDIA CUDA, or CPU int8 faster-whisper (cached per file)."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")

    msize = (model_size or "base").strip()
    cache_p = _transcript_cache_path(p, msize)
    cached = False
    used_backend = detect_whisper_backend(backend, whisper_cli_path)

    if cache_p.is_file():
        data = json.loads(cache_p.read_text(encoding="utf-8"))
        cues = data.get("cues", [])
        detected_lang = data.get("language", "")
        used_backend = data.get("backend", used_backend)
        cached = True
    elif _is_parakeet_model(msize):
        cues, _words, detected_lang, _dur = _run_parakeet_onnx(p, msize)
        used_backend = "directml/onnx"
        cache_p.write_text(
            json.dumps({"source": str(p), "model": msize, "backend": used_backend, "language": detected_lang, "cues": cues}, ensure_ascii=False),
            encoding="utf-8",
        )
    elif used_backend == "vulkan":
        cues, _words, detected_lang, _dur = _run_whisper_cpp(
            p, msize, language, whisper_cli_path, split_lines=True
        )
        cache_p.write_text(
            json.dumps({"source": str(p), "model": msize, "backend": "vulkan", "language": detected_lang, "cues": cues}, ensure_ascii=False),
            encoding="utf-8",
        )
    else:
        try:
            import numpy as np
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Optional dependency 'faster-whisper' is not installed. "
                "Install it in Kino's Python environment with: pip install faster-whisper"
            ) from exc

        ffmpeg = _require_bin("ffmpeg")
        pcm_proc = _run_cmd(
            [ffmpeg, "-v", "error", "-i", str(p), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
            timeout=180,
        )
        audio_np = np.frombuffer(pcm_proc.stdout, dtype=np.float32).copy()

        dev = "cuda" if used_backend == "cuda" else "cpu"
        ctype = "float16" if dev == "cuda" else "int8"
        model = WhisperModel(msize, device=dev, compute_type=ctype)
        segments, info = model.transcribe(audio_np, language=language or None, vad_filter=True)
        cues = []
        for seg in segments:
            txt = (seg.text or "").strip()
            if not txt:
                continue
            s_sec = round(float(seg.start), 3)
            e_sec = round(float(seg.end), 3)
            cues.append(
                {
                    "start_sec": s_sec,
                    "end_sec": e_sec,
                    "start_str": format_hhmmss(s_sec),
                    "text": txt,
                }
            )
        detected_lang = getattr(info, "language", "") or ""
        cache_p.write_text(
            json.dumps({"source": str(p), "model": msize, "backend": used_backend, "language": detected_lang, "cues": cues}, ensure_ascii=False),
            encoding="utf-8",
        )

    q = (query or "").strip()
    if q:
        if regex:
            rx = re.compile(q, re.IGNORECASE)
            filtered = [c for c in cues if rx.search(c["text"])]
        else:
            qf = q.casefold()
            filtered = [c for c in cues if qf in c["text"].casefold()]
    else:
        filtered = cues

    cap = min(50000, max(1, int(limit)))
    return {
        "path": str(p),
        "model": msize,
        "backend": used_backend,
        "language": detected_lang,
        "cached": cached,
        "total_cues": len(cues),
        "matched_cues": len(filtered),
        "cues": filtered[:cap],
    }


def _fmt_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def cues_to_srt(cues: list[dict[str, Any]]) -> str:
    """Convert timestamped cues into standard SubRip (.srt) format."""
    blocks: list[str] = []
    for i, c in enumerate(cues, start=1):
        start_s = _fmt_srt_ts(float(c.get("start_sec", 0.0)))
        end_s = _fmt_srt_ts(max(float(c.get("start_sec", 0.0)) + 0.2, float(c.get("end_sec", 0.0))))
        text = str(c.get("text") or "").strip()
        if not text:
            continue
        blocks.append(f"{i}\n{start_s} --> {end_s}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def generate_subtitles_srt(
    path: str | Path,
    *,
    output_path: str | Path | None = None,
    save_beside_video: bool = True,
    model_size: str = "base",
    language: str | None = None,
    backend: str = "auto",
    whisper_cli_path: str = "",
) -> dict[str, Any]:
    """Auto-generate a standard .srt subtitle file via cached Vulkan/CUDA/CPU Whisper transcription."""
    p = Path(path).resolve()
    res = transcribe_media(
        p,
        model_size=model_size,
        language=language,
        backend=backend,
        whisper_cli_path=whisper_cli_path,
        limit=50000,
    )
    srt_text = cues_to_srt(res["cues"])
    if output_path:
        out_p = Path(output_path)
    elif save_beside_video:
        out_p = p.with_suffix(".kino.srt")
    else:
        sub_dir = default_state_dir() / "subtitles"
        sub_dir.mkdir(parents=True, exist_ok=True)
        out_p = sub_dir / f"{p.stem}.kino.srt"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(srt_text, encoding="utf-8")
    return {
        "source": str(p),
        "srt_path": str(out_p),
        "model": res["model"],
        "backend": res.get("backend", "cpu"),
        "language": res["language"],
        "cached": res["cached"],
        "total_cues": res["total_cues"],
        "cues": res["cues"],
    }


_WORD_TOK_RE = re.compile(r"[a-z0-9]+|[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]")
_SECTION_HDR_RE = re.compile(r"^\s*\[[^\]]{1,40}\]\s*$")


def _tokenize_for_align(text: str) -> list[str]:
    cleaned = (text or "").casefold().replace("\u2019", "'").replace("'", "")
    return _WORD_TOK_RE.findall(cleaned)


def _transcribe_words(
    path: Path,
    model_size: str = "base",
    language: str | None = None,
    backend: str = "auto",
    whisper_cli_path: str = "",
) -> tuple[list[dict[str, Any]], float]:
    """Run (and cache) Vulkan whisper.cpp or faster-whisper with word_timestamps=True for lyric/script alignment."""
    st = path.stat()
    cache_dir = default_state_dir() / "transcripts"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem)[:60]
    cache_p = cache_dir / f"{safe_stem}_{st.st_size}_{int(st.st_mtime)}_{model_size}_words_v3.json"

    if cache_p.is_file():
        data = json.loads(cache_p.read_text(encoding="utf-8"))
        return data.get("words", []), float(data.get("duration", 0.0))

    if _is_parakeet_model(model_size):
        _cues, words, _lang, dur = _run_parakeet_onnx(path, model_size)
        cache_p.write_text(json.dumps({"source": str(path), "duration": dur, "words": words}, ensure_ascii=False), encoding="utf-8")
        return words, dur

    used_backend = detect_whisper_backend(backend, whisper_cli_path)
    if used_backend == "vulkan":
        _cues, words, _lang, dur = _run_whisper_cpp(path, model_size, language, whisper_cli_path)
        cache_p.write_text(json.dumps({"source": str(path), "duration": dur, "words": words}, ensure_ascii=False), encoding="utf-8")
        return words, dur

    try:
        import numpy as np
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Optional dependency 'faster-whisper' is not installed. "
            "Install it with: pip install faster-whisper"
        ) from exc

    ffmpeg = _require_bin("ffmpeg")
    pcm_proc = _run_cmd(
        [ffmpeg, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
        timeout=180,
    )
    audio_np = np.frombuffer(pcm_proc.stdout, dtype=np.float32).copy()
    dur = round(len(audio_np) / 16000.0, 3)

    dev = "cuda" if used_backend == "cuda" else "cpu"
    ctype = "float16" if dev == "cuda" else "int8"
    model = WhisperModel(model_size, device=dev, compute_type=ctype)
    segments, _info = model.transcribe(audio_np, language=language or None, word_timestamps=True, vad_filter=False)
    words: list[dict[str, Any]] = []
    for seg in segments:
        seg_words = getattr(seg, "words", None) or []
        if seg_words:
            for w in seg_words:
                for tok in _tokenize_for_align(getattr(w, "word", "")):
                    words.append({"tok": tok, "start": round(float(w.start), 3), "end": round(float(w.end), 3)})
        else:
            toks = _tokenize_for_align(getattr(seg, "text", ""))
            if toks:
                span = max(0.2, float(seg.end) - float(seg.start))
                for idx_t, tok in enumerate(toks):
                    t0 = float(seg.start) + span * (idx_t / len(toks))
                    t1 = float(seg.start) + span * ((idx_t + 1) / len(toks))
                    words.append({"tok": tok, "start": round(t0, 3), "end": round(t1, 3)})

    cache_p.write_text(json.dumps({"source": str(path), "duration": dur, "words": words}, ensure_ascii=False), encoding="utf-8")
    return words, dur


def _word_match_score(a: str, b: str) -> float:
    if a == b:
        return 3.0
    if len(a) >= 3 and len(b) >= 3:
        if a.startswith(b[:3]) or b.startswith(a[:3]):
            # Light phonetic/stem credit (e.g. mines/minds, smoove/smoover, mining/minding)
            common = sum(1 for ch in set(a) if ch in b)
            if common >= max(2, min(len(a), len(b)) - 2):
                return 1.2
    return -1.5


def align_lyrics_with_words(
    lyrics_text: str,
    words: list[dict[str, Any]],
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Monotonically align pasted lyric lines to a Whisper word timeline using global DP + interpolation."""
    raw_lines = [ln.strip() for ln in (lyrics_text or "").splitlines()]
    lines = [ln for ln in raw_lines if ln and not _SECTION_HDR_RE.match(ln)]
    if not lines:
        raise ValueError("Lyrics text is empty")

    # Build flat token stream for lyrics while tracking each line's [tok_start, tok_end)
    lyric_toks: list[str] = []
    line_spans: list[tuple[int, int]] = []
    for ln in lines:
        s_i = len(lyric_toks)
        toks = _tokenize_for_align(ln)
        lyric_toks.extend(toks)
        line_spans.append((s_i, len(lyric_toks)))

    word_toks = [str(w["tok"]) for w in words]
    matched_word_for_tok: list[int | None] = [None] * len(lyric_toks)

    n_l = len(lyric_toks)
    n_w = len(word_toks)
    if n_l and n_w and (n_l * n_w) <= 2_500_000:
        # Global Needleman-Wunsch DP maximizes total matched words (prevents greedy chorus-skipping)
        gap_l = -0.35  # skipping an unmatched lyric token (e.g. dropped chant/ad-lib)
        gap_w = -0.35  # skipping an extra Whisper token
        dp = [[0.0] * (n_w + 1) for _ in range(n_l + 1)]
        bt = [[0] * (n_w + 1) for _ in range(n_l + 1)]  # 1=diag, 2=up(skip lyric), 3=left(skip word)
        for i in range(1, n_l + 1):
            dp[i][0] = i * gap_l
            bt[i][0] = 2
        for j in range(1, n_w + 1):
            dp[0][j] = j * gap_w
            bt[0][j] = 3
        for i in range(1, n_l + 1):
            lt = lyric_toks[i - 1]
            lt_len = len(lt)
            lt_p3 = lt[:3] if lt_len >= 3 else ""
            lt_set = set(lt) if lt_len >= 3 else None
            dp_i = dp[i]
            dp_prev = dp[i - 1]
            bt_i = bt[i]
            for j in range(1, n_w + 1):
                wt = word_toks[j - 1]
                if lt == wt:
                    score = 3.0
                elif lt_p3 and len(wt) >= 3 and (wt.startswith(lt_p3) or lt.startswith(wt[:3])):
                    common = sum(1 for ch in lt_set if ch in wt)  # type: ignore[union-attr]
                    score = 1.2 if common >= max(2, min(lt_len, len(wt)) - 2) else -1.5
                else:
                    score = -1.5
                s_diag = dp_prev[j - 1] + score
                s_up = dp_prev[j] + gap_l
                s_left = dp_i[j - 1] + gap_w
                if s_diag >= s_up and s_diag >= s_left:
                    dp_i[j] = s_diag
                    bt_i[j] = 1
                elif s_up >= s_left:
                    dp_i[j] = s_up
                    bt_i[j] = 2
                else:
                    dp_i[j] = s_left
                    bt_i[j] = 3

        # Traceback and keep only genuine positive-scoring word matches
        i, j = n_l, n_w
        while i > 0 or j > 0:
            move = bt[i][j]
            if move == 1:
                if _word_match_score(lyric_toks[i - 1], word_toks[j - 1]) > 0:
                    matched_word_for_tok[i - 1] = j - 1
                i -= 1
                j -= 1
            elif move == 2:
                i -= 1
            else:
                j -= 1
    elif n_l and n_w:
        # Memory-bounded fallback for very long movie scripts (> ~1500x1500 tokens)
        from difflib import SequenceMatcher

        sm = SequenceMatcher(None, lyric_toks, word_toks, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    matched_word_for_tok[i1 + k] = j1 + k

    # Derive anchor (start, end) + unmatched token count for each line
    anchors: list[tuple[float, float] | None] = []
    unmatched_counts: list[int] = []
    for s_i, e_i in line_spans:
        hit_positions = [(k, matched_word_for_tok[k]) for k in range(s_i, e_i) if matched_word_for_tok[k] is not None]
        if hit_positions:
            first_w = words[hit_positions[0][1]]  # type: ignore[index]
            last_w = words[hit_positions[-1][1]]  # type: ignore[index]
            anchors.append((float(first_w["start"]), max(float(first_w["start"]) + 0.4, float(last_w["end"]))))
            unmatched_counts.append(max(0, (e_i - s_i) - len(hit_positions)))
        else:
            anchors.append(None)
            unmatched_counts.append(0)

    # Interpolate any unanchored lines smoothly between neighboring anchors (or across [0, duration])
    total_dur = max(float(duration_sec or 0.0), (float(words[-1]["end"]) if words else len(lines) * 3.0))
    n_lines = len(lines)
    resolved: list[tuple[float, float]] = [(0.0, 0.0)] * n_lines

    i = 0
    while i < n_lines:
        if anchors[i] is not None:
            resolved[i] = anchors[i]  # type: ignore[assignment]
            i += 1
            continue
        run_start = i
        while i < n_lines and anchors[i] is None:
            i += 1
        run_end = i  # exclusive
        t_left = resolved[run_start - 1][1] if run_start > 0 else 0.0
        t_right = anchors[run_end][0] if (run_end < n_lines and anchors[run_end] is not None) else total_dur
        if t_right <= t_left:
            t_right = t_left + (run_end - run_start) * 2.5
        step = (t_right - t_left) / (run_end - run_start)
        for k in range(run_start, run_end):
            s_t = t_left + (k - run_start) * step
            e_t = s_t + max(0.3, step * 0.92)
            resolved[k] = (s_t, e_t)

    # Extend lines that have unmatched ad-libs/chants (e.g. "(ever and ever, coal forever)") into available gap
    for idx in range(n_lines):
        if unmatched_counts[idx] >= 2:
            s_t, e_t = resolved[idx]
            next_s = resolved[idx + 1][0] if (idx + 1) < n_lines else total_dur
            avail = (next_s - 0.15) - e_t
            if avail > 0.15:
                extra = min(avail, unmatched_counts[idx] * 0.6)
                resolved[idx] = (s_t, e_t + extra)

    # Enforce strict monotonic non-overlapping order
    cues: list[dict[str, Any]] = []
    prev_end = 0.0
    for ln, (s_t, e_t) in zip(lines, resolved):
        s_clean = max(prev_end, round(s_t, 3))
        e_clean = max(s_clean + 0.35, round(e_t, 3))
        prev_end = e_clean
        cues.append(
            {
                "start_sec": s_clean,
                "end_sec": e_clean,
                "start_str": format_hhmmss(s_clean),
                "text": ln,
            }
        )
    return cues


def align_lyrics_to_srt(
    path: str | Path,
    lyrics_text: str,
    *,
    output_path: str | Path | None = None,
    save_beside_video: bool = True,
    model_size: str = "base",
    language: str | None = None,
    backend: str = "auto",
    whisper_cli_path: str = "",
) -> dict[str, Any]:
    """Align pasted lyrics text to a video/song using Vulkan/CUDA/CPU Whisper word timestamps and export .srt."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    words, dur = _transcribe_words(p, model_size=model_size, language=language, backend=backend, whisper_cli_path=whisper_cli_path)
    cues = align_lyrics_with_words(lyrics_text, words, dur)
    srt_text = cues_to_srt(cues)

    if output_path:
        out_p = Path(output_path)
    elif save_beside_video:
        out_p = p.with_suffix(".lyrics.srt")
    else:
        sub_dir = default_state_dir() / "subtitles"
        sub_dir.mkdir(parents=True, exist_ok=True)
        out_p = sub_dir / f"{p.stem}.lyrics.srt"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(srt_text, encoding="utf-8")
    return {
        "source": str(p),
        "srt_path": str(out_p),
        "model": model_size,
        "total_cues": len(cues),
        "words_detected": len(words),
        "cues": cues,
    }
