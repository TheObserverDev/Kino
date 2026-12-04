from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from kino.ipc import KinoIpcServer, send_ipc_command
from kino.libmpv_loader import prepare_libmpv_environment
from kino.mcp_server import handle_rpc_request
from kino.media import (
    build_contact_sheet,
    export_audio,
    export_clip,
    export_gif,
    extract_frames,
    extract_subtitles,
    probe_media,
)
from kino.state import (
    KinoState,
    discover_sibling_media,
    load_m3u_playlist,
    natural_sort_key,
    save_m3u_playlist,
)


@pytest.fixture(scope="module")
def sample_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("kino_media")
    vid = d / "ep_01_demo.mp4"
    subprocess.check_call(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24:duration=4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(vid),
        ]
    )
    srt = vid.with_suffix(".srt")
    srt.write_text(
        "1\n00:00:00,200 --> 00:00:01,500\nWelcome to Kino player!\n\n"
        "2\n00:00:02,000 --> 00:00:03,500\nAbsolute cinema — palettegen GIF ready.\n",
        encoding="utf-8",
    )
    return vid


def test_probe_subtitles_frames_sheet_clip_and_gif(sample_video: Path, tmp_path: Path) -> None:
    # 1. Probe
    info = probe_media(sample_video)
    assert 3.5 <= info["duration_sec"] <= 4.5
    assert info["video_tracks"][0]["width"] == 320
    assert info["video_tracks"][0]["height"] == 180
    assert len(info["audio_tracks"]) == 1
    est = info["est_tokens"]
    assert est["raw_video_standard"] > 0 and est["contact_sheet_4x3"] == 1400
    assert est["recommended_strategy"] == "raw_ok"

    # 2. Subtitle search (sidecar .srt)
    subs = extract_subtitles(sample_video, query="cinema")
    assert subs["total_cues"] == 2
    assert subs["matched_cues"] == 1
    assert subs["cues"][0]["start_sec"] == 2.0

    # 3. Extract frames
    fr = extract_frames(sample_video, [0.5, 2.5], output_dir=tmp_path / "frames", width=320)
    assert len(fr["frames"]) == 2
    assert Path(fr["frames"][0]["path"]).is_file()

    # 4. Contact sheet (2x2) + zoomed exact_seek + scenes mode
    sheet = build_contact_sheet(sample_video, cols=2, rows=2, tile_width=200, output_path=tmp_path / "sheet.jpg")
    sheet_p = Path(sheet["output_path"])
    assert sheet_p.is_file()
    assert sheet["exact_seek"] is True
    with Image.open(sheet_p) as im:
        assert im.width > 380 and im.height > 200

    scene_sheet = build_contact_sheet(sample_video, cols=2, rows=2, mode="scenes", output_path=tmp_path / "scenes.jpg")
    assert Path(scene_sheet["output_path"]).is_file()

    # 5. Export MP4 clip
    clip = export_clip(sample_video, 0.5, 2.5, output_path=tmp_path / "clip.mp4", reencode=True)
    clip_p = Path(clip["output_path"])
    assert clip_p.is_file() and clip["size_bytes"] > 1000
    clip_probe = probe_media(clip_p)
    assert 1.5 <= clip_probe["duration_sec"] <= 2.5

    # 6. Export two-pass palettegen animated GIF
    gif = export_gif(sample_video, 0.5, 2.5, output_path=tmp_path / "out.gif", fps=12, width=240)
    gif_p = Path(gif["output_path"])
    assert gif_p.is_file() and gif["size_bytes"] > 1000
    assert gif_p.read_bytes()[:6] in {b"GIF89a", b"GIF87a"}
    with Image.open(gif_p) as gim:
        assert getattr(gim, "is_animated", False) is True
        assert getattr(gim, "n_frames", 1) >= 15

    # 7. Export audio-only MP3 snippet
    aud = export_audio(sample_video, 0.5, 2.5, output_path=tmp_path / "out.mp3", fmt="mp3")
    aud_p = Path(aud["output_path"])
    assert aud_p.is_file() and aud["size_bytes"] > 1000
    aud_probe = probe_media(aud_p)
    assert len(aud_probe["video_tracks"]) == 0
    assert len(aud_probe["audio_tracks"]) == 1
    assert 1.5 <= aud_probe["duration_sec"] <= 2.5


def test_state_natural_sorting_and_m3u_playlists(tmp_path: Path) -> None:
    # Natural episode sorting: Ep 2 before Ep 10
    names = ["Show Ep 10.mkv", "Show Ep 2.mkv", "Show Ep 1.mkv"]
    assert sorted(names, key=natural_sort_key) == ["Show Ep 1.mkv", "Show Ep 2.mkv", "Show Ep 10.mkv"]

    folder = tmp_path / "season1"
    folder.mkdir()
    for n in names:
        (folder / n).write_bytes(b"fake")
    sibs = discover_sibling_media(folder / "Show Ep 2.mkv")
    assert [Path(x).name for x in sibs] == ["Show Ep 1.mkv", "Show Ep 2.mkv", "Show Ep 10.mkv"]

    m3u = save_m3u_playlist(tmp_path / "list.m3u8", sibs)
    assert load_m3u_playlist(m3u) == sibs

    st = KinoState(tmp_path / "state.db")
    st.set_setting("gif_fps", "20")
    assert st.get_setting("gif_fps") == "20"
    st.upsert_history(folder / "Show Ep 2.mkv", position_sec=142.5, duration_sec=1440.0, speed=1.25)
    got = st.get_file_state(folder / "Show Ep 2.mkv")
    assert got is not None and got["position_sec"] == 142.5 and got["speed"] == 1.25
    assert len(st.list_recent()) == 1


def test_ipc_roundtrip_and_mcp_stdio_headless(sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KINO_STATE_DIR", str(tmp_path / "kino_state"))

    # 1. IPC server + client round-trip
    seen: list[tuple[str, dict]] = []
    srv = KinoIpcServer(lambda cmd, params: (seen.append((cmd, params)) or {"ok_cmd": cmd, "ts": params.get("timestamp_sec")}))
    srv.start()
    try:
        res = send_ipc_command("open_and_play", {"path": str(sample_video), "timestamp_sec": 12.5})
        assert res["ok_cmd"] == "open_and_play" and res["ts"] == 12.5
    finally:
        srv.stop()

    # 2. MCP tools/list & direct tool call
    listed = handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert listed is not None and len(listed["result"]["tools"]) == 16

    # 2a. Cached kino_transcribe query filtering works even without faster-whisper installed
    from kino.media import _transcript_cache_path

    cpath = _transcript_cache_path(sample_video, "base")
    cpath.write_text(
        json.dumps(
            {
                "source": str(sample_video),
                "model": "base",
                "language": "en",
                "cues": [
                    {"start_sec": 1.0, "end_sec": 2.0, "start_str": "00:01", "text": "Hello world"},
                    {"start_sec": 2.5, "end_sec": 3.5, "start_str": "00:02", "text": "Glowing butterfly perched"},
                ],
            }
        ),
        encoding="utf-8",
    )
    tr_rpc = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 24,
            "method": "tools/call",
            "params": {"name": "kino_transcribe", "arguments": {"path": str(sample_video), "query": "butterfly"}},
        }
    )
    assert tr_rpc is not None and tr_rpc["result"]["isError"] is False
    tr_data = json.loads(tr_rpc["result"]["content"][0]["text"])
    assert tr_data["cached"] is True and tr_data["matched_cues"] == 1 and tr_data["cues"][0]["start_sec"] == 2.5

    # 2b. Auto-generate .srt from cached transcript produces valid SubRip
    from kino.media import generate_subtitles_srt

    gen = generate_subtitles_srt(sample_video, output_path=tmp_path / "auto.srt", model_size="base")
    srt_p = Path(gen["srt_path"])
    assert srt_p.is_file() and gen["total_cues"] == 2
    srt_body = srt_p.read_text(encoding="utf-8")
    assert "00:00:02,500 --> 00:00:03,500" in srt_body and "Glowing butterfly perched" in srt_body

    probe_rpc = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "kino_probe_media", "arguments": {"path": str(sample_video)}},
        }
    )
    assert probe_rpc is not None and probe_rpc["result"]["isError"] is False
    assert json.loads(probe_rpc["result"]["content"][0]["text"])["video_tracks"][0]["width"] == 320

    # 2b. kino_contact_sheet returns inline MCP ImageContent by default (and respects inline_image=False)
    import base64

    sheet_rpc = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 22,
            "method": "tools/call",
            "params": {"name": "kino_contact_sheet", "arguments": {"path": str(sample_video), "cols": 2, "rows": 2, "output_path": str(tmp_path / "rpc_sheet.jpg")}},
        }
    )
    assert sheet_rpc is not None and sheet_rpc["result"]["isError"] is False
    content = sheet_rpc["result"]["content"]
    assert len(content) == 2 and content[1]["type"] == "image" and content[1]["mimeType"] == "image/jpeg"
    assert base64.b64decode(content[1]["data"])[:3] == b"\xff\xd8\xff"

    sheet_no_img = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 23,
            "method": "tools/call",
            "params": {"name": "kino_contact_sheet", "arguments": {"path": str(sample_video), "cols": 2, "rows": 2, "inline_image": False, "output_path": str(tmp_path / "rpc_sheet2.jpg")}},
        }
    )
    assert sheet_no_img is not None and len(sheet_no_img["result"]["content"]) == 1

    # 3. Subprocess launcher.py --mcp under Windows cp1252 (proves zero GUI/Qt imports & UTF-8 safety)
    launcher = Path(__file__).resolve().parent.parent / "launcher.py"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "kino_search_subtitles", "arguments": {"path": str(sample_video), "query": "cinema"}}},
    ]
    proc = subprocess.run(
        [sys.executable, str(launcher), "--mcp"],
        input=("\n".join(json.dumps(r) for r in reqs) + "\n").encode("utf-8"),
        capture_output=True,
        env=dict(os.environ, PYTHONIOENCODING="cp1252"),
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    out = [json.loads(ln) for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert out[0]["result"]["serverInfo"]["name"] == "kino-mcp"
    sub_res = json.loads(out[1]["result"]["content"][0]["text"])
    assert "—" in sub_res["cues"][0]["text"]


def test_libmpv_loads_on_host() -> None:
    prepare_libmpv_environment()
    import mpv  # type: ignore[import-untyped]

    assert hasattr(mpv, "MPV")


def test_align_lyrics_monotonic_and_interpolated() -> None:
    from kino.media import align_lyrics_with_words

    lyrics = """
    [Verse 1]
    Stars across the quiet sky
    Unheard bridge line in the middle
    [Chorus]
    Glowing butterfly take flight
    """
    # Simulated Whisper word timeline (matches line 1 at 10s..12s and line 3 at 20s..23s; line 2 missing -> interpolated)
    words = [
        {"tok": "stars", "start": 10.0, "end": 10.5},
        {"tok": "across", "start": 10.6, "end": 11.0},
        {"tok": "the", "start": 11.0, "end": 11.2},
        {"tok": "quiet", "start": 11.3, "end": 11.7},
        {"tok": "sky", "start": 11.8, "end": 12.2},
        {"tok": "glowing", "start": 20.0, "end": 20.8},
        {"tok": "butterfly", "start": 20.9, "end": 21.8},
        {"tok": "take", "start": 21.9, "end": 22.3},
        {"tok": "flight", "start": 22.4, "end": 23.0},
    ]
    cues = align_lyrics_with_words(lyrics, words, duration_sec=30.0)
    assert [c["text"] for c in cues] == [
        "Stars across the quiet sky",
        "Unheard bridge line in the middle",
        "Glowing butterfly take flight",
    ]
    assert cues[0]["start_sec"] == 10.0 and cues[0]["end_sec"] == 12.2
    assert 12.2 <= cues[1]["start_sec"] < cues[1]["end_sec"] <= 20.0
    assert cues[2]["start_sec"] == 20.0 and cues[2]["end_sec"] == 23.0

    # Verify whisper.cpp -ojf JSON parser extracts both segment cues and word tokens
    from kino.media import parse_whisper_cpp_json

    sample_ojf = {
        "result": {"language": "en"},
        "transcription": [
            {
                "offsets": {"from": 1500, "to": 3200},
                "text": " Glowing butterfly",
                "tokens": [
                    {"text": "[_BEG_]", "offsets": {"from": 1500, "to": 1500}},
                    {"text": " Glowing", "offsets": {"from": 1500, "to": 2200}},
                    {"text": " butterfly", "offsets": {"from": 2200, "to": 3200}},
                ],
            }
        ],
    }
    seg_cues, tok_words, lang = parse_whisper_cpp_json(sample_ojf)
    assert lang == "en" and len(seg_cues) == 1 and seg_cues[0]["start_sec"] == 1.5
    assert [w["tok"] for w in tok_words] == ["glowing", "butterfly"]


def test_whisper_dtw_lead_clamp_and_contraction_tokens() -> None:
    from kino.media import _dtw_preset_for_model, _tokenize_for_align, parse_whisper_cpp_json

    assert _dtw_preset_for_model("large-v3-turbo-q5_0") == "large.v3.turbo"
    assert _dtw_preset_for_model("large-v3-turbo-q8_0") == "large.v3.turbo"
    assert _dtw_preset_for_model("base") == "base"
    assert _dtw_preset_for_model("custom-unknown") is None

    # Contractions match informal apostrophe-free lyrics 1:1
    assert _tokenize_for_align("we're it’s I'm ain't") == ["were", "its", "im", "aint"]

    # t_dtw (centiseconds) overrides stretched segment offsets and clamps solo lead-in gaps
    dtw_ojf = {
        "result": {"language": "en"},
        "transcription": [
            {
                "offsets": {"from": 0, "to": 11480},
                "text": " I remember the days",
                "tokens": [
                    {"text": "[_BEG_]", "offsets": {"from": 0, "to": 0}, "t_dtw": -1},
                    {"text": " I", "offsets": {"from": 90, "to": 8000}, "t_dtw": 802},
                    {"text": " remember", "offsets": {"from": 8000, "to": 8470}, "t_dtw": 836},
                    {"text": " the", "offsets": {"from": 8540, "to": 8700}, "t_dtw": 852},
                    {"text": " days", "offsets": {"from": 8700, "to": 8960}, "t_dtw": 894},
                ],
            },
            {
                "offsets": {"from": 37260, "to": 46180},
                "text": " What the news",
                "tokens": [
                    {"text": " What", "offsets": {"from": 37350, "to": 38070}, "t_dtw": 4080},
                    {"text": " the", "offsets": {"from": 38070, "to": 38680}, "t_dtw": 4338},
                    {"text": " news", "offsets": {"from": 38680, "to": 39490}, "t_dtw": 4364},
                ],
            },
        ],
    }
    seg_cues, tok_words, _lang = parse_whisper_cpp_json(dtw_ojf)
    assert seg_cues[0]["start_sec"] == 8.02
    assert tok_words[0]["start"] == 8.02
    # 'What' (40.80) before 'the' (43.38) is clamped to 42.93 so it doesn't bleed into the solo
    assert seg_cues[1]["start_sec"] == 42.93
    assert tok_words[4]["start"] == 42.93


def test_bpe_subword_merge_dp_repeated_chorus_and_trailing_adlib() -> None:
    from kino.media import align_lyrics_with_words, parse_whisper_cpp_json

    # 1. BPE subwords without leading space merge into whole words (" we" + "'re" -> "were")
    bpe_ojf = {
        "result": {"language": "en"},
        "transcription": [
            {
                "offsets": {"from": 1000, "to": 2500},
                "text": " Baby we're going down",
                "tokens": [
                    {"text": " Baby", "offsets": {"from": 1000, "to": 1400}, "t_dtw": 100},
                    {"text": " we", "offsets": {"from": 1400, "to": 1600}, "t_dtw": 140},
                    {"text": "'re", "offsets": {"from": 1600, "to": 1750}, "t_dtw": 160},
                    {"text": " going", "offsets": {"from": 1750, "to": 2100}, "t_dtw": 175},
                    {"text": " down", "offsets": {"from": 2100, "to": 2500}, "t_dtw": 210},
                ],
            }
        ],
    }
    _cues, bpe_words, _lang = parse_whisper_cpp_json(bpe_ojf)
    assert [w["tok"] for w in bpe_words] == ["baby", "were", "going", "down"]

    # 2. Global DP does NOT skip a repeated final chorus when a single earlier line was dropped by Whisper,
    #    and extends a line with unmatched trailing ad-libs into the gap before the next line.
    lyrics = """
    we still mining coal forever (ever and ever, coal forever)
    im in these god damn mines
    and I have lost my mind
    [CHORUS]
    Cause I am the smoove off
    And you are the shoulders
    im in these god damn mines
    and I have lost my mind
    """
    words = [
        {"tok": "we", "start": 135.0, "end": 135.2},
        {"tok": "still", "start": 135.2, "end": 135.5},
        {"tok": "mining", "start": 135.5, "end": 135.9},
        {"tok": "coal", "start": 135.9, "end": 136.3},
        {"tok": "forever", "start": 136.3, "end": 136.7},
        # 2.9s gap here for "(ever and ever, coal forever)"
        {"tok": "im", "start": 139.6, "end": 139.8},
        {"tok": "in", "start": 139.8, "end": 140.0},
        {"tok": "these", "start": 140.0, "end": 140.4},
        {"tok": "goddamn", "start": 140.4, "end": 141.0},
        {"tok": "minds", "start": 141.0, "end": 141.5},
        # Notice: "and I have lost my mind" is DROPPED here and only appears at 166s!
        {"tok": "cause", "start": 153.2, "end": 153.5},
        {"tok": "i", "start": 153.5, "end": 153.7},
        {"tok": "am", "start": 153.7, "end": 153.9},
        {"tok": "the", "start": 153.9, "end": 154.1},
        {"tok": "smoover", "start": 154.1, "end": 154.5},
        {"tok": "and", "start": 154.8, "end": 155.0},
        {"tok": "you", "start": 155.0, "end": 155.3},
        {"tok": "are", "start": 155.3, "end": 155.5},
        {"tok": "the", "start": 155.5, "end": 156.0},
        {"tok": "shoulders", "start": 156.0, "end": 156.5},
        {"tok": "im", "start": 162.5, "end": 162.9},
        {"tok": "in", "start": 162.9, "end": 163.2},
        {"tok": "these", "start": 163.2, "end": 163.8},
        {"tok": "goddamn", "start": 163.8, "end": 165.1},
        {"tok": "minds", "start": 165.1, "end": 165.9},
        {"tok": "and", "start": 166.2, "end": 166.4},
        {"tok": "i", "start": 166.4, "end": 166.6},
        {"tok": "have", "start": 166.6, "end": 166.9},
        {"tok": "lost", "start": 166.9, "end": 167.3},
        {"tok": "my", "start": 167.3, "end": 167.7},
        {"tok": "mind", "start": 167.7, "end": 168.0},
    ]
    cues = align_lyrics_with_words(lyrics, words, duration_sec=175.0)
    # Line 0 extends past 136.7 into the 139.6 gap for its trailing ad-lib
    assert cues[0]["end_sec"] > 138.5 and cues[0]["end_sec"] <= 139.5
    # Final chorus ("Cause I am the smoove off") MUST lock onto 153.2, NOT get pushed after 168s!
    assert cues[3]["text"] == "Cause I am the smoove off"
    assert abs(cues[3]["start_sec"] - 153.2) < 0.2
    assert cues[-1]["text"] == "and I have lost my mind"
    assert abs(cues[-1]["start_sec"] - 166.2) < 0.2


def test_bughunt_regressions_vtt_m3u_gif_subs_and_mcp_notifications(sample_video: Path, tmp_path: Path) -> None:
    from kino.media import export_gif, parse_srt_text

    # 1. WebVTT MM:SS.mmm (no hours) parses cleanly
    vtt = "WEBVTT\n\n01:23.450 --> 01:25.100\nShort VTT timestamp\n"
    vtt_cues = parse_srt_text(vtt)
    assert len(vtt_cues) == 1 and vtt_cues[0]["start_sec"] == 83.45 and vtt_cues[0]["end_sec"] == 85.1

    # 2. M3U with UTF-8 BOM and file:/// URI loads cleanly
    m3u_p = tmp_path / "bom.m3u8"
    uri = sample_video.as_uri()
    m3u_p.write_text(f"\ufeff#EXTM3U\n#EXTINF:-1,Clip\n{uri}\n", encoding="utf-8")
    loaded = load_m3u_playlist(m3u_p)
    assert len(loaded) == 1 and Path(loaded[0]).resolve() == sample_video.resolve()

    # 3. GIF with burn_subtitles=True works with -copyts and sidecar .srt
    gif_res = export_gif(sample_video, 0.5, 2.5, output_path=tmp_path / "burned.gif", fps=8, width=240, burn_subtitles=True)
    assert Path(gif_res["output_path"]).is_file() and gif_res["size_bytes"] > 500

    # 4. JSON-RPC 2.0 notifications (without 'id') return None instead of -32601 error
    assert handle_rpc_request({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}) is None


def test_new_mcp_qol_tools_sub_context_history_osd_playlist_and_live_frame(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    from PIL import Image

    monkeypatch.setenv("KINO_STATE_DIR", str(tmp_path / "kino_qol"))

    # 1. before/after subtitle context (TraceLens parity)
    sub_p = tmp_path / "dialog.srt"
    sub_p.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nLine one\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nLine two\n\n"
        "3\n00:00:03,000 --> 00:00:04,000\nSecret target phrase\n\n"
        "4\n00:00:04,000 --> 00:00:05,000\nLine four\n\n"
        "5\n00:00:05,000 --> 00:00:06,000\nLine five\n",
        encoding="utf-8",
    )
    sub_rpc = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "kino_search_subtitles",
                "arguments": {"path": str(sample_video), "subtitle_path": str(sub_p), "query": "target", "before": 1, "after": 1},
            },
        }
    )
    assert sub_rpc is not None and sub_rpc["result"]["isError"] is False
    sub_data = json.loads(sub_rpc["result"]["content"][0]["text"])
    assert sub_data["matched_cues"] == 1
    assert [(c["text"], c["is_match"]) for c in sub_data["cues"]] == [
        ("Line two", False),
        ("Secret target phrase", True),
        ("Line four", False),
    ]

    # 2. kino_list_history reads SQLite headlessly
    st = KinoState()
    st.upsert_history(sample_video, position_sec=1.5, duration_sec=4.0)
    hist_rpc = handle_rpc_request(
        {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "kino_list_history", "arguments": {"limit": 5}}}
    )
    assert hist_rpc is not None and hist_rpc["result"]["isError"] is False
    hist_data = json.loads(hist_rpc["result"]["content"][0]["text"])
    assert hist_data["count"] == 1 and Path(hist_data["items"][0]["path"]).resolve() == sample_video.resolve()

    # 3. IPC-backed kino_capture_current_frame (inline JPEG), kino_get_playlist, kino_show_osd
    fake_jpg = tmp_path / "live_frame.jpg"
    Image.new("RGB", (64, 36), (30, 60, 90)).save(fake_jpg, format="JPEG")

    def _mock_ipc(cmd: str, params: dict) -> dict:
        if cmd == "capture_current_frame":
            return {"output_path": str(fake_jpg), "with_subs": params.get("with_subs", True), "position_sec": 2.0}
        if cmd == "get_playlist":
            return {"current_index": 0, "current_path": str(sample_video), "count": 1, "items": [{"index": 0, "path": str(sample_video), "file_name": sample_video.name, "is_current": True}]}
        if cmd == "show_osd":
            return {"shown": True, "text": params["text"], "duration_sec": params["duration_sec"]}
        return {}

    srv = KinoIpcServer(_mock_ipc)
    srv.start()
    try:
        fr_rpc = handle_rpc_request(
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "kino_capture_current_frame", "arguments": {"with_subs": True}}}
        )
        assert fr_rpc is not None and fr_rpc["result"]["isError"] is False
        content = fr_rpc["result"]["content"]
        assert len(content) == 2 and content[1]["type"] == "image" and content[1]["mimeType"] == "image/jpeg"
        assert base64.b64decode(content[1]["data"])[:3] == b"\xff\xd8\xff"

        pl_rpc = handle_rpc_request(
            {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "kino_get_playlist", "arguments": {}}}
        )
        assert pl_rpc is not None and json.loads(pl_rpc["result"]["content"][0]["text"])["count"] == 1

        osd_rpc = handle_rpc_request(
            {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "kino_show_osd", "arguments": {"text": "Subtitles loaded", "duration_sec": 2.5}}}
        )
        assert osd_rpc is not None and json.loads(osd_rpc["result"]["content"][0]["text"])["shown"] is True
    finally:
        srv.stop()


def test_kotoba_anime_whisper_and_parakeet_support() -> None:
    from kino.media import (
        _dtw_preset_for_model,
        _ggml_model_url,
        _is_parakeet_model,
        _parakeet_tokens_to_cues_and_words,
    )

    assert "kotoba-tech/kotoba-whisper-v2.0-ggml" in _ggml_model_url("kotoba-whisper-v2.0-q5_0")
    assert "kotoba-tech/kotoba-whisper-v2.0-ggml" in _ggml_model_url("kotoba-whisper-v2.0")
    assert "Aratako/anime-whisper-ggml" in _ggml_model_url("anime-whisper-q8_0")
    assert "Aratako/anime-whisper-ggml" in _ggml_model_url("anime-whisper")
    assert "ggerganov/whisper.cpp" in _ggml_model_url("large-v3-turbo-q5_0")

    # Distilled Japanese models skip standard 32-layer DTW presets safely
    assert _dtw_preset_for_model("kotoba-whisper-v2.0-q5_0") is None
    assert _dtw_preset_for_model("anime-whisper-q8_0") is None

    # Parakeet detection and token-to-cue/word conversion
    assert _is_parakeet_model("parakeet-tdt-0.6b-v3") is True
    assert _is_parakeet_model("large-v3-turbo-q5_0") is False
    cues, words = _parakeet_tokens_to_cues_and_words(
        ["\u2581Hello", "\u2581world.", "\u2581Next", "\u2581line"],
        [1.0, 1.4, 3.0, 3.4],
        offset_sec=10.0,
    )
    assert len(cues) == 2
    assert cues[0]["text"] == "Hello world." and cues[0]["start_sec"] == 11.0
    assert cues[1]["text"] == "Next line" and cues[1]["start_sec"] == 13.0
    assert [w["tok"] for w in words] == ["hello", "world", "next", "line"]
