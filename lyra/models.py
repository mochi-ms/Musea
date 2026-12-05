"""Core data models for Lyra."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional
import uuid


@dataclass
class LyricLine:
    """A single line of lyrics with optional timestamp, Korean pronunciation, and translation."""

    text: str
    pronunciation: str = ""
    translation: str = ""
    time_sec: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "pronunciation": self.pronunciation,
            "translation": self.translation,
            "time_sec": self.time_sec,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LyricLine":
        return cls(
            text=str(data.get("text", "")),
            pronunciation=str(data.get("pronunciation", "")),
            translation=str(data.get("translation", "")),
            time_sec=data.get("time_sec", None),
        )


@dataclass
class SearchCandidate:
    """A candidate track returned by an authoritative lyrics/music source."""

    source: str                 # e.g. "NAVER VIBE", "LRCLIB"
    source_id: str
    title: str
    artist: str
    album: str = ""
    duration_sec: float = 0.0
    cover_url: str = ""
    has_sync: bool = False
    has_lyrics: bool = True
    credibility_score: int = 90
    credibility_label: str = "공식 음원 DB"
    # Preloaded payload if already fetched (e.g., from LRCLIB search)
    raw_plain_lyrics: str = ""
    raw_synced_lyrics: str = ""
    credits: Dict[str, List[str]] = field(default_factory=dict)

    @property
    def unique_key(self) -> str:
        return f"{self.source}:{self.source_id}"


@dataclass
class SongRecord:
    """Full song entry stored in the local library or displayed in the viewer."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = ""
    artist: str = ""
    album: str = ""
    language: str = "AUTO"      # KR, JP, EN, ZH, MIXED
    duration_sec: float = 0.0
    cover_url: str = ""
    cover_local_path: str = ""
    source: str = ""
    source_id: str = ""
    credibility_label: str = ""
    has_sync: bool = False
    credits: Dict[str, List[str]] = field(default_factory=dict)
    lines: List[LyricLine] = field(default_factory=list)
    favorite: bool = False
    tags: List[str] = field(default_factory=list)
    notes: str = ""
    youtube_url: str = ""
    youtube_title: str = ""
    sync_offset: float = 0.0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def plain_text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    def pronunciation_text(self) -> str:
        return "\n".join(line.pronunciation or line.text for line in self.lines)

    def to_lrc(self, include_pronunciation: bool = True) -> str:
        out = [
            f"[ti:{self.title}]",
            f"[ar:{self.artist}]",
        ]
        if self.album:
            out.append(f"[al:{self.album}]")
        out.append("[by:Lyra Lyrics Studio]")
        for line in self.lines:
            if line.time_sec is not None:
                m = int(line.time_sec // 60)
                s = line.time_sec % 60
                tag = f"[{m:02d}:{s:05.2f}]"
            else:
                tag = ""
            out.append(f"{tag}{line.text}")
            if include_pronunciation and line.pronunciation and line.pronunciation != line.text:
                out.append(f"{tag}({line.pronunciation})")
        return "\n".join(out)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "language": self.language,
            "duration_sec": self.duration_sec,
            "cover_url": self.cover_url,
            "cover_local_path": self.cover_local_path,
            "source": self.source,
            "source_id": self.source_id,
            "credibility_label": self.credibility_label,
            "has_sync": self.has_sync,
            "credits": self.credits,
            "lines": [l.to_dict() for l in self.lines],
            "favorite": self.favorite,
            "tags": self.tags,
            "notes": self.notes,
            "youtube_url": self.youtube_url,
            "youtube_title": self.youtube_title,
            "sync_offset": self.sync_offset,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SongRecord":
        return cls(
            id=str(data.get("id", uuid.uuid4().hex[:12])),
            title=str(data.get("title", "")),
            artist=str(data.get("artist", "")),
            album=str(data.get("album", "")),
            language=str(data.get("language", "AUTO")),
            duration_sec=float(data.get("duration_sec", 0.0) or 0.0),
            cover_url=str(data.get("cover_url", "")),
            cover_local_path=str(data.get("cover_local_path", "")),
            source=str(data.get("source", "")),
            source_id=str(data.get("source_id", "")),
            credibility_label=str(data.get("credibility_label", "")),
            has_sync=bool(data.get("has_sync", False)),
            credits=dict(data.get("credits", {})),
            lines=[LyricLine.from_dict(x) for x in data.get("lines", [])],
            favorite=bool(data.get("favorite", False)),
            tags=list(data.get("tags", [])),
            notes=str(data.get("notes", "")),
            youtube_url=str(data.get("youtube_url", "")),
            youtube_title=str(data.get("youtube_title", "")),
            sync_offset=float(data.get("sync_offset", 0.0) or 0.0),
            created_at=str(data.get("created_at", datetime.now().isoformat(timespec="seconds"))),
            updated_at=str(data.get("updated_at", datetime.now().isoformat(timespec="seconds"))),
        )


@dataclass
class AppSettings:
    """Persistent user preferences for Studio & Game Overlay HUD."""

    # Display mode: "orig_pron", "pron_only", "orig_pron_trans", "orig_only"
    display_mode: str = "orig_pron"
    auto_translate: bool = False
    # Overlay geometry & appearance
    overlay_opacity: float = 0.86
    overlay_font_size: int = 16
    overlay_x: int = 60
    overlay_y: int = 80
    overlay_width: int = 440
    overlay_height: int = 580
    overlay_click_through: bool = False
    overlay_minimal_hud: bool = False
    overlay_auto_scroll_speed: float = 28.0   # pixels/sec for unsynced auto-scroll
    # Main window & Audio
    studio_font_size: int = 17
    minimize_to_tray: bool = True
    audio_volume: int = 65     # 0..100 perceptual volume
    audio_muted: bool = False
    # Hotkeys (display labels; bound in win32_overlay)
    hotkey_toggle_overlay: str = "Alt+L"
    hotkey_click_through: str = "Alt+K"
    hotkey_minimal_hud: str = "Alt+B"
    hotkey_play_pause: str = "Alt+Space"
    hotkey_scroll_up: str = "Alt+Up"
    hotkey_scroll_down: str = "Alt+Down"
    hotkey_vol_down: str = "Alt+-"
    hotkey_vol_up: str = "Alt+="
    # Library file path override (empty = default Documents/LyraLibrary/lyra_library.json)
    library_path: str = ""
    recent_queries: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AppSettings":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)
