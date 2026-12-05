"""Apple Music-Inspired Flagship Studio Main Window for Lyra (v2: Fluid Motion + YouTube Audio Sync)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QIcon, QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME
from ..audio_player import AudioSyncController
from ..library import LibraryManager
from ..models import SearchCandidate, SongRecord
from ..sources import get_research_service
from ..theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_PRESSED,
    ACCENT_SOFT,
    BG_APP,
    BG_CARD,
    BG_CARD_HOVER,
    BG_SIDEBAR,
    BG_TITLEBAR,
    BORDER_HAIRLINE,
    BORDER_STRONG,
    DEFAULT_AMBIENT_PALETTE,
    TEXT_SECONDARY,
    TEXT_TERTIARY,
    app_font,
    extract_album_palette,
    resource_path,
    svg_icon,
)
from ..win32_overlay import apply_windows_rounded_corners
from .overlay_window import OverlayWindow
from .widgets import (
    AnimatedAlbumArt,
    AppleAmbientStage,
    AppleLCDCapsule,
    AppleLyricsScrollView,
    FadeStackedWidget,
    LibraryAlbumCard,
    LyricEditorDialog,
    SearchResultRow,
    SegmentedPillBar,
    TopResultCard,
    format_duration,
    get_image_loader,
    make_badge,
)


QUICK_SUGGESTIONS = [
    "요아소비 아이돌",
    "요네즈 켄시 레몬",
    "브루노 마스 아파트",
    "Charlie Puth Attention",
    "아이유 밤편지",
    "히게단 Pretender",
]


class MainWindow(QWidget):
    """Flagship Apple Music-styled desktop studio window with living motion & YouTube audio sync."""

    _search_finished = Signal(str, list)
    _song_loaded = Signal(object)
    _translation_loaded = Signal(object)

    def __init__(
        self,
        library: LibraryManager,
        overlay: OverlayWindow,
        audio: AudioSyncController,
    ) -> None:
        super().__init__()
        self.library = library
        self.overlay = overlay
        self.audio = audio
        self.settings = library.settings
        self._pool = ThreadPoolExecutor(max_workers=3)

        self._current_song: Optional[SongRecord] = None
        self._candidates: List[SearchCandidate] = []
        self._library_fav_only = False
        self._library_lang = "ALL"
        self._drag_pos: Optional[QPoint] = None
        self._scrubbing = False

        self.setWindowTitle(f"{APP_NAME} — Lyrics & Game Overlay")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setMinimumSize(1020, 680)
        self.resize(1240, 800)

        icon_png = resource_path("assets/lyra_icon.png")
        if icon_png.exists():
            self.setWindowIcon(QIcon(str(icon_png)))

        self._build_ui()
        self._wire_audio_signals()

        self._search_finished.connect(self._on_search_results)
        self._song_loaded.connect(self._on_song_loaded)
        self._translation_loaded.connect(self._on_translation_ready)

        self.overlay.song_selected.connect(self._on_overlay_song_selected)
        self.overlay.save_requested.connect(self._save_song_to_library)
        self.overlay.open_studio_requested.connect(self.bring_to_front)
        self.overlay.settings_changed.connect(self._sync_overlay_controls_ui)

        # Animated toast banner
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._fade_out_toast)

        self.refresh_library_views()
        self._switch_nav("search", animate=False)

    # =======================================================================
    # UI Construction
    # =======================================================================

    def _build_ui(self) -> None:
        self.setObjectName("MainRoot")
        self.setStyleSheet(f"QWidget#MainRoot {{ background: {BG_APP}; }}")

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # -------------------------------------------------------------------
        # Left Apple Music Vibrancy Sidebar (234px — Clean macOS Dark Style)
        # -------------------------------------------------------------------
        self.sidebar = QFrame()
        self.sidebar.setFixedWidth(234)
        self.sidebar.setObjectName("AppleSidebar")
        self.sidebar.setStyleSheet(f"""
            #AppleSidebar {{
                background: {BG_SIDEBAR};
                border-right: 1px solid {BORDER_HAIRLINE};
            }}
        """)
        sb_lay = QVBoxLayout(self.sidebar)
        sb_lay.setContentsMargins(14, 16, 14, 14)
        sb_lay.setSpacing(8)

        # Brand Header
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo_lbl = QLabel()
        logo_lbl.setFixedSize(30, 30)
        icon_png = resource_path("assets/lyra_icon.png")
        if icon_png.exists():
            pm = QPixmap(str(icon_png)).scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pm.setDevicePixelRatio(2)
            logo_lbl.setPixmap(pm)
        brand_row.addWidget(logo_lbl)

        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        b_title = QLabel("Lyra")
        b_title.setFont(app_font(15, QFont.Weight.Bold))
        b_title.setStyleSheet("color: #FFFFFF;")
        b_sub = QLabel("Lyrics & Audio Studio")
        b_sub.setFont(app_font(9, QFont.Weight.Medium))
        b_sub.setStyleSheet(f"color: {TEXT_TERTIARY};")
        brand_text.addWidget(b_title)
        brand_text.addWidget(b_sub)
        brand_row.addLayout(brand_text)
        brand_row.addStretch()
        sb_lay.addLayout(brand_row)

        sb_lay.addSpacing(4)

        # Sidebar Quick Search Input
        sb_search_wrap = QFrame()
        sb_search_wrap.setObjectName("SidebarSearch")
        sb_search_wrap.setStyleSheet("""
            #SidebarSearch {
                background: rgba(255, 255, 255, 0.065);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 10px;
            }
        """)
        ss_lay = QHBoxLayout(sb_search_wrap)
        ss_lay.setContentsMargins(9, 4, 9, 4)
        ss_lay.setSpacing(6)
        ss_ico = QLabel()
        ss_ico.setPixmap(svg_icon("search", "#9696A2", 14).pixmap(14, 14))
        ss_lay.addWidget(ss_ico)
        self.sb_search_input = QLineEdit()
        self.sb_search_input.setPlaceholderText("빠른 검색")
        self.sb_search_input.setFont(app_font(11))
        self.sb_search_input.setStyleSheet("QLineEdit { background: transparent; border: none; color: #F5F5F7; padding: 3px 0; }")
        self.sb_search_input.returnPressed.connect(self._on_sidebar_search)
        ss_lay.addWidget(self.sb_search_input, 1)
        sb_lay.addWidget(sb_search_wrap)

        sb_lay.addSpacing(8)

        # Navigation Sections
        self._nav_buttons = {}
        sb_lay.addWidget(self._section_label("탐색"))
        self._add_nav_btn(sb_lay, "search", "가사 검색", "search")
        self._add_nav_btn(sb_lay, "stage", "지금 보는 곡", "lyrics")

        sb_lay.addSpacing(10)
        sb_lay.addWidget(self._section_label("보관함"))
        self._add_nav_btn(sb_lay, "library", "모든 저장 곡", "library")
        self._add_nav_btn(sb_lay, "favorites", "즐겨찾기", "heart")

        sb_lay.addSpacing(10)
        sb_lay.addWidget(self._section_label("게임 HUD"))
        self._add_nav_btn(sb_lay, "overlay_cfg", "오버레이 설정", "overlay")

        sb_lay.addStretch()

        # Bottom Game Overlay Launch Card
        hud_card = QFrame()
        hud_card.setObjectName("SidebarHudCard")
        hud_card.setStyleSheet("""
            #SidebarHudCard {
                background: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 14px;
            }
        """)
        hc_lay = QVBoxLayout(hud_card)
        hc_lay.setContentsMargins(12, 11, 12, 11)
        hc_lay.setSpacing(8)

        hc_top = QHBoxLayout()
        hc_title = QLabel("게임 오버레이")
        hc_title.setFont(app_font(11, QFont.Weight.Bold))
        self.sb_hud_status = QLabel("대기 중")
        self.sb_hud_status.setFont(app_font(9, QFont.Weight.DemiBold))
        self.sb_hud_status.setStyleSheet(f"color: {TEXT_TERTIARY};")
        hc_top.addWidget(hc_title)
        hc_top.addStretch()
        hc_top.addWidget(self.sb_hud_status)
        hc_lay.addLayout(hc_top)

        self.sb_overlay_btn = QPushButton("  오버레이 띄우기")
        self.sb_overlay_btn.setIcon(svg_icon("overlay", "#FFFFFF", 14))
        self.sb_overlay_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sb_overlay_btn.setFixedHeight(34)
        self.sb_overlay_btn.setFont(app_font(11, QFont.Weight.Bold))
        self.sb_overlay_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT};
                color: #FFFFFF;
                border: none;
                border-radius: 10px;
            }}
            QPushButton:hover {{ background: {ACCENT_HOVER}; }}
            QPushButton:pressed {{ background: {ACCENT_PRESSED}; }}
        """)
        self.sb_overlay_btn.clicked.connect(self.toggle_overlay)
        hc_lay.addWidget(self.sb_overlay_btn)

        hc_hint = QLabel("Alt+L 검색 · Alt+K 클릭통과")
        hc_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hc_hint.setFont(app_font(9))
        hc_hint.setStyleSheet(f"color: {TEXT_TERTIARY};")
        hc_lay.addWidget(hc_hint)

        sb_lay.addWidget(hud_card)
        outer.addWidget(self.sidebar)

        # -------------------------------------------------------------------
        # Right Main Content Column (Unified Apple Music Top Bar + Fade Pages)
        # -------------------------------------------------------------------
        right_col = QWidget()
        right_col.setObjectName("RightColumn")
        right_col.setStyleSheet(f"#RightColumn {{ background: {BG_APP}; }}")
        rc_lay = QVBoxLayout(right_col)
        rc_lay.setContentsMargins(0, 0, 0, 0)
        rc_lay.setSpacing(0)

        # Top Translucent Apple Music Header Bar
        self.titlebar = QFrame()
        self.titlebar.setFixedHeight(58)
        self.titlebar.setObjectName("AppleTitleBar")
        self.titlebar.setStyleSheet(f"""
            #AppleTitleBar {{
                background: {BG_TITLEBAR};
                border-bottom: 1px solid {BORDER_HAIRLINE};
            }}
        """)
        tb_lay = QHBoxLayout(self.titlebar)
        tb_lay.setContentsMargins(16, 8, 12, 8)
        tb_lay.setSpacing(8)

        # Left Apple Transport & Volume Controls!
        self.tb_reset_btn = self._tb_icon_btn("reset", "처음부터 재생")
        self.tb_reset_btn.clicked.connect(self.audio.stop_and_reset)
        self.tb_play_btn = self._tb_icon_btn("play", "재생 / 일시정지 (Alt+Space)")
        self.tb_play_btn.clicked.connect(self.audio.toggle_play)

        self.tb_mute_btn = self._tb_icon_btn("volume_high", "음소거 전환")
        self.tb_mute_btn.clicked.connect(self.audio.toggle_mute)

        self.tb_vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.tb_vol_slider.setRange(0, 100)
        self.tb_vol_slider.setValue(self.audio.volume)
        self.tb_vol_slider.setFixedWidth(84)
        self.tb_vol_slider.setToolTip("음악 볼륨 조절 (Alt+- / Alt+=)")
        self.tb_vol_slider.valueChanged.connect(self._on_vol_slider_changed)

        self.tb_vol_pct = QLabel(f"{self.audio.volume}%")
        self.tb_vol_pct.setFixedWidth(32)
        self.tb_vol_pct.setFont(app_font(9, QFont.Weight.DemiBold))
        self.tb_vol_pct.setStyleSheet(f"color: {TEXT_TERTIARY};")

        tb_lay.addWidget(self.tb_reset_btn)
        tb_lay.addWidget(self.tb_play_btn)
        tb_lay.addSpacing(6)
        tb_lay.addWidget(self.tb_mute_btn)
        tb_lay.addWidget(self.tb_vol_slider)
        tb_lay.addWidget(self.tb_vol_pct)

        tb_lay.addStretch(1)

        # Center Authentic Apple Music LCD Capsule (with hairline progress + equalizer!)
        self.lcd = AppleLCDCapsule()
        self.lcd.clicked.connect(lambda: self._switch_nav("stage") if self._current_song else None)
        tb_lay.addWidget(self.lcd)

        tb_lay.addStretch(1)

        # Right: Overlay Quick Pill + Clean Window Controls
        self.tb_overlay_pill = QPushButton("  오버레이")
        self.tb_overlay_pill.setIcon(svg_icon("overlay", "#F5F5F7", 14))
        self.tb_overlay_pill.setFixedHeight(30)
        self.tb_overlay_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tb_overlay_pill.setFont(app_font(10, QFont.Weight.DemiBold))
        self.tb_overlay_pill.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #F5F5F7;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 15px;
                padding: 0 12px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.15); }
        """)
        self.tb_overlay_pill.clicked.connect(self.toggle_overlay)
        tb_lay.addWidget(self.tb_overlay_pill)

        btn_min = self._tb_icon_btn("minimize", "최소화")
        btn_min.clicked.connect(self.showMinimized)
        btn_max = self._tb_icon_btn("maximize", "최대화 / 복원")
        btn_max.clicked.connect(self._toggle_maximize)
        btn_cls = self._tb_icon_btn("close", "닫기", danger=True)
        btn_cls.clicked.connect(self.close)
        for b in (btn_min, btn_max, btn_cls):
            tb_lay.addWidget(b)

        rc_lay.addWidget(self.titlebar)

        # Smooth Cross-Fade Page Stack
        self.pages = FadeStackedWidget()
        self.page_search = self._build_search_page()
        self.page_stage = self._build_stage_page()
        self.page_library = self._build_library_page()
        self.page_overlay_cfg = self._build_overlay_settings_page()

        self.pages.addWidget(self.page_search)       # 0
        self.pages.addWidget(self.page_stage)        # 1
        self.pages.addWidget(self.page_library)      # 2
        self.pages.addWidget(self.page_overlay_cfg)  # 3
        rc_lay.addWidget(self.pages, 1)

        outer.addWidget(right_col, 1)

        # Animated Floating Toast Pill
        self.toast_lbl = QLabel(self)
        self.toast_lbl.setFont(app_font(11, QFont.Weight.DemiBold))
        self.toast_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast_lbl.setStyleSheet("""
            QLabel {
                background: rgba(30, 30, 36, 0.95);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 0.18);
                border-radius: 16px;
                padding: 8px 18px;
            }
        """)
        self._toast_eff = QGraphicsOpacityEffect(self.toast_lbl)
        self.toast_lbl.setGraphicsEffect(self._toast_eff)
        self._toast_hiding = False
        self._toast_opacity_anim = QPropertyAnimation(self._toast_eff, b"opacity", self)
        self._toast_opacity_anim.finished.connect(self._on_toast_anim_finished)
        self._toast_pos_anim = QPropertyAnimation(self.toast_lbl, b"pos", self)
        self.toast_lbl.hide()

        self._size_grip = QSizeGrip(self)
        self._size_grip.setFixedSize(16, 16)
        self._size_grip.setStyleSheet("background: transparent;")

        self._update_volume_ui(self.audio.volume, self.audio.muted)

    def _wire_audio_signals(self) -> None:
        self.audio.playing_changed.connect(self._on_audio_playing)
        self.audio.position_changed.connect(self._on_audio_position)
        self.audio.active_line_changed.connect(self._on_audio_active_line)
        self.audio.volume_changed.connect(self._update_volume_ui)
        self.audio.sync_offset_changed.connect(self._on_sync_offset_changed)
        self.audio.youtube_status_changed.connect(self._on_youtube_status)
        self.audio.youtube_linked.connect(self._on_youtube_linked)
        self.audio.youtube_candidates_changed.connect(self._on_yt_candidates_changed)
        self.audio.unsynced_scroll_step.connect(self._on_unsynced_step)

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setFont(app_font(10, QFont.Weight.Bold))
        lbl.setStyleSheet(f"color: {TEXT_TERTIARY}; padding: 2px 10px;")
        return lbl

    def _add_nav_btn(self, layout: QVBoxLayout, key: str, label: str, icon_name: str) -> None:
        btn = QPushButton(f"   {label}")
        btn.setFixedHeight(35)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFont(app_font(12, QFont.Weight.DemiBold))
        btn.setProperty("icon_name", icon_name)
        btn.setProperty("base_label", label)
        btn.clicked.connect(lambda: self._switch_nav(key))
        self._nav_buttons[key] = btn
        layout.addWidget(btn)

    def _tb_icon_btn(self, icon_name: str, tooltip: str, danger: bool = False) -> QPushButton:
        btn = QPushButton()
        btn.setFixedSize(28, 28)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setIcon(svg_icon(icon_name, "#CFCFD8", 14))
        hover_bg = "rgba(250, 45, 72, 0.85)" if danger else "rgba(255, 255, 255, 0.12)"
        btn.setStyleSheet(f"""
            QPushButton {{ background: transparent; border: none; border-radius: 8px; }}
            QPushButton:hover {{ background: {hover_bg}; }}
        """)
        return btn

    # =======================================================================
    # Page 0: Apple Music Search & Multi-Source Research
    # =======================================================================

    def _build_search_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(34, 24, 34, 20)
        lay.setSpacing(15)

        h1 = QLabel("가사 검색")
        h1.setFont(app_font(24, QFont.Weight.Bold))
        h1.setStyleSheet("color: #FFFFFF;")
        sub = QLabel("NAVER VIBE 공식 음원 DB · LRCLIB 싱크 DB 실시간 리서치 · 한국어 발음 · YouTube 오디오 동시 재생")
        sub.setFont(app_font(11))
        sub.setStyleSheet(f"color: {TEXT_SECONDARY};")
        lay.addWidget(h1)
        lay.addWidget(sub)

        # Hero Apple Search Capsule
        search_frame = QFrame()
        search_frame.setObjectName("HeroSearchBar")
        search_frame.setFixedHeight(50)
        search_frame.setStyleSheet("""
            #HeroSearchBar {
                background: #1F1F24;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 15px;
            }
        """)
        sf_lay = QHBoxLayout(search_frame)
        sf_lay.setContentsMargins(16, 5, 7, 5)
        sf_lay.setSpacing(10)

        ico = QLabel()
        ico.setPixmap(svg_icon("search", ACCENT, 18).pixmap(18, 18))
        sf_lay.addWidget(ico)

        self.main_search_input = QLineEdit()
        self.main_search_input.setPlaceholderText("곡 제목이나 아티스트를 입력하세요 (예: 요아소비 아이돌, 요네즈 켄시 레몬, Charlie Puth Attention)")
        self.main_search_input.setFont(app_font(13))
        self.main_search_input.setStyleSheet("QLineEdit { background: transparent; border: none; color: #FFFFFF; }")
        self.main_search_input.returnPressed.connect(lambda: self.run_search(self.main_search_input.text()))
        sf_lay.addWidget(self.main_search_input, 1)

        self.main_search_btn = QPushButton("리서치")
        self.main_search_btn.setFixedSize(90, 36)
        self.main_search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_search_btn.setFont(app_font(12, QFont.Weight.Bold))
        self.main_search_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT};
                color: #FFFFFF;
                border: none;
                border-radius: 11px;
            }}
            QPushButton:hover {{ background: {ACCENT_HOVER}; }}
            QPushButton:pressed {{ background: {ACCENT_PRESSED}; }}
        """)
        self.main_search_btn.clicked.connect(lambda: self.run_search(self.main_search_input.text()))
        sf_lay.addWidget(self.main_search_btn)
        lay.addWidget(search_frame)

        # Quick Suggestion Chips
        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        chip_lbl = QLabel("추천 검색")
        chip_lbl.setFont(app_font(10, QFont.Weight.Bold))
        chip_lbl.setStyleSheet(f"color: {TEXT_TERTIARY};")
        chips_row.addWidget(chip_lbl)
        for q_text in QUICK_SUGGESTIONS:
            chip = QPushButton(q_text)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setFixedHeight(28)
            chip.setFont(app_font(10, QFont.Weight.Medium))
            chip.setStyleSheet("""
                QPushButton {
                    background: rgba(255, 255, 255, 0.055);
                    color: rgba(245, 245, 247, 0.84);
                    border: 1px solid rgba(255, 255, 255, 0.08);
                    border-radius: 14px;
                    padding: 0 12px;
                }
                QPushButton:hover {
                    background: rgba(250, 45, 72, 0.20);
                    border-color: rgba(250, 45, 72, 0.45);
                    color: #FFFFFF;
                }
            """)
            chip.clicked.connect(lambda _=False, q=q_text: self._trigger_chip_search(q))
            chips_row.addWidget(chip)
        chips_row.addStretch()
        lay.addLayout(chips_row)

        # Scrollable Results Body
        self.search_scroll = QScrollArea()
        self.search_scroll.setWidgetResizable(True)
        self.search_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.search_body = QWidget()
        self.search_body.setStyleSheet("background: transparent;")
        self.search_body_lay = QVBoxLayout(self.search_body)
        self.search_body_lay.setContentsMargins(0, 6, 8, 24)
        self.search_body_lay.setSpacing(12)
        self.search_scroll.setWidget(self.search_body)
        lay.addWidget(self.search_scroll, 1)

        self._render_search_welcome()
        return page

    def _render_search_welcome(self) -> None:
        self._clear_layout(self.search_body_lay)
        grid = QGridLayout()
        grid.setSpacing(14)
        cards = [
            ("sparkles", "공신력 통합 리서치", "NAVER VIBE 공식 음원 DB와 LRCLIB 싱크 가사를 동시에 검색해 정확한 원문·싱크·앨범아트를 가져옵니다."),
            ("lyrics", "자동 한국어 발음 & 번역", "일본어(한자·가나), 영어(팝 슬랭·13만 발음사전), 중국어 가사를 노래 부르기 편한 한국어 발음으로 변환합니다."),
            ("youtube", "유튜브 링크 오디오 싱크 재생", "유튜브 링크를 붙여넣거나 [자동 매칭]으로 실제 음악을 가사와 함께 재생하고 볼륨도 부드럽게 조절할 수 있습니다."),
            ("overlay", "로블록스·게임 전용 오버레이", "게임 중 알트탭 없이 Alt+L로 검색하고, Alt+K 클릭 통과 모드와 Alt+-/= 볼륨 단축키로 편하게 즐기세요."),
        ]
        for idx, (ico_name, title, desc) in enumerate(cards):
            card = QFrame()
            card.setObjectName("WelcomeCard")
            card.setStyleSheet(f"""
                #WelcomeCard {{
                    background: {BG_CARD};
                    border: 1px solid {BORDER_HAIRLINE};
                    border-radius: 16px;
                }}
            """)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(18, 16, 18, 16)
            cl.setSpacing(8)
            ic_lbl = QLabel()
            ic_lbl.setFixedSize(34, 34)
            ic_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic_lbl.setStyleSheet(f"background: {ACCENT_SOFT}; border-radius: 10px;")
            ic_lbl.setPixmap(svg_icon(ico_name, ACCENT, 18).pixmap(18, 18))
            t_lbl = QLabel(title)
            t_lbl.setFont(app_font(13, QFont.Weight.Bold))
            d_lbl = QLabel(desc)
            d_lbl.setWordWrap(True)
            d_lbl.setFont(app_font(11))
            d_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; line-height: 1.48;")
            cl.addWidget(ic_lbl)
            cl.addWidget(t_lbl)
            cl.addWidget(d_lbl)
            cl.addStretch()
            grid.addWidget(card, idx // 2, idx % 2)

        wrap = QWidget()
        wrap.setLayout(grid)
        self.search_body_lay.addWidget(wrap)

        if self.settings.recent_queries:
            r_hdr = QLabel("최근 검색어")
            r_hdr.setFont(app_font(13, QFont.Weight.Bold))
            r_hdr.setStyleSheet("padding-top: 8px;")
            self.search_body_lay.addWidget(r_hdr)
            r_row = QHBoxLayout()
            r_row.setSpacing(8)
            for rq in self.settings.recent_queries[:8]:
                b = QPushButton(rq)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setFixedHeight(30)
                b.setFont(app_font(11))
                b.setStyleSheet("""
                    QPushButton {
                        background: rgba(255,255,255,0.05);
                        color: rgba(255,255,255,0.78);
                        border: 1px solid rgba(255,255,255,0.08);
                        border-radius: 15px;
                        padding: 0 14px;
                    }
                    QPushButton:hover { background: rgba(255,255,255,0.12); color: #FFFFFF; }
                """)
                b.clicked.connect(lambda _=False, q=rq: self._trigger_chip_search(q))
                r_row.addWidget(b)
            r_row.addStretch()
            rw = QWidget()
            rw.setLayout(r_row)
            self.search_body_lay.addWidget(rw)

        self.search_body_lay.addStretch()

    # =======================================================================
    # Page 1: Apple Music Full-Bleed Living Fluid Live Lyrics Stage
    # =======================================================================

    def _build_stage_page(self) -> QWidget:
        self.ambient_stage = AppleAmbientStage()
        stage_lay = QHBoxLayout(self.ambient_stage)
        stage_lay.setContentsMargins(34, 22, 24, 20)
        stage_lay.setSpacing(30)

        # ---- Left Column: Floating Animated Cover + Streamlined Playback + YouTube Link ----
        left_panel = QWidget()
        left_panel.setFixedWidth(326)
        left_panel.setStyleSheet("background: transparent;")
        ll = QVBoxLayout(left_panel)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(10)

        # Animated Apple Music Floating Album Art (gently scales up when playing!)
        self.stage_cover = AnimatedAlbumArt(max_size=236, radius=18)
        ll.addWidget(self.stage_cover, 0, Qt.AlignmentFlag.AlignHCenter)

        # Song Title & Artist
        self.stage_title = QLabel("곡을 선택해 주세요")
        self.stage_title.setFont(app_font(18, QFont.Weight.Bold))
        self.stage_title.setWordWrap(True)
        self.stage_title.setStyleSheet("color: #FFFFFF;")
        ll.addWidget(self.stage_title)

        self.stage_artist = QLabel("가사 검색 탭에서 노래를 찾으면 여기에 표시됩니다")
        self.stage_artist.setFont(app_font(12, QFont.Weight.Medium))
        self.stage_artist.setWordWrap(True)
        self.stage_artist.setStyleSheet("color: rgba(255, 255, 255, 0.72);")
        ll.addWidget(self.stage_artist)

        # Metadata Badges Row
        self.stage_badges_row = QHBoxLayout()
        self.stage_badges_row.setSpacing(6)
        self.stage_badges_row.addStretch()
        ll.addLayout(self.stage_badges_row)

        # Unified Apple Music Playback & Volume Deck
        sync_box = QFrame()
        sync_box.setObjectName("SyncBox")
        sync_box.setStyleSheet("""
            #SyncBox {
                background: rgba(0, 0, 0, 0.25);
                border: 1px solid rgba(255, 255, 255, 0.11);
                border-radius: 15px;
            }
        """)
        sbl = QVBoxLayout(sync_box)
        sbl.setContentsMargins(14, 11, 14, 11)
        sbl.setSpacing(6)

        self.stage_scrubber = QSlider(Qt.Orientation.Horizontal)
        self.stage_scrubber.setRange(0, 1000)
        self.stage_scrubber.setProperty("accent", "true")
        self.stage_scrubber.sliderPressed.connect(lambda: setattr(self, "_scrubbing", True))
        self.stage_scrubber.sliderReleased.connect(self._on_scrub_released)
        self.stage_scrubber.sliderMoved.connect(self._on_scrub_moved)
        sbl.addWidget(self.stage_scrubber)

        time_row = QHBoxLayout()
        self.stage_elapsed_lbl = QLabel("0:00")
        self.stage_elapsed_lbl.setFont(app_font(9, QFont.Weight.DemiBold))
        self.stage_elapsed_lbl.setStyleSheet("color: rgba(255,255,255,0.72);")
        self.stage_audio_state_lbl = QLabel("타이머 모드")
        self.stage_audio_state_lbl.setFont(app_font(9, QFont.Weight.Medium))
        self.stage_audio_state_lbl.setStyleSheet("color: rgba(255,255,255,0.52);")
        self.stage_duration_lbl = QLabel("0:00")
        self.stage_duration_lbl.setFont(app_font(9, QFont.Weight.DemiBold))
        self.stage_duration_lbl.setStyleSheet("color: rgba(255,255,255,0.56);")
        time_row.addWidget(self.stage_elapsed_lbl)
        time_row.addStretch()
        time_row.addWidget(self.stage_audio_state_lbl)
        time_row.addStretch()
        time_row.addWidget(self.stage_duration_lbl)
        sbl.addLayout(time_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)
        btn_slow = self._stage_mini_btn("-0.5s")
        btn_slow.setToolTip("가사 싱크 0.5초 늦추기")
        btn_slow.clicked.connect(lambda: self._nudge_sync(-0.5))

        btn_rst = QPushButton()
        btn_rst.setFixedSize(32, 32)
        btn_rst.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rst.setToolTip("처음부터")
        btn_rst.setIcon(svg_icon("reset", "#FFFFFF", 15))
        btn_rst.setStyleSheet("QPushButton { background: rgba(255,255,255,0.10); border: none; border-radius: 16px; } QPushButton:hover { background: rgba(255,255,255,0.20); }")
        btn_rst.clicked.connect(self.audio.stop_and_reset)

        self.stage_play_btn = QPushButton()
        self.stage_play_btn.setFixedSize(44, 44)
        self.stage_play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stage_play_btn.setToolTip("재생 / 일시정지")
        self.stage_play_btn.setIcon(svg_icon("play", "#141418", 18))
        self.stage_play_btn.setStyleSheet("""
            QPushButton { background: #FFFFFF; border: none; border-radius: 22px; }
            QPushButton:hover { background: rgba(255,255,255,0.88); }
        """)
        self.stage_play_btn.clicked.connect(self.audio.toggle_play)

        btn_fast = self._stage_mini_btn("+0.5s")
        btn_fast.setToolTip("가사 싱크 0.5초 앞당기기")
        btn_fast.clicked.connect(lambda: self._nudge_sync(+0.5))

        ctrl_row.addStretch()
        ctrl_row.addWidget(btn_slow)
        ctrl_row.addWidget(btn_rst)
        ctrl_row.addWidget(self.stage_play_btn)
        ctrl_row.addWidget(btn_fast)
        ctrl_row.addStretch()
        sbl.addLayout(ctrl_row)

        # Inline Volume Control inside Stage Deck too (super intuitive!)
        vol_row = QHBoxLayout()
        vol_row.setSpacing(7)
        self.stage_mute_btn = QPushButton()
        self.stage_mute_btn.setFixedSize(24, 24)
        self.stage_mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stage_mute_btn.setIcon(svg_icon("volume_high", "#D6D6E0", 14))
        self.stage_mute_btn.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 12px; } QPushButton:hover { background: rgba(255,255,255,0.14); }")
        self.stage_mute_btn.clicked.connect(self.audio.toggle_mute)

        self.stage_vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.stage_vol_slider.setRange(0, 100)
        self.stage_vol_slider.setValue(self.audio.volume)
        self.stage_vol_slider.valueChanged.connect(self._on_vol_slider_changed)

        self.stage_vol_lbl = QLabel(f"{self.audio.volume}%")
        self.stage_vol_lbl.setFixedWidth(32)
        self.stage_vol_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.stage_vol_lbl.setFont(app_font(9, QFont.Weight.DemiBold))
        self.stage_vol_lbl.setStyleSheet("color: rgba(255,255,255,0.62);")

        vol_row.addWidget(self.stage_mute_btn)
        vol_row.addWidget(self.stage_vol_slider, 1)
        vol_row.addWidget(self.stage_vol_lbl)
        sbl.addLayout(vol_row)
        ll.addWidget(sync_box)

        # ---- Sleek YouTube Audio Link Capsule ----
        yt_box = QFrame()
        yt_box.setObjectName("YouTubeLinkBox")
        yt_box.setStyleSheet("""
            #YouTubeLinkBox {
                background: rgba(0, 0, 0, 0.24);
                border: 1px solid rgba(255, 255, 255, 0.11);
                border-radius: 13px;
            }
        """)
        yt_v = QVBoxLayout(yt_box)
        yt_v.setContentsMargins(11, 9, 11, 9)
        yt_v.setSpacing(6)

        yt_top = QHBoxLayout()
        yt_top.setSpacing(6)
        yt_ico = QLabel()
        yt_ico.setPixmap(svg_icon("youtube", ACCENT, 15).pixmap(15, 15))
        yt_hdr = QLabel("YouTube")
        yt_hdr.setFont(app_font(10, QFont.Weight.Bold))
        yt_hdr.setStyleSheet("color: rgba(255,255,255,0.88);")

        self.btn_yt_auto = QPushButton("자동 매칭")
        self.btn_yt_auto.setFixedHeight(22)
        self.btn_yt_auto.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_yt_auto.setFont(app_font(9, QFont.Weight.Bold))
        self.btn_yt_auto.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT_SOFT};
                color: #FF788E;
                border: 1px solid rgba(250, 45, 72, 0.38);
                border-radius: 8px;
                padding: 0 9px;
            }}
            QPushButton:hover {{ background: {ACCENT}; color: #FFFFFF; }}
        """)
        self.btn_yt_auto.clicked.connect(self._on_auto_match_yt)

        self.btn_yt_pick = QPushButton("다른 영상")
        self.btn_yt_pick.setFixedHeight(22)
        self.btn_yt_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_yt_pick.setToolTip("공식 마스터 / MV / 일본어·한국어 다른 버전 선택")
        self.btn_yt_pick.setFont(app_font(9, QFont.Weight.DemiBold))
        self.btn_yt_pick.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.10);
                color: rgba(255, 255, 255, 0.88);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 8px;
                padding: 0 8px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.20); color: #FFFFFF; }
        """)
        self.btn_yt_pick.clicked.connect(self._show_yt_candidate_menu)

        self.btn_yt_unlink = QPushButton()
        self.btn_yt_unlink.setFixedSize(22, 22)
        self.btn_yt_unlink.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_yt_unlink.setToolTip("유튜브 연동 해제")
        self.btn_yt_unlink.setIcon(svg_icon("close", "#B0B0BC", 11))
        self.btn_yt_unlink.setStyleSheet("QPushButton { background: rgba(255,255,255,0.08); border: none; border-radius: 11px; } QPushButton:hover { background: rgba(250,45,72,0.35); }")
        self.btn_yt_unlink.clicked.connect(self._on_unlink_yt)
        self.btn_yt_unlink.hide()

        yt_top.addWidget(yt_ico)
        yt_top.addWidget(yt_hdr)
        yt_top.addStretch()
        yt_top.addWidget(self.btn_yt_auto)
        yt_top.addWidget(self.btn_yt_pick)
        yt_top.addWidget(self.btn_yt_unlink)
        yt_v.addLayout(yt_top)

        yt_in_row = QHBoxLayout()
        yt_in_row.setSpacing(6)
        self.yt_url_input = QLineEdit()
        self.yt_url_input.setPlaceholderText("YouTube 링크 붙여넣기 (Enter)...")
        self.yt_url_input.setFont(app_font(10))
        self.yt_url_input.setStyleSheet("""
            QLineEdit {
                background: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 8px;
                padding: 5px 9px;
                color: #FFFFFF;
            }
            QLineEdit:focus { border-color: #FA2D48; }
        """)
        self.yt_url_input.returnPressed.connect(self._on_link_yt_url)

        self.btn_yt_link = QPushButton("연동")
        self.btn_yt_link.setFixedSize(46, 28)
        self.btn_yt_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_yt_link.setFont(app_font(10, QFont.Weight.Bold))
        self.btn_yt_link.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.14);
                color: #FFFFFF;
                border: none;
                border-radius: 8px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.24); }
        """)
        self.btn_yt_link.clicked.connect(self._on_link_yt_url)
        yt_in_row.addWidget(self.yt_url_input, 1)
        yt_in_row.addWidget(self.btn_yt_link)
        yt_v.addLayout(yt_in_row)

        self.yt_status_lbl = QLabel("링크를 넣거나 [자동 매칭]을 누르면 실제 음악이 함께 재생됩니다")
        self.yt_status_lbl.setFont(app_font(9))
        self.yt_status_lbl.setStyleSheet("color: rgba(255,255,255,0.52);")
        yt_v.addWidget(self.yt_status_lbl)

        ll.addWidget(yt_box)

        # ---- Streamlined Single-Row Apple Action Bar (Ultra-clean!) ----
        act_row = QHBoxLayout()
        act_row.setSpacing(7)

        self.btn_save_lib = self._glass_action_btn("heart", "저장", accent=True)
        self.btn_save_lib.clicked.connect(self._on_stage_save_clicked)

        self.btn_send_overlay = self._glass_action_btn("overlay", "오버레이")
        self.btn_send_overlay.clicked.connect(self._send_current_to_overlay)

        self.btn_translate = self._stage_icon_pill("globe", "한국어 해석 번역 불러오기")
        self.btn_translate.clicked.connect(self._request_translation)

        self.btn_edit = self._stage_icon_pill("edit", "가사·발음·링크 편집")
        self.btn_edit.clicked.connect(self._open_editor)

        self.btn_more = self._stage_icon_pill("more", "복사 · 파일 내보내기")
        self.btn_more.clicked.connect(self._show_more_menu)

        act_row.addWidget(self.btn_save_lib, 1)
        act_row.addWidget(self.btn_send_overlay, 1)
        act_row.addWidget(self.btn_translate)
        act_row.addWidget(self.btn_edit)
        act_row.addWidget(self.btn_more)
        ll.addLayout(act_row)

        ll.addStretch()
        stage_lay.addWidget(left_panel)

        # ---- Right Column: Floating Mode Bar + Apple Depth-of-Field Kinetic Lyrics ----
        right_panel = QWidget()
        right_panel.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(right_panel)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.stage_mode_bar = SegmentedPillBar(
            [
                ("orig_pron", "원문 + 발음"),
                ("pron_only", "발음만"),
                ("orig_pron_trans", "원문 + 발음 + 번역"),
                ("orig_only", "원문만"),
            ],
            initial=self.settings.display_mode,
        )
        self.stage_mode_bar.changed.connect(self._on_stage_display_mode_changed)
        top_bar.addWidget(self.stage_mode_bar)
        top_bar.addStretch()

        f_minus = self._stage_mini_btn("A-")
        f_minus.clicked.connect(lambda: self._adjust_studio_font(-1))
        f_plus = self._stage_mini_btn("A+")
        f_plus.clicked.connect(lambda: self._adjust_studio_font(+1))
        top_bar.addWidget(f_minus)
        top_bar.addWidget(f_plus)
        rl.addLayout(top_bar)

        self.stage_lyrics = AppleLyricsScrollView(overlay_mode=False)
        self.stage_lyrics.set_font_size(self.settings.studio_font_size)
        self.stage_lyrics.set_display_mode(self.settings.display_mode)
        self.stage_lyrics.line_clicked.connect(self._on_stage_line_clicked)
        self.stage_lyrics.line_right_clicked.connect(self._on_stage_line_context)
        rl.addWidget(self.stage_lyrics, 1)

        stage_lay.addWidget(right_panel, 1)
        return self.ambient_stage

    def _stage_mini_btn(self, text: str) -> QPushButton:
        b = QPushButton(text)
        b.setFixedHeight(26)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFont(app_font(10, QFont.Weight.Bold))
        b.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.11);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 9px;
                padding: 0 9px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.22); }
        """)
        return b

    def _stage_icon_pill(self, icon_name: str, tooltip: str) -> QPushButton:
        b = QPushButton()
        b.setFixedSize(36, 36)
        b.setToolTip(tooltip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setIcon(svg_icon(icon_name, "#FFFFFF", 15))
        b.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.11);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 11px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.21); }
        """)
        return b

    def _glass_action_btn(self, icon_name: str, label: str, accent: bool = False) -> QPushButton:
        b = QPushButton(f"  {label}")
        b.setIcon(svg_icon(icon_name, "#FFFFFF", 14))
        b.setFixedHeight(36)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFont(app_font(11, QFont.Weight.DemiBold))
        if accent:
            b.setStyleSheet(f"""
                QPushButton {{
                    background: {ACCENT};
                    color: #FFFFFF;
                    border: none;
                    border-radius: 11px;
                    padding: 0 12px;
                }}
                QPushButton:hover {{ background: {ACCENT_HOVER}; }}
            """)
        else:
            b.setStyleSheet("""
                QPushButton {
                    background: rgba(255, 255, 255, 0.11);
                    color: #FFFFFF;
                    border: 1px solid rgba(255, 255, 255, 0.12);
                    border-radius: 11px;
                    padding: 0 11px;
                }
                QPushButton:hover { background: rgba(255, 255, 255, 0.21); }
            """)
        return b

    # =======================================================================
    # Page 2: Apple Music Local Library Album Grid
    # =======================================================================

    def _build_library_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(34, 24, 34, 20)
        lay.setSpacing(14)

        top = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(3)
        self.lib_title_lbl = QLabel("보관함")
        self.lib_title_lbl.setFont(app_font(24, QFont.Weight.Bold))
        self.lib_path_lbl = QLabel(f"로컬 라이브러리 파일: {self.library.library_path}")
        self.lib_path_lbl.setFont(app_font(10))
        self.lib_path_lbl.setStyleSheet(f"color: {TEXT_TERTIARY};")
        col.addWidget(self.lib_title_lbl)
        col.addWidget(self.lib_path_lbl)
        top.addLayout(col)
        top.addStretch()

        btn_folder = self._lib_tool_btn("folder", "폴더 열기")
        btn_folder.clicked.connect(self.library.open_library_folder)
        btn_export = self._lib_tool_btn("download", "JSON 백업")
        btn_export.clicked.connect(self._export_library)
        btn_import = self._lib_tool_btn("plus", "가져오기")
        btn_import.clicked.connect(self._import_library)
        for b in (btn_folder, btn_export, btn_import):
            top.addWidget(b)
        lay.addLayout(top)

        filt_row = QHBoxLayout()
        filt_row.setSpacing(10)
        self.lib_filter_input = QLineEdit()
        self.lib_filter_input.setPlaceholderText("저장된 곡 제목, 가수, 가사/발음 내용으로 즉시 필터링...")
        self.lib_filter_input.setFixedHeight(36)
        self.lib_filter_input.setFont(app_font(11))
        self.lib_filter_input.setStyleSheet(f"""
            QLineEdit {{
                background: #1F1F24;
                border: 1px solid {BORDER_STRONG};
                border-radius: 10px;
                padding: 0 14px;
                color: #FFFFFF;
            }}
            QLineEdit:focus {{ border-color: {ACCENT}; }}
        """)
        self.lib_filter_input.textChanged.connect(lambda: self.refresh_library_views())
        filt_row.addWidget(self.lib_filter_input, 1)

        self.lib_lang_bar = SegmentedPillBar(
            [("ALL", "전체"), ("JP", "일본어"), ("EN", "영어"), ("KR", "한국어"), ("MIXED", "혼합")],
            initial="ALL",
        )
        self.lib_lang_bar.changed.connect(self._on_lib_lang_changed)
        filt_row.addWidget(self.lib_lang_bar)
        lay.addLayout(filt_row)

        self.lib_scroll = QScrollArea()
        self.lib_scroll.setWidgetResizable(True)
        self.lib_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lib_grid_host = QWidget()
        self.lib_grid_host.setStyleSheet("background: transparent;")
        self.lib_grid_vbox = QVBoxLayout(self.lib_grid_host)
        self.lib_grid_vbox.setContentsMargins(0, 8, 8, 24)
        self.lib_grid_vbox.setSpacing(16)
        self.lib_scroll.setWidget(self.lib_grid_host)
        lay.addWidget(self.lib_scroll, 1)
        return page

    def _lib_tool_btn(self, icon_name: str, text: str) -> QPushButton:
        b = QPushButton(f"  {text}")
        b.setIcon(svg_icon(icon_name, "#F5F5F7", 14))
        b.setFixedHeight(34)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFont(app_font(10, QFont.Weight.DemiBold))
        b.setStyleSheet(f"""
            QPushButton {{
                background: {BG_CARD};
                color: #F5F5F7;
                border: 1px solid {BORDER_STRONG};
                border-radius: 10px;
                padding: 0 13px;
            }}
            QPushButton:hover {{ background: {BG_CARD_HOVER}; }}
        """)
        return b

    # =======================================================================
    # Page 3: Game Overlay Control Center
    # =======================================================================

    def _build_overlay_settings_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("OverlayCfgPage")
        page.setStyleSheet(f"#OverlayCfgPage {{ background: {BG_APP}; }}")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(34, 24, 34, 28)
        lay.setSpacing(16)

        h1 = QLabel("게임 오버레이 설정")
        h1.setFont(app_font(24, QFont.Weight.Bold))
        sub = QLabel("로블록스 및 모든 게임 위에서 알트탭 없이 가사를 검색하고 유튜브 음악을 들으며 따라 부를 수 있습니다")
        sub.setFont(app_font(11))
        sub.setStyleSheet(f"color: {TEXT_SECONDARY};")
        lay.addWidget(h1)
        lay.addWidget(sub)

        c1 = self._settings_card("오버레이 실시간 제어")
        c1_lay = c1.layout()
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.cfg_toggle_overlay_btn = self._glass_action_btn("overlay", "오버레이 띄우기 / 숨기기", accent=True)
        self.cfg_toggle_overlay_btn.clicked.connect(self.toggle_overlay)
        self.cfg_clickthrough_btn = self._glass_action_btn("lock", "클릭 통과 (고스트) 모드 전환")
        self.cfg_clickthrough_btn.clicked.connect(self.overlay.toggle_click_through)
        self.cfg_minimal_btn = self._glass_action_btn("eye", "미니멀 가사 전용 HUD 전환")
        self.cfg_minimal_btn.clicked.connect(self.overlay.toggle_minimal_hud)
        btn_row.addWidget(self.cfg_toggle_overlay_btn)
        btn_row.addWidget(self.cfg_clickthrough_btn)
        btn_row.addWidget(self.cfg_minimal_btn)
        c1_lay.addLayout(btn_row)

        self.cfg_opacity_val = QLabel(f"{int(self.settings.overlay_opacity * 100)}%")
        self.cfg_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.cfg_opacity_slider.setRange(22, 98)
        self.cfg_opacity_slider.setValue(int(self.settings.overlay_opacity * 100))
        self.cfg_opacity_slider.setProperty("accent", "true")
        self.cfg_opacity_slider.valueChanged.connect(self._on_cfg_opacity)
        c1_lay.addLayout(self._slider_row("오버레이 배경 투명도", self.cfg_opacity_slider, self.cfg_opacity_val))

        self.cfg_font_val = QLabel(f"{self.settings.overlay_font_size} pt")
        self.cfg_font_slider = QSlider(Qt.Orientation.Horizontal)
        self.cfg_font_slider.setRange(11, 28)
        self.cfg_font_slider.setValue(self.settings.overlay_font_size)
        self.cfg_font_slider.setProperty("accent", "true")
        self.cfg_font_slider.valueChanged.connect(self._on_cfg_font)
        c1_lay.addLayout(self._slider_row("오버레이 가사 글자 크기", self.cfg_font_slider, self.cfg_font_val))

        self.cfg_speed_val = QLabel(f"{int(self.settings.overlay_auto_scroll_speed)} px/s")
        self.cfg_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.cfg_speed_slider.setRange(10, 80)
        self.cfg_speed_slider.setValue(int(self.settings.overlay_auto_scroll_speed))
        self.cfg_speed_slider.setProperty("accent", "true")
        self.cfg_speed_slider.valueChanged.connect(self._on_cfg_speed)
        c1_lay.addLayout(self._slider_row("비싱크 곡 자동 스크롤 속도", self.cfg_speed_slider, self.cfg_speed_val))
        lay.addWidget(c1)

        c2 = self._settings_card("글로벌 단축키 (로블록스·게임 플레이 중 언제든 작동)")
        c2_lay = c2.layout()
        hotkeys = [
            ("Alt + L", "오버레이 열기 & 즉시 검색창 포커스", "알트탭 없이 바로 노래 제목을 입력해 검색합니다"),
            ("Alt + K", "클릭 통과 (고스트) 모드 ON / OFF", "켜면 마우스 클릭이 로블록스/게임으로 그대로 통과됩니다"),
            ("Alt + B", "미니멀 가사 전용 HUD ON / OFF", "상·하단 바를 숨기고 투명한 가사만 깔끔하게 띄웁니다"),
            ("Alt + Space", "유튜브 음악 & 싱크 가사 재생·일시정지", "연동된 유튜브 음악과 싱크 가사를 동시에 재생/정지합니다"),
            ("Alt + ↑ / ↓", "오버레이 가사 스크롤", "클릭 통과 모드가 켜져 있어도 키보드로 가사를 넘깁니다"),
            ("Alt + - / =", "게임 중 음악 볼륨 조절 (±8%)", "게임 화면에서 나가지 않고 음악 소리를 바로 줄이거나 키웁니다"),
        ]
        for keycap, title, desc in hotkeys:
            row = QHBoxLayout()
            row.setSpacing(12)
            kc = QLabel(keycap)
            kc.setFixedWidth(98)
            kc.setAlignment(Qt.AlignmentFlag.AlignCenter)
            kc.setFont(app_font(10, QFont.Weight.Bold))
            kc.setStyleSheet(f"""
                QLabel {{
                    background: {ACCENT_SOFT};
                    color: #FF758B;
                    border: 1px solid rgba(250, 45, 72, 0.35);
                    border-radius: 8px;
                    padding: 5px 8px;
                }}
            """)
            txt = QVBoxLayout()
            txt.setSpacing(1)
            tl = QLabel(title)
            tl.setFont(app_font(11, QFont.Weight.DemiBold))
            dl = QLabel(desc)
            dl.setFont(app_font(10))
            dl.setStyleSheet(f"color: {TEXT_SECONDARY};")
            txt.addWidget(tl)
            txt.addWidget(dl)
            row.addWidget(kc)
            row.addLayout(txt, 1)
            c2_lay.addLayout(row)
        lay.addWidget(c2)

        c3 = self._settings_card("로블록스 및 게임 호환성 안내")
        c3_lay = c3.layout()
        tip = QLabel(
            "• 로블록스(Roblox)는 기본적으로 Borderless Fullscreen으로 실행되므로 별도 설정 없이 바로 게임 위에 오버레이가 표시됩니다.\n"
            "• 다른 PC 게임에서 오버레이가 가려질 경우, 게임 그래픽 설정을 [테두리 없는 창 모드(Borderless)] 또는 [창 모드]로 선택해 주세요.\n"
            "• Lyra는 저수준 키보드 훅 대신 Windows 공식 RegisterHotKey API를 사용하여 관리자 권한이 필요 없고 안티치트와 안전하게 호환됩니다."
        )
        tip.setWordWrap(True)
        tip.setFont(app_font(11))
        tip.setStyleSheet(f"color: {TEXT_SECONDARY}; line-height: 1.55;")
        c3_lay.addWidget(tip)
        lay.addWidget(c3)

        lay.addStretch()
        scroll.setWidget(page)
        return scroll

    def _settings_card(self, title: str) -> QFrame:
        card = QFrame()
        card.setObjectName("SettingsCard")
        card.setStyleSheet(f"""
            #SettingsCard {{
                background: {BG_CARD};
                border: 1px solid {BORDER_HAIRLINE};
                border-radius: 16px;
            }}
        """)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(20, 16, 20, 18)
        cl.setSpacing(12)
        t = QLabel(title)
        t.setFont(app_font(14, QFont.Weight.Bold))
        cl.addWidget(t)
        return card

    def _slider_row(self, label: str, slider: QSlider, val_lbl: QLabel) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        l = QLabel(label)
        l.setFixedWidth(185)
        l.setFont(app_font(11, QFont.Weight.Medium))
        l.setStyleSheet(f"color: {TEXT_SECONDARY};")
        val_lbl.setFixedWidth(56)
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        val_lbl.setFont(app_font(11, QFont.Weight.Bold))
        row.addWidget(l)
        row.addWidget(slider, 1)
        row.addWidget(val_lbl)
        return row

    # =======================================================================
    # Navigation (Refined macOS Apple Music Sidebar Active Style + Fade!)
    # =======================================================================

    def _switch_nav(self, key: str, animate: bool = True) -> None:
        for k, btn in self._nav_buttons.items():
            active = k == key
            ico_name = btn.property("icon_name")
            # Authentic macOS Apple Music: soft glass active pill + crimson icon + pure white text!
            btn.setIcon(svg_icon(ico_name, ACCENT if active else "#A4A4B0", 16))
            if active:
                btn.setStyleSheet("""
                    QPushButton {
                        background: rgba(255, 255, 255, 0.11);
                        color: #FFFFFF;
                        border: 1px solid rgba(255, 255, 255, 0.08);
                        border-radius: 10px;
                        text-align: left;
                        padding: 0 12px;
                    }
                """)
            else:
                btn.setStyleSheet("""
                    QPushButton {
                        background: transparent;
                        color: rgba(245, 245, 247, 0.72);
                        border: 1px solid transparent;
                        border-radius: 10px;
                        text-align: left;
                        padding: 0 12px;
                    }
                    QPushButton:hover {
                        background: rgba(255, 255, 255, 0.06);
                        color: #FFFFFF;
                    }
                """)

        target_idx = {"search": 0, "stage": 1, "library": 2, "favorites": 2, "overlay_cfg": 3}.get(key, 0)
        if key == "library":
            self._library_fav_only = False
            self.lib_title_lbl.setText("보관함")
            self.refresh_library_views()
        elif key == "favorites":
            self._library_fav_only = True
            self.lib_title_lbl.setText("즐겨찾기")
            self.refresh_library_views()
        elif key == "overlay_cfg":
            self._sync_overlay_controls_ui()

        if animate:
            self.pages.setCurrentIndexSmooth(target_idx)
        else:
            self.pages.setCurrentIndex(target_idx)

        if key == "search":
            self.main_search_input.setFocus()

    # =======================================================================
    # Search & Song Loading
    # =======================================================================

    def _on_sidebar_search(self) -> None:
        q = self.sb_search_input.text().strip()
        if q:
            self.main_search_input.setText(q)
            self._switch_nav("search")
            self.run_search(q)

    def _trigger_chip_search(self, q: str) -> None:
        self.main_search_input.setText(q)
        self.run_search(q)

    def run_search(self, query: str) -> None:
        q = query.strip()
        if not q:
            return
        self.library.add_recent_query(q)
        self._switch_nav("search")
        self._clear_layout(self.search_body_lay)

        loading = QLabel(f"'{q}' — NAVER VIBE 공식 DB 및 LRCLIB 글로벌 DB 동시 리서칭 중...")
        loading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading.setFont(app_font(13, QFont.Weight.DemiBold))
        loading.setStyleSheet(f"color: {TEXT_SECONDARY}; padding: 64px;")
        self.search_body_lay.addWidget(loading)
        self.search_body_lay.addStretch()

        self._pool.submit(self._search_worker, q)

    def _search_worker(self, query: str) -> None:
        cands = get_research_service().search(query)
        self._search_finished.emit(query, cands)

    def _on_search_results(self, query: str, candidates: List[SearchCandidate]) -> None:
        self._candidates = candidates
        self._clear_layout(self.search_body_lay)

        if not candidates:
            empty = QLabel(f"'{query}'에 대한 검색 결과를 찾지 못했습니다.\n아티스트명과 곡 제목을 함께 입력하거나 영문/원곡명으로 검색해 보세요.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setFont(app_font(13))
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; padding: 60px;")
            self.search_body_lay.addWidget(empty)
            self.search_body_lay.addStretch()
            return

        h_top = QLabel("상위 결과")
        h_top.setFont(app_font(15, QFont.Weight.Bold))
        self.search_body_lay.addWidget(h_top)

        hero = TopResultCard(candidates[0])
        hero.open_clicked.connect(self.load_candidate)
        self.search_body_lay.addWidget(hero)

        if len(candidates) > 1:
            h_more = QLabel(f"출처별 검색 결과 ({len(candidates)}곡)")
            h_more.setFont(app_font(15, QFont.Weight.Bold))
            h_more.setStyleSheet("padding-top: 8px;")
            self.search_body_lay.addWidget(h_more)
            for c in candidates[1:]:
                row = SearchResultRow(c, compact=False)
                row.clicked.connect(self.load_candidate)
                self.search_body_lay.addWidget(row)

        self.search_body_lay.addStretch()

    def load_candidate(self, cand: SearchCandidate) -> None:
        self.show_toast(f"'{cand.title}' 가사 및 한국어 발음 분석 중...")
        need_trans = self.settings.display_mode == "orig_pron_trans"
        self._pool.submit(self._load_song_worker, cand, need_trans)

    def _load_song_worker(self, cand: SearchCandidate, need_trans: bool) -> None:
        song = get_research_service().load_song(cand, include_translation=need_trans)
        self._song_loaded.emit(song)

    def _on_song_loaded(self, song: SongRecord) -> None:
        # Preserve any previously saved YouTube link or sync offset if song exists in library!
        existing = self.library.find_existing(song)
        if existing:
            if existing.youtube_url and not song.youtube_url:
                song.youtube_url = existing.youtube_url
                song.youtube_title = existing.youtube_title
            if existing.sync_offset and not song.sync_offset:
                song.sync_offset = existing.sync_offset
            song.favorite = existing.favorite
        self.display_song(song, switch_to_stage=True)
        self.show_toast(f"'{song.title}' 발음 가사 준비 완료 ({len(song.lines)}줄)")

    def display_song(self, song: SongRecord, switch_to_stage: bool = True) -> None:
        self._current_song = song
        self.audio.set_song(song, autoplay_if_linked=False)

        self.lcd.set_track(song.title, f"{song.artist} · {song.credibility_label or song.source or '보관함'}")
        self.lcd.set_progress(0.0)
        self.lcd.set_youtube_active(bool(song.youtube_url))

        self.stage_title.setText(song.title)
        sub = song.artist + (f" — {song.album}" if song.album else "")
        self.stage_artist.setText(sub)

        self._rebuild_stage_badges()

        self.stage_duration_lbl.setText(format_duration(self.audio.duration_sec))
        self.stage_elapsed_lbl.setText("0:00")
        self.stage_scrubber.setValue(0)

        self.yt_url_input.setText(song.youtube_url)
        self.btn_yt_unlink.setVisible(bool(song.youtube_url))
        if not song.youtube_url:
            self.yt_status_lbl.setText("링크를 넣거나 [자동 매칭]을 누르면 실제 음악이 함께 재생됩니다")
            self.yt_status_lbl.setStyleSheet("color: rgba(255,255,255,0.52);")

        src = song.cover_local_path or song.cover_url
        if src:
            get_image_loader().load(src, self._on_stage_cover_loaded)
        else:
            self.stage_cover.set_artwork(QPixmap())
            self.lcd.set_cover(QPixmap())
            self.ambient_stage.set_palette_colors(DEFAULT_AMBIENT_PALETTE)

        self.stage_lyrics.set_lines(
            song.lines,
            font_size=self.settings.studio_font_size,
            display_mode=self.settings.display_mode,
        )
        self._refresh_save_btn_state()
        self.overlay.set_song(song)

        if switch_to_stage:
            self._switch_nav("stage")

    def _rebuild_stage_badges(self) -> None:
        self._clear_layout(self.stage_badges_row)
        song = self._current_song
        if not song:
            self.stage_badges_row.addStretch()
            return
        short_src = "VIBE 공식 DB" if song.source == "NAVER VIBE" else "LRCLIB 싱크 DB" if song.source == "LRCLIB" else (song.source or "보관함")
        self.stage_badges_row.addWidget(make_badge(short_src, accent=True))
        lang_map = {"JP": "일본어 발음", "EN": "영어 발음", "ZH": "중국어 발음", "KR": "한국어", "MIXED": "다국어 발음"}
        self.stage_badges_row.addWidget(make_badge(lang_map.get(song.language, song.language)))
        if song.youtube_url:
            self.stage_badges_row.addWidget(make_badge("YT 음원", accent=True))
        elif song.has_sync:
            self.stage_badges_row.addWidget(make_badge("싱크"))
        self.stage_badges_row.addStretch()

    def _on_stage_cover_loaded(self, pm: QPixmap) -> None:
        if not pm.isNull():
            self.stage_cover.set_artwork(pm)
            self.lcd.set_cover(pm)
            self.ambient_stage.set_palette_colors(extract_album_palette(pm))

    def _on_overlay_song_selected(self, song: SongRecord) -> None:
        self.display_song(song, switch_to_stage=False)

    # =======================================================================
    # Unified AudioSyncController Callbacks & YouTube Linking
    # =======================================================================

    def _on_audio_playing(self, playing: bool) -> None:
        self.stage_play_btn.setIcon(svg_icon("pause" if playing else "play", "#141418", 18))
        self.tb_play_btn.setIcon(svg_icon("pause" if playing else "play", ACCENT if playing else "#CFCFD8", 14))
        self.lcd.set_playing(playing)
        self.stage_cover.set_playing(playing)
        self.ambient_stage.set_playing(playing)

    def _on_audio_position(self, elapsed: float, duration: float) -> None:
        self.stage_elapsed_lbl.setText(format_duration(elapsed))
        self.stage_duration_lbl.setText(format_duration(duration))
        ratio = min(1.0, elapsed / max(1.0, duration))
        self.lcd.set_progress(ratio)
        if not self._scrubbing:
            self.stage_scrubber.blockSignals(True)
            self.stage_scrubber.setValue(int(ratio * 1000))
            self.stage_scrubber.blockSignals(False)

    def _on_audio_active_line(self, idx: int) -> None:
        if idx >= 0:
            self.stage_lyrics.set_active_index(idx, focus_dim=True, smooth_scroll=True)
        else:
            self.stage_lyrics.clear_focus()

    def _on_unsynced_step(self, step: int) -> None:
        sb = self.stage_lyrics.verticalScrollBar()
        if sb.value() < sb.maximum():
            sb.setValue(sb.value() + step)

    def _on_scrub_moved(self, val: int) -> None:
        sec = (val / 1000.0) * self.audio.duration_sec
        self.stage_elapsed_lbl.setText(format_duration(sec))

    def _on_scrub_released(self) -> None:
        self._scrubbing = False
        sec = (self.stage_scrubber.value() / 1000.0) * self.audio.duration_sec
        self.audio.seek_seconds(sec)

    def _nudge_sync(self, delta: float) -> None:
        self.audio.nudge_sync(delta)
        if self._current_song and self.library.is_saved(self._current_song):
            self.library.save_song(self._current_song)
        self.show_toast(f"가사 싱크 오프셋: {self.audio.sync_offset:+.1f}초")

    def _on_stage_line_clicked(self, index: int) -> None:
        self.audio.seek_to_line(index)

    def _on_stage_line_context(self, index: int, global_pos: QPoint) -> None:
        if not self._current_song or index < 0 or index >= len(self._current_song.lines):
            return
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background: #222228; color: #F5F5F7; border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 6px; }
            QMenu::item { padding: 7px 16px; border-radius: 6px; }
            QMenu::item:selected { background: #FA2D48; color: #FFFFFF; }
            QMenu::separator { height: 1px; background: rgba(255,255,255,0.10); margin: 4px 8px; }
        """)
        a_snap = menu.addAction("지금 재생 위치에 이 줄 싱크 맞추기")
        a_jump = menu.addAction("이 줄 위치로 이동")
        menu.addSeparator()
        a_reset_sync = menu.addAction(f"싱크 오프셋 초기화 (현재 {self.audio.sync_offset:+.1f}s)")
        chosen = menu.exec(global_pos)
        if chosen == a_snap:
            off = self.audio.snap_sync_to_line(index)
            if off is not None:
                if self.library.is_saved(self._current_song):
                    self.library.save_song(self._current_song)
                self.show_toast(f"싱크 자동 보정 완료 ({off:+.2f}초) — 전체 가사가 맞춰졌습니다")
            else:
                self.show_toast("타임스탬프가 없는 가사 줄입니다")
        elif chosen == a_jump:
            self.audio.seek_to_line(index)
        elif chosen == a_reset_sync:
            self.audio.nudge_sync(-self.audio.sync_offset)
            if self.library.is_saved(self._current_song):
                self.library.save_song(self._current_song)
            self.show_toast("싱크 오프셋을 0.0초로 초기화했습니다")

    def _on_sync_offset_changed(self, offset: float) -> None:
        base = "YouTube 오디오" if self.audio.has_audio else "타이머 모드"
        if abs(offset) >= 0.05:
            self.stage_audio_state_lbl.setText(f"{base} ({offset:+.1f}s)")
        else:
            self.stage_audio_state_lbl.setText(base)

    def _on_yt_candidates_changed(self, cands: list) -> None:
        if cands:
            self.btn_yt_pick.setText(f"다른 영상 ({len(cands)})")
            if getattr(self, "_pending_open_yt_menu", False):
                self._pending_open_yt_menu = False
                self._show_yt_candidate_menu()
        else:
            self.btn_yt_pick.setText("다른 영상")

    def _show_yt_candidate_menu(self) -> None:
        if not self._current_song:
            return
        cands = self.audio.youtube_candidates
        if not cands:
            self._pending_open_yt_menu = True
            self.show_toast("유튜브 후보 목록을 검색 중입니다...")
            self.audio.fetch_youtube_candidates_only()
            return
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background: #202026; color: #F5F5F7; border: 1px solid rgba(255,255,255,0.16); border-radius: 12px; padding: 6px; }
            QMenu::item { padding: 8px 14px; border-radius: 7px; }
            QMenu::item:selected { background: #FA2D48; color: #FFFFFF; }
        """)
        cur_url = self._current_song.youtube_url
        action_map = {}
        for c in cands:
            mark = "✓ " if c.url == cur_url else "   "
            tag = f" · {c.match_note}" if c.match_note else ""
            short_t = c.title[:34] + ("…" if len(c.title) > 34 else "")
            short_ch = c.channel[:18] + ("…" if len(c.channel) > 18 else "")
            act = menu.addAction(f"{mark}{short_t}  [{c.duration_text}{tag}]  ({short_ch})")
            action_map[act] = c
        chosen = menu.exec(self.btn_yt_pick.mapToGlobal(QPoint(0, self.btn_yt_pick.height() + 4)))
        if chosen in action_map:
            self.audio.select_youtube_candidate(action_map[chosen], autoplay=True)

    def _on_vol_slider_changed(self, val: int) -> None:
        self.audio.set_volume(val)
        self.settings.audio_volume = val
        self.settings.audio_muted = self.audio.muted
        self.library.save_settings()

    def _update_volume_ui(self, pct: int, muted: bool) -> None:
        display_val = 0 if muted else pct
        for slider in (self.tb_vol_slider, self.stage_vol_slider):
            slider.blockSignals(True)
            slider.setValue(display_val)
            slider.blockSignals(False)
        lbl = "음소거" if muted else f"{pct}%"
        self.tb_vol_pct.setText(lbl)
        self.stage_vol_lbl.setText(lbl)
        ico = "volume_mute" if (muted or pct == 0) else ("volume_low" if pct < 45 else "volume_high")
        color = ACCENT if muted else "#CFCFD8"
        self.tb_mute_btn.setIcon(svg_icon(ico, color, 14))
        self.stage_mute_btn.setIcon(svg_icon(ico, color, 14))
        self.settings.audio_volume = pct
        self.settings.audio_muted = muted

    # ---- YouTube Controls ----

    def _on_link_yt_url(self) -> None:
        if not self._current_song:
            return
        raw = self.yt_url_input.text().strip()
        if not raw:
            self.show_toast("유튜브 URL을 입력하거나 [자동 매칭]을 눌러주세요")
            return
        self.audio.link_youtube_url(raw, autoplay=True)

    def _on_auto_match_yt(self) -> None:
        if not self._current_song:
            return
        self.audio.auto_match_youtube(autoplay=True)

    def _on_unlink_yt(self) -> None:
        self.audio.unlink_youtube()
        self.yt_url_input.clear()
        self.btn_yt_unlink.hide()
        self.lcd.set_youtube_active(False)
        self._rebuild_stage_badges()
        if self._current_song and self.library.is_saved(self._current_song):
            self.library.save_song(self._current_song)
        self.show_toast("유튜브 오디오 연동을 해제했습니다")

    def _on_youtube_status(self, state: str, msg: str) -> None:
        sf = app_font(9)
        self.yt_status_lbl.setText(QFontMetrics(sf).elidedText(msg, Qt.TextElideMode.ElideRight, 296))
        self.yt_status_lbl.setToolTip(msg)
        if state == "ready":
            self.yt_status_lbl.setStyleSheet("color: #6EE7B7;")
            self.stage_audio_state_lbl.setText("YouTube 오디오")
            self.stage_audio_state_lbl.setStyleSheet("color: #6EE7B7;")
            self.btn_yt_unlink.show()
            self.lcd.set_youtube_active(True)
        elif state == "loading":
            self.yt_status_lbl.setStyleSheet("color: #FCD34D;")
            self.stage_audio_state_lbl.setText("유튜브 연결 중...")
            self.stage_audio_state_lbl.setStyleSheet("color: #FCD34D;")
        elif state == "error":
            self.yt_status_lbl.setStyleSheet("color: #FF8095;")
            self.stage_audio_state_lbl.setText("타이머 모드")
            self.stage_audio_state_lbl.setStyleSheet("color: rgba(255,255,255,0.52);")
            self.show_toast(msg)
        else:
            self.yt_status_lbl.setStyleSheet("color: rgba(255,255,255,0.52);")
            self.stage_audio_state_lbl.setText("타이머 모드")
            self.stage_audio_state_lbl.setStyleSheet("color: rgba(255,255,255,0.52);")
            self.lcd.set_youtube_active(False)

    def _on_youtube_linked(self, canon_url: str, yt_title: str) -> None:
        self.yt_url_input.setText(canon_url)
        self.btn_yt_unlink.show()
        self._rebuild_stage_badges()
        if self._current_song and self.library.is_saved(self._current_song):
            self.library.save_song(self._current_song)
            self.refresh_library_views()
        self.show_toast(f"YouTube 연동 완료: {yt_title[:36]}")

    # =======================================================================
    # Stage Actions: Save, Translate, Edit, More Menu (Copy/Export)
    # =======================================================================

    def _save_song_to_library(self, song: SongRecord) -> None:
        self.library.save_song(song)
        self._refresh_save_btn_state()
        self.refresh_library_views()
        self.show_toast(f"'{song.title}' 로컬 보관함에 저장됨 (유튜브 링크 포함)")

    def _on_stage_save_clicked(self) -> None:
        if not self._current_song:
            return
        self._save_song_to_library(self._current_song)
        self.overlay._update_save_icon()

    def _refresh_save_btn_state(self) -> None:
        saved = bool(self._current_song and self.library.is_saved(self._current_song))
        self.btn_save_lib.setText(" 저장됨" if saved else " 저장")
        self.btn_save_lib.setIcon(svg_icon("check" if saved else "heart", "#FFFFFF", 14))

    def _send_current_to_overlay(self) -> None:
        if self._current_song:
            self.overlay.set_song(self._current_song)
        if not self.overlay.isVisible():
            self.overlay.show_smooth()
        else:
            self.overlay.raise_()
        self._sync_overlay_controls_ui()
        self.show_toast("게임 오버레이에 현재 곡을 표시했습니다 (Alt+K 클릭 통과)")

    def _request_translation(self) -> None:
        if not self._current_song:
            return
        self.stage_mode_bar.set_current("orig_pron_trans", emit=True)

    def _on_stage_display_mode_changed(self, mode: str) -> None:
        self.settings.display_mode = mode
        self.library.save_settings()
        self.stage_lyrics.set_display_mode(mode)
        self.overlay.sync_display_from_settings()
        if mode == "orig_pron_trans" and self._current_song and not any(l.translation for l in self._current_song.lines):
            self.show_toast("한국어 해석 번역 불러오는 중...")
            self._pool.submit(self._translate_worker, self._current_song)

    def _translate_worker(self, song: SongRecord) -> None:
        get_research_service().fetch_translation_for_song(song)
        self._translation_loaded.emit(song)

    def _on_translation_ready(self, song: SongRecord) -> None:
        if self._current_song is song:
            self.stage_lyrics.refresh_lines(song.lines)
            if self.library.is_saved(song):
                self.library.save_song(song)
        if self.overlay._song is song:
            self.overlay.lyrics_view.refresh_lines(song.lines)
        self.show_toast("한국어 해석 번역이 반영되었습니다")

    def _adjust_studio_font(self, delta: int) -> None:
        self.settings.studio_font_size = max(13, min(30, self.settings.studio_font_size + delta))
        self.library.save_settings()
        self.stage_lyrics.set_font_size(self.settings.studio_font_size)

    def _open_editor(self) -> None:
        if not self._current_song:
            return
        old_yt = self._current_song.youtube_url
        dlg = LyricEditorDialog(self._current_song, self)
        if dlg.exec():
            self.library.save_song(self._current_song)
            self.display_song(self._current_song, switch_to_stage=True)
            if self._current_song.youtube_url and self._current_song.youtube_url != old_yt:
                self.audio.link_youtube_url(self._current_song.youtube_url, autoplay=False)
            self._refresh_save_btn_state()
            self.refresh_library_views()
            self.show_toast("수정된 가사·발음·링크를 보관함에 저장했습니다")

    def _show_more_menu(self) -> None:
        if not self._current_song:
            return
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background: #222228; color: #F5F5F7; border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 6px; }
            QMenu::item { padding: 7px 18px; border-radius: 6px; }
            QMenu::item:selected { background: #FA2D48; color: #FFFFFF; }
            QMenu::separator { height: 1px; background: rgba(255,255,255,0.10); margin: 4px 8px; }
        """)
        a_copy = menu.addAction("발음 가사 클립보드 복사")
        menu.addSeparator()
        a_txt = menu.addAction("텍스트 파일로 내보내기 (.txt)")
        a_lrc = menu.addAction("싱크 가사 파일로 내보내기 (.lrc)")
        a_json = menu.addAction("JSON 데이터로 내보내기 (.json)")
        chosen = menu.exec(self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height() + 4)))
        if not chosen:
            return
        if chosen == a_copy:
            self._copy_current_lyrics()
            return
        fmt = "txt" if chosen == a_txt else "lrc" if chosen == a_lrc else "json"
        safe_name = "".join(c for c in f"{self._current_song.artist} - {self._current_song.title}" if c not in r'\/:*?"<>|').strip()
        path, _ = QFileDialog.getSaveFileName(self, "가사 내보내기", f"{safe_name}.{fmt}", f"*.{fmt}")
        if path:
            self.library.export_song_text(self._current_song, Path(path), fmt=fmt)
            self.show_toast(f"'{Path(path).name}' 파일로 내보냈습니다")

    def _copy_current_lyrics(self) -> None:
        if not self._current_song:
            return
        parts = [f"{self._current_song.title} — {self._current_song.artist}", ""]
        for l in self._current_song.lines:
            if not l.text:
                parts.append("")
                continue
            parts.append(l.text)
            if l.pronunciation and l.pronunciation != l.text:
                parts.append(l.pronunciation)
            if l.translation and self.settings.display_mode == "orig_pron_trans":
                parts.append(f"({l.translation})")
        QApplication.clipboard().setText("\n".join(parts))
        self.show_toast("원문 + 한국어 발음 가사를 클립보드에 복사했습니다")

    # =======================================================================
    # Library Grid & Backup
    # =======================================================================

    def _on_lib_lang_changed(self, lang: str) -> None:
        self._library_lang = lang
        self.refresh_library_views()

    def refresh_library_views(self) -> None:
        all_cnt = len(self.library.all_songs())
        if "library" in self._nav_buttons:
            self._nav_buttons["library"].setText(f"   모든 저장 곡  ({all_cnt})" if all_cnt else "   모든 저장 곡")

        q = self.lib_filter_input.text() if hasattr(self, "lib_filter_input") else ""
        songs = self.library.search_local(query=q, favorites_only=self._library_fav_only, lang=self._library_lang)

        self._clear_layout(self.lib_grid_vbox)
        if not songs:
            empty = QLabel(
                "아직 저장된 곡이 없습니다.\n'가사 검색' 탭에서 노래를 찾고 [보관함 저장]을 누르면\n"
                f"{self.library.library_path} 에 깔끔하게 보관됩니다."
            )
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setFont(app_font(12))
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; padding: 72px; line-height: 1.6;")
            self.lib_grid_vbox.addWidget(empty)
            self.lib_grid_vbox.addStretch()
            return

        grid_w = QWidget()
        grid = QGridLayout(grid_w)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        cols = 4
        for idx, s in enumerate(songs):
            card = LibraryAlbumCard(s)
            card.open_song.connect(lambda song_obj: self.display_song(song_obj, switch_to_stage=True))
            card.toggle_fav.connect(self._on_lib_toggle_fav)
            card.delete_song.connect(self._on_lib_delete)
            grid.addWidget(card, idx // cols, idx % cols, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(cols, 1)
        self.lib_grid_vbox.addWidget(grid_w)
        self.lib_grid_vbox.addStretch()

    def _on_lib_toggle_fav(self, song_id: str) -> None:
        self.library.toggle_favorite(song_id)
        self.refresh_library_views()

    def _on_lib_delete(self, song_id: str) -> None:
        self.library.delete_song(song_id)
        self._refresh_save_btn_state()
        self.refresh_library_views()
        self.show_toast("보관함에서 삭제했습니다")

    def _export_library(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "라이브러리 JSON 백업", "lyra_library_backup.json", "JSON Files (*.json)")
        if path:
            cnt = self.library.export_library_json(Path(path))
            self.show_toast(f"{cnt}곡을 '{Path(path).name}'에 백업했습니다")

    def _import_library(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "라이브러리 JSON 가져오기", "", "JSON Files (*.json)")
        if path:
            try:
                cnt = self.library.import_library_json(Path(path))
                self.refresh_library_views()
                self.show_toast(f"{cnt}곡을 보관함으로 가져왔습니다")
            except Exception as exc:
                self.show_toast(f"가져오기 실패: {exc}")

    # =======================================================================
    # Overlay Settings Sync & Animated Toast & Window Plumbing
    # =======================================================================

    def toggle_overlay(self) -> None:
        if self._current_song and self.overlay._song is None:
            self.overlay.set_song(self._current_song)
        self.overlay.toggle_visibility()
        self._sync_overlay_controls_ui()

    def _sync_overlay_controls_ui(self) -> None:
        vis = self.overlay.isVisible()
        self.sb_hud_status.setText("표시 중" if vis else "대기 중")
        self.sb_hud_status.setStyleSheet(f"color: {'#4ADE80' if vis else TEXT_TERTIARY};")
        self.sb_overlay_btn.setText("  오버레이 숨기기" if vis else "  오버레이 띄우기")

        self.cfg_opacity_slider.blockSignals(True)
        self.cfg_opacity_slider.setValue(int(self.settings.overlay_opacity * 100))
        self.cfg_opacity_slider.blockSignals(False)
        self.cfg_opacity_val.setText(f"{int(self.settings.overlay_opacity * 100)}%")

        self.cfg_font_slider.blockSignals(True)
        self.cfg_font_slider.setValue(self.settings.overlay_font_size)
        self.cfg_font_slider.blockSignals(False)
        self.cfg_font_val.setText(f"{self.settings.overlay_font_size} pt")

    def _on_cfg_opacity(self, val: int) -> None:
        self.cfg_opacity_val.setText(f"{val}%")
        self.overlay.set_opacity_value(val / 100.0)
        self.library.save_settings()

    def _on_cfg_font(self, val: int) -> None:
        self.cfg_font_val.setText(f"{val} pt")
        self.settings.overlay_font_size = val
        self.library.save_settings()
        self.overlay.sync_display_from_settings()

    def _on_cfg_speed(self, val: int) -> None:
        self.cfg_speed_val.setText(f"{val} px/s")
        self.settings.overlay_auto_scroll_speed = float(val)
        self.audio.set_auto_scroll_speed(float(val))
        self.library.save_settings()

    def show_toast(self, message: str, duration_ms: int = 2400) -> None:
        self.toast_lbl.setText(message)
        self.toast_lbl.adjustSize()
        tw = self.toast_lbl.width() + 14
        th = self.toast_lbl.height()
        end_pos = QPoint((self.width() - tw) // 2, self.height() - th - 26)
        start_pos = QPoint(end_pos.x(), end_pos.y() + 14)
        self.toast_lbl.resize(tw, th)
        self.toast_lbl.move(start_pos)
        self.toast_lbl.raise_()
        self.toast_lbl.show()

        self._toast_hiding = False
        self._toast_opacity_anim.stop()
        self._toast_pos_anim.stop()

        self._toast_opacity_anim.setDuration(200)
        self._toast_opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._toast_opacity_anim.setStartValue(0.0)
        self._toast_opacity_anim.setEndValue(1.0)
        self._toast_opacity_anim.start()

        self._toast_pos_anim.setDuration(240)
        self._toast_pos_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._toast_pos_anim.setStartValue(start_pos)
        self._toast_pos_anim.setEndValue(end_pos)
        self._toast_pos_anim.start()

        self._toast_timer.start(duration_ms)

    def _fade_out_toast(self) -> None:
        self._toast_hiding = True
        self._toast_opacity_anim.stop()
        self._toast_opacity_anim.setDuration(220)
        self._toast_opacity_anim.setStartValue(self._toast_eff.opacity())
        self._toast_opacity_anim.setEndValue(0.0)
        self._toast_opacity_anim.start()

    def _on_toast_anim_finished(self) -> None:
        if self._toast_hiding:
            self._toast_hiding = False
            self.toast_lbl.hide()

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    @staticmethod
    def _clear_layout(lay) -> None:
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_rounded_corners(int(self.winId()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._size_grip.move(self.width() - 16, self.height() - 16)
        if self.toast_lbl.isVisible():
            self.toast_lbl.move((self.width() - self.toast_lbl.width()) // 2, self.height() - self.toast_lbl.height() - 26)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 60:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.position().y() <= 60:
            self._toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self.isMaximized():
                self.showNormal()
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        if self.settings.minimize_to_tray and getattr(self, "_allow_tray_hide", True):
            event.ignore()
            self.hide()
            return
        self.audio.stop_and_reset()
        self.overlay.close()
        event.accept()
