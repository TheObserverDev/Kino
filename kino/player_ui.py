from __future__ import annotations

import base64
import json
import locale
import random
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, __version__
from .ipc import KinoIpcServer
from .libmpv_loader import find_libmpv_dir, prepare_libmpv_environment
from .media import (
    align_lyrics_to_srt,
    cues_to_srt,
    detect_whisper_backend,
    export_audio,
    export_clip,
    export_gif,
    extract_frames,
    extract_subtitles,
    find_whisper_cli,
    format_hhmmss,
    generate_subtitles_srt,
)
from .state import (
    KinoState,
    default_state_dir,
    discover_sibling_media,
    is_media_file,
    is_subtitle_file,
    load_m3u_playlist,
    save_m3u_playlist,
)

DARK_QSS = """
QMainWindow, QWidget {
    background-color: #0d1117;
    color: #e6edf3;
    font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
    font-size: 12.5px;
}
QLabel[mono="true"] {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    color: #c9d1d9;
}
QPushButton {
    background-color: #161b22;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 4px 9px;
}
QPushButton[compact="true"] {
    padding: 4px 7px;
    min-width: 26px;
}
QPushButton:hover {
    background-color: #1f2630;
    border-color: #58a6ff;
}
QPushButton:pressed {
    background-color: #12171f;
}
QPushButton:checked, QPushButton[accent="true"] {
    background-color: #1f6feb;
    border-color: #58a6ff;
    color: #ffffff;
}
QPushButton[accent="true"]:hover {
    background-color: #388bfd;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: #161b22;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 4px 8px;
}
QComboBox::drop-down {
    border: none;
    width: 18px;
}
QComboBox QAbstractItemView {
    background-color: #161b22;
    color: #e6edf3;
    border: 1px solid #30363d;
    selection-background-color: #1f3a5f;
}
QTabWidget::pane {
    border: 1px solid #30363d;
    border-radius: 6px;
    background-color: #0d1117;
    padding: 6px;
}
QTabBar::tab {
    background-color: #161b22;
    color: #8b949e;
    border: 1px solid #30363d;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 14px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #1f2630;
    color: #e6edf3;
    border-color: #58a6ff;
}
QListWidget {
    background-color: #0f141b;
    border: 1px solid #21262d;
    border-radius: 8px;
    outline: none;
    padding: 2px;
}
QListWidget::item {
    padding: 7px 10px;
    border-radius: 5px;
    margin: 1px 0;
}
QListWidget::item:hover {
    background-color: #161b22;
}
QListWidget::item:selected {
    background-color: #1f3a5f;
    color: #ffffff;
}
QSplitter::handle {
    background-color: #21262d;
    width: 2px;
}
QSplitter::handle:hover {
    background-color: #58a6ff;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #30363d;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #58a6ff;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #21262d;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #58a6ff;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #e6edf3;
    border: 1px solid #58a6ff;
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}
QToolTip {
    background-color: #161b22;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 5px;
    padding: 4px 8px;
}
"""


def _find_kino_asset(filename: str) -> Path | None:
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(getattr(sys, "_MEIPASS"))
        candidates.append(meipass / "build_scripts" / filename)
        candidates.append(meipass / "assets" / filename)
    candidates.append(Path(__file__).resolve().parent.parent / "build_scripts" / filename)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _find_kino_icon(prefer_png: bool = False) -> Path | None:
    names = ("kino_512.png", "kino.ico") if prefer_png else ("kino.ico", "kino_512.png")
    for nm in names:
        found = _find_kino_asset(nm)
        if found is not None:
            return found
    return None


def _make_vdiv() -> QFrame:
    div = QFrame()
    div.setFrameShape(QFrame.Shape.VLine)
    div.setFixedWidth(1)
    div.setFixedHeight(20)
    div.setStyleSheet("background-color: #30363d; border: none; margin: 0 2px;")
    return div


_ICON_CACHE: dict[tuple[str, str], QIcon] = {}


def _vec_icon(kind: str, color: str = "#e6edf3") -> QIcon:
    """Render crisp monochrome vector icons via QPainter (never falls back to Windows emoji boxes)."""
    key = (kind, color)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color)
    pen = QPen(c, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(c)

    if kind == "play":
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(10, 6), QPointF(10, 26), QPointF(25, 16)]))
    elif kind == "pause":
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(8, 6, 5.5, 20), 1.5, 1.5)
        p.drawRoundedRect(QRectF(18.5, 6, 5.5, 20), 1.5, 1.5)
    elif kind == "prev":
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(6, 7, 3.5, 18), 1.2, 1.2)
        p.drawPolygon(QPolygonF([QPointF(25, 7), QPointF(25, 25), QPointF(11, 16)]))
    elif kind == "next":
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(7, 7), QPointF(7, 25), QPointF(21, 16)]))
        p.drawRoundedRect(QRectF(22.5, 7, 3.5, 18), 1.2, 1.2)
    elif kind == "replay":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(7, 7, 18, 18), 30 * 16, 285 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(22, 5), QPointF(27, 12), QPointF(19, 12)]))
    elif kind in {"vol", "vol_low", "mute"}:
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(5, 12), QPointF(11, 12), QPointF(17, 7), QPointF(17, 25), QPointF(11, 20), QPointF(5, 20)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)
        if kind == "mute":
            p.drawLine(QPointF(21, 12), QPointF(27, 20))
            p.drawLine(QPointF(27, 12), QPointF(21, 20))
        else:
            p.drawArc(QRectF(16, 11, 8, 10), -45 * 16, 90 * 16)
            if kind == "vol":
                p.drawArc(QRectF(17, 7, 11, 18), -45 * 16, 90 * 16)
    elif kind == "search":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(6, 6, 14, 14))
        p.drawLine(QPointF(18, 18), QPointF(26, 26))
    elif kind == "fullscreen":
        p.setBrush(Qt.BrushStyle.NoBrush)
        for pts in [
            [(6, 12), (6, 6), (12, 6)],
            [(20, 6), (26, 6), (26, 12)],
            [(26, 20), (26, 26), (20, 26)],
            [(12, 26), (6, 26), (6, 20)],
        ]:
            p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pts]))
    elif kind == "playlist":
        p.setBrush(Qt.BrushStyle.NoBrush)
        for y in (9, 16, 23):
            p.drawLine(QPointF(6, y), QPointF(26, y))
    elif kind == "settings":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(11, 11, 10, 10))
        import math

        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(16 + 7.5 * math.cos(rad), 16 + 7.5 * math.sin(rad)),
                QPointF(16 + 11.5 * math.cos(rad), 16 + 11.5 * math.sin(rad)),
            )

    p.end()
    ico = QIcon(pm)
    _ICON_CACHE[key] = ico
    return ico


def _apply_windows_dark_chrome(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TheObserver.Kino.Desktop")
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


class ChapterSeekSlider(QSlider):
    """Seekbar with visual chapter ticks, A-B loop range highlight, and hover timestamp tooltip."""

    seekRequested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(0, 10000)
        self.setMouseTracking(True)
        self._duration = 0.0
        self._chapters: list[dict[str, Any]] = []
        self._loop_a: float | None = None
        self._loop_b: float | None = None
        self._dragging = False

    def set_duration(self, dur: float) -> None:
        self._duration = max(0.0, float(dur))
        self.update()

    def set_chapters(self, chapters: list[dict[str, Any]]) -> None:
        self._chapters = chapters or []
        self.update()

    def set_ab_loop(self, a: float | None, b: float | None) -> None:
        self._loop_a = a
        self._loop_b = b
        self.update()

    def set_position_sec(self, pos: float) -> None:
        if self._dragging or self._duration <= 0:
            return
        ratio = max(0.0, min(1.0, pos / self._duration))
        self.blockSignals(True)
        self.setValue(int(round(ratio * 10000)))
        self.blockSignals(False)

    def _x_to_sec(self, x: float) -> float:
        w = max(1, self.width())
        ratio = max(0.0, min(1.0, x / w))
        return ratio * self._duration

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            sec = self._x_to_sec(event.position().x())
            self.setValue(int(round((sec / self._duration) * 10000)))
            self.seekRequested.emit(sec)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._duration > 0:
            sec = self._x_to_sec(event.position().x())
            label = format_hhmmss(sec)
            for ch in reversed(self._chapters):
                if sec >= float(ch.get("time", 0.0)):
                    title = str(ch.get("title") or "").strip()
                    if title:
                        label = f"{label} · {title}"
                    break
            QToolTip.showText(self.mapToGlobal(QPoint(int(event.position().x()), -26)), label, self)
            if self._dragging:
                self.setValue(int(round((sec / self._duration) * 10000)))
                self.seekRequested.emit(sec)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if self._dragging:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        if self._duration <= 0:
            return
        painter = QPainter(self)
        w = self.width()
        h = self.height()

        # Draw A-B loop span highlight
        if self._loop_a is not None and self._loop_b is not None and self._loop_b > self._loop_a:
            x1 = int((self._loop_a / self._duration) * w)
            x2 = int((self._loop_b / self._duration) * w)
            painter.fillRect(x1, h // 2 - 4, max(2, x2 - x1), 8, QColor(63, 185, 80, 140))

        # Draw chapter tick marks
        if self._chapters:
            pen = QPen(QColor("#e6edf3"))
            pen.setWidth(2)
            painter.setPen(pen)
            for ch in self._chapters:
                t = float(ch.get("time", 0.0))
                if 0.0 < t < self._duration:
                    cx = int((t / self._duration) * w)
                    painter.drawLine(cx, h // 2 - 6, cx, h // 2 + 6)
        painter.end()


class _IpcBridge(QObject):
    """Marshals background IPC thread requests cleanly onto the Qt main thread."""

    request = Signal(str, object, object, object)


class SubtitleSearchDialog(QDialog):
    """Search embedded/sidecar subtitles — or auto-generate, sync, and export .srt subtitles."""

    jumpRequested = Signal(float)
    subtitleGenerated = Signal(str)  # path to newly generated .srt
    subtitleExported = Signal(str)  # path to user-exported .srt
    _genDone = Signal(object, str)  # result dict | None, error string

    def __init__(self, media_path: str, state: KinoState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.media_path = media_path
        self.state = state
        self.setWindowTitle("Subtitles, Auto-Generate & Export — Kino")
        self.resize(820, 480)
        self._cues: list[dict[str, Any]] = []
        self._source_srt_path: Path | None = None

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.query_input = QLineEdit()
        self.query_input.setPlaceholderText("Search dialogue (double-click to jump, F2 to edit)...")
        self.query_input.textChanged.connect(self._filter_cues)
        self.btn_autogen = QPushButton("Auto-Generate Subs")
        self.btn_autogen.setProperty("accent", True)
        self.btn_autogen.setToolTip("Locally transcribe speech with Whisper/Parakeet and load .srt into Kino")
        self.btn_autogen.clicked.connect(self._start_autogen)
        self.btn_sync_lyrics = QPushButton("Sync Lyrics...")
        self.btn_sync_lyrics.setToolTip("Paste exact song lyrics or script text and align them automatically to the audio")
        self.btn_sync_lyrics.clicked.connect(self._open_lyrics_paste)
        self.btn_edit_cue = QPushButton("Edit Cue...")
        self.btn_edit_cue.setToolTip("Edit the selected subtitle/lyric line text and start/end timing (F2)")
        self.btn_edit_cue.setEnabled(False)
        self.btn_edit_cue.clicked.connect(self._edit_selected_cue)
        self.btn_export_srt = QPushButton("Export .srt...")
        self.btn_export_srt.setToolTip("Save the currently loaded, generated, or edited subtitles to a .srt file")
        self.btn_export_srt.setEnabled(False)
        self.btn_export_srt.clicked.connect(self._export_srt)
        top.addWidget(self.query_input, 1)
        top.addWidget(self.btn_autogen)
        top.addWidget(self.btn_sync_lyrics)
        top.addWidget(self.btn_edit_cue)
        top.addWidget(self.btn_export_srt)
        lay.addLayout(top)

        self.status_lbl = QLabel("Loading subtitles...")
        self.status_lbl.setStyleSheet("color: #8b949e;")
        lay.addWidget(self.status_lbl)

        self.list_w = QListWidget()
        self.list_w.itemDoubleClicked.connect(self._on_jump)
        self.list_w.currentRowChanged.connect(lambda row: self.btn_edit_cue.setEnabled(row >= 0))
        lay.addWidget(self.list_w, 1)

        QShortcut(QKeySequence(Qt.Key.Key_F2), self, self._edit_selected_cue)

        self._genDone.connect(self._on_autogen_done)
        QTimer.singleShot(20, self._load_subs)

    def _load_subs(self) -> None:
        try:
            res = extract_subtitles(self.media_path, limit=50000)
            self._cues = res["cues"]
            src_raw = str(res.get("source") or "")
            src_p = Path(src_raw) if (src_raw and not src_raw.startswith("embedded:")) else None
            self._source_srt_path = src_p if (src_p is not None and src_p.suffix.lower() == ".srt" and src_p.is_file()) else None
            self.btn_export_srt.setEnabled(bool(self._cues))
            src_name = Path(src_raw).name if not src_raw.startswith("embedded:") else src_raw
            self.status_lbl.setText(f"Loaded {res['total_cues']} cues from {src_name}  (F2 or Edit Cue to modify)")
            self._filter_cues(self.query_input.text())
        except Exception:
            self._source_srt_path = None
            self.btn_export_srt.setEnabled(False)
            self.btn_edit_cue.setEnabled(False)
            self.status_lbl.setText("No embedded or sidecar subtitles found — click 'Auto-Generate Subs' to transcribe locally.")

    def _edit_selected_cue(self) -> None:
        item = self.list_w.currentItem()
        if item is None:
            return
        cue_idx = item.data(Qt.ItemDataRole.UserRole + 1)
        if not isinstance(cue_idx, int) or not (0 <= cue_idx < len(self._cues)):
            return
        cue = self._cues[cue_idx]

        ed = QDialog(self)
        ed.setWindowTitle(f"Edit Cue #{cue_idx + 1} — Kino")
        ed.resize(480, 220)
        _apply_windows_dark_chrome(int(ed.winId()))
        form = QFormLayout(ed)
        edit_s = QLineEdit(f"{float(cue['start_sec']):.3f}")
        edit_e = QLineEdit(f"{float(cue['end_sec']):.3f}")
        edit_txt = QPlainTextEdit(str(cue["text"]))
        edit_txt.setMaximumHeight(90)
        form.addRow("Start (sec or MM:SS):", edit_s)
        form.addRow("End (sec or MM:SS):", edit_e)
        form.addRow("Subtitle / Lyric text:", edit_txt)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(ed.accept)
        btns.rejected.connect(ed.reject)
        form.addRow(btns)
        if ed.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            new_s = _parse_timecode(edit_s.text())
            new_e = max(new_s + 0.2, _parse_timecode(edit_e.text()))
        except ValueError as exc:
            self.status_lbl.setText(f"Edit cancelled: {exc}")
            return
        new_txt = edit_txt.toPlainText().strip()
        if not new_txt:
            self.status_lbl.setText("Edit cancelled: subtitle text cannot be empty.")
            return

        cue["start_sec"] = round(new_s, 3)
        cue["end_sec"] = round(new_e, 3)
        cue["start_str"] = format_hhmmss(new_s)
        cue["text"] = new_txt
        self._filter_cues(self.query_input.text())

        # If backed by a writable .srt file, save immediately and hot-reload in Kino
        if self._source_srt_path is not None:
            try:
                self._source_srt_path.write_text(cues_to_srt(self._cues), encoding="utf-8")
                self.status_lbl.setText(f"Saved edit to {self._source_srt_path.name} and reloaded in player.")
                self.subtitleGenerated.emit(str(self._source_srt_path))
                return
            except Exception as exc:
                self.status_lbl.setText(f"Updated cue in memory (disk save failed: {exc}) — use Export .srt...")
                return
        self.status_lbl.setText(f"Updated cue #{cue_idx + 1} — click 'Export .srt...' to save.")

    def _export_srt(self) -> None:
        if not self._cues:
            self.status_lbl.setText("No subtitles loaded to export yet.")
            return
        media_p = Path(self.media_path)
        default_out = media_p.with_suffix(".srt")
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Subtitles (.srt)",
            str(default_out),
            "SubRip Subtitles (*.srt);;All Files (*.*)",
        )
        if not path_str:
            return
        out_p = Path(path_str)
        if not out_p.suffix:
            out_p = out_p.with_suffix(".srt")
        try:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(cues_to_srt(self._cues), encoding="utf-8")
            self.status_lbl.setText(f"Exported {len(self._cues)} cues -> {out_p.name}")
            self.subtitleExported.emit(str(out_p))
        except Exception as exc:
            self.status_lbl.setText(f"Export failed: {exc}")

    def _start_autogen(self) -> None:
        msize = self.state.get_setting("whisper_model", "base")
        beside = self.state.get_setting("whisper_save_beside", "1") == "1"
        backend = self.state.get_setting("whisper_backend", "auto")
        cli_path = self.state.get_setting("whisper_cli_path", "")
        active_b = detect_whisper_backend(backend, cli_path)
        self.btn_autogen.setEnabled(False)
        self.btn_sync_lyrics.setEnabled(False)
        self.status_lbl.setText(f"Transcribing with Whisper ({msize}, {active_b.upper()})... this may take a moment.")

        def _work() -> None:
            try:
                res = generate_subtitles_srt(
                    self.media_path,
                    save_beside_video=beside,
                    model_size=msize,
                    backend=backend,
                    whisper_cli_path=cli_path,
                )
                self._genDone.emit(res, "")
            except Exception as exc:
                self._genDone.emit(None, str(exc))

        threading.Thread(target=_work, daemon=True).start()

    def _open_lyrics_paste(self) -> None:
        paste_dlg = QDialog(self)
        paste_dlg.setWindowTitle("Paste Lyrics / Script to Sync — Kino")
        paste_dlg.resize(520, 420)
        _apply_windows_dark_chrome(int(paste_dlg.winId()))
        v = QVBoxLayout(paste_dlg)
        lbl = QLabel("Paste lyrics line by line (blank lines and [Chorus]/[Verse] headers are ignored automatically):")
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #8b949e;")
        v.addWidget(lbl)
        txt = QPlainTextEdit()
        txt.setPlaceholderText("Line 1 of lyrics...\nLine 2 of lyrics...\n...")
        v.addWidget(txt, 1)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Align && Load .srt")
        btns.accepted.connect(paste_dlg.accept)
        btns.rejected.connect(paste_dlg.reject)
        v.addWidget(btns)
        if paste_dlg.exec() != QDialog.DialogCode.Accepted:
            return
        lyrics = txt.toPlainText().strip()
        if not lyrics:
            return
        msize = self.state.get_setting("whisper_model", "base")
        beside = self.state.get_setting("whisper_save_beside", "1") == "1"
        backend = self.state.get_setting("whisper_backend", "auto")
        cli_path = self.state.get_setting("whisper_cli_path", "")
        active_b = detect_whisper_backend(backend, cli_path)
        self.btn_autogen.setEnabled(False)
        self.btn_sync_lyrics.setEnabled(False)
        self.status_lbl.setText(f"Scanning audio with Whisper ({msize}, {active_b.upper()}) & aligning pasted lyrics...")

        def _work() -> None:
            try:
                res = align_lyrics_to_srt(
                    self.media_path,
                    lyrics,
                    save_beside_video=beside,
                    model_size=msize,
                    backend=backend,
                    whisper_cli_path=cli_path,
                )
                self._genDone.emit(res, "")
            except Exception as exc:
                self._genDone.emit(None, str(exc))

        threading.Thread(target=_work, daemon=True).start()

    def _on_autogen_done(self, res: Any, err: str) -> None:
        self.btn_autogen.setEnabled(True)
        self.btn_sync_lyrics.setEnabled(True)
        if err or not isinstance(res, dict):
            self.status_lbl.setText(f"Auto-generate failed: {err}")
            return
        self._cues = res.get("cues", [])
        self.btn_export_srt.setEnabled(bool(self._cues))
        srt_p = str(res["srt_path"])
        self._source_srt_path = Path(srt_p) if Path(srt_p).is_file() else None
        self.status_lbl.setText(
            f"Generated {res['total_cues']} cues ({res.get('language') or 'auto'}) -> {Path(srt_p).name}  (F2 to edit)"
        )
        self._filter_cues(self.query_input.text())
        self.subtitleGenerated.emit(srt_p)

    def _filter_cues(self, text: str) -> None:
        self.list_w.clear()
        q = text.strip().casefold()
        shown = 0
        for idx_c, c in enumerate(self._cues):
            if q and q not in c["text"].casefold():
                continue
            item = QListWidgetItem(f"[{c['start_str']}]  {c['text']}")
            item.setData(Qt.ItemDataRole.UserRole, float(c["start_sec"]))
            item.setData(Qt.ItemDataRole.UserRole + 1, idx_c)
            self.list_w.addItem(item)
            shown += 1
            if shown >= 500:
                break
        self.btn_edit_cue.setEnabled(self.list_w.currentRow() >= 0)

    def _on_jump(self, item: QListWidgetItem) -> None:
        ts = float(item.data(Qt.ItemDataRole.UserRole) or 0.0)
        self.jumpRequested.emit(ts)


def _parse_timecode(raw: str) -> float:
    """Parse HH:MM:SS.ms, MM:SS.ms, or raw seconds into float seconds."""
    s = (raw or "").strip()
    if not s:
        return 0.0
    parts = s.split(":")
    try:
        if len(parts) == 1:
            return max(0.0, float(parts[0]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
    except ValueError as exc:
        raise ValueError(f"Invalid timecode '{raw}'. Use MM:SS, HH:MM:SS, or seconds.") from exc
    raise ValueError(f"Invalid timecode '{raw}'.")


class RangeLoopDialog(QDialog):
    """Precision A-B Loop & Timecode Range Picker with direct Clip / GIF / Audio export."""

    applyLoopRequested = Signal(object, object)  # float | None, float | None
    jumpRequested = Signal(float)
    exportRequested = Signal(str, float, float)  # "clip" | "gif" | "audio", start, end

    def __init__(
        self,
        current_pos: float,
        duration: float,
        loop_a: float | None,
        loop_b: float | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("A-B Loop & Timecode Range — Kino")
        self.resize(470, 230)
        self._cur_pos = max(0.0, float(current_pos))
        self._dur = max(0.0, float(duration))

        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        init_a = loop_a if loop_a is not None else self._cur_pos
        init_b = loop_b if loop_b is not None else (min(self._dur, init_a + 5.0) if self._dur > 0 else init_a + 5.0)

        # Start (A) row
        a_row = QHBoxLayout()
        self.edit_a = QLineEdit(format_hhmmss(init_a))
        self.edit_a.setPlaceholderText("MM:SS or HH:MM:SS.ms")
        btn_a_m = QPushButton("-0.5s")
        btn_a_m.clicked.connect(lambda: self._nudge(self.edit_a, -0.5))
        btn_a_p = QPushButton("+0.5s")
        btn_a_p.clicked.connect(lambda: self._nudge(self.edit_a, 0.5))
        btn_a_now = QPushButton("Now")
        btn_a_now.clicked.connect(lambda: self.edit_a.setText(format_hhmmss(self._cur_pos)))
        for w in (self.edit_a, btn_a_m, btn_a_p, btn_a_now):
            a_row.addWidget(w)
        form.addRow("Start (A):", a_row)

        # End (B) row
        b_row = QHBoxLayout()
        self.edit_b = QLineEdit(format_hhmmss(init_b))
        self.edit_b.setPlaceholderText("MM:SS or HH:MM:SS.ms")
        btn_b_m = QPushButton("-0.5s")
        btn_b_m.clicked.connect(lambda: self._nudge(self.edit_b, -0.5))
        btn_b_p = QPushButton("+0.5s")
        btn_b_p.clicked.connect(lambda: self._nudge(self.edit_b, 0.5))
        btn_b_now = QPushButton("Now")
        btn_b_now.clicked.connect(lambda: self.edit_b.setText(format_hhmmss(self._cur_pos)))
        for w in (self.edit_b, btn_b_m, btn_b_p, btn_b_now):
            b_row.addWidget(w)
        form.addRow("End (B):", b_row)

        lay.addLayout(form)

        # Loop action row
        loop_row = QHBoxLayout()
        btn_apply = QPushButton("Set A-B Loop")
        btn_apply.setProperty("accent", True)
        btn_apply.clicked.connect(self._on_apply_loop)
        btn_jump = QPushButton("Jump to A")
        btn_jump.clicked.connect(self._on_jump_a)
        btn_clear = QPushButton("Clear Loop")
        btn_clear.clicked.connect(self._on_clear_loop)
        loop_row.addWidget(btn_apply)
        loop_row.addWidget(btn_jump)
        loop_row.addWidget(btn_clear)
        lay.addLayout(loop_row)

        # Precision export row
        exp_row = QHBoxLayout()
        for label, kind in [("Export Clip (MP4)", "clip"), ("Export GIF", "gif"), ("Export Audio", "audio")]:
            b = QPushButton(label)
            b.clicked.connect(lambda _checked=False, k=kind: self._on_export(k))
            exp_row.addWidget(b)
        lay.addLayout(exp_row)

        self.err_lbl = QLabel("")
        self.err_lbl.setStyleSheet("color: #f85149; font-size: 12px;")
        lay.addWidget(self.err_lbl)

    def _nudge(self, edit: QLineEdit, delta: float) -> None:
        try:
            v = max(0.0, _parse_timecode(edit.text()) + delta)
            if self._dur > 0:
                v = min(self._dur, v)
            edit.setText(f"{v:.2f}" if (v % 1.0) else format_hhmmss(v))
            self.err_lbl.setText("")
        except ValueError as exc:
            self.err_lbl.setText(str(exc))

    def _read_range(self) -> tuple[float, float] | None:
        try:
            a = _parse_timecode(self.edit_a.text())
            b = _parse_timecode(self.edit_b.text())
        except ValueError as exc:
            self.err_lbl.setText(str(exc))
            return None
        if b <= a:
            self.err_lbl.setText("End (B) must be greater than Start (A).")
            return None
        self.err_lbl.setText("")
        return a, b

    def _on_apply_loop(self) -> None:
        rng = self._read_range()
        if rng is None:
            return
        self.applyLoopRequested.emit(rng[0], rng[1])
        self.accept()

    def _on_jump_a(self) -> None:
        try:
            a = _parse_timecode(self.edit_a.text())
            self.jumpRequested.emit(a)
            self.err_lbl.setText("")
        except ValueError as exc:
            self.err_lbl.setText(str(exc))

    def _on_clear_loop(self) -> None:
        self.applyLoopRequested.emit(None, None)
        self.accept()

    def _on_export(self, kind: str) -> None:
        rng = self._read_range()
        if rng is None:
            return
        self.exportRequested.emit(kind, rng[0], rng[1])
        self.accept()


class SettingsDialog(QDialog):
    """4-tab visual settings dialog replacing mpv.conf / input.conf editing."""

    historyCleared = Signal()

    def __init__(self, state: KinoState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("Kino Settings")
        self.resize(560, 440)

        root = QVBoxLayout(self)
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        set_ico = _find_kino_asset("kino_settings.png") or _find_kino_icon(prefer_png=True)
        if set_ico is not None:
            m_lbl = QLabel()
            m_lbl.setPixmap(
                QPixmap(str(set_ico)).scaled(
                    64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
            m_lbl.setFixedSize(64, 64)
            hdr.addWidget(m_lbl)
        h_txt = QLabel(f"<b>Kino {__version__}</b><br><span style='color:#8b949e;'>Offline libmpv Media Player &amp; 16-Tool MCP Server</span>")
        hdr.addWidget(h_txt, 1)
        root.addLayout(hdr)

        tabs = QTabWidget()
        root.addWidget(tabs, 1)

        # --- Tab 1: Playback & Controls ---
        t_play = QWidget()
        f_play = QFormLayout(t_play)
        f_play.setSpacing(10)

        self.chk_keep_open = QCheckBox("Keep window open on last frame when video ends (never auto-close)")
        self.chk_keep_open.setChecked(state.get_setting("keep_open", "1") == "1")
        f_play.addRow(self.chk_keep_open)

        self.chk_siblings = QCheckBox("Auto-queue sibling episodes in natural order when opening a file")
        self.chk_siblings.setChecked(state.get_setting("auto_queue_siblings", "1") == "1")
        f_play.addRow(self.chk_siblings)

        self.chk_resume = QCheckBox("Remember resume timestamp per file (skips < 5s or near end)")
        self.chk_resume.setChecked(state.get_setting("resume_enabled", "1") == "1")
        f_play.addRow(self.chk_resume)

        self.chk_fs_autohide = QCheckBox("Auto-hide bottom controls after 2s of mouse inactivity in fullscreen")
        self.chk_fs_autohide.setChecked(state.get_setting("fullscreen_autohide", "1") == "1")
        f_play.addRow(self.chk_fs_autohide)

        self.chk_tray = QCheckBox("Minimize to system tray on close (keeps background playback & MCP alive)")
        self.chk_tray.setChecked(state.get_setting("minimize_to_tray", "1") == "1")
        f_play.addRow(self.chk_tray)

        self.chk_media_keys = QCheckBox("Global hardware media hotkeys (Play/Pause, Next, Previous, Stop)")
        self.chk_media_keys.setChecked(state.get_setting("global_media_keys", "1") == "1")
        f_play.addRow(self.chk_media_keys)

        self.hwdec_box = QComboBox()
        if sys.platform == "darwin":
            hw_opts = ["auto-safe", "videotoolbox", "no"]
        elif sys.platform == "win32":
            hw_opts = ["auto-safe", "d3d11va", "no"]
        else:
            hw_opts = ["auto-safe", "vaapi", "nvdec", "no"]
        self.hwdec_box.addItems(hw_opts)
        cur_hw = state.get_setting("hwdec", "auto-safe")
        if cur_hw not in hw_opts:
            self.hwdec_box.addItem(cur_hw)
        self.hwdec_box.setCurrentText(cur_hw)
        f_play.addRow("Hardware decoding:", self.hwdec_box)

        self.seek_step = QSpinBox()
        self.seek_step.setRange(1, 60)
        self.seek_step.setSuffix(" s")
        self.seek_step.setValue(int(state.get_setting("seek_step", "5")))
        f_play.addRow("Arrow-key seek step:", self.seek_step)

        self.scroll_box = QComboBox()
        self.scroll_box.addItem("Adjust Volume", "volume")
        self.scroll_box.addItem("Seek Forward / Back", "seek")
        cur_scroll = state.get_setting("scroll_action", "volume")
        self.scroll_box.setCurrentIndex(0 if cur_scroll != "seek" else 1)
        f_play.addRow("Mouse scroll wheel:", self.scroll_box)

        tabs.addTab(t_play, "Playback")

        # --- Tab 2: Audio & Subtitles ---
        t_aud = QWidget()
        f_aud = QFormLayout(t_aud)
        f_aud.setSpacing(10)

        self.alang_edit = QLineEdit(state.get_setting("alang", "jpn,ja,eng,en"))
        self.alang_edit.setPlaceholderText("e.g. jpn,ja,eng")
        f_aud.addRow("Preferred audio languages:", self.alang_edit)

        self.slang_edit = QLineEdit(state.get_setting("slang", "eng,en"))
        self.slang_edit.setPlaceholderText("e.g. eng,en")
        f_aud.addRow("Preferred subtitle languages:", self.slang_edit)

        self.sub_scale = QDoubleSpinBox()
        self.sub_scale.setRange(0.4, 2.5)
        self.sub_scale.setSingleStep(0.1)
        self.sub_scale.setValue(float(state.get_setting("sub_scale", "1.0")))
        f_aud.addRow("Subtitle scale:", self.sub_scale)

        self.sub_pos = QSpinBox()
        self.sub_pos.setRange(0, 100)
        self.sub_pos.setSuffix("%")
        self.sub_pos.setValue(int(state.get_setting("sub_pos", "100")))
        f_aud.addRow("Subtitle vertical position:", self.sub_pos)

        self.vol_max_box = QComboBox()
        for vm in ["100", "150", "200"]:
            self.vol_max_box.addItem(f"{vm}%", vm)
        cur_vm = state.get_setting("volume_max", "150")
        idx_vm = self.vol_max_box.findData(cur_vm)
        self.vol_max_box.setCurrentIndex(idx_vm if idx_vm >= 0 else 1)
        f_aud.addRow("Max volume boost:", self.vol_max_box)

        self.chk_norm = QCheckBox("Enable audio loudness normalization (dynaudnorm — great for quiet movies)")
        self.chk_norm.setChecked(state.get_setting("audio_normalize", "0") == "1")
        f_aud.addRow(self.chk_norm)

        self.whisper_box = QComboBox()
        self.whisper_box.addItems(
            [
                "large-v3-turbo-q5_0",
                "large-v3-turbo-q8_0",
                "kotoba-whisper-v2.0-q5_0",
                "kotoba-whisper-v2.0",
                "anime-whisper-q8_0",
                "anime-whisper",
                "parakeet-tdt-0.6b-v3",
                "tiny",
                "base",
                "small",
                "medium",
            ]
        )
        self.whisper_box.setCurrentText(state.get_setting("whisper_model", "large-v3-turbo-q5_0"))
        self.whisper_box.setToolTip(
            "Whisper GGML models run on Vulkan GPU (whisper-cli). "
            "kotoba-whisper / anime-whisper specialize in Japanese/anime. "
            "parakeet-tdt-0.6b-v3 uses optional onnx-asr + DirectML/CUDA/CPU."
        )
        f_aud.addRow("Auto-subtitle ASR model:", self.whisper_box)

        self.whisper_backend_box = QComboBox()
        self.whisper_backend_box.addItems(["auto", "vulkan", "cuda", "cpu"])
        self.whisper_backend_box.setCurrentText(state.get_setting("whisper_backend", "auto"))
        active_wb = detect_whisper_backend(
            state.get_setting("whisper_backend", "auto"),
            state.get_setting("whisper_cli_path", ""),
        )
        self.whisper_backend_box.setToolTip(f"Active backend right now: {active_wb.upper()}")
        f_aud.addRow(f"Whisper GPU backend (active: {active_wb.upper()}):", self.whisper_backend_box)

        wcli_row = QHBoxLayout()
        self.wcli_edit = QLineEdit(state.get_setting("whisper_cli_path", ""))
        det_wcli = find_whisper_cli(state.get_setting("whisper_cli_path", ""))
        self.wcli_edit.setPlaceholderText(str(det_wcli) if det_wcli else "Drop whisper-cli.exe (Vulkan) in kino/bin/ or browse...")
        btn_wcli = QPushButton("Browse...")
        btn_wcli.clicked.connect(self._browse_wcli_path)
        wcli_row.addWidget(self.wcli_edit, 1)
        wcli_row.addWidget(btn_wcli)
        f_aud.addRow("whisper-cli (Vulkan GPU):", wcli_row)

        self.chk_whisper_beside = QCheckBox("Save auto-generated .kino.srt / .lyrics.srt beside the video")
        self.chk_whisper_beside.setChecked(state.get_setting("whisper_save_beside", "1") == "1")
        f_aud.addRow(self.chk_whisper_beside)

        tabs.addTab(t_aud, "Audio & Subs")

        # --- Tab 3: Captures & Exports ---
        t_cap = QWidget()
        f_cap = QFormLayout(t_cap)
        f_cap.setSpacing(10)

        out_row = QHBoxLayout()
        self.out_dir_edit = QLineEdit(state.get_setting("output_dir", ""))
        self.out_dir_edit.setPlaceholderText(str(default_state_dir()))
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_output_dir)
        btn_open_dir = QPushButton("Open")
        btn_open_dir.clicked.connect(self._open_output_dir)
        out_row.addWidget(self.out_dir_edit, 1)
        out_row.addWidget(btn_browse)
        out_row.addWidget(btn_open_dir)
        f_cap.addRow("Export Folder:", out_row)

        self.gif_fps = QSpinBox()
        self.gif_fps.setRange(5, 30)
        self.gif_fps.setValue(int(state.get_setting("gif_fps", "15")))
        f_cap.addRow("GIF FPS:", self.gif_fps)

        self.gif_width = QSpinBox()
        self.gif_width.setRange(240, 1280)
        self.gif_width.setSingleStep(40)
        self.gif_width.setSuffix(" px")
        self.gif_width.setValue(int(state.get_setting("gif_width", "640")))
        f_cap.addRow("GIF Width:", self.gif_width)

        self.chk_gif_subs = QCheckBox("Burn subtitles into exported GIFs by default")
        self.chk_gif_subs.setChecked(state.get_setting("gif_burn_subs", "0") == "1")
        f_cap.addRow(self.chk_gif_subs)

        self.chk_clip_reencode = QCheckBox("Re-encode MP4 clips with H.264/AAC (frame-accurate cuts; unchecked = instant copy)")
        self.chk_clip_reencode.setChecked(state.get_setting("clip_reencode", "0") == "1")
        f_cap.addRow(self.chk_clip_reencode)

        self.aud_fmt_box = QComboBox()
        self.aud_fmt_box.addItems(["mp3", "wav", "flac", "m4a"])
        self.aud_fmt_box.setCurrentText(state.get_setting("audio_format", "mp3"))
        f_cap.addRow("Audio capture format:", self.aud_fmt_box)

        self.frame_fmt_box = QComboBox()
        self.frame_fmt_box.addItems(["png", "jpg"])
        self.frame_fmt_box.setCurrentText(state.get_setting("frame_format", "png"))
        f_cap.addRow("Frame screenshot format:", self.frame_fmt_box)

        tabs.addTab(t_cap, "Captures")

        # --- Tab 4: Engine & MCP ---
        t_eng = QWidget()
        f_eng = QFormLayout(t_eng)
        f_eng.setSpacing(10)

        mpv_row = QHBoxLayout()
        self.mpv_path_edit = QLineEdit(state.get_setting("libmpv_path", ""))
        detected_mpv = find_libmpv_dir(state.get_setting("libmpv_path", ""))
        self.mpv_path_edit.setPlaceholderText(str(detected_mpv) if detected_mpv else "Auto-detect")
        btn_mpv_browse = QPushButton("Browse...")
        btn_mpv_browse.clicked.connect(self._browse_mpv_path)
        mpv_row.addWidget(self.mpv_path_edit, 1)
        mpv_row.addWidget(btn_mpv_browse)
        f_eng.addRow("libmpv DLL override:", mpv_row)

        ff_ok = bool(shutil.which("ffmpeg")) and bool(shutil.which("ffprobe"))
        status_txt = (
            f"libmpv: {'Found (' + str(detected_mpv) + ')' if detected_mpv else 'System PATH'}   |   "
            f"ffmpeg/ffprobe: {'Ready' if ff_ok else 'Missing in PATH'}"
        )
        lbl_eng = QLabel(status_txt)
        lbl_eng.setStyleSheet("color: #3fb950;" if ff_ok else "color: #d29922;")
        lbl_eng.setWordWrap(True)
        f_eng.addRow("Engine status:", lbl_eng)

        self.chk_mcp_confirm = QCheckBox("Ask before an agent interrupts active playback (Show User confirmation)")
        self.chk_mcp_confirm.setChecked(state.get_setting("mcp_confirm_interrupt", "1") == "1")
        f_eng.addRow(self.chk_mcp_confirm)

        self.mcp_preview = QPlainTextEdit()
        self.mcp_preview.setReadOnly(True)
        self.mcp_preview.setMaximumHeight(110)
        self.mcp_preview.setPlainText(self._build_mcp_json())
        f_eng.addRow("MCP Config:", self.mcp_preview)

        mcp_btns = QHBoxLayout()
        btn_copy_mcp = QPushButton("Copy MCP Config JSON")
        btn_copy_mcp.setProperty("accent", True)
        btn_copy_mcp.clicked.connect(self._copy_mcp_json)
        btn_clear_hist = QPushButton("Clear Watch History")
        btn_clear_hist.clicked.connect(self._clear_history)
        mcp_btns.addWidget(btn_copy_mcp)
        mcp_btns.addWidget(btn_clear_hist)
        mcp_btns.addStretch(1)
        f_eng.addRow("", mcp_btns)

        tabs.addTab(t_eng, "Engine & MCP")

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._save_and_accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _build_mcp_json(self) -> str:
        if getattr(sys, "frozen", False):
            exe_p = Path(sys.executable)
            mcp_exe = exe_p.with_name("KinoMCP.exe")
            if mcp_exe.is_file():
                cfg = {"mcpServers": {"kino": {"command": str(mcp_exe), "args": []}}}
            else:
                cfg = {"mcpServers": {"kino": {"command": str(exe_p), "args": ["--mcp"]}}}
        else:
            launcher = str(Path(__file__).resolve().parent.parent / "launcher.py")
            py = sys.executable
            if sys.platform == "win32" and Path(py).name.lower() == "pythonw.exe":
                py_con = Path(py).with_name("python.exe")
                if py_con.is_file():
                    py = str(py_con)
            cfg = {"mcpServers": {"kino": {"command": py, "args": [launcher, "--mcp"]}}}
        return json.dumps(cfg, indent=2)

    def _copy_mcp_json(self) -> None:
        QApplication.clipboard().setText(self.mcp_preview.toPlainText())
        QMessageBox.information(self, "Copied", "Kino MCP config JSON copied to clipboard.")

    def _clear_history(self) -> None:
        ans = QMessageBox.question(
            self,
            "Clear Watch History",
            "Clear all saved Continue Watching timestamps and history?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            removed = self.state.clear_history()
            self.historyCleared.emit()
            QMessageBox.information(self, "History Cleared", f"Removed {removed} history entries.")

    def _browse_mpv_path(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "Select libmpv DLL", "", "DLL Files (*.dll);;All Files (*)")
        if chosen:
            self.mpv_path_edit.setText(chosen)

    def _browse_wcli_path(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "Select whisper-cli (Vulkan GPU) executable", "", "Executables (*.exe);;All Files (*)")
        if chosen:
            self.wcli_edit.setText(chosen)

    def _browse_output_dir(self) -> None:
        start_dir = self.out_dir_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Choose Export Folder for GIFs, Clips & Frames", start_dir)
        if chosen:
            self.out_dir_edit.setText(chosen)

    def _open_output_dir(self) -> None:
        target = Path(self.out_dir_edit.text().strip() or str(default_state_dir()))
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _save_and_accept(self) -> None:
        self.state.set_setting("keep_open", "1" if self.chk_keep_open.isChecked() else "0")
        self.state.set_setting("auto_queue_siblings", "1" if self.chk_siblings.isChecked() else "0")
        self.state.set_setting("resume_enabled", "1" if self.chk_resume.isChecked() else "0")
        self.state.set_setting("fullscreen_autohide", "1" if self.chk_fs_autohide.isChecked() else "0")
        self.state.set_setting("minimize_to_tray", "1" if self.chk_tray.isChecked() else "0")
        self.state.set_setting("global_media_keys", "1" if self.chk_media_keys.isChecked() else "0")
        self.state.set_setting("hwdec", self.hwdec_box.currentText())
        self.state.set_setting("seek_step", str(self.seek_step.value()))
        self.state.set_setting("scroll_action", str(self.scroll_box.currentData() or "volume"))

        self.state.set_setting("alang", self.alang_edit.text().strip())
        self.state.set_setting("slang", self.slang_edit.text().strip())
        self.state.set_setting("sub_scale", f"{self.sub_scale.value():.2f}")
        self.state.set_setting("sub_pos", str(self.sub_pos.value()))
        self.state.set_setting("volume_max", str(self.vol_max_box.currentData() or "150"))
        self.state.set_setting("audio_normalize", "1" if self.chk_norm.isChecked() else "0")
        self.state.set_setting("whisper_model", self.whisper_box.currentText())
        self.state.set_setting("whisper_backend", self.whisper_backend_box.currentText())
        self.state.set_setting("whisper_cli_path", self.wcli_edit.text().strip())
        self.state.set_setting("whisper_save_beside", "1" if self.chk_whisper_beside.isChecked() else "0")

        self.state.set_setting("output_dir", self.out_dir_edit.text().strip())
        self.state.set_setting("gif_fps", str(self.gif_fps.value()))
        self.state.set_setting("gif_width", str(self.gif_width.value()))
        self.state.set_setting("gif_burn_subs", "1" if self.chk_gif_subs.isChecked() else "0")
        self.state.set_setting("clip_reencode", "1" if self.chk_clip_reencode.isChecked() else "0")
        self.state.set_setting("audio_format", self.aud_fmt_box.currentText())
        self.state.set_setting("frame_format", self.frame_fmt_box.currentText())

        self.state.set_setting("libmpv_path", self.mpv_path_edit.text().strip())
        self.state.set_setting("mcp_confirm_interrupt", "1" if self.chk_mcp_confirm.isChecked() else "0")
        self.accept()


class KinoMainWindow(QMainWindow):
    toastSignal = Signal(str, str)  # message, optional capture_path
    fileLoadedSignal = Signal()
    eofReachedSignal = Signal()

    def __init__(self, state: KinoState) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1220, 740)
        self.setAcceptDrops(True)

        self._playlist: list[str] = []
        self._current_index: int = -1
        self._current_path: str = ""
        self._loop_mode: str = self.state.get_setting("loop_mode", "off")  # off | one | all
        self._shuffle: bool = False
        self._ab_a: float | None = None
        self._ab_b: float | None = None
        self._clip_start: float | None = None
        self._gif_start: float | None = None
        self._aud_start: float | None = None
        self._ui_hidden: bool = False
        self._playlist_was_visible: bool = True
        self._last_capture_path: str = ""
        self._sub_dialog: SubtitleSearchDialog | None = None
        self._range_dialog: RangeLoopDialog | None = None
        self._pending_seek: float | None = None
        self._pending_paused: bool | None = None
        self._file_loaded_event = threading.Event()
        self._player: Any = None
        self._track_sync_guard = False
        self._last_play_paused: bool | None = None
        self._last_pos_str: str = ""
        self._last_dur_sec: float = -1.0
        self._force_quit: bool = False
        self._tray: QSystemTrayIcon | None = None
        self._tray_notified: bool = False
        self._tray_now_act: QAction | None = None
        self._registered_hotkeys: set[int] = set()
        self._vol_save_timer = QTimer(self)
        self._vol_save_timer.setSingleShot(True)
        self._vol_save_timer.setInterval(350)
        self._vol_save_timer.timeout.connect(lambda: self.state.set_setting("volume", str(self.vol_slider.value())))

        self._build_ui()
        self._restore_window_geometry()
        self._bind_shortcuts()
        self._setup_tray_icon()

        self.toastSignal.connect(self._on_toast_signal)
        self.fileLoadedSignal.connect(self._handle_file_loaded)
        self.eofReachedSignal.connect(self._handle_eof_reached)

        # IPC bridge for headless MCP -> live "Show User" control
        self._ipc_bridge = _IpcBridge()
        self._ipc_bridge.request.connect(self._handle_ipc_on_main_thread)
        self._ipc_server = KinoIpcServer(self._dispatch_ipc_from_thread)
        self._ipc_server.start()

        # Poll playback progress & persist resume state cleanly
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(200)
        self._ui_timer.timeout.connect(self._poll_player)
        self._ui_timer.start()

        self._fs_hide_timer = QTimer(self)
        self._fs_hide_timer.setSingleShot(True)
        self._fs_hide_timer.setInterval(2000)
        self._fs_hide_timer.timeout.connect(self._on_fs_autohide_timeout)

        self._save_counter = 0
        self._apply_loop_mode_ui()
        self._apply_live_settings()
        self._refresh_recent_list()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        _apply_windows_dark_chrome(int(self.winId()))
        self._sync_global_media_hotkeys()

    def _setup_tray_icon(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        ico_p = _find_kino_icon()
        tray_icon = QIcon(str(ico_p)) if ico_p is not None else self.windowIcon()
        self._tray = QSystemTrayIcon(tray_icon, self)
        self._tray.setToolTip(f"{APP_NAME} — Media Player & MCP")

        menu = QMenu(self)
        self._tray_now_act = menu.addAction("Idle")
        self._tray_now_act.setEnabled(False)
        menu.addSeparator()
        act_show = menu.addAction("Show Kino")
        act_show.triggered.connect(self._bring_to_front)
        menu.addSeparator()
        act_pp = menu.addAction("Play / Pause")
        act_pp.triggered.connect(self.toggle_pause)
        act_next = menu.addAction("Next")
        act_next.triggered.connect(self.play_next)
        act_prev = menu.addAction("Previous")
        act_prev.triggered.connect(self.play_prev)
        act_stop = menu.addAction("Stop && Release File")
        act_stop.triggered.connect(self._stop_playback)
        menu.addSeparator()
        act_quit = menu.addAction("Quit Kino")
        act_quit.triggered.connect(self._quit_app)

        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        if self.state.get_setting("minimize_to_tray", "1") == "1":
            self._tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible() and not self.isMinimized():
                self.raise_()
                self.activateWindow()
            else:
                self._bring_to_front()

    def _quit_app(self) -> None:
        self._force_quit = True
        self.close()

    def _unregister_global_media_hotkeys(self) -> None:
        if sys.platform != "win32" or not self._registered_hotkeys:
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            for hk_id in list(self._registered_hotkeys):
                user32.UnregisterHotKey(hwnd, hk_id)
                self._registered_hotkeys.discard(hk_id)
        except Exception:
            self._registered_hotkeys.clear()

    def _sync_global_media_hotkeys(self) -> None:
        if sys.platform != "win32":
            return
        want = self.state.get_setting("global_media_keys", "1") == "1"
        if not want:
            self._unregister_global_media_hotkeys()
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            MOD_NOREPEAT = 0x4000
            # Virtual-Key codes: Play/Pause, Next, Previous, Stop
            specs = [
                (0x4B01, 0xB3),  # VK_MEDIA_PLAY_PAUSE
                (0x4B02, 0xB0),  # VK_MEDIA_NEXT_TRACK
                (0x4B03, 0xB1),  # VK_MEDIA_PREV_TRACK
                (0x4B04, 0xB2),  # VK_MEDIA_STOP
            ]
            for hk_id, vk in specs:
                if hk_id not in self._registered_hotkeys:
                    if user32.RegisterHotKey(hwnd, hk_id, MOD_NOREPEAT, vk):
                        self._registered_hotkeys.add(hk_id)
        except Exception:
            pass

    def nativeEvent(self, eventType, message):  # type: ignore[override]
        if sys.platform == "win32" and eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                import ctypes.wintypes as wt

                msg = wt.MSG.from_address(int(message))
                if msg.message == 0x0312:  # WM_HOTKEY
                    hk_id = int(msg.wParam)
                    if hk_id == 0x4B01:
                        self.toggle_pause()
                        return True, 0
                    if hk_id == 0x4B02:
                        self.play_next()
                        return True, 0
                    if hk_id == 0x4B03:
                        self.play_prev()
                        return True, 0
                    if hk_id == 0x4B04:
                        self._stop_playback()
                        return True, 0
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Main splitter: [Video / Home Stack] | [Collapsible Playlist Drawer]
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        root_lay.addWidget(self.splitter, 1)

        self.stage_stack = QStackedWidget()
        self.splitter.addWidget(self.stage_stack)

        # Page 0: Continue Watching / Home Screen
        home = QWidget()
        home_lay = QVBoxLayout(home)
        home_lay.setContentsMargins(36, 32, 36, 24)
        home_lay.setSpacing(14)

        hero_row = QHBoxLayout()
        hero_row.setSpacing(18)
        png_ico = _find_kino_icon(prefer_png=True)
        if png_ico is not None:
            mascot_lbl = QLabel()
            pm = QPixmap(str(png_ico)).scaled(
                96, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            mascot_lbl.setPixmap(pm)
            mascot_lbl.setFixedSize(96, 96)
            hero_row.addWidget(mascot_lbl)

        hero_text_col = QVBoxLayout()
        hero_text_col.setSpacing(4)
        hero = QLabel("Kino")
        hero.setStyleSheet("font-size: 32px; font-weight: 700; color: #e6edf3;")
        sub = QLabel("Drop any video, folder, or subtitle file here — or pick up where you left off.")
        sub.setStyleSheet("color: #8b949e; font-size: 14px;")
        hero_text_col.addStretch(1)
        hero_text_col.addWidget(hero)
        hero_text_col.addWidget(sub)
        hero_text_col.addStretch(1)
        hero_row.addLayout(hero_text_col, 1)
        home_lay.addLayout(hero_row)

        btn_row = QHBoxLayout()
        btn_open_home = QPushButton("Open Video...")
        btn_open_home.setProperty("accent", True)
        btn_open_home.clicked.connect(self._open_file_dialog)
        btn_folder_home = QPushButton("Open Folder / Playlist...")
        btn_folder_home.clicked.connect(self._open_folder_dialog)
        btn_row.addWidget(btn_open_home)
        btn_row.addWidget(btn_folder_home)
        btn_row.addStretch(1)
        home_lay.addLayout(btn_row)

        rec_lbl = QLabel("Continue Watching")
        rec_lbl.setStyleSheet("font-weight: 600; color: #58a6ff; margin-top: 8px;")
        home_lay.addWidget(rec_lbl)

        self.recent_list = QListWidget()
        self.recent_list.itemDoubleClicked.connect(self._on_recent_clicked)
        home_lay.addWidget(self.recent_list, 1)

        hint_lbl = QLabel("Shortcuts:  Space Play  ·  , / . Frame  ·  PgUp/PgDn Chapter  ·  V/S/# Sub & Audio  ·  F Full  ·  H Hide UI  ·  C/G/U Capture  ·  Ctrl+E Reveal  ·  A Range  ·  R Loop  ·  M Mute")
        hint_lbl.setStyleSheet("color: #6e7681; font-size: 11.5px; margin-top: 4px;")
        hint_lbl.setWordWrap(True)
        home_lay.addWidget(hint_lbl)
        self.stage_stack.addWidget(home)

        # Page 1: Native libmpv Video Surface
        self.video_surface = QWidget()
        self.video_surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.video_surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.video_surface.setMouseTracking(True)
        self.video_surface.setStyleSheet("background-color: #000000;")
        self.video_surface.installEventFilter(self)
        self.stage_stack.addWidget(self.video_surface)

        # Page 2: Audio-Only "Now Playing" Stage featuring Kino-chan with headphones
        self.audio_stage = QWidget()
        self.audio_stage.setStyleSheet("background-color: #0d1117;")
        aud_lay = QVBoxLayout(self.audio_stage)
        aud_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        aud_lay.setSpacing(14)
        music_ico = _find_kino_asset("kino_music.png") or _find_kino_icon(prefer_png=True)
        if music_ico is not None:
            m_art = QLabel()
            m_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
            m_art.setPixmap(
                QPixmap(str(music_ico)).scaled(
                    200, 200, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
            aud_lay.addWidget(m_art)
        self.audio_title_lbl = QLabel("Now Playing")
        self.audio_title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.audio_title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #e6edf3;")
        self.audio_title_lbl.setWordWrap(True)
        aud_sub = QLabel("Audio Playback  ·  Space Play/Pause  ·  R Gapless Loop  ·  U Capture Audio")
        aud_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        aud_sub.setStyleSheet("color: #8b949e; font-size: 12.5px;")
        aud_lay.addWidget(self.audio_title_lbl)
        aud_lay.addWidget(aud_sub)
        self.stage_stack.addWidget(self.audio_stage)

        # Right panel: First-class Playlist Drawer
        self.playlist_panel = QWidget()
        self.playlist_panel.setMinimumWidth(260)
        self.playlist_panel.setMaximumWidth(460)
        pl_lay = QVBoxLayout(self.playlist_panel)
        pl_lay.setContentsMargins(8, 8, 8, 8)
        pl_lay.setSpacing(6)

        pl_head = QHBoxLayout()
        pl_title = QLabel("Playlist")
        pl_title.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.pl_count_lbl = QLabel("0 items")
        self.pl_count_lbl.setStyleSheet("color: #8b949e;")
        pl_head.addWidget(pl_title)
        pl_head.addStretch(1)
        pl_head.addWidget(self.pl_count_lbl)
        pl_lay.addLayout(pl_head)

        self.pl_filter = QLineEdit()
        self.pl_filter.setPlaceholderText("Filter playlist...")
        self.pl_filter.textChanged.connect(self._refresh_playlist_widget)
        pl_lay.addWidget(self.pl_filter)

        self.pl_list = QListWidget()
        self.pl_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.pl_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.pl_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.pl_list.model().rowsMoved.connect(self._on_playlist_reordered)
        self.pl_list.itemDoubleClicked.connect(self._on_playlist_item_double_clicked)
        pl_lay.addWidget(self.pl_list, 1)

        pl_btns_1 = QHBoxLayout()
        for label, cb in [
            ("+ Files", self._add_files_to_playlist),
            ("Remove", self._remove_selected_playlist_item),
            ("Clear", self._clear_playlist),
        ]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            pl_btns_1.addWidget(b)
        pl_lay.addLayout(pl_btns_1)

        pl_btns_2 = QHBoxLayout()
        self.btn_shuffle = QPushButton("Shuffle")
        self.btn_shuffle.setCheckable(True)
        self.btn_shuffle.toggled.connect(self._toggle_shuffle)
        btn_load_m3u = QPushButton("Load M3U")
        btn_load_m3u.clicked.connect(self._load_m3u_dialog)
        btn_save_m3u = QPushButton("Save M3U")
        btn_save_m3u.clicked.connect(self._save_m3u_dialog)
        pl_btns_2.addWidget(self.btn_shuffle)
        pl_btns_2.addWidget(btn_load_m3u)
        pl_btns_2.addWidget(btn_save_m3u)
        pl_lay.addLayout(pl_btns_2)

        self.splitter.addWidget(self.playlist_panel)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)

        # Bottom Control Deck
        self.control_deck = QWidget()
        self.control_deck.setStyleSheet("background-color: #11161d; border-top: 1px solid #21262d;")
        ctrl_lay = QVBoxLayout(self.control_deck)
        ctrl_lay.setContentsMargins(10, 6, 10, 8)
        ctrl_lay.setSpacing(6)

        # Seekbar row
        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self.lbl_pos = QLabel("00:00")
        self.lbl_pos.setProperty("mono", True)
        self.lbl_pos.setMinimumWidth(50)
        self.seek_slider = ChapterSeekSlider()
        self.seek_slider.seekRequested.connect(self._seek_to)
        self.lbl_dur = QLabel("00:00")
        self.lbl_dur.setProperty("mono", True)
        self.lbl_dur.setMinimumWidth(50)
        self.lbl_dur.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        seek_row.addWidget(self.lbl_pos)
        seek_row.addWidget(self.seek_slider, 1)
        seek_row.addWidget(self.lbl_dur)
        ctrl_lay.addLayout(seek_row)

        # Transport + Tracks + Capture + Window row (cleanly grouped with subtle vertical dividers)
        bar = QHBoxLayout()
        bar.setSpacing(5)

        btn_prev = QPushButton()
        btn_prev.setIcon(_vec_icon("prev"))
        btn_prev.setIconSize(QSize(15, 15))
        btn_prev.setProperty("compact", True)
        btn_prev.setToolTip("Previous in Playlist")
        btn_prev.clicked.connect(self.play_prev)

        self.btn_play = QPushButton()
        self.btn_play.setIcon(_vec_icon("play", "#ffffff"))
        self.btn_play.setIconSize(QSize(16, 16))
        self.btn_play.setProperty("accent", True)
        self.btn_play.setMinimumWidth(42)
        self.btn_play.setToolTip("Play / Pause (Space or click video)")
        self.btn_play.clicked.connect(self.toggle_pause)

        btn_next = QPushButton()
        btn_next.setIcon(_vec_icon("next"))
        btn_next.setIconSize(QSize(15, 15))
        btn_next.setProperty("compact", True)
        btn_next.setToolTip("Next in Playlist")
        btn_next.clicked.connect(self.play_next)

        btn_replay = QPushButton()
        btn_replay.setIcon(_vec_icon("replay"))
        btn_replay.setIconSize(QSize(15, 15))
        btn_replay.setProperty("compact", True)
        btn_replay.setToolTip("Replay from 00:00")
        btn_replay.clicked.connect(lambda: self._seek_to(0.0, unpause=True))

        self.btn_loop_bar = QPushButton("Loop: Off")
        self.btn_loop_bar.setToolTip("Cycle Loop mode: Off -> One (gapless) -> All (R)")
        self.btn_loop_bar.clicked.connect(self._cycle_loop_mode)

        bar.addWidget(btn_prev)
        bar.addWidget(self.btn_play)
        bar.addWidget(btn_next)
        bar.addWidget(btn_replay)
        bar.addWidget(self.btn_loop_bar)

        # Mute button + Volume slider
        self._muted = False
        self._pre_mute_vol = int(self.state.get_setting("volume", "100"))
        self.btn_mute = QPushButton()
        self.btn_mute.setIcon(_vec_icon("vol"))
        self.btn_mute.setIconSize(QSize(15, 15))
        self.btn_mute.setProperty("compact", True)
        self.btn_mute.setToolTip("Mute / Unmute (M)")
        self.btn_mute.clicked.connect(self.toggle_mute)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 150)
        self.vol_slider.setFixedWidth(78)
        init_vol = int(self.state.get_setting("volume", "100"))
        self.vol_slider.setValue(init_vol)
        self.lbl_vol = QLabel(f"{init_vol}%")
        self.lbl_vol.setProperty("mono", True)
        self.lbl_vol.setFixedWidth(36)
        self.vol_slider.valueChanged.connect(self._set_volume)
        bar.addWidget(self.btn_mute)
        bar.addWidget(self.vol_slider)
        bar.addWidget(self.lbl_vol)

        bar.addWidget(_make_vdiv())

        # Speed + Audio & Subtitle Track selectors
        self.speed_box = QComboBox()
        self.speed_box.setMaximumWidth(62)
        self.speed_box.setToolTip("Playback Speed")
        for sp in ["0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x", "2.5x"]:
            self.speed_box.addItem(sp)
        self.speed_box.setCurrentText("1.0x")
        self.speed_box.currentTextChanged.connect(self._on_speed_changed)
        bar.addWidget(self.speed_box)

        self.audio_box = QComboBox()
        self.audio_box.setMaximumWidth(104)
        self.audio_box.setToolTip("Audio Track")
        self.audio_box.addItem("Audio: —", "")
        self.audio_box.currentIndexChanged.connect(self._on_audio_track_changed)
        self.sub_box = QComboBox()
        self.sub_box.setMaximumWidth(104)
        self.sub_box.setToolTip("Subtitle Track")
        self.sub_box.addItem("Subs: —", "")
        self.sub_box.currentIndexChanged.connect(self._on_sub_track_changed)
        btn_sub_search = QPushButton()
        btn_sub_search.setIcon(_vec_icon("search"))
        btn_sub_search.setIconSize(QSize(15, 15))
        btn_sub_search.setProperty("compact", True)
        btn_sub_search.setToolTip("Search Subtitles & Jump to Line (Ctrl+F)")
        btn_sub_search.clicked.connect(self._open_subtitle_search)
        bar.addWidget(self.audio_box)
        bar.addWidget(self.sub_box)
        bar.addWidget(btn_sub_search)

        bar.addStretch(1)

        # Capture Studio group
        self.btn_ab = QPushButton("A-B")
        self.btn_ab.setToolTip("Open precision A-B Loop & Timecode Range picker (A)")
        self.btn_ab.clicked.connect(self._open_range_picker)
        btn_shot = QPushButton("PNG")
        btn_shot.setToolTip("Save current frame screenshot")
        btn_shot.clicked.connect(self._capture_frame)
        self.btn_clip = QPushButton("Clip")
        self.btn_clip.setToolTip("Toggle MP4 Clip recording: press C to start/stop (or uses active A-B loop)")
        self.btn_clip.clicked.connect(self._toggle_clip_recording)
        self.btn_gif = QPushButton("GIF")
        self.btn_gif.setToolTip("Toggle GIF recording: press G to start/stop (or uses active A-B loop)")
        self.btn_gif.clicked.connect(self._toggle_gif_recording)
        self.btn_aud = QPushButton("Audio")
        self.btn_aud.setToolTip("Toggle Audio capture: press U to start/stop (or uses active A-B loop)")
        self.btn_aud.clicked.connect(self._toggle_audio_recording)

        for w in [self.btn_ab, btn_shot, self.btn_clip, self.btn_gif, self.btn_aud]:
            bar.addWidget(w)

        bar.addWidget(_make_vdiv())

        # Window Controls group
        self.btn_pip = QPushButton("Top")
        self.btn_pip.setCheckable(True)
        self.btn_pip.setToolTip("Always on Top (P)")
        self.btn_pip.toggled.connect(self._toggle_always_on_top)

        self.btn_hide_ui = QPushButton("Hide")
        self.btn_hide_ui.setToolTip("Hide UI for pure video (H or right-click video to restore)")
        self.btn_hide_ui.clicked.connect(self.toggle_ui_hidden)

        self.btn_full = QPushButton()
        self.btn_full.setIcon(_vec_icon("fullscreen"))
        self.btn_full.setIconSize(QSize(15, 15))
        self.btn_full.setProperty("compact", True)
        self.btn_full.setCheckable(True)
        self.btn_full.setToolTip("Borderless Fullscreen (F or double-click video)")
        self.btn_full.clicked.connect(self.toggle_fullscreen)

        self.btn_pl_toggle = QPushButton()
        self.btn_pl_toggle.setIcon(_vec_icon("playlist"))
        self.btn_pl_toggle.setIconSize(QSize(15, 15))
        self.btn_pl_toggle.setProperty("compact", True)
        self.btn_pl_toggle.setCheckable(True)
        self.btn_pl_toggle.setChecked(True)
        self.btn_pl_toggle.setToolTip("Toggle Playlist Drawer (L)")
        self.btn_pl_toggle.toggled.connect(self.playlist_panel.setVisible)

        btn_settings = QPushButton()
        btn_settings.setIcon(_vec_icon("settings"))
        btn_settings.setIconSize(QSize(15, 15))
        btn_settings.setProperty("compact", True)
        btn_settings.setToolTip("Kino Settings")
        btn_settings.clicked.connect(self._open_settings)

        for w in [self.btn_pip, self.btn_hide_ui, self.btn_full, self.btn_pl_toggle, btn_settings]:
            bar.addWidget(w)

        ctrl_lay.addLayout(bar)

        self.toast_lbl = QPushButton("")
        self.toast_lbl.setFlat(True)
        self.toast_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toast_lbl.setStyleSheet("QPushButton { color: #3fb950; font-size: 12px; text-align: left; border: none; background: transparent; padding: 1px 2px; } QPushButton:hover { text-decoration: underline; }")
        self.toast_lbl.setToolTip("Click (or press Ctrl+E) to reveal last saved capture")
        self.toast_lbl.clicked.connect(self._reveal_last_capture)
        self.toast_lbl.setVisible(False)
        ctrl_lay.addWidget(self.toast_lbl)

        root_lay.addWidget(self.control_deck)

    def _init_mpv(self) -> None:
        prepare_libmpv_environment(self.state.get_setting("libmpv_path", ""))
        locale.setlocale(locale.LC_NUMERIC, "C")
        try:
            import mpv  # type: ignore[import-untyped]
        except Exception as exc:
            QMessageBox.critical(
                self,
                "libmpv not found",
                f"Could not load libmpv ({exc}).\nSet KINO_LIBMPV_PATH or pick libmpv-2.dll in Settings -> Engine & MCP.",
            )
            return

        keep_open = "yes" if self.state.get_setting("keep_open", "1") == "1" else "no"
        vol_max = int(self.state.get_setting("volume_max", "150"))
        self._player = mpv.MPV(
            wid=str(int(self.video_surface.winId())),
            keep_open=keep_open,
            loop_file="inf" if self._loop_mode == "one" else "no",
            hwdec=self.state.get_setting("hwdec", "auto-safe"),
            sub_auto="fuzzy",
            osc=False,
            input_default_bindings=False,
            input_vo_keyboard=False,
            volume=min(vol_max, int(self.state.get_setting("volume", "100"))),
            volume_max=vol_max,
        )
        self._apply_live_settings()

        @self._player.event_callback("file-loaded")
        def _on_file_loaded(_event) -> None:
            self.fileLoadedSignal.emit()

        @self._player.property_observer("eof-reached")
        def _on_eof(_name, value) -> None:
            if value:
                self.eofReachedSignal.emit()

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self.toggle_pause)
        QShortcut(QKeySequence("F"), self, self.toggle_fullscreen)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self._exit_fullscreen)
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._seek_relative(float(self.state.get_setting("seek_step", "5"))))
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._seek_relative(-float(self.state.get_setting("seek_step", "5"))))
        QShortcut(QKeySequence("Shift+Right"), self, lambda: self._seek_relative(30.0))
        QShortcut(QKeySequence("Shift+Left"), self, lambda: self._seek_relative(-30.0))
        QShortcut(QKeySequence("L"), self, lambda: self.btn_pl_toggle.toggle())
        QShortcut(QKeySequence("P"), self, lambda: self.btn_pip.toggle())
        QShortcut(QKeySequence("Ctrl+O"), self, self._open_file_dialog)
        QShortcut(QKeySequence("Ctrl+F"), self, self._open_subtitle_search)
        QShortcut(QKeySequence("A"), self, self._open_range_picker)
        QShortcut(QKeySequence("C"), self, self._toggle_clip_recording)
        QShortcut(QKeySequence("G"), self, self._toggle_gif_recording)
        QShortcut(QKeySequence("U"), self, self._toggle_audio_recording)
        QShortcut(QKeySequence("R"), self, self._cycle_loop_mode)
        QShortcut(QKeySequence("M"), self, self.toggle_mute)
        QShortcut(QKeySequence("H"), self, self.toggle_ui_hidden)
        QShortcut(QKeySequence("["), self, lambda: self._adjust_sub_delay(-0.1))
        QShortcut(QKeySequence("]"), self, lambda: self._adjust_sub_delay(0.1))
        QShortcut(QKeySequence("."), self, self._frame_step_forward)
        QShortcut(QKeySequence(","), self, self._frame_step_backward)
        QShortcut(QKeySequence(Qt.Key.Key_PageUp), self, lambda: self._step_chapter(-1))
        QShortcut(QKeySequence(Qt.Key.Key_PageDown), self, lambda: self._step_chapter(1))
        QShortcut(QKeySequence("V"), self, self._toggle_sub_visibility)
        QShortcut(QKeySequence("S"), self, self._cycle_sub_track)
        QShortcut(QKeySequence("#"), self, self._cycle_audio_track)
        QShortcut(QKeySequence("Ctrl+E"), self, self._reveal_last_capture)
        QShortcut(QKeySequence(Qt.Key.Key_MediaTogglePlayPause), self, self.toggle_pause)
        QShortcut(QKeySequence(Qt.Key.Key_MediaPlay), self, self._media_play)
        QShortcut(QKeySequence(Qt.Key.Key_MediaPause), self, self._media_pause)
        QShortcut(QKeySequence(Qt.Key.Key_MediaNext), self, self.play_next)
        QShortcut(QKeySequence(Qt.Key.Key_MediaPrevious), self, self.play_prev)
        QShortcut(QKeySequence(Qt.Key.Key_MediaStop), self, self._stop_playback)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.video_surface:
            if event.type() == QEvent.Type.MouseButtonPress:
                btn = getattr(event, "button", lambda: None)()
                if btn == Qt.MouseButton.LeftButton:
                    self.toggle_pause()
                    return True
                if btn == Qt.MouseButton.RightButton:
                    self.toggle_ui_hidden()
                    return True
            if event.type() == QEvent.Type.MouseButtonDblClick:
                self.toggle_fullscreen()
                return True
            if event.type() == QEvent.Type.MouseMove and self.isFullScreen() and not self._ui_hidden:
                if self.state.get_setting("fullscreen_autohide", "1") == "1":
                    if not self.control_deck.isVisible():
                        self.control_deck.setVisible(True)
                    self._fs_hide_timer.start()
            if event.type() == QEvent.Type.Wheel:
                delta = event.angleDelta().y()  # type: ignore[attr-defined]
                if self.state.get_setting("scroll_action", "volume") == "seek":
                    step_s = float(self.state.get_setting("seek_step", "5"))
                    self._seek_relative(step_s if delta > 0 else -step_s)
                else:
                    step = 5 if delta > 0 else -5
                    vmax = self.vol_slider.maximum()
                    self.vol_slider.setValue(max(0, min(vmax, self.vol_slider.value() + step)))
                return True
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # type: ignore[override]
        urls = event.mimeData().urls()
        media_paths: list[str] = []
        sub_paths: list[str] = []
        for u in urls:
            local = u.toLocalFile()
            if not local:
                continue
            p = Path(local)
            if p.is_dir():
                for child in sorted(p.iterdir()):
                    if child.is_file() and is_media_file(child):
                        media_paths.append(str(child.resolve()))
            elif p.is_file():
                if is_subtitle_file(p):
                    sub_paths.append(str(p.resolve()))
                elif p.suffix.lower() in {".m3u", ".m3u8"}:
                    media_paths.extend(load_m3u_playlist(p))
                elif is_media_file(p):
                    media_paths.append(str(p.resolve()))

        for sp in sub_paths:
            if self._player is not None and self._current_path:
                self._player.sub_add(sp)
                self._sync_track_dropdowns()
                self._show_toast(f"Loaded subtitle: {Path(sp).name}")

        if len(media_paths) == 1:
            self.open_media(media_paths[0], auto_queue_siblings=self.state.get_setting("auto_queue_siblings", "1") == "1")
        elif len(media_paths) > 1:
            self.set_playlist(media_paths, play_index=0)

    def _on_toast_signal(self, msg: str, capture_path: str) -> None:
        if capture_path:
            self._last_capture_path = capture_path
            msg = f"{msg}   [Click or Ctrl+E to reveal]"
        self._show_toast(msg)

    def _show_toast(self, msg: str) -> None:
        self.toast_lbl.setText(msg)
        self.toast_lbl.setVisible(True)
        QTimer.singleShot(5500, lambda: self.toast_lbl.setVisible(False) if self.toast_lbl.text() == msg else None)

    def _reveal_last_capture(self) -> None:
        if not self._last_capture_path:
            return
        p = Path(self._last_capture_path)
        folder = p.parent if p.parent.is_dir() else default_state_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _restore_window_geometry(self) -> None:
        raw = self.state.get_setting("window_geometry", "")
        if raw:
            try:
                self.restoreGeometry(base64.b64decode(raw))
            except Exception:
                pass

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._save_current_history()
        try:
            geom = base64.b64encode(bytes(self.saveGeometry())).decode("ascii")
            self.state.set_setting("window_geometry", geom)
        except Exception:
            pass
        if (
            not self._force_quit
            and self.state.get_setting("minimize_to_tray", "1") == "1"
            and self._tray is not None
            and self._tray.isVisible()
        ):
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self._tray.showMessage(
                    APP_NAME,
                    "Still running in the system tray (right-click for playback controls or Quit).",
                    QSystemTrayIcon.MessageIcon.Information,
                    2500,
                )
            return
        self._unregister_global_media_hotkeys()
        if self._tray is not None:
            self._tray.hide()
        self._ipc_server.stop()
        if self._player is not None:
            try:
                self._player.terminate()
            except Exception:
                pass
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()

    # --- Media & Playlist operations ---

    def open_media(
        self,
        path: str,
        *,
        timestamp_sec: float | None = None,
        paused: bool | None = None,
        auto_queue_siblings: bool = True,
    ) -> None:
        p = str(Path(path).resolve())
        if not Path(p).is_file():
            self._show_toast(f"File not found: {p}")
            return
        if auto_queue_siblings:
            siblings = discover_sibling_media(p)
            self._playlist = siblings
            self._current_index = siblings.index(p) if p in siblings else 0
        else:
            if p not in self._playlist:
                self._playlist.append(p)
            self._current_index = self._playlist.index(p)

        self._refresh_playlist_widget()
        self._play_index(self._current_index, timestamp_sec=timestamp_sec, paused=paused)

    def set_playlist(self, paths: list[str], *, clear: bool = True, play_index: int | None = None) -> None:
        resolved = [str(Path(x).resolve()) for x in paths if Path(x).is_file()]
        if clear:
            self._playlist = resolved
        else:
            for item in resolved:
                if item not in self._playlist:
                    self._playlist.append(item)
        self._refresh_playlist_widget()
        if play_index is not None and 0 <= play_index < len(self._playlist):
            self._play_index(play_index)

    def _play_index(self, idx: int, *, timestamp_sec: float | None = None, paused: bool | None = None) -> None:
        if not (0 <= idx < len(self._playlist)):
            return
        self.stage_stack.setCurrentWidget(self.video_surface)
        if self._player is None:
            QApplication.processEvents()
            self._init_mpv()
        if self._player is None:
            return
        self._save_current_history()
        self._current_index = idx
        self._current_path = self._playlist[idx]
        self._ab_a = None
        self._ab_b = None
        self._clip_start = None
        self._gif_start = None
        self._aud_start = None
        self.btn_clip.setText("Clip")
        self.btn_clip.setStyleSheet("")
        self.btn_gif.setText("GIF")
        self.btn_gif.setStyleSheet("")
        self.btn_aud.setText("Audio")
        self.btn_aud.setStyleSheet("")
        self.seek_slider.set_ab_loop(None, None)
        self.btn_ab.setText("A-B")
        self.btn_ab.setStyleSheet("")

        resume_on = self.state.get_setting("resume_enabled", "1") == "1"
        saved = self.state.get_file_state(self._current_path) if resume_on else None
        if timestamp_sec is not None:
            self._pending_seek = max(0.0, float(timestamp_sec))
        elif saved and saved["position_sec"] > 5.0 and (saved["duration_sec"] <= 0 or saved["position_sec"] < saved["duration_sec"] * 0.95):
            self._pending_seek = float(saved["position_sec"])
        else:
            self._pending_seek = None

        self._pending_paused = paused
        self._file_loaded_event.clear()
        is_audio_only = Path(self._current_path).suffix.lower() in {".mp3", ".flac", ".wav", ".ogg", ".opus", ".m4a", ".aac"}
        if is_audio_only:
            self.audio_title_lbl.setText(Path(self._current_path).stem)
            self.stage_stack.setCurrentWidget(self.audio_stage)
        else:
            self.stage_stack.setCurrentWidget(self.video_surface)
        self.setWindowTitle(f"{Path(self._current_path).name} — {APP_NAME}")
        if self._tray_now_act is not None:
            self._tray_now_act.setText(Path(self._current_path).name[:48])
        if self._tray is not None:
            self._tray.setToolTip(f"{APP_NAME} — {Path(self._current_path).name}")
        self._player.play(self._current_path)
        if paused is not None:
            self._player.pause = bool(paused)
        else:
            self._player.pause = False
        self._refresh_playlist_widget()

    def _handle_file_loaded(self) -> None:
        if self._player is None:
            return
        if self._pending_seek is not None:
            try:
                self._player.seek(self._pending_seek, "absolute+exact")
            except Exception:
                pass
            self._pending_seek = None
        if self._pending_paused is not None:
            self._player.pause = bool(self._pending_paused)
            self._pending_paused = None

        try:
            dur = float(self._player.duration or 0.0)
            self.seek_slider.set_duration(dur)
            self.lbl_dur.setText(format_hhmmss(dur))
            chapters = self._player.chapter_list or []
            self.seek_slider.set_chapters(chapters)
        except Exception:
            pass
        self._sync_track_dropdowns()
        self._file_loaded_event.set()

    def _handle_eof_reached(self) -> None:
        if not self._playlist:
            return
        if self._loop_mode == "one":
            self._seek_to(0.0, unpause=True)
            return
        if self._shuffle and len(self._playlist) > 1:
            choices = [i for i in range(len(self._playlist)) if i != self._current_index]
            self._play_index(random.choice(choices))
            return
        if self._current_index + 1 < len(self._playlist):
            self._play_index(self._current_index + 1)
            return
        if self._loop_mode == "all" and self._playlist:
            self._play_index(0)
            return
        # Default: keep-open=yes parks cleanly on the last frame with a helpful toast
        self._show_toast("Finished playback — parked on final frame (click Replay or Next)")

    def _sync_track_dropdowns(self) -> None:
        if self._player is None:
            return
        self._track_sync_guard = True
        try:
            tracks = self._player.track_list or []
            self.audio_box.clear()
            self.sub_box.clear()
            self.audio_box.addItem("Audio: Off", "no")
            self.sub_box.addItem("Sub: Off", "no")
            sel_a = 0
            sel_s = 0
            for tr in tracks:
                ttype = tr.get("type")
                tid = str(tr.get("id", ""))
                lang = tr.get("lang") or ""
                title = tr.get("title") or ""
                label = f"#{tid} {lang} {title}".strip()
                if ttype == "audio":
                    self.audio_box.addItem(f"Aud: {label}", tid)
                    if tr.get("selected"):
                        sel_a = self.audio_box.count() - 1
                elif ttype == "sub":
                    self.sub_box.addItem(f"Sub: {label}", tid)
                    if tr.get("selected"):
                        sel_s = self.sub_box.count() - 1
            self.audio_box.setCurrentIndex(sel_a)
            self.sub_box.setCurrentIndex(sel_s)
        finally:
            self._track_sync_guard = False

    def _poll_player(self) -> None:
        if self._player is None or not self._current_path:
            return
        try:
            pos = float(self._player.time_pos or 0.0)
            dur = float(self._player.duration or 0.0)
            paused = bool(self._player.pause)
            pos_str = format_hhmmss(pos)
            if pos_str != self._last_pos_str:
                self._last_pos_str = pos_str
                self.lbl_pos.setText(pos_str)
            if dur > 0:
                if abs(dur - self._last_dur_sec) > 0.05:
                    self._last_dur_sec = dur
                    self.seek_slider.set_duration(dur)
                    self.lbl_dur.setText(format_hhmmss(dur))
                self.seek_slider.set_position_sec(pos)
            if paused != self._last_play_paused:
                self._last_play_paused = paused
                self.btn_play.setIcon(_vec_icon("play" if paused else "pause", "#ffffff"))

            # Enforce A-B loop cleanly
            if self._ab_a is not None and self._ab_b is not None and pos >= self._ab_b:
                self._player.seek(self._ab_a, "absolute")

            # Live Clip / GIF / Audio recording elapsed counters
            if self._clip_start is not None:
                c_elapsed = max(0.0, pos - self._clip_start)
                self.btn_clip.setText(f"● CLIP {c_elapsed:.1f}s")
            if self._gif_start is not None:
                elapsed = max(0.0, pos - self._gif_start)
                self.btn_gif.setText(f"● GIF {elapsed:.1f}s")
            if self._aud_start is not None:
                a_elapsed = max(0.0, pos - self._aud_start)
                self.btn_aud.setText(f"● AUD {a_elapsed:.1f}s")

            self._save_counter += 1
            if self._save_counter >= 15:  # Every ~3 seconds
                self._save_counter = 0
                self._save_current_history()
        except Exception:
            pass

    def _save_current_history(self) -> None:
        if self._player is None or not self._current_path:
            return
        try:
            pos = float(self._player.time_pos or 0.0)
            dur = float(self._player.duration or 0.0)
            speed = float(self._player.speed or 1.0)
            self.state.upsert_history(self._current_path, position_sec=pos, duration_sec=dur, speed=speed)
        except Exception:
            pass

    def _refresh_recent_list(self) -> None:
        self.recent_list.clear()
        for row in self.state.list_recent(limit=25):
            if not Path(row["path"]).is_file():
                continue
            prog = f"{format_hhmmss(row['position_sec'])} / {format_hhmmss(row['duration_sec'])}" if row["duration_sec"] > 0 else ""
            item = QListWidgetItem(f"{row['title']}   —   {prog}")
            item.setData(Qt.ItemDataRole.UserRole, row["path"])
            item.setToolTip(row["path"])
            self.recent_list.addItem(item)

    def _on_recent_clicked(self, item: QListWidgetItem) -> None:
        path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if path:
            self.open_media(path, auto_queue_siblings=self.state.get_setting("auto_queue_siblings", "1") == "1")

    # --- Controls ---

    def toggle_pause(self) -> None:
        if self._player is not None and self._current_path:
            self._player.pause = not bool(self._player.pause)

    def _media_play(self) -> None:
        if self._player is not None and self._current_path:
            self._player.pause = False

    def _media_pause(self) -> None:
        if self._player is not None and self._current_path:
            self._player.pause = True

    def _stop_playback(self) -> None:
        if self._player is not None and self._current_path:
            self._save_current_history()
            try:
                self._player.command("stop")
            except Exception:
                pass
        self._current_path = ""
        self._current_index = -1
        self._ab_a = None
        self._ab_b = None
        self.seek_slider.set_ab_loop(None, None)
        self.stage_stack.setCurrentIndex(0)
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        if self._tray_now_act is not None:
            self._tray_now_act.setText("Idle")
        if self._tray is not None:
            self._tray.setToolTip(f"{APP_NAME} — Media Player & MCP")
        self._refresh_recent_list()
        self._show_toast("Playback stopped & file handle released")

    def _seek_to(self, sec: float, *, unpause: bool = False) -> None:
        if self._player is not None and self._current_path:
            self._player.seek(max(0.0, float(sec)), "absolute+exact")
            if unpause:
                self._player.pause = False

    def _seek_relative(self, delta: float) -> None:
        if self._player is not None and self._current_path:
            self._player.seek(float(delta), "relative")

    def _frame_step_forward(self) -> None:
        if self._player is not None and self._current_path:
            try:
                self._player.pause = True
                try:
                    self._player.command("frame-step", "1", "mute")
                except Exception:
                    self._player.command("frame-step")
            except Exception:
                pass

    def _frame_step_backward(self) -> None:
        if self._player is not None and self._current_path:
            try:
                self._player.pause = True
                self._player.command("frame-back-step")
            except Exception:
                pass

    def _step_chapter(self, delta: int) -> None:
        if self._player is None or not self._current_path:
            return
        try:
            self._player.command("add", "chapter", int(delta))
            ch_idx = self._player.chapter
            chapters = self._player.chapter_list or []
            if isinstance(ch_idx, int) and 0 <= ch_idx < len(chapters):
                title = chapters[ch_idx].get("title") or f"Chapter {ch_idx + 1}"
                self._show_toast(f"Chapter {ch_idx + 1}/{len(chapters)}: {title}")
        except Exception:
            pass

    def _toggle_sub_visibility(self) -> None:
        if self._player is None or not self._current_path:
            return
        try:
            vis = not bool(self._player.sub_visibility)
            self._player.sub_visibility = vis
            self._show_toast(f"Subtitles: {'On' if vis else 'Off'}")
        except Exception:
            pass

    def _cycle_sub_track(self) -> None:
        if self._player is None or not self._current_path:
            return
        try:
            self._player.command("cycle", "sub")
            QTimer.singleShot(60, self._sync_track_dropdowns)
            self._show_toast(f"Subtitle track: {self._player.sid}")
        except Exception:
            pass

    def _cycle_audio_track(self) -> None:
        if self._player is None or not self._current_path:
            return
        try:
            self._player.command("cycle", "audio")
            QTimer.singleShot(60, self._sync_track_dropdowns)
            self._show_toast(f"Audio track: {self._player.aid}")
        except Exception:
            pass

    def play_next(self) -> None:
        if not self._playlist:
            return
        nxt = (self._current_index + 1) % len(self._playlist)
        self._play_index(nxt)

    def play_prev(self) -> None:
        if not self._playlist:
            return
        prv = (self._current_index - 1) % len(self._playlist)
        self._play_index(prv)

    def toggle_mute(self) -> None:
        if not self._muted and self.vol_slider.value() > 0:
            self._pre_mute_vol = self.vol_slider.value()
            self._muted = True
            self.vol_slider.setValue(0)
        else:
            self._muted = False
            self.vol_slider.setValue(max(10, self._pre_mute_vol))

    def _set_volume(self, val: int) -> None:
        self.lbl_vol.setText(f"{val}%")
        self.btn_mute.setIcon(_vec_icon("mute" if val == 0 else ("vol_low" if val < 50 else "vol")))
        if val > 0:
            self._muted = False
        self._vol_save_timer.start()
        if self._player is not None:
            self._player.volume = val

    def _on_speed_changed(self, text: str) -> None:
        if self._player is not None:
            try:
                self._player.speed = float(text.rstrip("x"))
            except Exception:
                pass

    def _on_audio_track_changed(self, _idx: int) -> None:
        if self._track_sync_guard or self._player is None:
            return
        aid = self.audio_box.currentData()
        if aid:
            self._player.aid = aid

    def _on_sub_track_changed(self, _idx: int) -> None:
        if self._track_sync_guard or self._player is None:
            return
        sid = self.sub_box.currentData()
        if sid:
            self._player.sid = sid

    def _adjust_sub_delay(self, delta: float) -> None:
        if self._player is None:
            return
        cur = float(self._player.sub_delay or 0.0) + delta
        self._player.sub_delay = round(cur, 2)
        self._show_toast(f"Subtitle delay: {cur:+.1f}s")

    def toggle_ui_hidden(self) -> None:
        self._ui_hidden = not self._ui_hidden
        if self._ui_hidden:
            self._playlist_was_visible = self.playlist_panel.isVisible()
            self.control_deck.setVisible(False)
            self.playlist_panel.setVisible(False)
        else:
            self.control_deck.setVisible(True)
            self.playlist_panel.setVisible(self._playlist_was_visible)
            self.btn_pl_toggle.blockSignals(True)
            self.btn_pl_toggle.setChecked(self._playlist_was_visible)
            self.btn_pl_toggle.blockSignals(False)

    def _on_fs_autohide_timeout(self) -> None:
        if self.isFullScreen() and not self._ui_hidden and self.state.get_setting("fullscreen_autohide", "1") == "1":
            self.control_deck.setVisible(False)

    def _apply_live_settings(self) -> None:
        vmax = max(100, min(200, int(self.state.get_setting("volume_max", "150"))))
        self.vol_slider.setRange(0, vmax)
        if self.vol_slider.value() > vmax:
            self.vol_slider.setValue(vmax)
        if self._tray is not None:
            want_tray = self.state.get_setting("minimize_to_tray", "1") == "1"
            self._tray.setVisible(want_tray)
        self._sync_global_media_hotkeys()
        if self._player is None:
            return
        try:
            self._player.keep_open = "yes" if self.state.get_setting("keep_open", "1") == "1" else "no"
            self._player.hwdec = self.state.get_setting("hwdec", "auto-safe")
            self._player.volume_max = vmax
            alang = self.state.get_setting("alang", "").strip()
            slang = self.state.get_setting("slang", "").strip()
            if alang:
                self._player.alang = alang
            if slang:
                self._player.slang = slang
            self._player.sub_scale = float(self.state.get_setting("sub_scale", "1.0"))
            self._player.sub_pos = int(self.state.get_setting("sub_pos", "100"))
            self._player.af = "lavfi=[dynaudnorm]" if self.state.get_setting("audio_normalize", "0") == "1" else ""
        except Exception:
            pass

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._fs_hide_timer.stop()
            self.showNormal()
            self.btn_full.setChecked(False)
            if not self._ui_hidden:
                self.control_deck.setVisible(True)
                self.playlist_panel.setVisible(self._playlist_was_visible)
                self.btn_pl_toggle.blockSignals(True)
                self.btn_pl_toggle.setChecked(self._playlist_was_visible)
                self.btn_pl_toggle.blockSignals(False)
        else:
            if not self._ui_hidden:
                self._playlist_was_visible = self.playlist_panel.isVisible()
            self.playlist_panel.setVisible(False)
            self.btn_pl_toggle.blockSignals(True)
            self.btn_pl_toggle.setChecked(False)
            self.btn_pl_toggle.blockSignals(False)
            self.showFullScreen()
            self.btn_full.setChecked(True)
            if self.state.get_setting("fullscreen_autohide", "1") == "1":
                self._fs_hide_timer.start()

    def _exit_fullscreen(self) -> None:
        if self._ui_hidden:
            self.toggle_ui_hidden()
        if self.isFullScreen():
            self.toggle_fullscreen()

    def _toggle_always_on_top(self, checked: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
        self.show()
        _apply_windows_dark_chrome(int(self.winId()))

    def _open_range_picker(self) -> None:
        if self._player is None or not self._current_path:
            return
        if self._range_dialog is not None:
            self._range_dialog.close()
        pos = float(self._player.time_pos or 0.0)
        dur = float(self._player.duration or 0.0)
        dlg = RangeLoopDialog(pos, dur, self._ab_a, self._ab_b, self)
        dlg.setModal(False)
        dlg.applyLoopRequested.connect(self._set_ab_loop_range)
        dlg.jumpRequested.connect(lambda ts: self._seek_to(ts))
        dlg.exportRequested.connect(self._export_from_range_dialog)
        self._range_dialog = dlg
        dlg.show()
        _apply_windows_dark_chrome(int(dlg.winId()))

    def _set_ab_loop_range(self, a: float | None, b: float | None) -> None:
        self._ab_a = a
        self._ab_b = b
        self.seek_slider.set_ab_loop(a, b)
        if a is not None and b is not None:
            self.btn_ab.setText(f"{format_hhmmss(a)}-{format_hhmmss(b)}")
            self.btn_ab.setStyleSheet("background-color: #238636; border-color: #3fb950; color: #ffffff;")
            self._seek_to(a)
            self._show_toast(f"A-B loop active: {format_hhmmss(a)} -> {format_hhmmss(b)}")
        else:
            self.btn_ab.setText("A-B")
            self.btn_ab.setStyleSheet("")
            self._show_toast("A-B loop cleared")

    def _export_from_range_dialog(self, kind: str, start: float, end: float) -> None:
        if kind == "clip":
            self._run_clip_export(start, end)
        elif kind == "gif":
            self._run_gif_export(start, end)
        elif kind == "audio":
            self._run_audio_export(start, end)

    # --- Capture: Frame / Clip / Auto GIF ---

    def _resolve_export_dir(self, default_subdir: str) -> Path:
        custom = self.state.get_setting("output_dir", "").strip()
        d = Path(custom) if custom else (default_state_dir() / default_subdir)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _capture_frame(self) -> None:
        if self._player is None or not self._current_path:
            return
        pos = float(self._player.time_pos or 0.0)
        src = self._current_path
        out_dir = self._resolve_export_dir("frames")
        frame_fmt = self.state.get_setting("frame_format", "png")

        def _work() -> None:
            try:
                res = extract_frames(src, [pos], output_dir=out_dir, width=1920, fmt=frame_fmt, exact=True)
                out = res["frames"][0]["path"]
                self.toastSignal.emit(f"Saved frame: {Path(out).name}", out)
            except Exception as exc:
                self.toastSignal.emit(f"Frame capture failed: {exc}", "")

        threading.Thread(target=_work, daemon=True).start()

    def _toggle_clip_recording(self) -> None:
        if self._player is None or not self._current_path:
            return
        pos = float(self._player.time_pos or 0.0)

        # If an explicit A-B loop is already set and we're not recording, export the A-B range immediately
        if self._clip_start is None and self._ab_a is not None and self._ab_b is not None and self._ab_b > self._ab_a:
            self._run_clip_export(self._ab_a, self._ab_b)
            return

        # Press 1: Start clip recording
        if self._clip_start is None:
            self._clip_start = pos
            self.btn_clip.setText("● CLIP 0.0s")
            self.btn_clip.setStyleSheet("background-color: #da3633; border-color: #f85149; color: #ffffff; font-weight: 600;")
            self._show_toast(f"Clip start marked at {format_hhmmss(pos)} — press C (or click Clip) again to stop & export")
            return

        # Press 2: Stop clip recording & export MP4
        start = self._clip_start
        end = pos
        self._clip_start = None
        self.btn_clip.setText("Clip")
        self.btn_clip.setStyleSheet("")
        if end < start:
            start, end = end, start
        if (end - start) < 0.2:
            self._show_toast("Clip segment too short (< 0.2s) — cancelled")
            return
        self._run_clip_export(start, end)

    def _run_clip_export(self, start: float, end: float) -> None:
        src = self._current_path
        reenc = self.state.get_setting("clip_reencode", "0") == "1"
        out_file = self._resolve_export_dir("clips") / f"{Path(src).stem}_{int(start)}s_{int(end)}s.mp4"
        self._show_toast(f"Exporting MP4 clip ({format_hhmmss(start)} -> {format_hhmmss(end)})...")

        def _work() -> None:
            try:
                res = export_clip(src, start, end, output_path=out_file, reencode=reenc)
                kb = res["size_bytes"] / 1024.0
                self.toastSignal.emit(f"Saved clip ({kb:.0f} KB): {Path(res['output_path']).name}", res["output_path"])
            except Exception as exc:
                self.toastSignal.emit(f"Clip export failed: {exc}", "")

        threading.Thread(target=_work, daemon=True).start()

    def _toggle_gif_recording(self) -> None:
        if self._player is None or not self._current_path:
            return
        pos = float(self._player.time_pos or 0.0)

        # If an explicit A-B loop is already set and we're not recording, export the A-B range immediately
        if self._gif_start is None and self._ab_a is not None and self._ab_b is not None and self._ab_b > self._ab_a:
            self._run_gif_export(self._ab_a, self._ab_b)
            return

        # Press 1: Start recording GIF from current timestamp
        if self._gif_start is None:
            self._gif_start = pos
            self.btn_gif.setText("● GIF 0.0s")
            self.btn_gif.setStyleSheet("background-color: #da3633; border-color: #f85149; color: #ffffff; font-weight: 600;")
            self._show_toast(f"GIF start marked at {format_hhmmss(pos)} — press G (or click GIF) again to stop & export")
            return

        # Press 2: Stop recording and export [start, end]
        start = self._gif_start
        end = pos
        self._gif_start = None
        self.btn_gif.setText("GIF")
        self.btn_gif.setStyleSheet("")
        if end < start:
            start, end = end, start
        if (end - start) < 0.2:
            self._show_toast("GIF segment too short (< 0.2s) — cancelled")
            return
        self._run_gif_export(start, end)

    def _run_gif_export(self, start: float, end: float) -> None:
        src = self._current_path
        fps = int(self.state.get_setting("gif_fps", "15"))
        width = int(self.state.get_setting("gif_width", "640"))
        burn = self.state.get_setting("gif_burn_subs", "0") == "1"
        out_file = self._resolve_export_dir("gifs") / f"{Path(src).stem}_{int(start)}s_{int(end)}s.gif"
        self._show_toast(f"Generating GIF ({format_hhmmss(start)} -> {format_hhmmss(end)}, {fps}fps, {width}px)...")

        def _work() -> None:
            try:
                res = export_gif(src, start, end, output_path=out_file, fps=fps, width=width, burn_subtitles=burn)
                mb = res["size_bytes"] / (1024 * 1024)
                self.toastSignal.emit(f"Saved GIF ({mb:.2f} MB): {Path(res['output_path']).name}", res["output_path"])
            except Exception as exc:
                self.toastSignal.emit(f"GIF export failed: {exc}", "")

        threading.Thread(target=_work, daemon=True).start()

    def _toggle_audio_recording(self) -> None:
        if self._player is None or not self._current_path:
            return
        pos = float(self._player.time_pos or 0.0)

        # If an explicit A-B loop is already set and we're not recording, export the A-B audio range immediately
        if self._aud_start is None and self._ab_a is not None and self._ab_b is not None and self._ab_b > self._ab_a:
            self._run_audio_export(self._ab_a, self._ab_b)
            return

        # Press 1: Start audio capture
        if self._aud_start is None:
            self._aud_start = pos
            self.btn_aud.setText("● AUD 0.0s")
            self.btn_aud.setStyleSheet("background-color: #da3633; border-color: #f85149; color: #ffffff; font-weight: 600;")
            self._show_toast(f"Audio capture started at {format_hhmmss(pos)} — press U (or click Audio) again to stop & export")
            return

        # Press 2: Stop audio capture & export MP3
        start = self._aud_start
        end = pos
        self._aud_start = None
        self.btn_aud.setText("Audio")
        self.btn_aud.setStyleSheet("")
        if end < start:
            start, end = end, start
        if (end - start) < 0.2:
            self._show_toast("Audio segment too short (< 0.2s) — cancelled")
            return
        self._run_audio_export(start, end)

    def _run_audio_export(self, start: float, end: float) -> None:
        src = self._current_path
        afmt = self.state.get_setting("audio_format", "mp3")
        out_file = self._resolve_export_dir("audio") / f"{Path(src).stem}_{int(start)}s_{int(end)}s.{afmt}"
        self._show_toast(f"Capturing {afmt.upper()} audio ({format_hhmmss(start)} -> {format_hhmmss(end)})...")

        def _work() -> None:
            try:
                res = export_audio(src, start, end, output_path=out_file, fmt=afmt)
                kb = res["size_bytes"] / 1024.0
                self.toastSignal.emit(f"Saved audio ({kb:.0f} KB): {Path(res['output_path']).name}", res["output_path"])
            except Exception as exc:
                self.toastSignal.emit(f"Audio capture failed: {exc}", "")

        threading.Thread(target=_work, daemon=True).start()

    # --- Playlist Drawer helpers ---

    def _refresh_playlist_widget(self) -> None:
        q = self.pl_filter.text().strip().casefold()
        self.pl_list.clear()
        for i, p in enumerate(self._playlist):
            name = Path(p).name
            if q and q not in name.casefold():
                continue
            prefix = "▶ " if i == self._current_index else f"{i + 1}. "
            item = QListWidgetItem(f"{prefix}{name}")
            item.setData(Qt.ItemDataRole.UserRole, p)
            item.setToolTip(p)
            self.pl_list.addItem(item)
        self.pl_count_lbl.setText(f"{len(self._playlist)} items")
        self._highlight_current_playlist_row()

    def _highlight_current_playlist_row(self) -> None:
        for row_i in range(self.pl_list.count()):
            it = self.pl_list.item(row_i)
            if it and it.data(Qt.ItemDataRole.UserRole) == self._current_path:
                self.pl_list.setCurrentRow(row_i)
                break

    def _on_playlist_item_double_clicked(self, item: QListWidgetItem) -> None:
        p = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if p in self._playlist:
            self._play_index(self._playlist.index(p))

    def _on_playlist_reordered(self, *_args) -> None:
        if self.pl_filter.text().strip():
            return
        new_order: list[str] = []
        for i in range(self.pl_list.count()):
            it = self.pl_list.item(i)
            if it:
                new_order.append(str(it.data(Qt.ItemDataRole.UserRole)))
        self._playlist = new_order
        if self._current_path in self._playlist:
            self._current_index = self._playlist.index(self._current_path)

    def _add_files_to_playlist(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Add Media Files")
        if files:
            self.set_playlist(files, clear=False, play_index=0 if not self._current_path else None)

    def _remove_selected_playlist_item(self) -> None:
        it = self.pl_list.currentItem()
        if not it:
            return
        p = str(it.data(Qt.ItemDataRole.UserRole) or "")
        if p in self._playlist:
            self._playlist.remove(p)
            if self._current_path in self._playlist:
                self._current_index = self._playlist.index(self._current_path)
            else:
                self._current_index = -1
            self._refresh_playlist_widget()

    def _clear_playlist(self) -> None:
        self._playlist.clear()
        self._current_index = -1
        self._refresh_playlist_widget()

    def _apply_loop_mode_ui(self) -> None:
        if self._loop_mode not in {"off", "one", "all"}:
            self._loop_mode = "off"
        label = {"off": "Loop: Off", "one": "Loop: One", "all": "Loop: All"}[self._loop_mode]
        active = self._loop_mode != "off"
        style = "background-color: #1f6feb; border-color: #58a6ff; color: #ffffff;" if active else ""
        self.btn_loop_bar.setText(label)
        self.btn_loop_bar.setStyleSheet(style)
        if self._player is not None:
            try:
                self._player.loop_file = "inf" if self._loop_mode == "one" else "no"
            except Exception:
                pass

    def _cycle_loop_mode(self) -> None:
        order = ["off", "one", "all"]
        self._loop_mode = order[(order.index(self._loop_mode) + 1) % len(order)]
        self.state.set_setting("loop_mode", self._loop_mode)
        self._apply_loop_mode_ui()
        self._show_toast(f"Loop mode: {self._loop_mode.title()}")

    def _toggle_shuffle(self, checked: bool) -> None:
        self._shuffle = checked

    def _load_m3u_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load M3U Playlist", "", "Playlists (*.m3u *.m3u8)")
        if path:
            items = load_m3u_playlist(path)
            self.set_playlist(items, clear=True, play_index=0 if items else None)

    def _save_m3u_dialog(self) -> None:
        if not self._playlist:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save M3U Playlist", "playlist.m3u8", "Playlists (*.m3u8 *.m3u)")
        if path:
            save_m3u_playlist(path, self._playlist)
            self._show_toast(f"Saved playlist: {Path(path).name}")

    def _open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open Video / Audio")
        if path:
            self.open_media(path, auto_queue_siblings=self.state.get_setting("auto_queue_siblings", "1") == "1")

    def _open_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Open Media Folder")
        if folder:
            items = [str(p.resolve()) for p in Path(folder).iterdir() if p.is_file() and is_media_file(p)]
            from .state import natural_sort_key

            items.sort(key=natural_sort_key)
            if items:
                self.set_playlist(items, clear=True, play_index=0)

    def _open_subtitle_search(self) -> None:
        if not self._current_path:
            return
        if self._sub_dialog is not None and self._sub_dialog.media_path == self._current_path:
            self._sub_dialog.show()
            self._sub_dialog.raise_()
            self._sub_dialog.activateWindow()
            return
        if self._sub_dialog is not None:
            self._sub_dialog.close()
        dlg = SubtitleSearchDialog(self._current_path, self.state, self)
        dlg.setModal(False)
        dlg.jumpRequested.connect(lambda ts: self._seek_to(ts))
        dlg.subtitleGenerated.connect(self._load_generated_subtitle)
        dlg.subtitleExported.connect(lambda p: self._on_toast_signal(f"Exported SRT: {Path(p).name}", p))
        self._sub_dialog = dlg
        dlg.show()
        _apply_windows_dark_chrome(int(dlg.winId()))

    def _load_generated_subtitle(self, srt_path: str) -> None:
        if self._player is not None and Path(srt_path).is_file():
            try:
                target_norm = str(Path(srt_path).resolve()).lower() if sys.platform == "win32" else str(Path(srt_path).resolve())
                existing_id: int | None = None
                for tr in self._player.track_list or []:
                    if tr.get("type") != "sub":
                        continue
                    ext_fn = tr.get("external-filename") or ""
                    if not ext_fn:
                        continue
                    try:
                        cand_norm = str(Path(ext_fn).resolve()).lower() if sys.platform == "win32" else str(Path(ext_fn).resolve())
                    except OSError:
                        continue
                    if cand_norm == target_norm:
                        existing_id = int(tr.get("id"))
                        break

                if existing_id is not None:
                    self._player.sid = existing_id
                    self._player.command("sub-reload", existing_id)
                else:
                    self._player.sub_add(srt_path, "select")
                QTimer.singleShot(80, self._sync_track_dropdowns)
                self._on_toast_signal(f"Loaded subtitles: {Path(srt_path).name}", srt_path)
            except Exception as exc:
                self._show_toast(f"Saved {Path(srt_path).name} (load error: {exc})")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.state, self)
        dlg.historyCleared.connect(self._refresh_recent_list)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._apply_live_settings()
            self._show_toast("Settings saved and applied")

    # --- IPC Handler (MCP Show User mode) ---

    def _dispatch_ipc_from_thread(self, cmd: str, params: dict[str, Any]) -> dict[str, Any]:
        if cmd == "ping":
            return {"pong": True, "version": __version__}
        done = threading.Event()
        box: dict[str, Any] = {}
        self._ipc_bridge.request.emit(cmd, params, box, done)
        wait_lim = 60.0 if cmd == "open_and_play" else 4.0
        if not done.wait(timeout=wait_lim):
            raise TimeoutError("Timed out waiting for Kino UI thread")
        if "error" in box:
            raise RuntimeError(box["error"])
        res_initial = box.get("result", {})
        # For open_and_play, only wait for file-loaded if the user accepted switching now
        if cmd == "open_and_play" and res_initial.get("accepted", True) and not res_initial.get("queued_next"):
            if self._file_loaded_event.wait(timeout=2.5):
                done2 = threading.Event()
                box2: dict[str, Any] = {}
                self._ipc_bridge.request.emit("get_status", {}, box2, done2)
                if done2.wait(timeout=1.5) and "result" in box2:
                    res = box2["result"]
                    res["accepted"] = True
                    if "requested_timestamp_sec" in res_initial:
                        res["requested_timestamp_sec"] = res_initial["requested_timestamp_sec"]
                    return res
        return res_initial

    def _confirm_agent_interrupt(self, target_path: str, timestamp_sec: float, note: str) -> str:
        """Returns 'switch', 'queue', or 'cancel'."""
        self._bring_to_front()
        mb = QMessageBox(self)
        mb.setWindowTitle("Agent wants to show you a video — Kino")
        agent_ico = _find_kino_asset("kino_agent.png") or _find_kino_icon(prefer_png=True)
        if agent_ico is not None:
            mb.setIconPixmap(
                QPixmap(str(agent_ico)).scaled(
                    76, 76, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
        else:
            mb.setIcon(QMessageBox.Icon.Question)
        target_name = Path(target_path).name
        cur_name = Path(self._current_path).name
        ts_str = format_hhmmss(timestamp_sec)
        body = f"An agent wants to open:\n  {target_name}  at  {ts_str}"
        if note.strip():
            body += f"\n\nNote: {note.strip()}"
        body += f"\n\nCurrently loaded: {cur_name}\nSwitch playback now?"
        mb.setText(body)
        btn_switch = mb.addButton("Switch Now", QMessageBox.ButtonRole.AcceptRole)
        btn_queue = mb.addButton("Queue Next", QMessageBox.ButtonRole.ActionRole)
        mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        mb.setDefaultButton(btn_switch)
        mb.exec()
        clicked = mb.clickedButton()
        if clicked is btn_switch:
            return "switch"
        if clicked is btn_queue:
            return "queue"
        return "cancel"

    def _handle_ipc_on_main_thread(self, cmd: str, params: dict[str, Any], box: dict[str, Any], done: threading.Event) -> None:
        try:
            if cmd == "open_and_play":
                req_path = str(Path(params["path"]).resolve())
                req_ts = float(params.get("timestamp_sec", 0.0))
                req_note = str(params.get("note", ""))
                user_initiated = bool(params.get("user_initiated", False))
                ask_confirm = (not user_initiated) and (self.state.get_setting("mcp_confirm_interrupt", "1") == "1")

                if ask_confirm and self._current_path:
                    choice = self._confirm_agent_interrupt(req_path, req_ts, req_note)
                    if choice == "cancel":
                        st = self._build_status()
                        st["accepted"] = False
                        st["declined_by_user"] = True
                        box["result"] = st
                        return
                    if choice == "queue":
                        insert_at = min(len(self._playlist), self._current_index + 1) if self._current_index >= 0 else len(self._playlist)
                        if req_path in self._playlist:
                            self._playlist.remove(req_path)
                            if self._current_path in self._playlist:
                                self._current_index = self._playlist.index(self._current_path)
                            insert_at = min(len(self._playlist), self._current_index + 1)
                        self._playlist.insert(insert_at, req_path)
                        self._refresh_playlist_widget()
                        self._show_toast(f"Queued next: {Path(req_path).name}")
                        st = self._build_status()
                        st["accepted"] = True
                        st["queued_next"] = True
                        box["result"] = st
                        return

                self.open_media(
                    req_path,
                    timestamp_sec=req_ts,
                    paused=bool(params.get("paused", False)),
                    auto_queue_siblings=bool(params.get("auto_queue_siblings", True)),
                )
                self._bring_to_front()
                st = self._build_status()
                st["accepted"] = True
                st["requested_timestamp_sec"] = round(req_ts, 3)
                box["result"] = st
            elif cmd == "get_status":
                box["result"] = self._build_status()
            elif cmd == "get_playlist":
                box["result"] = {
                    "current_index": self._current_index,
                    "current_path": self._current_path,
                    "count": len(self._playlist),
                    "items": [
                        {
                            "index": idx,
                            "path": item_p,
                            "file_name": Path(item_p).name,
                            "is_current": idx == self._current_index,
                        }
                        for idx, item_p in enumerate(self._playlist)
                    ],
                }
            elif cmd == "show_osd":
                osd_text = str(params.get("text") or "").strip()
                dur_s = max(0.5, min(15.0, float(params.get("duration_sec", 3.0))))
                if osd_text:
                    if self._player is not None and self._current_path:
                        try:
                            self._player.command("show-text", osd_text, int(dur_s * 1000))
                        except Exception:
                            self._show_toast(osd_text)
                    else:
                        self._show_toast(osd_text)
                box["result"] = {"shown": bool(osd_text), "text": osd_text, "duration_sec": dur_s}
            elif cmd == "capture_current_frame":
                if self._player is None or not self._current_path:
                    raise RuntimeError("No media is currently loaded in Kino")
                with_subs = bool(params.get("with_subs", True))
                max_w = min(1920, max(320, int(params.get("width", 1280))))
                pos = round(float(self._player.time_pos or 0.0), 3)
                out_dir = default_state_dir() / "frames"
                out_dir.mkdir(parents=True, exist_ok=True)
                stem = Path(self._current_path).stem
                raw_png = out_dir / f"{stem}_live_{int(pos * 1000)}ms.png"
                out_jpg = out_dir / f"{stem}_live_{int(pos * 1000)}ms.jpg"
                mode = "subtitles" if with_subs else "video"
                self._player.command("screenshot-to-file", str(raw_png), mode)
                if not raw_png.is_file():
                    raise RuntimeError("libmpv did not produce a screenshot frame")
                from PIL import Image

                with Image.open(raw_png) as im:
                    rgb = im.convert("RGB")
                    if rgb.width > max_w:
                        new_h = max(1, int(round(rgb.height * (max_w / rgb.width))))
                        rgb = rgb.resize((max_w, new_h), Image.Resampling.LANCZOS)
                    rgb.save(out_jpg, format="JPEG", quality=88)
                try:
                    raw_png.unlink()
                except OSError:
                    pass
                box["result"] = {
                    "output_path": str(out_jpg),
                    "media_path": self._current_path,
                    "file_name": Path(self._current_path).name,
                    "position_sec": pos,
                    "position_str": format_hhmmss(pos),
                    "with_subs": with_subs,
                    "size_bytes": out_jpg.stat().st_size,
                }
            elif cmd == "queue_playlist":
                self.set_playlist(
                    params.get("paths", []),
                    clear=bool(params.get("clear", False)),
                    play_index=params.get("play_index"),
                )
                if params.get("show_window") or params.get("play_index") is not None:
                    self._bring_to_front()
                box["result"] = self._build_status()
            elif cmd == "control":
                act = str(params.get("action", ""))
                if act == "seek" and params.get("timestamp_sec") is not None:
                    self._seek_to(float(params["timestamp_sec"]))
                elif act == "pause" and self._player is not None:
                    self._player.pause = True
                elif act == "resume" and self._player is not None:
                    self._player.pause = False
                elif act == "toggle_pause":
                    self.toggle_pause()
                elif act == "next":
                    self.play_next()
                elif act == "prev":
                    self.play_prev()
                elif act == "set_speed" and params.get("speed") is not None and self._player is not None:
                    spd = max(0.25, min(4.0, float(params["speed"])))
                    self._player.speed = spd
                elif act == "set_track" and self._player is not None:
                    if params.get("audio_id") is not None:
                        self._player.aid = str(params["audio_id"])
                    if params.get("sub_id") is not None:
                        self._player.sid = str(params["sub_id"])
                    QTimer.singleShot(60, self._sync_track_dropdowns)
                elif act == "set_ab_loop":
                    la = float(params["loop_a"]) if params.get("loop_a") is not None else None
                    lb = float(params["loop_b"]) if params.get("loop_b") is not None else None
                    self._set_ab_loop_range(la, lb)
                elif act == "show_window":
                    self._bring_to_front()
                box["result"] = self._build_status()
            else:
                box["error"] = f"Unknown IPC command: {cmd}"
        except Exception as exc:
            box["error"] = str(exc)
        finally:
            done.set()

    def _bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                import ctypes

                hwnd = int(self.winId())
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def _build_status(self) -> dict[str, Any]:
        pos = 0.0
        dur = 0.0
        paused = True
        speed = 1.0
        if self._player is not None and self._current_path:
            try:
                pos = round(float(self._player.time_pos or 0.0), 3)
                dur = round(float(self._player.duration or 0.0), 3)
                paused = bool(self._player.pause)
                speed = float(self._player.speed or 1.0)
            except Exception:
                pass
        return {
            "path": self._current_path,
            "file_name": Path(self._current_path).name if self._current_path else "",
            "position_sec": pos,
            "position_str": format_hhmmss(pos),
            "duration_sec": dur,
            "duration_str": format_hhmmss(dur),
            "paused": paused,
            "speed": speed,
            "playlist_count": len(self._playlist),
            "playlist_index": self._current_index,
        }


def run_desktop_app(
    *,
    initial_files: list[str] | None = None,
    initial_timestamp: float = 0.0,
    start_paused: bool = False,
) -> None:
    import os

    # On Linux Wayland sessions, prefer XWayland (xcb) so libmpv's embedded wid surface attaches cleanly
    if sys.platform.startswith("linux") and os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        if os.environ.get("DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(DARK_QSS)

    ico = _find_kino_icon()
    if ico is not None:
        app.setWindowIcon(QIcon(str(ico)))

    state = KinoState()
    win = KinoMainWindow(state)
    if ico is not None:
        win.setWindowIcon(QIcon(str(ico)))
    win.show()

    files = initial_files or []
    if len(files) == 1:
        QTimer.singleShot(
            120,
            lambda: win.open_media(
                files[0],
                timestamp_sec=initial_timestamp if initial_timestamp > 0 else None,
                paused=True if start_paused else None,
                auto_queue_siblings=state.get_setting("auto_queue_siblings", "1") == "1",
            ),
        )
    elif len(files) > 1:
        QTimer.singleShot(120, lambda: win.set_playlist(files, clear=True, play_index=0))

    sys.exit(app.exec())
