"""Unified YouTube Audio Streaming, Real-Time Lyric Sync & Volume Controller (v3.0).

Upgrades in v3.0:
- Uses strict 5-factor YouTube Innertube Studio Master Matcher (`find_best_youtube_tracks`):
  guarantees correct artist, title, language/version (e.g. Japanese 'ほうき星' vs Korean '혜성'),
  and 'Provided to YouTube' Studio Art Track master audio matching synced lyric durations!
- Exposes top 6 scored `YouTubeCandidate`s (`youtube_candidates_changed`) so the user can
  switch between Studio Master, Official MV, Alternate Language, Acoustic, or Live in 1 click!
- Adds `snap_sync_to_line(index)`: 1-click instant sync calibration to lock ANY custom MV/cover
  timeline directly onto the active lyric line!
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer

from .models import SongRecord
from .youtube_search import YouTubeCandidate, find_best_youtube_tracks

RE_YT_ID = re.compile(
    r"(?:v=|youtu\.be/|youtube\.com/(?:embed/|shorts/|live/))([A-Za-z0-9_-]{11})"
)


def normalize_youtube_url(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    m = RE_YT_ID.search(s)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return f"https://www.youtube.com/watch?v={s}"
    if s.startswith("http://") or s.startswith("https://"):
        return s
    return ""


class AudioSyncController(QObject):
    """Single shared playback, YouTube streaming, volume, candidate picker, and lyric-sync engine."""

    song_changed = Signal(object)              # SongRecord
    playing_changed = Signal(bool)             # is_playing
    position_changed = Signal(float, float)    # elapsed_sec, duration_sec
    active_line_changed = Signal(int)          # lyric index (-1 if none)
    volume_changed = Signal(int, bool)         # volume 0..100, muted
    sync_offset_changed = Signal(float)        # seconds
    youtube_status_changed = Signal(str, str)  # state ("none"|"loading"|"ready"|"error"), message
    youtube_linked = Signal(str, str)          # canonical_url, yt_title
    youtube_candidates_changed = Signal(list)  # List[YouTubeCandidate]
    unsynced_scroll_step = Signal(int)

    _resolve_finished = Signal(int, bool, str, str, str, float, str)
    _candidates_found = Signal(int, list, bool)  # token, List[YouTubeCandidate], autoplay

    def __init__(self, initial_volume: int = 65, initial_muted: bool = False, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=3)
        self._resolve_token = 0
        self._stream_cache: Dict[str, Tuple[str, str, float, float]] = {}

        self._song: Optional[SongRecord] = None
        self._yt_candidates: List[YouTubeCandidate] = []
        self._audio_ready = False
        self._audio_loading = False
        self._autoplay_after_load = False
        self._playing = False
        self._elapsed_sec = 0.0
        self._duration_sec = 180.0
        self._sync_offset = 0.0
        self._active_idx = -1
        self._auto_scroll_speed = 28.0

        self._volume_pct = max(0, min(100, int(initial_volume)))
        self._muted = bool(initial_muted)

        self._audio_out = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio_out)
        self._apply_audio_volume()

        self._player.positionChanged.connect(self._on_media_position)
        self._player.durationChanged.connect(self._on_media_duration)
        self._player.playbackStateChanged.connect(self._on_media_state)
        self._player.mediaStatusChanged.connect(self._on_media_status)
        self._player.errorOccurred.connect(self._on_media_error)

        self._fallback_timer = QTimer(self)
        self._fallback_timer.setInterval(50)
        self._fallback_timer.timeout.connect(self._on_fallback_tick)

        self._resolve_finished.connect(self._on_resolve_finished)
        self._candidates_found.connect(self._on_candidates_found)

    @property
    def current_song(self) -> Optional[SongRecord]:
        return self._song

    @property
    def youtube_candidates(self) -> List[YouTubeCandidate]:
        return list(self._yt_candidates)

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def has_audio(self) -> bool:
        return self._audio_ready

    @property
    def volume(self) -> int:
        return self._volume_pct

    @property
    def muted(self) -> bool:
        return self._muted

    @property
    def elapsed_sec(self) -> float:
        return self._elapsed_sec

    @property
    def duration_sec(self) -> float:
        return self._duration_sec

    @property
    def sync_offset(self) -> float:
        return self._sync_offset

    def set_auto_scroll_speed(self, px_per_sec: float) -> None:
        self._auto_scroll_speed = max(8.0, float(px_per_sec))

    # ------------------------------------------------------------------
    # Song Loading & Strict YouTube Linking
    # ------------------------------------------------------------------

    def set_song(self, song: SongRecord, autoplay_if_linked: bool = False) -> None:
        self.stop_and_reset(emit_clear=False)
        self._resolve_token += 1
        self._song = song
        self._yt_candidates = []
        self._sync_offset = float(song.sync_offset or 0.0)
        self._audio_ready = False
        self._audio_loading = False
        self._player.setSource(QUrl())

        dur = song.duration_sec
        if not dur and song.lines:
            timed = [l.time_sec for l in song.lines if l.time_sec is not None]
            if timed:
                dur = max(timed) + 6.0
        self._duration_sec = max(1.0, dur or 180.0)
        self._elapsed_sec = 0.0
        self._active_idx = -1

        self.song_changed.emit(song)
        self.youtube_candidates_changed.emit([])
        self.sync_offset_changed.emit(self._sync_offset)
        self.position_changed.emit(0.0, self._duration_sec)
        self.active_line_changed.emit(-1)

        if song.youtube_url:
            self.link_youtube_url(song.youtube_url, autoplay=autoplay_if_linked)
        else:
            self.youtube_status_changed.emit("none", "유튜브 링크 미연동 (타이머 모드)")

    def link_youtube_url(self, raw_url: str, autoplay: bool = True) -> None:
        canon = normalize_youtube_url(raw_url)
        if not canon:
            self.youtube_status_changed.emit("error", "올바른 유튜브 링크를 입력해 주세요")
            return
        self._start_stream_extract(canon, autoplay=autoplay)

    def select_youtube_candidate(self, cand: YouTubeCandidate, autoplay: bool = True) -> None:
        """Switch directly to a specific YouTubeCandidate chosen by the user."""
        self._start_stream_extract(cand.url, autoplay=autoplay, known_title=cand.title, known_dur=cand.duration_sec)

    def auto_match_youtube(self, autoplay: bool = True) -> None:
        """Find best Studio Master Art Track matching artist, title, language & duration."""
        if not self._song:
            return
        self._resolve_token += 1
        token = self._resolve_token
        self._audio_ready = False
        self._audio_loading = True
        self._fallback_timer.stop()
        self._player.stop()
        self.youtube_status_changed.emit("loading", "유튜브 공식 마스터 음원 정밀 매칭 중...")
        song_ref = self._song
        self._pool.submit(self._find_candidates_worker, token, song_ref, autoplay)

    def fetch_youtube_candidates_only(self) -> None:
        """Populate candidate switcher menu without interrupting current playback."""
        if not self._song:
            return
        token = self._resolve_token
        song_ref = self._song

        def _worker():
            cands = find_best_youtube_tracks(song_ref, limit=6)
            if token == self._resolve_token:
                self._yt_candidates = cands
                self.youtube_candidates_changed.emit(cands)

        self._pool.submit(_worker)

    def _find_candidates_worker(self, token: int, song: SongRecord, autoplay: bool) -> None:
        try:
            cands = find_best_youtube_tracks(song, limit=6)
        except Exception:
            cands = []
        self._candidates_found.emit(token, cands, autoplay)

    def _on_candidates_found(self, token: int, cands: List[YouTubeCandidate], autoplay: bool) -> None:
        if token != self._resolve_token:
            return
        self._yt_candidates = cands
        self.youtube_candidates_changed.emit(cands)

        # Strict minimum relevance guard: never attach a garbage unrelated video!
        valid = [c for c in cands if c.score > -40.0]
        if not valid:
            self._audio_loading = False
            self.youtube_status_changed.emit(
                "error",
                "정확히 일치하는 공식 음원을 못 찾았습니다. 유튜브 링크를 직접 붙여넣어 주세요.",
            )
            return

        best = valid[0]
        self._start_stream_extract(
            best.url,
            autoplay=autoplay,
            known_title=best.title,
            known_dur=best.duration_sec,
        )

    def unlink_youtube(self) -> None:
        self._resolve_token += 1
        self.stop_and_reset()
        self._audio_ready = False
        self._audio_loading = False
        self._player.setSource(QUrl())
        if self._song:
            self._song.youtube_url = ""
            self._song.youtube_title = ""
        self.youtube_status_changed.emit("none", "유튜브 연동 해제됨")

    def _start_stream_extract(
        self,
        canon_url: str,
        autoplay: bool,
        known_title: str = "",
        known_dur: float = 0.0,
    ) -> None:
        self._resolve_token += 1
        token = self._resolve_token
        self._autoplay_after_load = autoplay
        self._audio_ready = False
        self._audio_loading = True
        self._fallback_timer.stop()
        self._player.stop()

        if canon_url in self._stream_cache:
            stream_url, yt_title, dur, ts = self._stream_cache[canon_url]
            if time.time() - ts < 9000:
                self._on_resolve_finished(token, True, canon_url, stream_url, yt_title, dur, "")
                return

        self.youtube_status_changed.emit("loading", "오디오 스트림 연결 중...")
        self._pool.submit(self._ytdlp_extract_stream, token, canon_url, known_title, known_dur)

    def _ytdlp_extract_stream(self, token: int, canon_url: str, known_title: str, known_dur: float) -> None:
        try:
            import yt_dlp

            opts = {
                "format": "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best",
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": True,
                "socket_timeout": 12,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(canon_url, download=False)
                if "entries" in info and info["entries"]:
                    info = info["entries"][0]
                stream_url = str(info.get("url") or "")
                vid = str(info.get("id") or "")
                final_url = f"https://www.youtube.com/watch?v={vid}" if vid else canon_url
                yt_title = str(info.get("title") or known_title or "YouTube Audio")
                dur = float(info.get("duration") or known_dur or 0.0)

            if not stream_url:
                self._resolve_finished.emit(token, False, "", "", "", 0.0, "오디오 스트림 URL을 추출할 수 없습니다")
                return
            self._resolve_finished.emit(token, True, final_url, stream_url, yt_title, dur, "")
        except Exception as exc:
            short_err = str(exc).splitlines()[0][:90]
            self._resolve_finished.emit(token, False, "", "", "", 0.0, f"유튜브 연결 오류: {short_err}")

    def _on_resolve_finished(
        self,
        token: int,
        ok: bool,
        canon_url: str,
        stream_url: str,
        yt_title: str,
        dur: float,
        error_msg: str,
    ) -> None:
        if token != self._resolve_token:
            return
        self._audio_loading = False
        if not ok:
            self._audio_ready = False
            self.youtube_status_changed.emit("error", error_msg)
            return

        self._stream_cache[canon_url] = (stream_url, yt_title, dur, time.time())
        if self._song:
            self._song.youtube_url = canon_url
            self._song.youtube_title = yt_title
        if dur > 0:
            self._duration_sec = dur
            self.position_changed.emit(self._elapsed_sec, self._duration_sec)

        self._audio_ready = True
        self._player.setSource(QUrl(stream_url))
        self.youtube_linked.emit(canon_url, yt_title)
        self.youtube_status_changed.emit("ready", f"연동됨 · {yt_title}")

        if self._autoplay_after_load:
            self.play()

    # ------------------------------------------------------------------
    # Playback, Seeking & 1-Click Instant Sync Calibration
    # ------------------------------------------------------------------

    def play(self) -> None:
        if not self._song:
            return
        if self._audio_ready:
            self._fallback_timer.stop()
            self._player.play()
            self._set_playing_state(True)
        else:
            self._fallback_timer.start()
            self._set_playing_state(True)

    def pause(self) -> None:
        if self._audio_ready:
            self._player.pause()
        self._fallback_timer.stop()
        self._set_playing_state(False)

    def toggle_play(self) -> None:
        if self._playing:
            self.pause()
        else:
            self.play()

    def stop_and_reset(self, emit_clear: bool = True) -> None:
        self._fallback_timer.stop()
        self._player.stop()
        self._elapsed_sec = 0.0
        self._active_idx = -1
        self._set_playing_state(False)
        if emit_clear:
            self.position_changed.emit(0.0, self._duration_sec)
            self.active_line_changed.emit(-1)

    def seek_seconds(self, sec: float) -> None:
        sec = max(0.0, min(self._duration_sec, float(sec)))
        self._elapsed_sec = sec
        if self._audio_ready:
            self._player.setPosition(int(sec * 1000))
        self.position_changed.emit(self._elapsed_sec, self._duration_sec)
        self._update_active_lyric_from_time(self._elapsed_sec)

    def seek_to_line(self, index: int) -> None:
        if not self._song or index < 0 or index >= len(self._song.lines):
            return
        line = self._song.lines[index]
        if line.time_sec is not None:
            target = max(0.0, line.time_sec - self._sync_offset)
            self.seek_seconds(target)
        else:
            self._active_idx = index
            self.active_line_changed.emit(index)

    def snap_sync_to_line(self, index: int) -> Optional[float]:
        """1-Click Sync Calibration: lock the given lyric line to the current audio position!

        If an MV has e.g. a 14.2s intro, right-clicking line 1 when the singer starts singing
        instantly computes sync_offset = line.time_sec - elapsed_sec so the entire song locks in!
        """
        if not self._song or index < 0 or index >= len(self._song.lines):
            return None
        line = self._song.lines[index]
        if line.time_sec is None:
            return None
        self._sync_offset = round(line.time_sec - self._elapsed_sec, 2)
        self._song.sync_offset = self._sync_offset
        self.sync_offset_changed.emit(self._sync_offset)
        self._active_idx = index
        self.active_line_changed.emit(index)
        return self._sync_offset

    def nudge_sync(self, delta_sec: float) -> None:
        self._sync_offset = round(self._sync_offset + delta_sec, 2)
        if self._song:
            self._song.sync_offset = self._sync_offset
        self.sync_offset_changed.emit(self._sync_offset)
        self._update_active_lyric_from_time(self._elapsed_sec)

    # ------------------------------------------------------------------
    # Volume & Mute Controls (Perceptual Logarithmic Curve)
    # ------------------------------------------------------------------

    def set_volume(self, pct: int) -> None:
        pct = max(0, min(100, int(pct)))
        self._volume_pct = pct
        if pct > 0 and self._muted:
            self._muted = False
        self._apply_audio_volume()
        self.volume_changed.emit(self._volume_pct, self._muted)

    def adjust_volume(self, delta: int) -> None:
        self.set_volume(self._volume_pct + delta)

    def toggle_mute(self) -> None:
        self._muted = not self._muted
        self._apply_audio_volume()
        self.volume_changed.emit(self._volume_pct, self._muted)

    def _apply_audio_volume(self) -> None:
        self._audio_out.setMuted(self._muted)
        linear = self._volume_pct / 100.0
        perceptual = QAudio.convertVolume(
            linear,
            QAudio.VolumeScale.LogarithmicVolumeScale,
            QAudio.VolumeScale.LinearVolumeScale,
        )
        self._audio_out.setVolume(float(perceptual))

    # ------------------------------------------------------------------
    # Internal QtMultimedia & Timer Handlers
    # ------------------------------------------------------------------

    def _set_playing_state(self, playing: bool) -> None:
        if self._playing != playing:
            self._playing = playing
            self.playing_changed.emit(playing)

    def _on_media_position(self, pos_ms: int) -> None:
        if not self._audio_ready:
            return
        self._elapsed_sec = pos_ms / 1000.0
        self.position_changed.emit(self._elapsed_sec, self._duration_sec)
        self._update_active_lyric_from_time(self._elapsed_sec)

    def _on_media_duration(self, dur_ms: int) -> None:
        if dur_ms > 0:
            self._duration_sec = dur_ms / 1000.0
            self.position_changed.emit(self._elapsed_sec, self._duration_sec)

    def _on_media_state(self, state: QMediaPlayer.PlaybackState) -> None:
        self._set_playing_state(state == QMediaPlayer.PlaybackState.PlayingState)

    def _on_media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._set_playing_state(False)
            self._active_idx = -1
            self.active_line_changed.emit(-1)

    def _on_media_error(self, error, msg: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            self._audio_ready = False
            self._set_playing_state(False)
            self.youtube_status_changed.emit("error", f"오디오 재생 오류: {msg[:80]}")

    def _on_fallback_tick(self) -> None:
        if not self._song:
            self._fallback_timer.stop()
            return
        self._elapsed_sec += 0.05
        self.position_changed.emit(self._elapsed_sec, self._duration_sec)
        if self._song.has_sync:
            self._update_active_lyric_from_time(self._elapsed_sec)
        else:
            step = max(1, int(self._auto_scroll_speed * 0.05))
            self.unsynced_scroll_step.emit(step)

    def _update_active_lyric_from_time(self, elapsed_sec: float) -> None:
        if not self._song or not self._song.has_sync:
            return
        t = elapsed_sec + self._sync_offset
        idx = -1
        for i, line in enumerate(self._song.lines):
            if line.time_sec is not None and line.time_sec <= t:
                idx = i
            elif line.time_sec is not None and line.time_sec > t:
                break
        if idx != self._active_idx:
            self._active_idx = idx
            self.active_line_changed.emit(idx)
