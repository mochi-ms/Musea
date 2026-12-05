"""Apple Music Liquid Glass Game Overlay HUD for Lyra (Roblox & All PC Games).

Connected to the unified AudioSyncController:
- Real YouTube audio synced live with lyrics & Korean pronunciation
- Compact inline Volume slider + Mute button (plus global Alt+- / Alt+= hotkeys!)
- One-click YouTube auto-match button right inside the overlay header
- Smooth Apple fade-in / fade-out transitions
- Click-Through Ghost Mode (Alt+K), Minimal Borderless HUD (Alt+B), Zero Alt-Tab Search (Alt+L)
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Tuple

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..audio_player import AudioSyncController
from ..library import LibraryManager
from ..models import SearchCandidate, SongRecord
from ..sources import get_research_service
from ..theme import (
    ACCENT,
    ACCENT_HOVER,
    DEFAULT_AMBIENT_PALETTE,
    app_font,
    extract_album_palette,
    rounded_pixmap,
    svg_icon,
)
from ..win32_overlay import (
    ensure_window_topmost,
    force_focus_window,
    set_window_click_through,
)
from .widgets import (
    AppleLyricsScrollView,
    MiniEqualizerWidget,
    SearchResultRow,
    SegmentedPillBar,
    format_duration,
    get_image_loader,
)


class OverlayWindow(QWidget):
    """Floating Apple Music Liquid Glass Lyrics & YouTube Audio HUD for Roblox and PC games."""

    song_selected = Signal(object)       # SongRecord loaded inside overlay -> sync Studio
    save_requested = Signal(object)      # SongRecord -> save to library
    open_studio_requested = Signal()
    settings_changed = Signal()

    _search_done = Signal(list)
    _song_loaded = Signal(object)
    _trans_loaded = Signal(object)

    RESIZE_MARGIN = 10

    def __init__(
        self,
        library: LibraryManager,
        audio: AudioSyncController,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.library = library
        self.audio = audio
        self.settings = library.settings
        self._pool = ThreadPoolExecutor(max_workers=2)
        self._song: Optional[SongRecord] = None
        self._palette: Tuple[QColor, QColor, QColor] = DEFAULT_AMBIENT_PALETTE

        # Drag / Resize tracking
        self._drag_pos: Optional[QPoint] = None
        self._resizing = False
        self._resize_start_pos = QPoint()
        self._resize_start_geo = None

        # Smooth Apple show/hide fade animation
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(170)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hiding = False
        self._fade_anim.finished.connect(self._on_fade_finished)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(340, 270)
        self.resize(max(440, self.settings.overlay_width), self.settings.overlay_height)
        self.move(self.settings.overlay_x, self.settings.overlay_y)

        self._build_ui()
        self._wire_audio_signals()

        self._search_done.connect(self._render_search_results)
        self._song_loaded.connect(self._on_song_ready)
        self._trans_loaded.connect(self._on_translation_ready)

        # Gentle topmost guard for borderless fullscreen games (Roblox, etc.)
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(2000)
        self._topmost_timer.timeout.connect(self._guard_topmost)
        self._topmost_timer.start()

        self._apply_minimal_state()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

        # ---- Top Header Bar (Draggable) ----
        self.header_bar = QFrame()
        self.header_bar.setObjectName("OverlayHeader")
        self.header_bar.setStyleSheet("""
            #OverlayHeader {
                background: rgba(255, 255, 255, 0.065);
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 13px;
            }
        """)
        hlay = QHBoxLayout(self.header_bar)
        hlay.setContentsMargins(8, 6, 7, 6)
        hlay.setSpacing(6)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(32, 32)
        self.cover_lbl.setPixmap(rounded_pixmap(QPixmap(), 32, 7))
        hlay.addWidget(self.cover_lbl)

        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        t_row = QHBoxLayout()
        t_row.setSpacing(5)
        self.title_lbl = QLabel("Lyra 오버레이")
        self.title_lbl.setFont(app_font(11, QFont.Weight.Bold))
        self.title_lbl.setStyleSheet("color: #FFFFFF; background: transparent;")
        self.mini_eq = MiniEqualizerWidget(ACCENT)
        self.mini_eq.hide()
        t_row.addWidget(self.title_lbl)
        t_row.addWidget(self.mini_eq)
        t_row.addStretch()

        self.artist_lbl = QLabel("Alt+L 검색 · Alt+K 클릭통과")
        self.artist_lbl.setFont(app_font(9))
        self.artist_lbl.setStyleSheet("color: rgba(255,255,255,0.62); background: transparent;")
        title_box.addLayout(t_row)
        title_box.addWidget(self.artist_lbl)
        hlay.addLayout(title_box, 1)

        self.btn_search = self._icon_btn("search", "오버레이 내 빠른 검색 (Alt+L)")
        self.btn_search.clicked.connect(self.toggle_search_panel)

        self.btn_lib = self._icon_btn("library", "저장된 보관함에서 바로 선택")
        self.btn_lib.clicked.connect(self.toggle_library_panel)

        self.btn_yt = self._icon_btn("youtube", "유튜브 공식 음원 자동 매칭·재생")
        self.btn_yt.clicked.connect(self._on_yt_btn_clicked)

        self.btn_save = self._icon_btn("heart", "현재 곡 보관함에 저장")
        self.btn_save.clicked.connect(self._on_save_clicked)

        self.btn_lock = self._icon_btn("unlock", "클릭 통과 (고스트) 모드 전환 (Alt+K)")
        self.btn_lock.clicked.connect(self.toggle_click_through)

        self.btn_minimal = self._icon_btn("eye", "미니멀 가사 전용 HUD (Alt+B)")
        self.btn_minimal.clicked.connect(self.toggle_minimal_hud)

        self.btn_close = self._icon_btn("close", "오버레이 숨기기 (Alt+L)")
        self.btn_close.clicked.connect(self.hide_smooth)

        for b in (self.btn_search, self.btn_lib, self.btn_yt, self.btn_save, self.btn_lock, self.btn_minimal, self.btn_close):
            hlay.addWidget(b)

        root.addWidget(self.header_bar)

        # ---- Click-Through Ghost Mode Micro-Banner ----
        self.ghost_banner = QLabel("클릭 통과 ON · Alt+K 해제 · Alt+↑↓ 스크롤 · Alt+-/= 볼륨")
        self.ghost_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ghost_banner.setFont(app_font(9, QFont.Weight.DemiBold))
        self.ghost_banner.setStyleSheet("""
            QLabel {
                background: rgba(250, 45, 72, 0.24);
                color: #FFDCE2;
                border: 1px solid rgba(250, 45, 72, 0.40);
                border-radius: 9px;
                padding: 3px 10px;
            }
        """)
        self.ghost_banner.hide()
        root.addWidget(self.ghost_banner)

        # ---- Inline Quick Search Bar (Zero Alt-Tab!) ----
        self.search_bar_wrap = QFrame()
        self.search_bar_wrap.setObjectName("OverlaySearchWrap")
        self.search_bar_wrap.setStyleSheet("""
            #OverlaySearchWrap {
                background: rgba(255, 255, 255, 0.09);
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 12px;
            }
        """)
        slay = QHBoxLayout(self.search_bar_wrap)
        slay.setContentsMargins(10, 4, 6, 4)
        slay.setSpacing(6)

        s_ico = QLabel()
        s_ico.setPixmap(svg_icon("search", "#C6C6D0", 14).pixmap(14, 14))
        slay.addWidget(s_ico)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("곡 제목이나 가수 검색 (예: 요아소비 아이돌, APT)...")
        self.search_input.setFont(app_font(11))
        self.search_input.setStyleSheet("QLineEdit { background: transparent; border: none; color: #FFFFFF; padding: 4px 2px; }")
        self.search_input.returnPressed.connect(self._run_overlay_search)
        slay.addWidget(self.search_input, 1)

        self.search_go_btn = QPushButton("검색")
        self.search_go_btn.setFixedHeight(26)
        self.search_go_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.search_go_btn.setFont(app_font(10, QFont.Weight.Bold))
        self.search_go_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT};
                color: #FFFFFF;
                border: none;
                border-radius: 9px;
                padding: 0 11px;
            }}
            QPushButton:hover {{ background: {ACCENT_HOVER}; }}
        """)
        self.search_go_btn.clicked.connect(self._run_overlay_search)
        slay.addWidget(self.search_go_btn)
        root.addWidget(self.search_bar_wrap)

        # ---- Main Stacked Body ----
        self.body_stack = QStackedWidget()
        self.body_stack.setStyleSheet("background: transparent;")

        self.lyrics_view = AppleLyricsScrollView(overlay_mode=True)
        self.lyrics_view.set_font_size(self.settings.overlay_font_size)
        self.lyrics_view.set_display_mode(self.settings.display_mode)
        self.lyrics_view.line_clicked.connect(self._on_line_clicked)
        self.lyrics_view.line_right_clicked.connect(self._on_line_context)
        self.body_stack.addWidget(self.lyrics_view)

        self.results_scroll = QScrollArea()
        self.results_scroll.setWidgetResizable(True)
        self.results_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results_container = QWidget()
        self.results_container.setStyleSheet("background: transparent;")
        self.results_layout = QVBoxLayout(self.results_container)
        self.results_layout.setContentsMargins(2, 4, 2, 8)
        self.results_layout.setSpacing(6)
        self.results_layout.addStretch()
        self.results_scroll.setWidget(self.results_container)
        self.body_stack.addWidget(self.results_scroll)

        self.lib_scroll = QScrollArea()
        self.lib_scroll.setWidgetResizable(True)
        self.lib_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lib_container = QWidget()
        self.lib_container.setStyleSheet("background: transparent;")
        self.lib_layout = QVBoxLayout(self.lib_container)
        self.lib_layout.setContentsMargins(2, 4, 2, 8)
        self.lib_layout.setSpacing(6)
        self.lib_layout.addStretch()
        self.lib_scroll.setWidget(self.lib_container)
        self.body_stack.addWidget(self.lib_scroll)

        root.addWidget(self.body_stack, 1)

        # ---- Bottom Translucent Controls Dock (Playback + Volume + Opacity) ----
        self.footer_bar = QFrame()
        self.footer_bar.setObjectName("OverlayFooter")
        self.footer_bar.setStyleSheet("""
            #OverlayFooter {
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.085);
                border-radius: 13px;
            }
        """)
        fmain = QVBoxLayout(self.footer_bar)
        fmain.setContentsMargins(9, 6, 9, 6)
        fmain.setSpacing(6)

        # Row 1: Play / Reset / Time + Mode Switcher
        row1 = QHBoxLayout()
        row1.setSpacing(5)

        self.btn_play = self._icon_btn("play", "음악 & 싱크 가사 재생 (Alt+Space)", accent=True)
        self.btn_play.clicked.connect(self.audio.toggle_play)
        row1.addWidget(self.btn_play)

        self.btn_reset = self._icon_btn("reset", "처음으로 되감기")
        self.btn_reset.clicked.connect(self.audio.stop_and_reset)
        row1.addWidget(self.btn_reset)

        self.time_lbl = QLabel("0:00")
        self.time_lbl.setFont(app_font(10, QFont.Weight.DemiBold))
        self.time_lbl.setStyleSheet("color: rgba(255,255,255,0.78); padding: 0 2px;")
        row1.addWidget(self.time_lbl)

        row1.addStretch()

        self.mode_bar = SegmentedPillBar(
            [("orig_pron", "원문+발음"), ("pron_only", "발음만"), ("orig_pron_trans", "+번역")],
            initial=self.settings.display_mode if self.settings.display_mode != "orig_only" else "orig_pron",
        )
        self.mode_bar.changed.connect(self._on_display_mode_changed)
        row1.addWidget(self.mode_bar)
        fmain.addLayout(row1)

        # Row 2: Volume Mute + Slider | Opacity Slider | A-/A+ / 스튜디오
        row2 = QHBoxLayout()
        row2.setSpacing(5)

        self.btn_mute = self._icon_btn("volume_high", "음소거 전환")
        self.btn_mute.setFixedSize(24, 24)
        self.btn_mute.clicked.connect(self.audio.toggle_mute)
        row2.addWidget(self.btn_mute)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(self.audio.volume)
        self.vol_slider.setFixedWidth(68)
        self.vol_slider.setToolTip("음악 볼륨 (Alt+- / Alt+=)")
        self.vol_slider.setProperty("accent", "true")
        self.vol_slider.valueChanged.connect(self._on_vol_slider)
        row2.addWidget(self.vol_slider)

        sep = QLabel("·")
        sep.setStyleSheet("color: rgba(255,255,255,0.28); padding: 0 2px;")
        row2.addWidget(sep)

        op_lbl = QLabel("투명")
        op_lbl.setFont(app_font(9))
        op_lbl.setStyleSheet("color: rgba(255,255,255,0.55);")
        row2.addWidget(op_lbl)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(22, 98)
        self.opacity_slider.setValue(int(self.settings.overlay_opacity * 100))
        self.opacity_slider.setFixedWidth(58)
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        row2.addWidget(self.opacity_slider)

        row2.addStretch()

        btn_fminus = self._mini_text_btn("A-")
        btn_fminus.clicked.connect(lambda: self._adjust_font(-1))
        btn_fplus = self._mini_text_btn("A+")
        btn_fplus.clicked.connect(lambda: self._adjust_font(+1))
        btn_studio = self._mini_text_btn("스튜디오")
        btn_studio.clicked.connect(self.open_studio_requested.emit)
        row2.addWidget(btn_fminus)
        row2.addWidget(btn_fplus)
        row2.addWidget(btn_studio)

        fmain.addLayout(row2)
        root.addWidget(self.footer_bar)

        self._show_empty_welcome()
        self._update_volume_ui(self.audio.volume, self.audio.muted)

    def _wire_audio_signals(self) -> None:
        self.audio.playing_changed.connect(self._on_audio_playing_changed)
        self.audio.position_changed.connect(self._on_audio_position_changed)
        self.audio.active_line_changed.connect(self._on_audio_active_line)
        self.audio.volume_changed.connect(self._update_volume_ui)
        self.audio.youtube_status_changed.connect(self._on_youtube_status)
        self.audio.unsynced_scroll_step.connect(self._on_unsynced_step)

    def _icon_btn(self, icon_name: str, tooltip: str, accent: bool = False) -> QPushButton:
        btn = QPushButton()
        btn.setFixedSize(26, 26)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setIcon(svg_icon(icon_name, "#FFFFFF" if accent else "#D6D6E0", 14))
        if accent:
            btn.setStyleSheet(f"""
                QPushButton {{ background: {ACCENT}; border: none; border-radius: 13px; }}
                QPushButton:hover {{ background: {ACCENT_HOVER}; }}
            """)
        else:
            btn.setStyleSheet("""
                QPushButton { background: transparent; border: none; border-radius: 13px; }
                QPushButton:hover { background: rgba(255, 255, 255, 0.14); }
            """)
        return btn

    def _mini_text_btn(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setFixedHeight(22)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFont(app_font(9, QFont.Weight.DemiBold))
        btn.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.09);
                color: rgba(255, 255, 255, 0.85);
                border: none;
                border-radius: 8px;
                padding: 0 7px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.18); color: #FFFFFF; }
        """)
        return btn

    def _show_empty_welcome(self) -> None:
        self.lyrics_view.set_lines([])
        while self.lyrics_view._vbox.count():
            it = self.lyrics_view._vbox.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        guide = QLabel(
            "게임 위에서 바로 검색하고 음악과 함께 따라 부르세요\n\n"
            "• Alt + L : 오버레이 열기 / 즉시 검색\n"
            "• Alt + K : 클릭 통과 (로블록스 조작 유지)\n"
            "• Alt + B : 미니멀 가사 전용 HUD\n"
            "• Alt + Space : 유튜브 음악 & 싱크 재생\n"
            "• Alt + ↑ / ↓ : 클릭 통과 중 가사 스크롤\n"
            "• Alt + - / = : 게임 중 음악 볼륨 조절"
        )
        guide.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        guide.setWordWrap(True)
        guide.setFont(app_font(11))
        guide.setStyleSheet("color: rgba(255,255,255,0.74); padding: 18px 14px; line-height: 1.6;")
        self.lyrics_view._vbox.addWidget(guide)
        self.lyrics_view._vbox.addStretch()

    # ---- Audio Controller Sync Callbacks ----

    def _on_audio_playing_changed(self, playing: bool) -> None:
        self.btn_play.setIcon(svg_icon("pause" if playing else "play", "#FFFFFF", 14))
        self.mini_eq.setVisible(playing)
        self.mini_eq.set_playing(playing)

    def _on_audio_position_changed(self, elapsed: float, duration: float) -> None:
        self.time_lbl.setText(format_duration(elapsed))

    def _on_audio_active_line(self, idx: int) -> None:
        if idx >= 0:
            self.lyrics_view.set_active_index(idx, focus_dim=True, smooth_scroll=True)
        else:
            self.lyrics_view.clear_focus()

    def _on_unsynced_step(self, step: int) -> None:
        if not self.isVisible():
            return
        sb = self.lyrics_view.verticalScrollBar()
        if sb.value() < sb.maximum():
            sb.setValue(sb.value() + step)

    def _on_youtube_status(self, state: str, msg: str) -> None:
        if state == "ready":
            self.btn_yt.setIcon(svg_icon("youtube", ACCENT, 15))
            self.btn_yt.setToolTip(f"YouTube 오디오 연동됨: {msg}")
        elif state == "loading":
            self.btn_yt.setIcon(svg_icon("youtube", "#FBBF24", 15))
            self.btn_yt.setToolTip(msg)
        else:
            self.btn_yt.setIcon(svg_icon("youtube", "#D6D6E0", 14))
            self.btn_yt.setToolTip("유튜브 공식 음원 자동 매칭·재생")

    def _on_yt_btn_clicked(self) -> None:
        if not self._song:
            return
        if self.audio.has_audio:
            self.audio.toggle_play()
        else:
            self.audio.auto_match_youtube(autoplay=True)

    def _on_vol_slider(self, val: int) -> None:
        self.audio.set_volume(val)

    def _update_volume_ui(self, pct: int, muted: bool) -> None:
        self.vol_slider.blockSignals(True)
        self.vol_slider.setValue(0 if muted else pct)
        self.vol_slider.blockSignals(False)
        ico = "volume_mute" if (muted or pct == 0) else ("volume_low" if pct < 45 else "volume_high")
        self.btn_mute.setIcon(svg_icon(ico, ACCENT if muted else "#D6D6E0", 13))

    # ---- Public API ----

    def set_song(self, song: SongRecord) -> None:
        self._song = song
        max_w = max(90, self.width() - 315)
        tf = app_font(11, QFont.Weight.Bold)
        self.title_lbl.setText(QFontMetrics(tf).elidedText(song.title, Qt.TextElideMode.ElideRight, max_w))
        self.title_lbl.setToolTip(song.title)
        sub = song.artist
        if song.language and song.language != "KR":
            sub += f" · {song.language} 발음"
        af = app_font(9)
        self.artist_lbl.setText(QFontMetrics(af).elidedText(sub, Qt.TextElideMode.ElideRight, max_w + 18))

        self._update_save_icon()
        self.btn_yt.setIcon(svg_icon("youtube", ACCENT if song.youtube_url else "#D6D6E0", 14))

        src = song.cover_local_path or song.cover_url
        if src:
            get_image_loader().load(src, self._on_cover_loaded)
        else:
            self._palette = DEFAULT_AMBIENT_PALETTE
            self.cover_lbl.setPixmap(rounded_pixmap(QPixmap(), 32, 7))
            self.update()

        self.lyrics_view.set_lines(
            song.lines,
            font_size=self.settings.overlay_font_size,
            display_mode=self.settings.display_mode,
        )
        self.body_stack.setCurrentIndex(0)

    def _on_cover_loaded(self, pm: QPixmap) -> None:
        if not pm.isNull():
            self.cover_lbl.setPixmap(rounded_pixmap(pm, 32, 7))
            self._palette = extract_album_palette(pm)
            self.update()

    def _update_save_icon(self) -> None:
        saved = bool(self._song and self.library.is_saved(self._song))
        self.btn_save.setIcon(svg_icon("heart_filled" if saved else "heart", ACCENT if saved else "#D6D6E0", 14))

    def show_smooth(self) -> None:
        self._hiding = False
        self._fade_anim.stop()
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
        self.raise_()
        ensure_window_topmost(int(self.winId()), no_activate=True)
        set_window_click_through(int(self.winId()), self.settings.overlay_click_through)
        self._fade_anim.setStartValue(self.windowOpacity())
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def hide_smooth(self) -> None:
        if not self.isVisible():
            return
        self._hiding = True
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self.windowOpacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def _on_fade_finished(self) -> None:
        if self._hiding:
            self._hiding = False
            self.hide()
            self.setWindowOpacity(1.0)
            self.settings_changed.emit()

    def summon_for_search(self) -> None:
        """Invoked via Alt+L: show overlay smoothly, unlock click-through, focus search immediately."""
        if self.isVisible() and not self.settings.overlay_click_through and self.search_input.hasFocus():
            self.hide_smooth()
            return
        if self.settings.overlay_click_through:
            self.set_click_through(False)
        if self.settings.overlay_minimal_hud:
            self.settings.overlay_minimal_hud = False
            self._apply_minimal_state()
        self.show_smooth()
        ensure_window_topmost(int(self.winId()), no_activate=False)
        force_focus_window(int(self.winId()))
        self.search_bar_wrap.show()
        self.search_input.setFocus()
        self.search_input.selectAll()

    def toggle_visibility(self) -> None:
        if self.isVisible():
            self.hide_smooth()
        else:
            self.show_smooth()

    def set_click_through(self, enabled: bool) -> None:
        self.settings.overlay_click_through = enabled
        self.library.save_settings()
        if self.isVisible():
            set_window_click_through(int(self.winId()), enabled)
        self.btn_lock.setIcon(svg_icon("lock" if enabled else "unlock", ACCENT if enabled else "#D6D6E0", 14))
        self.ghost_banner.setVisible(enabled)
        if enabled:
            self.search_bar_wrap.hide()
            self.body_stack.setCurrentIndex(0)
        self.settings_changed.emit()
        self.update()

    def toggle_click_through(self) -> None:
        self.set_click_through(not self.settings.overlay_click_through)

    def toggle_minimal_hud(self) -> None:
        self.settings.overlay_minimal_hud = not self.settings.overlay_minimal_hud
        self.library.save_settings()
        self._apply_minimal_state()
        self.settings_changed.emit()

    def _apply_minimal_state(self) -> None:
        minimal = self.settings.overlay_minimal_hud
        self.header_bar.setVisible(not minimal)
        self.footer_bar.setVisible(not minimal)
        if minimal:
            self.search_bar_wrap.hide()
            self.body_stack.setCurrentIndex(0)
        self.update()

    def toggle_search_panel(self) -> None:
        if self.search_bar_wrap.isVisible() and self.body_stack.currentIndex() == 1:
            self.search_bar_wrap.hide()
            self.body_stack.setCurrentIndex(0)
        else:
            self.search_bar_wrap.show()
            self.search_input.setFocus()
            self.search_input.selectAll()

    def toggle_library_panel(self) -> None:
        if self.body_stack.currentIndex() == 2:
            self.body_stack.setCurrentIndex(0)
            return
        self._populate_quick_library()
        self.body_stack.setCurrentIndex(2)

    def _populate_quick_library(self) -> None:
        while self.lib_layout.count():
            it = self.lib_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        songs = self.library.all_songs()
        if not songs:
            lbl = QLabel("저장된 곡이 없습니다.\n검색 후 하트(♥) 버튼으로 저장해 보세요.")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFont(app_font(11))
            lbl.setStyleSheet("color: rgba(255,255,255,0.60); padding: 28px;")
            self.lib_layout.addWidget(lbl)
            self.lib_layout.addStretch()
            return

        hdr = QLabel(f"내 보관함 ({len(songs)}곡)")
        hdr.setFont(app_font(10, QFont.Weight.Bold))
        hdr.setStyleSheet("color: rgba(255,255,255,0.58); padding: 2px 6px;")
        self.lib_layout.addWidget(hdr)

        for s in songs:
            cand = SearchCandidate(
                source=s.source or "LIBRARY",
                source_id=s.id,
                title=s.title,
                artist=s.artist,
                album=s.album,
                duration_sec=s.duration_sec,
                cover_url=s.cover_local_path or s.cover_url,
                has_sync=s.has_sync,
            )
            row = SearchResultRow(cand, compact=True)
            row.clicked.connect(lambda _c, song_obj=s: self._pick_library_song(song_obj))
            self.lib_layout.addWidget(row)
        self.lib_layout.addStretch()

    def _pick_library_song(self, song: SongRecord) -> None:
        self.song_selected.emit(song)
        self.body_stack.setCurrentIndex(0)

    # ---- Inline Search ----

    def _run_overlay_search(self) -> None:
        q = self.search_input.text().strip()
        if not q:
            return
        self.library.add_recent_query(q)
        self._show_status_in_results(f"'{q}' 공신력 음원 DB 리서칭 중...")
        self.body_stack.setCurrentIndex(1)
        self._pool.submit(self._search_worker, q)

    def _search_worker(self, q: str) -> None:
        cands = get_research_service().search(q)
        self._search_done.emit(cands)

    def _show_status_in_results(self, msg: str) -> None:
        while self.results_layout.count():
            it = self.results_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        lbl = QLabel(msg)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setFont(app_font(11))
        lbl.setStyleSheet("color: rgba(255,255,255,0.72); padding: 30px;")
        self.results_layout.addWidget(lbl)
        self.results_layout.addStretch()

    def _render_search_results(self, candidates: List[SearchCandidate]) -> None:
        while self.results_layout.count():
            it = self.results_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        if not candidates:
            self._show_status_in_results("검색 결과가 없습니다. 영문/원곡명으로도 검색해 보세요.")
            return

        hdr = QLabel(f"검색 결과 ({len(candidates)}곡) — 클릭하여 바로 보기")
        hdr.setFont(app_font(10, QFont.Weight.Bold))
        hdr.setStyleSheet("color: rgba(255,255,255,0.58); padding: 2px 6px;")
        self.results_layout.addWidget(hdr)

        for c in candidates[:8]:
            row = SearchResultRow(c, compact=True)
            row.clicked.connect(self._load_candidate)
            self.results_layout.addWidget(row)
        self.results_layout.addStretch()

    def _load_candidate(self, cand: SearchCandidate) -> None:
        self._show_status_in_results(f"'{cand.title}' 가사 및 한국어 발음 생성 중...")
        need_trans = self.settings.display_mode == "orig_pron_trans"
        self._pool.submit(self._load_song_worker, cand, need_trans)

    def _load_song_worker(self, cand: SearchCandidate, need_trans: bool) -> None:
        song = get_research_service().load_song(cand, include_translation=need_trans)
        self._song_loaded.emit(song)

    def _on_song_ready(self, song: SongRecord) -> None:
        self.search_bar_wrap.hide()
        self.song_selected.emit(song)

    def _on_translation_ready(self, song: SongRecord) -> None:
        if self._song is song:
            self.lyrics_view.refresh_lines(song.lines)

    # ---- Interaction & Display Controls ----

    def _on_line_clicked(self, index: int) -> None:
        self.audio.seek_to_line(index)

    def _on_line_context(self, index: int, global_pos: QPoint) -> None:
        if not self._song or index < 0 or index >= len(self._song.lines):
            return
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background: #222228; color: #F5F5F7; border: 1px solid rgba(255,255,255,0.16); border-radius: 10px; padding: 6px; }
            QMenu::item { padding: 7px 14px; border-radius: 6px; }
            QMenu::item:selected { background: #FA2D48; color: #FFFFFF; }
        """)
        a_snap = menu.addAction("지금 재생 위치에 이 줄 싱크 맞추기")
        a_rst = menu.addAction(f"싱크 오프셋 초기화 ({self.audio.sync_offset:+.1f}s)")
        chosen = menu.exec(global_pos)
        if chosen == a_snap:
            self.audio.snap_sync_to_line(index)
            if self.library.is_saved(self._song):
                self.library.save_song(self._song)
        elif chosen == a_rst:
            self.audio.nudge_sync(-self.audio.sync_offset)
            if self.library.is_saved(self._song):
                self.library.save_song(self._song)

    def scroll_lyrics(self, delta: int) -> None:
        self.lyrics_view.scroll_by(delta)

    def _on_display_mode_changed(self, mode: str) -> None:
        self.settings.display_mode = mode
        self.library.save_settings()
        self.lyrics_view.set_display_mode(mode)
        if mode == "orig_pron_trans" and self._song and not any(l.translation for l in self._song.lines):
            self._pool.submit(self._fetch_trans_worker, self._song)
        self.settings_changed.emit()

    def _fetch_trans_worker(self, song: SongRecord) -> None:
        get_research_service().fetch_translation_for_song(song)
        self._trans_loaded.emit(song)

    def _on_opacity_changed(self, val: int) -> None:
        self.settings.overlay_opacity = val / 100.0
        self.library.save_settings()
        self.update()
        self.settings_changed.emit()

    def set_opacity_value(self, opacity: float) -> None:
        self.settings.overlay_opacity = max(0.20, min(0.98, opacity))
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(int(self.settings.overlay_opacity * 100))
        self.opacity_slider.blockSignals(False)
        self.update()

    def _adjust_font(self, delta: int) -> None:
        new_sz = max(11, min(28, self.settings.overlay_font_size + delta))
        self.settings.overlay_font_size = new_sz
        self.library.save_settings()
        self.lyrics_view.set_font_size(new_sz)
        self.settings_changed.emit()

    def sync_display_from_settings(self) -> None:
        self.lyrics_view.set_font_size(self.settings.overlay_font_size)
        self.lyrics_view.set_display_mode(self.settings.display_mode)
        if self.settings.display_mode in ("orig_pron", "pron_only", "orig_pron_trans"):
            self.mode_bar.set_current(self.settings.display_mode, emit=False)
        self.set_opacity_value(self.settings.overlay_opacity)

    def _on_save_clicked(self) -> None:
        if self._song:
            self.save_requested.emit(self._song)
            self._update_save_icon()

    def _guard_topmost(self) -> None:
        if self.isVisible():
            ensure_window_topmost(int(self.winId()), no_activate=True)

    # ---- Liquid Glass Paint & Drag/Resize ----

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        path = QPainterPath()
        path.addRoundedRect(rect, 18.0, 18.0)
        painter.setClipPath(path)

        alpha = int(self.settings.overlay_opacity * 255)
        if self.settings.overlay_minimal_hud:
            alpha = int(alpha * 0.62)

        painter.fillRect(rect, QColor(14, 14, 18, alpha))

        g1 = QRadialGradient(QPointF(self.width() * 0.18, self.height() * 0.15), self.width() * 0.95)
        c1 = QColor(self._palette[0])
        c1.setAlpha(int(alpha * 0.52))
        g1.setColorAt(0.0, c1)
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, g1)

        g2 = QRadialGradient(QPointF(self.width() * 0.85, self.height() * 0.85), self.width() * 0.85)
        c2 = QColor(self._palette[1])
        c2.setAlpha(int(alpha * 0.44))
        g2.setColorAt(0.0, c2)
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, g2)

        painter.setClipping(False)
        if not self.settings.overlay_minimal_hud:
            border_c = QColor(250, 45, 72, 130) if self.settings.overlay_click_through else QColor(255, 255, 255, 36)
            painter.setPen(border_c)
            painter.drawRoundedRect(rect, 18.0, 18.0)

        painter.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        ensure_window_topmost(int(self.winId()), no_activate=True)
        set_window_click_through(int(self.winId()), self.settings.overlay_click_through)

    def _in_resize_corner(self, pos: QPoint) -> bool:
        return (
            pos.x() >= self.width() - self.RESIZE_MARGIN - 8
            and pos.y() >= self.height() - self.RESIZE_MARGIN - 8
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            p = event.position().toPoint()
            if self._in_resize_corner(p):
                self._resizing = True
                self._resize_start_pos = event.globalPosition().toPoint()
                self._resize_start_geo = self.geometry()
            else:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        p = event.position().toPoint()
        if self._resizing and self._resize_start_geo is not None:
            diff = event.globalPosition().toPoint() - self._resize_start_pos
            nw = max(self.minimumWidth(), self._resize_start_geo.width() + diff.x())
            nh = max(self.minimumHeight(), self._resize_start_geo.height() + diff.y())
            self.resize(nw, nh)
            event.accept()
        elif self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
        else:
            self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._in_resize_corner(p) else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._resizing or self._drag_pos is not None:
            self._resizing = False
            self._drag_pos = None
            geo = self.geometry()
            self.settings.overlay_x = geo.x()
            self.settings.overlay_y = geo.y()
            self.settings.overlay_width = geo.width()
            self.settings.overlay_height = geo.height()
            self.library.save_settings()
        super().mouseReleaseEvent(event)
