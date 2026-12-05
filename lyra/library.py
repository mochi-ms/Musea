r"""Local Library File & Settings Persistence Manager for Lyra.

Stores the user's saved songs, Korean pronunciation lyrics, translations,
and album art cache in a clean portable folder:
    %USERPROFILE%\Documents\LyraLibrary\
        ├── lyra_library.json   (portable human-readable UTF-8 library file!)
        ├── lyra_settings.json  (overlay & studio preferences)
        └── covers/             (cached album artwork for instant offline loading)
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import urllib.request
from typing import Dict, List, Optional

from .models import AppSettings, SongRecord


def default_data_dir() -> Path:
    docs = Path.home() / "Documents"
    base = docs / "LyraLibrary" if docs.exists() else Path.home() / "LyraLibrary"
    base.mkdir(parents=True, exist_ok=True)
    return base


class LibraryManager:
    """Manages local library JSON file, cover cache, import/export, and app settings."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = data_dir or default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.covers_dir = self.data_dir / "covers"
        self.covers_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "lyra_settings.json"
        self.settings = self._load_settings()
        self.library_path = (
            Path(self.settings.library_path)
            if self.settings.library_path
            else self.data_dir / "lyra_library.json"
        )
        self._songs: Dict[str, SongRecord] = {}
        self.load()

    # ---- Settings ----

    def _load_settings(self) -> AppSettings:
        if self.settings_path.exists():
            try:
                raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
                return AppSettings.from_dict(raw)
            except Exception:
                pass
        return AppSettings()

    def save_settings(self) -> None:
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(self.settings.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self.settings_path)

    def add_recent_query(self, query: str) -> None:
        q = query.strip()
        if not q:
            return
        recents = [x for x in self.settings.recent_queries if x.lower() != q.lower()]
        recents.insert(0, q)
        self.settings.recent_queries = recents[:12]
        self.save_settings()

    # ---- Library File CRUD ----

    def load(self) -> None:
        self._songs.clear()
        if not self.library_path.exists():
            self._persist()
            return
        try:
            payload = json.loads(self.library_path.read_text(encoding="utf-8"))
            items = payload.get("songs", []) if isinstance(payload, dict) else payload
            for item in items:
                song = SongRecord.from_dict(item)
                self._songs[song.id] = song
        except Exception:
            self._songs = {}

    def _persist(self) -> None:
        self.library_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "app": "Lyra",
            "schema_version": 1,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "song_count": len(self._songs),
            "songs": [s.to_dict() for s in self.all_songs()],
        }
        tmp = self.library_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.library_path)

    def all_songs(self) -> List[SongRecord]:
        return sorted(
            self._songs.values(),
            key=lambda s: (s.favorite, s.updated_at),
            reverse=True,
        )

    def find_existing(self, song: SongRecord) -> Optional[SongRecord]:
        """Check if a song already exists by ID or (source, source_id) or (title, artist)."""
        if song.id in self._songs:
            return self._songs[song.id]
        for existing in self._songs.values():
            if song.source and song.source_id and existing.source == song.source and existing.source_id == song.source_id:
                return existing
            if (
                existing.title.strip().lower() == song.title.strip().lower()
                and existing.artist.strip().lower() == song.artist.strip().lower()
            ):
                return existing
        return None

    def is_saved(self, song: SongRecord) -> bool:
        return self.find_existing(song) is not None

    def save_song(self, song: SongRecord) -> SongRecord:
        """Save or update a song in the local library file (and cache its cover art)."""
        existing = self.find_existing(song)
        if existing is not None:
            song.id = existing.id
            song.created_at = existing.created_at
            song.favorite = existing.favorite or song.favorite
        song.updated_at = datetime.now().isoformat(timespec="seconds")

        if song.cover_url and not song.cover_local_path:
            cached = self.cache_cover(song.cover_url)
            if cached:
                song.cover_local_path = str(cached)

        self._songs[song.id] = song
        self._persist()
        return song

    def delete_song(self, song_id: str) -> bool:
        if song_id in self._songs:
            del self._songs[song_id]
            self._persist()
            return True
        return False

    def toggle_favorite(self, song_id: str) -> Optional[bool]:
        song = self._songs.get(song_id)
        if not song:
            return None
        song.favorite = not song.favorite
        song.updated_at = datetime.now().isoformat(timespec="seconds")
        self._persist()
        return song.favorite

    def search_local(self, query: str = "", favorites_only: bool = False, lang: str = "ALL") -> List[SongRecord]:
        q = query.strip().lower()
        out: List[SongRecord] = []
        for s in self.all_songs():
            if favorites_only and not s.favorite:
                continue
            if lang != "ALL" and s.language != lang:
                continue
            if q:
                hay = f"{s.title} {s.artist} {s.album} {' '.join(s.tags)}".lower()
                if q not in hay:
                    # Also match inside lyrics / Korean pronunciation!
                    lyr_match = any(
                        q in l.text.lower() or q in l.pronunciation.lower()
                        for l in s.lines[:40]
                    )
                    if not lyr_match:
                        continue
            out.append(s)
        return out

    # ---- Cover Art Cache ----

    def cache_cover(self, url: str) -> Optional[Path]:
        if not url:
            return None
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        target = self.covers_dir / f"{key}.jpg"
        if target.exists() and target.stat().st_size > 200:
            return target
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            if len(data) > 200:
                target.write_bytes(data)
                return target
        except Exception:
            pass
        return None

    # ---- Import / Export ----

    def export_library_json(self, dest_path: Path) -> int:
        payload = {
            "app": "Lyra",
            "schema_version": 1,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "songs": [s.to_dict() for s in self.all_songs()],
        }
        dest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return len(self._songs)

    def import_library_json(self, src_path: Path) -> int:
        payload = json.loads(src_path.read_text(encoding="utf-8"))
        items = payload.get("songs", []) if isinstance(payload, dict) else payload
        added = 0
        for item in items:
            song = SongRecord.from_dict(item)
            self.save_song(song)
            added += 1
        return added

    def export_song_text(self, song: SongRecord, dest_path: Path, fmt: str = "txt") -> None:
        if fmt == "lrc":
            dest_path.write_text(song.to_lrc(include_pronunciation=True), encoding="utf-8")
        elif fmt == "json":
            dest_path.write_text(
                json.dumps(song.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        else:
            blocks = [
                f"{song.title} — {song.artist}",
                f"앨범: {song.album}" if song.album else "",
                f"출처: {song.credibility_label or song.source}",
                "-" * 42,
                "",
            ]
            for l in song.lines:
                if not l.text:
                    blocks.append("")
                    continue
                blocks.append(l.text)
                if l.pronunciation and l.pronunciation != l.text:
                    blocks.append(f"  {l.pronunciation}")
                if l.translation:
                    blocks.append(f"  [{l.translation}]")
            dest_path.write_text("\n".join(b for b in blocks if b is not None), encoding="utf-8")

    def open_library_folder(self) -> None:
        os.startfile(str(self.library_path.parent))
