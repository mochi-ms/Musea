"""Apple Music-Inspired Design System, Dynamic Album-Art Palette Extractor & Vector Icons."""

from __future__ import annotations

import colorsys
from pathlib import Path
import sys
from typing import Dict, List, Tuple

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# ---------------------------------------------------------------------------
# Apple Music Dark Mode Color Tokens
# ---------------------------------------------------------------------------

BG_APP = "#121214"
BG_SIDEBAR = "#1B1B1E"
BG_TITLEBAR = "#18181B"
BG_CARD = "#1E1E22"
BG_CARD_HOVER = "#28282E"
BG_INPUT = "rgba(255, 255, 255, 0.08)"
BG_INPUT_FOCUS = "rgba(255, 255, 255, 0.12)"

ACCENT = "#FA2D48"          # Signature Apple Music Crimson-Rose
ACCENT_HOVER = "#FF4760"
ACCENT_PRESSED = "#E0213B"
ACCENT_SOFT = "rgba(250, 45, 72, 0.16)"
ACCENT_GLOW = "rgba(250, 45, 72, 0.34)"

TEXT_PRIMARY = "#F5F5F7"
TEXT_SECONDARY = "rgba(235, 235, 245, 0.64)"
TEXT_TERTIARY = "rgba(235, 235, 245, 0.38)"
BORDER_HAIRLINE = "rgba(255, 255, 255, 0.08)"
BORDER_STRONG = "rgba(255, 255, 255, 0.15)"

FONT_FAMILY = "Noto Sans KR"
FONT_FALLBACKS = ["Noto Sans KR", "Noto Sans JP", "Malgun Gothic", "Segoe UI"]

DEFAULT_AMBIENT_PALETTE: Tuple[QColor, QColor, QColor] = (
    QColor(92, 22, 46),     # Deep Apple crimson-plum
    QColor(34, 24, 62),     # Midnight indigo-violet
    QColor(18, 18, 24),     # Obsidian base
)


def resource_path(relative: str) -> Path:
    """Resolve asset paths both in dev mode and inside PyInstaller one-file bundle."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative


def app_font(size: int = 13, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(FONT_FAMILY, size)
    f.setFamilies(FONT_FALLBACKS)
    f.setWeight(weight)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


# ---------------------------------------------------------------------------
# Apple Music Chameleon Dynamic Color Mesh Extractor
# ---------------------------------------------------------------------------

def extract_album_palette(pixmap: QPixmap) -> Tuple[QColor, QColor, QColor]:
    """Extract three lush, rich, dark-balanced Apple Music backdrop colors from album art."""
    if pixmap.isNull():
        return DEFAULT_AMBIENT_PALETTE

    img = pixmap.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).toImage()
    img = img.convertToFormat(QImage.Format.Format_RGB32)

    buckets: Dict[int, List[Tuple[float, float, float, float]]] = {}
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            r, g, b = c.red() / 255.0, c.green() / 255.0, c.blue() / 255.0
            h, s, v = colorsys.rgb_to_hsv(r, g, b)
            # Weight vivid mid-tone pixels higher for authentic Apple Music glow
            weight = (0.25 + s * 1.6) * (1.0 - abs(v - 0.55))
            hb = int(h * 12) % 12
            buckets.setdefault(hb, []).append((h, s, v, weight))

    ranked = sorted(
        buckets.values(),
        key=lambda items: sum(it[3] for it in items),
        reverse=True,
    )

    def _to_lush_qcolor(items, target_v: float, min_s: float = 0.42, max_s: float = 0.78) -> QColor:
        if not items:
            return QColor(58, 22, 42)
        tw = sum(it[3] for it in items) or 1.0
        # Weighted average saturation & value; pick dominant hue
        h = items[0][0]
        s = sum(it[1] * it[3] for it in items) / tw
        s = max(min_s, min(max_s, s * 1.15))
        r, g, b = colorsys.hsv_to_rgb(h, s, target_v)
        return QColor(int(r * 255), int(g * 255), int(b * 255))

    c1 = _to_lush_qcolor(ranked[0], target_v=0.46) if len(ranked) >= 1 else DEFAULT_AMBIENT_PALETTE[0]
    c2 = _to_lush_qcolor(ranked[1], target_v=0.34) if len(ranked) >= 2 else c1.darker(145)
    c3 = _to_lush_qcolor(ranked[2], target_v=0.22, min_s=0.30) if len(ranked) >= 3 else QColor(18, 18, 24)
    return c1, c2, c3


# ---------------------------------------------------------------------------
# Crisp SF-Symbols-Inspired Monochrome SVG Icon Library
# ---------------------------------------------------------------------------

SVG_PATHS: Dict[str, str] = {
    "search": (
        '<circle cx="11" cy="11" r="7" fill="none" stroke="{c}" stroke-width="2"/>'
        '<line x1="16.5" y1="16.5" x2="21" y2="21" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
    ),
    "lyrics": (
        '<rect x="3" y="4" width="18" height="14" rx="4" fill="none" stroke="{c}" stroke-width="1.9"/>'
        '<path d="M8 18 L6 21.5 L11.5 18" fill="none" stroke="{c}" stroke-width="1.9" stroke-linejoin="round"/>'
        '<line x1="7.5" y1="9" x2="16.5" y2="9" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
        '<line x1="7.5" y1="13" x2="13.5" y2="13" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
    ),
    "music": (
        '<path d="M9 18V6l11-2v12" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="6.5" cy="18" r="2.5" fill="none" stroke="{c}" stroke-width="1.9"/>'
        '<circle cx="17.5" cy="16" r="2.5" fill="none" stroke="{c}" stroke-width="1.9"/>'
    ),
    "library": (
        '<rect x="3.5" y="4" width="4" height="16" rx="1.2" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<rect x="10" y="4" width="4" height="16" rx="1.2" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<path d="M16.5 4.5 L20.5 19.5" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
    ),
    "heart": (
        '<path d="M12 20.5s-7.5-4.8-9.2-9.2C1.6 8 3.8 4.8 7.2 4.8c1.9 0 3.5 1 4.8 2.6 '
        '1.3-1.6 2.9-2.6 4.8-2.6 3.4 0 5.6 3.2 4.4 6.5C19.5 15.7 12 20.5 12 20.5z" '
        'fill="none" stroke="{c}" stroke-width="1.9" stroke-linejoin="round"/>'
    ),
    "heart_filled": (
        '<path d="M12 20.5s-7.5-4.8-9.2-9.2C1.6 8 3.8 4.8 7.2 4.8c1.9 0 3.5 1 4.8 2.6 '
        '1.3-1.6 2.9-2.6 4.8-2.6 3.4 0 5.6 3.2 4.4 6.5C19.5 15.7 12 20.5 12 20.5z" '
        'fill="{c}" stroke="{c}" stroke-width="1.2" stroke-linejoin="round"/>'
    ),
    "overlay": (
        '<rect x="2.5" y="4" width="14" height="11" rx="2.5" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<rect x="9.5" y="10" width="12" height="10" rx="2.5" fill="{c}" fill-opacity="0.22" stroke="{c}" stroke-width="1.8"/>'
    ),
    "lock": (
        '<rect x="5" y="11" width="14" height="10" rx="2.5" fill="none" stroke="{c}" stroke-width="1.9"/>'
        '<path d="M8 11V7.5a4 4 0 0 1 8 0V11" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
    ),
    "unlock": (
        '<rect x="5" y="11" width="14" height="10" rx="2.5" fill="none" stroke="{c}" stroke-width="1.9"/>'
        '<path d="M8 11V7.5a4 4 0 0 1 7.6-1.6" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
    ),
    "play": (
        '<path d="M7 5.2 L19.5 12 L7 18.8 Z" fill="{c}" stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>'
    ),
    "pause": (
        '<rect x="6.5" y="5" width="3.8" height="14" rx="1.4" fill="{c}"/>'
        '<rect x="13.7" y="5" width="3.8" height="14" rx="1.4" fill="{c}"/>'
    ),
    "reset": (
        '<path d="M4.5 12a7.5 7.5 0 1 1 2.2 5.3" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
        '<polyline points="4.5 7.5 4.5 12 9 12" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>'
    ),
    "plus": (
        '<line x1="12" y1="5" x2="12" y2="19" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
        '<line x1="5" y1="12" x2="19" y2="12" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
    ),
    "check": (
        '<polyline points="4.5 12.5 9.5 17.5 19.5 6.5" fill="none" stroke="{c}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="8.5" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<ellipse cx="12" cy="12" rx="3.8" ry="8.5" fill="none" stroke="{c}" stroke-width="1.6"/>'
        '<line x1="3.8" y1="12" x2="20.2" y2="12" stroke="{c}" stroke-width="1.6"/>'
    ),
    "edit": (
        '<path d="M15.5 4.5l4 4L9 19H5v-4L15.5 4.5z" fill="none" stroke="{c}" stroke-width="1.8" stroke-linejoin="round"/>'
    ),
    "download": (
        '<path d="M12 4v11m0 0l-4-4m4 4l4-4" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M4.5 17.5v1.5a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-1.5" fill="none" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
    ),
    "folder": (
        '<path d="M3.5 7a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7z" '
        'fill="none" stroke="{c}" stroke-width="1.8" stroke-linejoin="round"/>'
    ),
    "trash": (
        '<path d="M4.5 7h15M9.5 7V5a1.5 1.5 0 0 1 1.5-1.5h2A1.5 1.5 0 0 1 14.5 5v2" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
        '<path d="M6.5 7l1 12.5a1.5 1.5 0 0 0 1.5 1.5h6a1.5 1.5 0 0 0 1.5-1.5L17.5 7" fill="none" stroke="{c}" stroke-width="1.8" stroke-linejoin="round"/>'
    ),
    "sliders": (
        '<line x1="4" y1="7" x2="20" y2="7" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
        '<circle cx="9" cy="7" r="2.2" fill="{c}"/>'
        '<line x1="4" y1="12" x2="20" y2="12" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
        '<circle cx="16" cy="12" r="2.2" fill="{c}"/>'
        '<line x1="4" y1="17" x2="20" y2="17" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
        '<circle cx="11" cy="17" r="2.2" fill="{c}"/>'
    ),
    "close": (
        '<line x1="6.5" y1="6.5" x2="17.5" y2="17.5" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
        '<line x1="17.5" y1="6.5" x2="6.5" y2="17.5" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
    ),
    "minimize": (
        '<line x1="5.5" y1="12" x2="18.5" y2="12" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
    ),
    "maximize": (
        '<rect x="5.5" y="5.5" width="13" height="13" rx="2.5" fill="none" stroke="{c}" stroke-width="1.8"/>'
    ),
    "eye": (
        '<path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<circle cx="12" cy="12" r="2.8" fill="none" stroke="{c}" stroke-width="1.8"/>'
    ),
    "sparkles": (
        '<path d="M12 3l1.9 5.6L19.5 10.5l-5.6 1.9L12 18l-1.9-5.6-5.6-1.9 5.6-1.9L12 3z" '
        'fill="none" stroke="{c}" stroke-width="1.8" stroke-linejoin="round"/>'
    ),
    "clock": (
        '<circle cx="12" cy="12" r="8.5" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<polyline points="12 7.5 12 12 15.2 14" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
    ),
    "keyboard": (
        '<rect x="2.5" y="6" width="19" height="12" rx="2.5" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<line x1="6.5" y1="10" x2="7.5" y2="10" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
        '<line x1="11.5" y1="10" x2="12.5" y2="10" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
        '<line x1="16.5" y1="10" x2="17.5" y2="10" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
        '<line x1="7.5" y1="14.5" x2="16.5" y2="14.5" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
    ),
    "volume_high": (
        '<polygon points="3.5,9.5 8,9.5 12.5,5.5 12.5,18.5 8,14.5 3.5,14.5" fill="{c}" stroke="{c}" stroke-width="1.3" stroke-linejoin="round"/>'
        '<path d="M16 8.8a4.5 4.5 0 0 1 0 6.4" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
        '<path d="M18.8 6.2a8 8 0 0 1 0 11.6" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
    ),
    "volume_low": (
        '<polygon points="3.5,9.5 8,9.5 12.5,5.5 12.5,18.5 8,14.5 3.5,14.5" fill="{c}" stroke="{c}" stroke-width="1.3" stroke-linejoin="round"/>'
        '<path d="M16 9a4.2 4.2 0 0 1 0 6" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
    ),
    "volume_mute": (
        '<polygon points="3.5,9.5 8,9.5 12.5,5.5 12.5,18.5 8,14.5 3.5,14.5" fill="none" stroke="{c}" stroke-width="1.7" stroke-linejoin="round"/>'
        '<line x1="16" y1="9" x2="21" y2="15" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
        '<line x1="21" y1="9" x2="16" y2="15" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/>'
    ),
    "youtube": (
        '<rect x="2.5" y="5.5" width="19" height="13" rx="4" fill="none" stroke="{c}" stroke-width="1.8"/>'
        '<polygon points="10,9 15.8,12 10,15" fill="{c}"/>'
    ),
    "link": (
        '<path d="M10 13.5a4.5 4.5 0 0 0 6.4 0l2.2-2.2a4.5 4.5 0 0 0-6.4-6.4L10.8 6.3" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
        '<path d="M14 10.5a4.5 4.5 0 0 0-6.4 0l-2.2 2.2a4.5 4.5 0 0 0 6.4 6.4l1.4-1.4" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
    ),
    "more": (
        '<circle cx="6" cy="12" r="1.7" fill="{c}"/>'
        '<circle cx="12" cy="12" r="1.7" fill="{c}"/>'
        '<circle cx="18" cy="12" r="1.7" fill="{c}"/>'
    ),
}

_ICON_CACHE: Dict[Tuple[str, str, int], QIcon] = {}


def _normalize_svg_color(color: str) -> Tuple[str, float]:
    """Convert CSS hex or rgba(r,g,b,a) into SVG 1.2 Tiny-safe (#RRGGBB, opacity)."""
    c = color.strip()
    if c.lower().startswith("rgba(") and c.endswith(")"):
        parts = [p.strip() for p in c[5:-1].split(",")]
        if len(parts) == 4:
            try:
                r, g, b = int(float(parts[0])), int(float(parts[1])), int(float(parts[2]))
                a = float(parts[3])
                return f"#{r:02x}{g:02x}{b:02x}", max(0.0, min(1.0, a))
            except ValueError:
                pass
    return c, 1.0


def svg_icon(name: str, color: str = TEXT_PRIMARY, size: int = 18) -> QIcon:
    """Render a crisp anti-aliased vector QIcon from SVG_PATHS (SVG 1.2 Tiny compatible)."""
    key = (name, color, size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    hex_c, opacity = _normalize_svg_color(color)
    body = SVG_PATHS.get(name, SVG_PATHS["music"]).format(c=hex_c)
    svg_xml = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<g opacity="{opacity:.3f}">{body}</g></svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg_xml.encode("utf-8")))
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    icon = QIcon(pm)
    _ICON_CACHE[key] = icon
    return icon


def rounded_pixmap(pixmap: QPixmap, size: int, radius: int = 12) -> QPixmap:
    """Create a retina-sharp rounded-corner square pixmap (Apple Music album art style)."""
    dpr = 2
    target = QPixmap(size * dpr, size * dpr)
    target.fill(Qt.GlobalColor.transparent)
    target.setDevicePixelRatio(dpr)

    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    painter.setClipPath(path)

    if pixmap.isNull():
        # Sleek Apple Music placeholder art
        from PySide6.QtGui import QLinearGradient
        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor("#2D2532"))
        grad.setColorAt(1.0, QColor("#1B1B22"))
        painter.fillRect(0, 0, size, size, grad)
        ico = svg_icon("music", "rgba(255,255,255,0.28)", int(size * 0.42))
        ico.paint(painter, int(size * 0.29), int(size * 0.29), int(size * 0.42), int(size * 0.42))
    else:
        scaled = pixmap.scaled(
            size * dpr,
            size * dpr,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = (scaled.width() - size * dpr) // 2
        sy = (scaled.height() - size * dpr) // 2
        painter.drawPixmap(QRectF(0, 0, size, size), scaled, QRectF(sx, sy, size * dpr, size * dpr))

    # Subtle Apple Music 1px inner border
    painter.setClipping(False)
    painter.setPen(QColor(255, 255, 255, 26))
    painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), radius, radius)
    painter.end()
    return target


# ---------------------------------------------------------------------------
# Global Apple Music Dark QSS Stylesheet
# ---------------------------------------------------------------------------

GLOBAL_QSS = f"""
QWidget {{
    color: {TEXT_PRIMARY};
    font-family: "Noto Sans KR", "Noto Sans JP", "Malgun Gothic", "Segoe UI";
    outline: none;
}}

QLabel {{
    background: transparent;
}}

QScrollArea {{
    background: transparent;
    border: none;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 4px 2px 4px 2px;
}}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 0.18);
    border-radius: 3.5px;
    min-height: 36px;
}}
QScrollBar::handle:vertical:hover {{
    background: rgba(255, 255, 255, 0.34);
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}

QScrollBar:horizontal {{
    height: 0px;
}}

QToolTip {{
    background-color: #26262B;
    color: #F5F5F7;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    padding: 5px 9px;
    font-size: 12px;
}}

QSlider::groove:horizontal {{
    height: 4px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.16);
}}
QSlider::sub-page:horizontal {{
    background: rgba(255, 255, 255, 0.85);
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: #FFFFFF;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}}
QSlider[accent="true"]::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}
"""
