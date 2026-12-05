"""Apple Music-inspired animated custom UI widgets for Lyra Studio & Game Overlay HUD."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import LyricLine, SearchCandidate, SongRecord
from ..theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_PRESSED,
    ACCENT_SOFT,
    BG_CARD,
    BG_CARD_HOVER,
    BORDER_STRONG,
    DEFAULT_AMBIENT_PALETTE,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    TEXT_TERTIARY,
    app_font,
    rounded_pixmap,
    svg_icon,
)


# ---------------------------------------------------------------------------
# Async Album Cover Loader with In-Memory Cache
# ---------------------------------------------------------------------------

class ImageLoader(QObject):
    """Loads remote/local album artwork asynchronously and notifies callbacks on UI thread."""

    loaded = Signal(str, QPixmap)

    def __init__(self) -> None:
        super().__init__()
        self._pool = ThreadPoolExecutor(max_workers=4)
        self._cache: Dict[str, QPixmap] = {}
        self._inflight = set()
        self.loaded.connect(self._dispatch)
        self._callbacks: Dict[str, List[Callable[[QPixmap], None]]] = {}

    def load(self, url_or_path: str, callback: Callable[[QPixmap], None]) -> None:
        if not url_or_path:
            callback(QPixmap())
            return
        if url_or_path in self._cache:
            callback(self._cache[url_or_path])
            return

        p = Path(url_or_path)
        if not url_or_path.startswith("http") and p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                self._cache[url_or_path] = pm
                callback(pm)
                return

        self._callbacks.setdefault(url_or_path, []).append(callback)
        if url_or_path in self._inflight:
            return
        self._inflight.add(url_or_path)
        self._pool.submit(self._fetch_worker, url_or_path)

    def _fetch_worker(self, url: str) -> None:
        pm = QPixmap()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            pm.loadFromData(data)
        except Exception:
            pass
        self.loaded.emit(url, pm)

    def _dispatch(self, url: str, pm: QPixmap) -> None:
        self._inflight.discard(url)
        if not pm.isNull():
            self._cache[url] = pm
        cbs = self._callbacks.pop(url, [])
        for cb in cbs:
            try:
                cb(pm)
            except RuntimeError:
                pass


_IMG_LOADER: Optional[ImageLoader] = None


def get_image_loader() -> ImageLoader:
    global _IMG_LOADER
    if _IMG_LOADER is None:
        _IMG_LOADER = ImageLoader()
    return _IMG_LOADER


def format_duration(sec: float) -> str:
    if not sec or sec <= 0:
        return "0:00"
    total = int(round(sec))
    return f"{total // 60}:{total % 60:02d}"


# ---------------------------------------------------------------------------
# Apple Music Living Fluid Mesh Backdrop (Breathing Orbital Gradients!)
# ---------------------------------------------------------------------------

def _lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


class AppleAmbientStage(QWidget):
    """Apple Music Live Lyrics animated fluid multi-orb gradient backdrop."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._cur = list(DEFAULT_AMBIENT_PALETTE)
        self._start = list(DEFAULT_AMBIENT_PALETTE)
        self._target = list(DEFAULT_AMBIENT_PALETTE)
        self._phase = 0.0
        self._playing = False

        self._color_anim = QVariantAnimation(self)
        self._color_anim.setDuration(680)
        self._color_anim.setStartValue(0.0)
        self._color_anim.setEndValue(1.0)
        self._color_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._color_anim.valueChanged.connect(self._on_color_anim)

        # Gentle 25fps living liquid drift when visible (speeds up subtly during playback)
        self._drift_timer = QTimer(self)
        self._drift_timer.setInterval(40)
        self._drift_timer.timeout.connect(self._on_drift)

    def set_palette_colors(self, colors: Tuple[QColor, QColor, QColor]) -> None:
        self._start = list(self._cur)
        self._target = list(colors)
        self._color_anim.stop()
        self._color_anim.start()

    def set_playing(self, playing: bool) -> None:
        self._playing = playing
        self._sync_timer()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._drift_timer.stop()

    def _sync_timer(self) -> None:
        if self.isVisible():
            if not self._drift_timer.isActive():
                self._drift_timer.start()
        else:
            self._drift_timer.stop()

    def _on_drift(self) -> None:
        step = 0.022 if self._playing else 0.008
        self._phase = (self._phase + step) % (math.tau * 10.0)
        self.update()

    def _on_color_anim(self, val: float) -> None:
        self._cur = [_lerp_color(self._start[i], self._target[i], float(val)) for i in range(3)]
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p = self._phase

        # Deep obsidian-tinted base
        base = QLinearGradient(0, 0, w, h)
        base.setColorAt(0.0, self._cur[2].darker(185))
        base.setColorAt(1.0, QColor(12, 12, 16))
        painter.fillRect(0, 0, w, h, base)

        # Orb 1: Primary lush drift around album stage
        x1 = w * (0.22 + 0.08 * math.sin(p * 0.7))
        y1 = h * (0.28 + 0.09 * math.cos(p * 0.55))
        g1 = QRadialGradient(QPointF(x1, y1), max(w, h) * 0.70)
        c1 = QColor(self._cur[0])
        c1.setAlpha(215)
        g1.setColorAt(0.0, c1)
        c1_mid = QColor(self._cur[0])
        c1_mid.setAlpha(95)
        g1.setColorAt(0.50, c1_mid)
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(0, 0, w, h, g1)

        # Orb 2: Secondary harmonic drift behind lyrics
        x2 = w * (0.78 + 0.09 * math.cos(p * 0.6))
        y2 = h * (0.68 + 0.10 * math.sin(p * 0.45))
        g2 = QRadialGradient(QPointF(x2, y2), max(w, h) * 0.72)
        c2 = QColor(self._cur[1])
        c2.setAlpha(190)
        g2.setColorAt(0.0, c2)
        c2_mid = QColor(self._cur[1])
        c2_mid.setAlpha(72)
        g2.setColorAt(0.54, c2_mid)
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(0, 0, w, h, g2)

        # Orb 3: Soft breathing highlight orb across top-right
        x3 = w * (0.58 + 0.12 * math.sin(p * 0.35 + 1.4))
        y3 = h * (0.20 + 0.07 * math.cos(p * 0.50 + 0.8))
        g3 = QRadialGradient(QPointF(x3, y3), max(w, h) * 0.48)
        c3 = QColor(self._cur[0].lighter(120))
        c3.setAlpha(82 if self._playing else 55)
        g3.setColorAt(0.0, c3)
        g3.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(0, 0, w, h, g3)

        # Subtle dark legibility veil so white Apple Music lyrics pop effortlessly
        painter.fillRect(0, 0, w, h, QColor(8, 8, 12, 74))
        painter.end()


# ---------------------------------------------------------------------------
# Apple Music Animated 3-Bar Mini Audio Equalizer
# ---------------------------------------------------------------------------

class MiniEqualizerWidget(QWidget):
    """Three minimalist rounded audio bars dancing smoothly during music playback."""

    def __init__(self, color: str = ACCENT, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self._playing = False
        self._t = 0.0
        self.setFixedSize(16, 14)

        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)

    def set_playing(self, playing: bool) -> None:
        self._playing = playing
        if playing:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._t += 0.28
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color if self._playing else QColor(255, 255, 255, 70))

        bar_w = 3.0
        gap = 2.5
        max_h = self.height() - 2.0
        phases = (0.0, 2.1, 4.0)
        speeds = (1.0, 1.35, 0.85)
        for i in range(3):
            if self._playing:
                norm = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(self._t * speeds[i] + phases[i]))
            else:
                norm = 0.22
            bh = max(3.0, max_h * norm)
            x = 1.0 + i * (bar_w + gap)
            y = self.height() - bh - 1.0
            painter.drawRoundedRect(QRectF(x, y, bar_w, bh), 1.5, 1.5)
        painter.end()


# ---------------------------------------------------------------------------
# Apple Music Animated Scale-Up Floating Album Cover
# ---------------------------------------------------------------------------

class AnimatedAlbumArt(QWidget):
    """Apple Music signature cover art: gently scales from 93% (paused) to 100% (playing)."""

    def __init__(self, max_size: int = 248, radius: int = 18, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._max_size = max_size
        self._radius = radius
        self._scale = 0.94
        self._pixmap = rounded_pixmap(QPixmap(), max_size, radius)
        self.setFixedSize(max_size + 16, max_size + 16)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(420)
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._anim.valueChanged.connect(self._on_scale)

    def set_artwork(self, raw_pm: QPixmap) -> None:
        self._pixmap = rounded_pixmap(raw_pm, self._max_size, self._radius)
        self.update()

    def set_playing(self, playing: bool) -> None:
        target = 1.0 if playing else 0.935
        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack if playing else QEasingCurve.Type.OutCubic)
        self._anim.setStartValue(self._scale)
        self._anim.setEndValue(target)
        self._anim.start()

    def _on_scale(self, val: float) -> None:
        self._scale = float(val)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        side = self._max_size * self._scale
        x = (self.width() - side) / 2.0
        y = (self.height() - side) / 2.0

        # Soft layered ambient Apple drop shadow underneath cover
        for i, alpha in enumerate((26, 20, 14)):
            pad = 2 + i * 3
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(
                QRectF(x - pad * 0.4, y + 6 + i * 3, side + pad * 0.8, side + pad * 0.4),
                self._radius + 2,
                self._radius + 2,
            )

        painter.drawPixmap(QRectF(x, y, side, side), self._pixmap, QRectF(self._pixmap.rect()))
        painter.end()


# ---------------------------------------------------------------------------
# Apple Music Centered LCD Capsule with Integrated Bottom Hairline Progress
# ---------------------------------------------------------------------------

class AppleLCDCapsule(QFrame):
    """Authentic Apple Music desktop top-center LCD with equalizer, YT badge & hairline progress."""

    clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._progress = 0.0
        self.setFixedSize(446, 40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("AppleLCD")
        self.setStyleSheet("""
            #AppleLCD {
                background: rgba(255, 255, 255, 0.055);
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 11px;
            }
            #AppleLCD:hover {
                background: rgba(255, 255, 255, 0.085);
            }
        """)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 12, 5)
        lay.setSpacing(10)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(30, 30)
        self.cover_lbl.setPixmap(rounded_pixmap(QPixmap(), 30, 6))
        lay.addWidget(self.cover_lbl)

        txt = QVBoxLayout()
        txt.setSpacing(0)
        self.title_lbl = QLabel("Lyra — 가사 & 발음 스튜디오")
        self.title_lbl.setFont(app_font(11, QFont.Weight.DemiBold))
        self.title_lbl.setStyleSheet("color: #F5F5F7; background: transparent;")
        self.sub_lbl = QLabel("곡 검색 · 한국어 발음 · 유튜브 음원 싱크 재생")
        self.sub_lbl.setFont(app_font(9))
        self.sub_lbl.setStyleSheet(f"color: {TEXT_TERTIARY}; background: transparent;")
        txt.addWidget(self.title_lbl)
        txt.addWidget(self.sub_lbl)
        lay.addLayout(txt, 1)

        self.yt_badge = QLabel("YT")
        self.yt_badge.setFont(app_font(8, QFont.Weight.Bold))
        self.yt_badge.setStyleSheet(f"""
            QLabel {{
                background: {ACCENT_SOFT};
                color: #FF758B;
                border: 1px solid rgba(250, 45, 72, 0.40);
                border-radius: 6px;
                padding: 1px 6px;
            }}
        """)
        self.yt_badge.hide()
        lay.addWidget(self.yt_badge)

        self.eq = MiniEqualizerWidget(ACCENT)
        lay.addWidget(self.eq)

    def set_track(self, title: str, subtitle: str) -> None:
        tf = app_font(11, QFont.Weight.DemiBold)
        sf = app_font(9)
        self.title_lbl.setText(QFontMetrics(tf).elidedText(title, Qt.TextElideMode.ElideRight, 310))
        self.sub_lbl.setText(QFontMetrics(sf).elidedText(subtitle, Qt.TextElideMode.ElideRight, 310))

    def set_cover(self, pm: QPixmap) -> None:
        self.cover_lbl.setPixmap(rounded_pixmap(pm, 30, 6))

    def set_progress(self, ratio: float) -> None:
        self._progress = max(0.0, min(1.0, ratio))
        self.update()

    def set_playing(self, playing: bool) -> None:
        self.eq.set_playing(playing)

    def set_youtube_active(self, active: bool) -> None:
        self.yt_badge.setVisible(active)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._progress > 0.002:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 10, 10)
            painter.setClipPath(path)
            bar_w = (self.width() - 2) * self._progress
            painter.fillRect(QRectF(1, self.height() - 3.0, bar_w, 2.5), QColor(ACCENT))
            painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


# ---------------------------------------------------------------------------
# Silky Cross-Fade Stacked Widget (Apple Page Transitions)
# ---------------------------------------------------------------------------

class FadeStackedWidget(QStackedWidget):
    """QStackedWidget with silky Apple-style 210ms OutCubic opacity fade transitions."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fade_anim: Optional[QPropertyAnimation] = None

    def setCurrentIndexSmooth(self, index: int) -> None:
        if index == self.currentIndex():
            return
        super().setCurrentIndex(index)
        w = self.currentWidget()
        if w is None:
            return
        eff = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", self)
        anim.setDuration(210)
        anim.setStartValue(0.25)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _cleanup() -> None:
            # Remove QGraphicsOpacityEffect once done so nested QPainter / children render at full crispness
            if w.graphicsEffect() is eff:
                w.setGraphicsEffect(None)

        anim.finished.connect(_cleanup)
        self._fade_anim = anim
        anim.start()


# ---------------------------------------------------------------------------
# Apple-Style Segmented Pill Control
# ---------------------------------------------------------------------------

class SegmentedPillBar(QFrame):
    """Sleek Apple Music-style translucent pill segmented selector."""

    changed = Signal(str)

    def __init__(self, options: List[Tuple[str, str]], initial: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._buttons: Dict[str, QPushButton] = {}
        self._current = initial or (options[0][0] if options else "")
        self.setObjectName("SegmentedPillBar")
        self.setStyleSheet("""
            #SegmentedPillBar {
                background: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 16px;
            }
        """)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        for key, label in options:
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(26)
            btn.setFont(app_font(11, QFont.Weight.DemiBold))
            btn.clicked.connect(lambda checked=False, k=key: self.set_current(k, emit=True))
            self._buttons[key] = btn
            lay.addWidget(btn)

        self._refresh_styles()

    def set_current(self, key: str, emit: bool = False) -> None:
        if key not in self._buttons:
            return
        changed = self._current != key
        self._current = key
        self._refresh_styles()
        if emit and changed:
            self.changed.emit(key)

    def current_key(self) -> str:
        return self._current

    def _refresh_styles(self) -> None:
        for k, btn in self._buttons.items():
            if k == self._current:
                btn.setStyleSheet("""
                    QPushButton {
                        background: rgba(255, 255, 255, 0.22);
                        color: #FFFFFF;
                        border: none;
                        border-radius: 13px;
                        padding: 0 12px;
                    }
                """)
            else:
                btn.setStyleSheet("""
                    QPushButton {
                        background: transparent;
                        color: rgba(255, 255, 255, 0.62);
                        border: none;
                        border-radius: 13px;
                        padding: 0 12px;
                    }
                    QPushButton:hover {
                        color: #FFFFFF;
                        background: rgba(255, 255, 255, 0.07);
                    }
                """)


# ---------------------------------------------------------------------------
# Credibility / Language Small Pill Badge
# ---------------------------------------------------------------------------

def make_badge(text: str, accent: bool = False, soft_bg: Optional[str] = None) -> QLabel:
    lbl = QLabel(text)
    lbl.setFont(app_font(10, QFont.Weight.DemiBold))
    if accent:
        bg = soft_bg or ACCENT_SOFT
        fg = "#FF6E84"
        border = "rgba(250, 45, 72, 0.34)"
    else:
        bg = soft_bg or "rgba(255, 255, 255, 0.09)"
        fg = "rgba(245, 245, 247, 0.80)"
        border = "rgba(255, 255, 255, 0.10)"
    lbl.setStyleSheet(f"""
        QLabel {{
            background: {bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 9px;
            padding: 2px 8px;
        }}
    """)
    lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return lbl


# ---------------------------------------------------------------------------
# Apple Music "상위 결과" Top Hero Result Card
# ---------------------------------------------------------------------------

class TopResultCard(QFrame):
    """Hero top search match card styled after Apple Music Search Top Result."""

    open_clicked = Signal(object)

    def __init__(self, candidate: SearchCandidate, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.candidate = candidate
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("TopResultCard")
        self.setStyleSheet(f"""
            #TopResultCard {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 rgba(250, 45, 72, 0.13),
                    stop:0.55 {BG_CARD},
                    stop:1 #1A1A20);
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 16px;
            }}
            #TopResultCard:hover {{
                border: 1px solid rgba(250, 45, 72, 0.44);
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 rgba(250, 45, 72, 0.20),
                    stop:0.55 {BG_CARD_HOVER},
                    stop:1 #212129);
            }}
        """)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 16, 20, 16)
        lay.setSpacing(18)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(92, 92)
        self.cover_lbl.setPixmap(rounded_pixmap(QPixmap(), 92, 14))
        lay.addWidget(self.cover_lbl)

        info = QVBoxLayout()
        info.setSpacing(5)
        info.setContentsMargins(0, 2, 0, 2)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        badge_row.addWidget(make_badge(candidate.credibility_label or candidate.source, accent=True))
        if candidate.has_sync:
            badge_row.addWidget(make_badge("싱크 가사 지원"))
        badge_row.addStretch()
        info.addLayout(badge_row)

        title_lbl = QLabel(candidate.title)
        title_lbl.setFont(app_font(17, QFont.Weight.Bold))
        title_lbl.setStyleSheet("color: #FFFFFF; background: transparent;")
        info.addWidget(title_lbl)

        sub = candidate.artist
        if candidate.album:
            sub += f"  ·  {candidate.album}"
        dur = format_duration(candidate.duration_sec) if candidate.duration_sec else ""
        if dur:
            sub += f"  ·  {dur}"
        sub_lbl = QLabel(sub)
        sub_lbl.setFont(app_font(12))
        sub_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; background: transparent;")
        info.addWidget(sub_lbl)
        info.addStretch()

        lay.addLayout(info, 1)

        cta = QPushButton("  발음 가사 보기")
        cta.setIcon(svg_icon("lyrics", "#FFFFFF", 15))
        cta.setCursor(Qt.CursorShape.PointingHandCursor)
        cta.setFixedHeight(38)
        cta.setFont(app_font(12, QFont.Weight.Bold))
        cta.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT};
                color: #FFFFFF;
                border: none;
                border-radius: 19px;
                padding: 0 18px;
            }}
            QPushButton:hover {{ background: {ACCENT_HOVER}; }}
            QPushButton:pressed {{ background: {ACCENT_PRESSED}; }}
        """)
        cta.clicked.connect(lambda: self.open_clicked.emit(self.candidate))
        lay.addWidget(cta, 0, Qt.AlignmentFlag.AlignVCenter)

        if candidate.cover_url:
            get_image_loader().load(candidate.cover_url, self._on_cover)

    def _on_cover(self, pm: QPixmap) -> None:
        if not pm.isNull():
            self.cover_lbl.setPixmap(rounded_pixmap(pm, 92, 14))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.open_clicked.emit(self.candidate)
        super().mousePressEvent(event)


# ---------------------------------------------------------------------------
# Apple Music Track Row
# ---------------------------------------------------------------------------

class SearchResultRow(QFrame):
    """Sleek Apple Music-style song result list row."""

    clicked = Signal(object)

    def __init__(self, candidate: SearchCandidate, compact: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.candidate = candidate
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("SearchResultRow")
        self.setStyleSheet("""
            #SearchResultRow {
                background: rgba(255, 255, 255, 0.025);
                border: 1px solid rgba(255, 255, 255, 0.04);
                border-radius: 12px;
            }
            #SearchResultRow:hover {
                background: rgba(255, 255, 255, 0.085);
                border: 1px solid rgba(255, 255, 255, 0.12);
            }
        """)

        art_sz = 40 if compact else 48
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 12, 8)
        lay.setSpacing(12)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(art_sz, art_sz)
        self.cover_lbl.setPixmap(rounded_pixmap(QPixmap(), art_sz, 8))
        lay.addWidget(self.cover_lbl)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title_lbl = QLabel(candidate.title)
        title_lbl.setFont(app_font(12 if compact else 13, QFont.Weight.DemiBold))
        title_lbl.setStyleSheet("color: #F5F5F7; background: transparent;")
        text_col.addWidget(title_lbl)

        sub = candidate.artist
        if not compact and candidate.album:
            sub += f" · {candidate.album}"
        sub_lbl = QLabel(sub)
        sub_lbl.setFont(app_font(10 if compact else 11))
        sub_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; background: transparent;")
        text_col.addWidget(sub_lbl)
        lay.addLayout(text_col, 1)

        if not compact:
            src_pill = make_badge(
                "VIBE 공식" if candidate.source == "NAVER VIBE" else "LRCLIB",
                accent=(candidate.source == "NAVER VIBE"),
            )
            lay.addWidget(src_pill)
            if candidate.has_sync:
                lay.addWidget(make_badge("싱크"))

        dur = format_duration(candidate.duration_sec) if candidate.duration_sec else ""
        if dur and not compact:
            dur_lbl = QLabel(dur)
            dur_lbl.setFont(app_font(11))
            dur_lbl.setStyleSheet(f"color: {TEXT_TERTIARY}; background: transparent; padding-left: 4px;")
            lay.addWidget(dur_lbl)

        if candidate.cover_url:
            get_image_loader().load(candidate.cover_url, lambda pm: self._set_art(pm, art_sz))

    def _set_art(self, pm: QPixmap, sz: int) -> None:
        if not pm.isNull():
            self.cover_lbl.setPixmap(rounded_pixmap(pm, sz, 8))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.candidate)
        super().mousePressEvent(event)


# ---------------------------------------------------------------------------
# Apple Music Library Album Card (Grid View)
# ---------------------------------------------------------------------------

class LibraryAlbumCard(QFrame):
    """Apple Music square album card for the local library grid."""

    open_song = Signal(object)
    toggle_fav = Signal(str)
    delete_song = Signal(str)

    def __init__(self, song: SongRecord, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.song = song
        self.setFixedWidth(196)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("LibraryAlbumCard")
        self.setStyleSheet("""
            #LibraryAlbumCard {
                background: rgba(255, 255, 255, 0.032);
                border: 1px solid rgba(255, 255, 255, 0.065);
                border-radius: 15px;
            }
            #LibraryAlbumCard:hover {
                background: rgba(255, 255, 255, 0.085);
                border: 1px solid rgba(255, 255, 255, 0.16);
            }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(7)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(172, 172)
        self.cover_lbl.setPixmap(rounded_pixmap(QPixmap(), 172, 12))
        lay.addWidget(self.cover_lbl)

        tf = app_font(12, QFont.Weight.Bold)
        elided_title = QFontMetrics(tf).elidedText(song.title, Qt.TextElideMode.ElideRight, 170)
        title_lbl = QLabel(elided_title)
        title_lbl.setFont(tf)
        title_lbl.setToolTip(song.title)
        title_lbl.setStyleSheet("color: #F5F5F7; background: transparent;")
        lay.addWidget(title_lbl)

        af = app_font(11)
        elided_artist = QFontMetrics(af).elidedText(song.artist, Qt.TextElideMode.ElideRight, 170)
        artist_lbl = QLabel(elided_artist)
        artist_lbl.setFont(af)
        artist_lbl.setToolTip(song.artist)
        artist_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; background: transparent;")
        lay.addWidget(artist_lbl)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 2, 0, 0)
        foot.setSpacing(5)
        lang_short = {"JP": "일본", "EN": "영어", "KR": "한국", "ZH": "중국", "MIXED": "혼합"}.get(song.language, song.language or "곡")
        foot.addWidget(make_badge(lang_short))
        if song.youtube_url:
            foot.addWidget(make_badge("YT", accent=True))
        elif song.has_sync:
            foot.addWidget(make_badge("싱크"))
        foot.addStretch()

        fav_btn = QPushButton()
        fav_btn.setFixedSize(26, 26)
        fav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fav_btn.setIcon(svg_icon("heart_filled" if song.favorite else "heart", ACCENT if song.favorite else "#8E8E98", 14))
        fav_btn.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 13px; } QPushButton:hover { background: rgba(255,255,255,0.12); }")
        fav_btn.clicked.connect(lambda: self.toggle_fav.emit(self.song.id))
        foot.addWidget(fav_btn)

        del_btn = QPushButton()
        del_btn.setFixedSize(26, 26)
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setIcon(svg_icon("trash", "#7A7A86", 13))
        del_btn.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 13px; } QPushButton:hover { background: rgba(250,45,72,0.22); }")
        del_btn.clicked.connect(lambda: self.delete_song.emit(self.song.id))
        foot.addWidget(del_btn)
        lay.addLayout(foot)

        src = song.cover_local_path or song.cover_url
        if src:
            get_image_loader().load(src, self._on_cover)

    def _on_cover(self, pm: QPixmap) -> None:
        if not pm.isNull():
            self.cover_lbl.setPixmap(rounded_pixmap(pm, 172, 12))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.open_song.emit(self.song)
        super().mousePressEvent(event)


# ---------------------------------------------------------------------------
# Apple Music Progressive Depth-of-Field Kinetic Lyrics View
# ---------------------------------------------------------------------------

class LyricLineBlock(QFrame):
    """Apple Music borderless frosted lyric line with progressive distance depth fade."""

    clicked = Signal(int)
    right_clicked = Signal(int, object)  # index, global QPoint

    def __init__(
        self,
        index: int,
        line: LyricLine,
        font_size: int = 18,
        display_mode: str = "orig_pron",
        overlay_mode: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.index = index
        self.line = line
        self._font_size = font_size
        self._display_mode = display_mode
        self._overlay_mode = overlay_mode
        self._distance: Optional[int] = None  # None = browsing/normal, 0 = active, 1..N = distance from active

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("LyricLineBlock")

        lay = QVBoxLayout(self)
        if overlay_mode:
            lay.setContentsMargins(14, 7, 14, 7)
            lay.setSpacing(2)
        else:
            lay.setContentsMargins(18, 11, 18, 11)
            lay.setSpacing(4)

        self.orig_lbl = QLabel(line.text)
        self.orig_lbl.setWordWrap(True)
        self.orig_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        self.pron_lbl = QLabel(line.pronunciation)
        self.pron_lbl.setWordWrap(True)
        self.pron_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        self.trans_lbl = QLabel(line.translation)
        self.trans_lbl.setWordWrap(True)
        self.trans_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        if overlay_mode:
            for lbl in (self.orig_lbl, self.pron_lbl, self.trans_lbl):
                eff = QGraphicsDropShadowEffect(lbl)
                eff.setBlurRadius(11)
                eff.setOffset(0, 1.5)
                eff.setColor(QColor(0, 0, 0, 238))
                lbl.setGraphicsEffect(eff)

        lay.addWidget(self.orig_lbl)
        lay.addWidget(self.pron_lbl)
        lay.addWidget(self.trans_lbl)

        self.apply_style(font_size, display_mode, None)

    def update_texts(self, line: LyricLine) -> None:
        self.line = line
        self.orig_lbl.setText(line.text)
        self.pron_lbl.setText(line.pronunciation)
        self.trans_lbl.setText(line.translation)
        self.apply_style(self._font_size, self._display_mode, self._distance)

    def apply_style(self, font_size: int, display_mode: str, distance: Optional[int] = None) -> None:
        self._font_size = font_size
        self._display_mode = display_mode
        self._distance = distance

        has_pron = bool(self.line.pronunciation and self.line.pronunciation.strip() != self.line.text.strip())
        has_trans = bool(self.line.translation and self.line.translation.strip())

        if not self.line.text.strip():
            self.orig_lbl.hide()
            self.pron_lbl.hide()
            self.trans_lbl.hide()
            self.setFixedHeight(10 if self._overlay_mode else 16)
            self.setStyleSheet("#LyricLineBlock { background: transparent; border: none; }")
            return

        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)

        if display_mode == "pron_only":
            if has_pron:
                self.orig_lbl.hide()
                self.pron_lbl.show()
            else:
                self.orig_lbl.show()
                self.pron_lbl.hide()
            self.trans_lbl.hide()
        elif display_mode == "orig_only":
            self.orig_lbl.show()
            self.pron_lbl.hide()
            self.trans_lbl.hide()
        elif display_mode == "orig_pron_trans":
            self.orig_lbl.show()
            self.pron_lbl.setVisible(has_pron)
            self.trans_lbl.setVisible(has_trans)
        else:
            self.orig_lbl.show()
            self.pron_lbl.setVisible(has_pron)
            self.trans_lbl.hide()

        is_active = distance == 0
        is_pron_primary = display_mode == "pron_only" and has_pron

        orig_pt = font_size + (2 if is_active else 0)
        pron_pt = (font_size + (2 if is_active else 0)) if is_pron_primary else max(11, int(font_size * 0.78))
        trans_pt = max(10, int(font_size * 0.68))

        self.orig_lbl.setFont(app_font(orig_pt, QFont.Weight.Bold if (distance is None or distance <= 1) else QFont.Weight.DemiBold))
        self.pron_lbl.setFont(app_font(pron_pt, QFont.Weight.Bold if (is_pron_primary or is_active) else QFont.Weight.Medium))
        self.trans_lbl.setFont(app_font(trans_pt, QFont.Weight.Normal))

        # Apple Music borderless frosted sheen + progressive spatial depth fade!
        if is_active:
            self.setStyleSheet("""
                #LyricLineBlock {
                    background: rgba(255, 255, 255, 0.095);
                    border: none;
                    border-radius: 15px;
                }
            """)
            self.orig_lbl.setStyleSheet("color: #FFFFFF; background: transparent;")
            self.pron_lbl.setStyleSheet(
                "color: #FFFFFF; background: transparent;"
                if is_pron_primary
                else "color: #FFD6DE; background: transparent;"
            )
            self.trans_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.80); background: transparent;")
        elif distance is not None:
            # Progressive Apple Music depth-of-field attenuation: ±1 = 62%, ±2 = 44%, ±3+ = 30%
            if distance == 1:
                o_a, p_a, t_a = 0.62, 0.58, 0.44
            elif distance == 2:
                o_a, p_a, t_a = 0.45, 0.42, 0.32
            else:
                o_a, p_a, t_a = 0.31, 0.29, 0.22
            self.setStyleSheet("""
                #LyricLineBlock {
                    background: transparent;
                    border: none;
                    border-radius: 15px;
                }
                #LyricLineBlock:hover {
                    background: rgba(255, 255, 255, 0.065);
                }
            """)
            self.orig_lbl.setStyleSheet(f"color: rgba(255, 255, 255, {o_a:.2f}); background: transparent;")
            self.pron_lbl.setStyleSheet(f"color: rgba(255, 214, 222, {p_a:.2f}); background: transparent;")
            self.trans_lbl.setStyleSheet(f"color: rgba(255, 255, 255, {t_a:.2f}); background: transparent;")
        else:
            # Relaxed reading mode (no active highlight)
            self.setStyleSheet("""
                #LyricLineBlock {
                    background: transparent;
                    border: none;
                    border-radius: 15px;
                }
                #LyricLineBlock:hover {
                    background: rgba(255, 255, 255, 0.075);
                }
            """)
            self.orig_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.94); background: transparent;")
            self.pron_lbl.setStyleSheet(
                "color: rgba(255, 255, 255, 0.96); background: transparent;"
                if is_pron_primary
                else "color: rgba(255, 206, 216, 0.88); background: transparent;"
            )
            self.trans_lbl.setStyleSheet("color: rgba(235, 235, 245, 0.64); background: transparent;")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.index)
        elif event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit(self.index, event.globalPosition().toPoint())
        super().mousePressEvent(event)


class AppleLyricsScrollView(QScrollArea):
    """Smooth kinetic Apple Music-style scrolling lyrics canvas with OutExpo glide."""

    line_clicked = Signal(int)
    line_right_clicked = Signal(int, object)

    def __init__(self, overlay_mode: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._overlay_mode = overlay_mode
        self._font_size = 15 if overlay_mode else 19
        self._display_mode = "orig_pron"
        self._blocks: List[LyricLineBlock] = []
        self._active_index: int = -1
        self._focus_mode: bool = False

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("background: transparent; border: none;")

        self._container = QWidget()
        self._container.setStyleSheet("background: transparent;")
        self._vbox = QVBoxLayout(self._container)
        if overlay_mode:
            self._vbox.setContentsMargins(6, 12, 8, 54)
            self._vbox.setSpacing(3)
        else:
            self._vbox.setContentsMargins(14, 18, 22, 110)
            self._vbox.setSpacing(5)
        self._vbox.addStretch()
        self.setWidget(self._container)

        self._scroll_anim = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._scroll_anim.setDuration(480)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutExpo)

    def set_lines(self, lines: List[LyricLine], font_size: Optional[int] = None, display_mode: Optional[str] = None) -> None:
        if font_size is not None:
            self._font_size = font_size
        if display_mode is not None:
            self._display_mode = display_mode

        self._active_index = -1
        self._focus_mode = False
        self._blocks.clear()

        while self._vbox.count():
            item = self._vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not lines:
            empty = QLabel("가사 데이터가 없습니다.\n다른 검색 결과를 선택하거나 직접 편집해 보세요.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setFont(app_font(13))
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; padding: 48px;")
            self._vbox.addWidget(empty)
            self._vbox.addStretch()
            return

        for idx, line in enumerate(lines):
            blk = LyricLineBlock(
                index=idx,
                line=line,
                font_size=self._font_size,
                display_mode=self._display_mode,
                overlay_mode=self._overlay_mode,
            )
            blk.clicked.connect(self.line_clicked.emit)
            blk.right_clicked.connect(self.line_right_clicked.emit)
            self._blocks.append(blk)
            self._vbox.addWidget(blk)

        self._vbox.addStretch()
        self.verticalScrollBar().setValue(0)

    def refresh_lines(self, lines: List[LyricLine]) -> None:
        if len(lines) != len(self._blocks):
            self.set_lines(lines)
            return
        for blk, line in zip(self._blocks, lines):
            blk.update_texts(line)

    def set_display_mode(self, mode: str) -> None:
        self._display_mode = mode
        self._reapply_all()

    def set_font_size(self, size: int) -> None:
        self._font_size = max(11, min(32, size))
        self._reapply_all()

    def set_active_index(self, index: int, focus_dim: bool = True, smooth_scroll: bool = True) -> None:
        if index == self._active_index and focus_dim == self._focus_mode:
            return
        self._active_index = index
        self._focus_mode = focus_dim and index >= 0
        self._reapply_all()

        if smooth_scroll and 0 <= index < len(self._blocks):
            blk = self._blocks[index]
            target_y = blk.y() - int(self.viewport().height() * 0.28)
            sb = self.verticalScrollBar()
            target_y = max(sb.minimum(), min(sb.maximum(), target_y))
            self._scroll_anim.stop()
            self._scroll_anim.setDuration(480)
            self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutExpo)
            self._scroll_anim.setStartValue(sb.value())
            self._scroll_anim.setEndValue(target_y)
            self._scroll_anim.start()

    def clear_focus(self) -> None:
        self._active_index = -1
        self._focus_mode = False
        self._reapply_all()

    def scroll_by(self, delta_px: int) -> None:
        sb = self.verticalScrollBar()
        target = max(sb.minimum(), min(sb.maximum(), sb.value() + delta_px))
        self._scroll_anim.stop()
        self._scroll_anim.setDuration(240)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_anim.setStartValue(sb.value())
        self._scroll_anim.setEndValue(target)
        self._scroll_anim.start()

    def _reapply_all(self) -> None:
        for i, blk in enumerate(self._blocks):
            if self._focus_mode and self._active_index >= 0:
                dist: Optional[int] = abs(i - self._active_index)
            elif self._active_index >= 0 and i == self._active_index:
                dist = 0
            else:
                dist = None
            blk.apply_style(self._font_size, self._display_mode, dist)


# ---------------------------------------------------------------------------
# Lyric & Pronunciation Inline Editor Dialog
# ---------------------------------------------------------------------------

class LyricEditorDialog(QDialog):
    """Clean Apple-style sheet to edit song title, artist, YouTube link, lyrics & pronunciation."""

    def __init__(self, song: SongRecord, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.song = song
        self.setWindowTitle("가사 및 발음 편집 — Lyra")
        self.resize(760, 610)
        self.setStyleSheet(f"""
            QDialog {{
                background: #18181C;
                color: {TEXT_PRIMARY};
            }}
            QLineEdit, QPlainTextEdit {{
                background: #232329;
                border: 1px solid {BORDER_STRONG};
                border-radius: 10px;
                padding: 8px 12px;
                color: #F5F5F7;
                font-size: 13px;
            }}
            QLineEdit:focus, QPlainTextEdit:focus {{
                border: 1px solid {ACCENT};
            }}
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)

        hdr = QLabel("가사 · 한국어 발음 · 유튜브 링크 편집")
        hdr.setFont(app_font(16, QFont.Weight.Bold))
        lay.addWidget(hdr)

        meta = QHBoxLayout()
        meta.setSpacing(10)
        self.title_edit = QLineEdit(song.title)
        self.title_edit.setPlaceholderText("곡 제목")
        self.artist_edit = QLineEdit(song.artist)
        self.artist_edit.setPlaceholderText("아티스트")
        meta.addWidget(self.title_edit, 3)
        meta.addWidget(self.artist_edit, 2)
        lay.addLayout(meta)

        self.yt_edit = QLineEdit(song.youtube_url)
        self.yt_edit.setPlaceholderText("연동할 YouTube URL (선택 사항, 예: https://www.youtube.com/watch?v=...)")
        lay.addWidget(self.yt_edit)

        cols = QHBoxLayout()
        cols.setSpacing(12)

        left = QVBoxLayout()
        l_lbl = QLabel("원문 가사 (줄 단위)")
        l_lbl.setFont(app_font(11, QFont.Weight.DemiBold))
        l_lbl.setStyleSheet(f"color: {TEXT_SECONDARY};")
        self.orig_edit = QPlainTextEdit("\n".join(l.text for l in song.lines))
        left.addWidget(l_lbl)
        left.addWidget(self.orig_edit)

        right = QVBoxLayout()
        r_lbl = QLabel("한국어 발음 가사 (같은 줄 번호에 매칭)")
        r_lbl.setFont(app_font(11, QFont.Weight.DemiBold))
        r_lbl.setStyleSheet("color: #FF8DA1;")
        self.pron_edit = QPlainTextEdit("\n".join(l.pronunciation for l in song.lines))
        right.addWidget(r_lbl)
        right.addWidget(self.pron_edit)

        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        lay.addLayout(cols, 1)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("취소")
        cancel_btn.setFixedHeight(36)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet("""
            QPushButton { background: rgba(255,255,255,0.09); color: #F5F5F7; border: none; border-radius: 10px; padding: 0 18px; }
            QPushButton:hover { background: rgba(255,255,255,0.16); }
        """)
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("변경사항 저장")
        save_btn.setFixedHeight(36)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setFont(app_font(12, QFont.Weight.Bold))
        save_btn.setStyleSheet(f"""
            QPushButton {{ background: {ACCENT}; color: #FFFFFF; border: none; border-radius: 10px; padding: 0 20px; }}
            QPushButton:hover {{ background: {ACCENT_HOVER}; }}
        """)
        save_btn.clicked.connect(self._apply_and_accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        lay.addLayout(btns)

    def _apply_and_accept(self) -> None:
        self.song.title = self.title_edit.text().strip() or self.song.title
        self.song.artist = self.artist_edit.text().strip() or self.song.artist
        self.song.youtube_url = self.yt_edit.text().strip()
        orig_lines = self.orig_edit.toPlainText().splitlines()
        pron_lines = self.pron_edit.toPlainText().splitlines()
        old_lines = self.song.lines
        new_lines: List[LyricLine] = []
        max_len = max(len(orig_lines), len(pron_lines))
        for i in range(max_len):
            t = orig_lines[i] if i < len(orig_lines) else ""
            p = pron_lines[i] if i < len(pron_lines) else ""
            ts = old_lines[i].time_sec if i < len(old_lines) else None
            tr = old_lines[i].translation if i < len(old_lines) else ""
            new_lines.append(LyricLine(text=t, pronunciation=p, translation=tr, time_sec=ts))
        self.song.lines = new_lines
        self.accept()
