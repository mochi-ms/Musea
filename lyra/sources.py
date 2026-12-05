"""Multi-Source Authoritative Lyrics & Metadata Research Engine for Lyra.

Authoritative sources queried cleanly in parallel:
1. NAVER VIBE Official Music API (Korea's official streaming catalog: Korean query resolution,
   official synced & plain lyrics, high-res album art, official lyricist/composer credits)
2. LRCLIB Open Synced Lyrics DB (Global authoritative open synced LRC & plain lyrics repository:
   excellent for J-pop, anime, global pop, indie, game OSTs)
3. iTunes Search API / Deezer API (High-res album artwork & canonical metadata enrichment)
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

from .models import LyricLine, SearchCandidate, SongRecord
from .pronunciation import get_pronunciation_engine

USER_AGENT_LYRA = "LyraLyricsStudio/1.0 (https://github.com/lyra-lyrics)"
USER_AGENT_WEB = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _http_get_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 8.0):
    h = {"User-Agent": USER_AGENT_LYRA, "Accept": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


# ---------------------------------------------------------------------------
# LRC & VIBE Synced Lyrics Parsers
# ---------------------------------------------------------------------------

RE_LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")


def parse_lrc_lyrics(synced_text: str) -> List[LyricLine]:
    """Parse standard [mm:ss.xx] LRC formatted lyrics into sorted LyricLine objects."""
    lines: List[LyricLine] = []
    for raw in synced_text.splitlines():
        matches = list(RE_LRC_TIME.finditer(raw))
        if not matches:
            continue
        lyric_body = RE_LRC_TIME.sub("", raw).strip()
        if not lyric_body:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_str = m.group(3) or "0"
            if len(frac_str) == 2:
                frac = int(frac_str) / 100.0
            elif len(frac_str) == 3:
                frac = int(frac_str) / 1000.0
            else:
                frac = int(frac_str) / 10.0
            t = mins * 60.0 + secs + frac
            lines.append(LyricLine(text=lyric_body, time_sec=round(t, 2)))
    lines.sort(key=lambda x: x.time_sec if x.time_sec is not None else 0.0)
    return lines


def parse_vibe_sync_lyrics(sync_text: str) -> List[LyricLine]:
    """Parse Naver VIBE syncLyric format: '0.20|Line text#3.40|Next line'."""
    if not sync_text:
        return []
    lines: List[LyricLine] = []
    # VIBE separates timed entries with '#' or newline
    entries = re.split(r"#|\r?\n", sync_text)
    for entry in entries:
        entry = entry.strip()
        if not entry or "|" not in entry:
            continue
        ts_str, text = entry.split("|", 1)
        text = text.strip()
        if not text:
            continue
        try:
            t = float(ts_str.strip())
        except ValueError:
            t = None
        lines.append(LyricLine(text=text, time_sec=round(t, 2) if t is not None else None))
    return lines


def parse_plain_lyrics(plain_text: str) -> List[LyricLine]:
    """Convert plain multi-line lyrics into LyricLine objects, preserving clean verse rhythm."""
    lines: List[LyricLine] = []
    prev_blank = False
    for raw in plain_text.splitlines():
        cleaned = raw.strip()
        if not cleaned:
            # Keep single blank spacer between verses, collapse consecutive blanks
            if lines and not prev_blank:
                lines.append(LyricLine(text=""))
                prev_blank = True
            continue
        lines.append(LyricLine(text=cleaned))
        prev_blank = False
    # Strip trailing blank line
    while lines and not lines[-1].text:
        lines.pop()
    return lines


def _parse_playtime(play_time: str) -> float:
    """Convert 'MM:SS' string to seconds."""
    if not play_time or ":" not in str(play_time):
        return 0.0
    try:
        parts = str(play_time).split(":")
        return float(int(parts[0]) * 60 + int(parts[1]))
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Source 1: NAVER VIBE Official Catalog
# ---------------------------------------------------------------------------

def search_vibe(query: str, limit: int = 8) -> List[SearchCandidate]:
    """Search Naver VIBE official music catalog (supports Korean queries for foreign songs!)."""
    url = f"https://apis.naver.com/vibeWeb/musicapiweb/v4/searchall?query={urllib.parse.quote(query)}"
    data = _http_get_json(
        url,
        headers={"User-Agent": USER_AGENT_WEB, "Referer": "https://vibe.naver.com/"},
        timeout=7.0,
    )
    tracks = (
        data.get("response", {})
        .get("result", {})
        .get("trackResult", {})
        .get("tracks", [])
    )
    candidates: List[SearchCandidate] = []
    for t in tracks[:limit]:
        tid = str(t.get("trackId", ""))
        title = str(t.get("trackTitle", "")).strip()
        artists = ", ".join(a.get("artistName", "") for a in t.get("artists", []) if a.get("artistName"))
        album_obj = t.get("album", {}) or {}
        album = str(album_obj.get("albumTitle", "")).strip()
        cover_url = str(album_obj.get("imageUrl", "")).strip()
        has_lyric = bool(t.get("hasLyric", False))
        duration = _parse_playtime(t.get("playTime", ""))
        if not tid or not title:
            continue
        candidates.append(
            SearchCandidate(
                source="NAVER VIBE",
                source_id=tid,
                title=title,
                artist=artists or "Unknown Artist",
                album=album,
                duration_sec=duration,
                cover_url=cover_url,
                has_sync=has_lyric,  # VIBE usually provides sync when hasLyric is True
                has_lyrics=has_lyric,
                credibility_score=98 if has_lyric else 72,
                credibility_label="NAVER VIBE 공식 음원 DB",
            )
        )
    return candidates


def fetch_vibe_lyrics(candidate: SearchCandidate) -> Tuple[List[LyricLine], bool, Dict[str, List[str]]]:
    """Fetch official lyrics, synced timestamps, and song credits for a Naver VIBE track."""
    url = f"https://apis.naver.com/vibeWeb/musicapiweb/track/{candidate.source_id}/info"
    data = _http_get_json(
        url,
        headers={"User-Agent": USER_AGENT_WEB, "Referer": "https://vibe.naver.com/"},
        timeout=8.0,
    )
    ti = data.get("response", {}).get("result", {}).get("trackInformation", {})
    credits: Dict[str, List[str]] = {}
    for key, label in [("lyricWriters", "작사"), ("composers", "작곡"), ("arrangers", "편곡")]:
        items = ti.get(key) or []
        names = [x.get("artistName") or x.get("name") or str(x) for x in items if x]
        names = [n for n in names if n and not n.startswith("{")]
        if names:
            credits[label] = names

    sync_raw = ti.get("syncLyric") or ""
    plain_raw = ti.get("lyric") or ""

    if sync_raw and "|" in sync_raw:
        lines = parse_vibe_sync_lyrics(sync_raw)
        if lines:
            return lines, True, credits

    if plain_raw:
        lines = parse_plain_lyrics(plain_raw)
        if lines:
            return lines, False, credits

    return [], False, credits


# ---------------------------------------------------------------------------
# Source 2: LRCLIB Open Authoritative Synced Lyrics Database
# ---------------------------------------------------------------------------

def search_lrclib(query: str, limit: int = 8) -> List[SearchCandidate]:
    """Search LRCLIB global open synced lyrics repository."""
    url = f"https://lrclib.net/api/search?q={urllib.parse.quote(query)}"
    items = _http_get_json(url, timeout=7.5)
    if not isinstance(items, list):
        return []

    candidates: List[SearchCandidate] = []
    for item in items:
        if item.get("instrumental"):
            continue
        synced = str(item.get("syncedLyrics") or "").strip()
        plain = str(item.get("plainLyrics") or "").strip()
        if not synced and not plain:
            continue
        title = str(item.get("trackName") or item.get("name") or "").strip()
        artist = str(item.get("artistName") or "Unknown Artist").strip()
        album = str(item.get("albumName") or "").strip()
        dur = float(item.get("duration") or 0.0)
        has_sync = bool(synced)

        candidates.append(
            SearchCandidate(
                source="LRCLIB",
                source_id=str(item.get("id", "")),
                title=title,
                artist=artist,
                album=album,
                duration_sec=dur,
                cover_url="",
                has_sync=has_sync,
                has_lyrics=True,
                credibility_score=91 if has_sync else 82,
                credibility_label="LRCLIB 공식 싱크 DB" if has_sync else "LRCLIB 가사 DB",
                raw_plain_lyrics=plain,
                raw_synced_lyrics=synced,
            )
        )
        if len(candidates) >= limit:
            break
    return candidates


# ---------------------------------------------------------------------------
# Source 3: High-Res Album Cover Enrichment (iTunes / Deezer)
# ---------------------------------------------------------------------------

def fetch_artwork_url(title: str, artist: str) -> str:
    """Resolve crisp high-resolution album cover art from iTunes or Deezer."""
    clean_title = re.sub(r"\s*[\(\[（【].*?[\)\]）】]", "", title).strip() or title
    q = urllib.parse.quote(f"{artist} {clean_title}".strip())

    # Try iTunes US first (gives crisp 600x600 square covers)
    try:
        data = _http_get_json(
            f"https://itunes.apple.com/search?term={q}&entity=song&limit=2&country=US",
            timeout=4.5,
        )
        results = data.get("results") or []
        if results:
            art = results[0].get("artworkUrl100", "")
            if art:
                return art.replace("100x100bb", "600x600bb")
    except Exception:
        pass

    # Fallback: Deezer public search
    try:
        data = _http_get_json(f"https://api.deezer.com/search?q={q}&limit=2", timeout=4.5)
        items = data.get("data") or []
        if items:
            alb = items[0].get("album") or {}
            return alb.get("cover_big") or alb.get("cover_medium") or ""
    except Exception:
        pass

    return ""


# ---------------------------------------------------------------------------
# Unified Multi-Source Research Orchestrator
# ---------------------------------------------------------------------------

def _normalize_key(title: str, artist: str) -> str:
    t = re.sub(r"[\s\(\)\[\]「」『』\-_.,!?'\"~]+", "", title.lower())
    a = re.sub(r"[\s\(\)\[\]\-_.,!?'\"~]+", "", artist.lower())
    return f"{t[:24]}|{a[:16]}"


class LyricsResearchService:
    """Coordinates parallel authoritative searches, cover art enrichment, and Korean pronunciation."""

    def search(self, query: str) -> List[SearchCandidate]:
        """Search authoritative sources in parallel and return ranked candidates."""
        q = query.strip()
        if not q:
            return []

        vibe_results: List[SearchCandidate] = []
        lrc_results: List[SearchCandidate] = []

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_vibe = pool.submit(self._safe_search_vibe, q)
            f_lrc = pool.submit(self._safe_search_lrclib, q)
            vibe_results = f_vibe.result()
            lrc_results = f_lrc.result()

        # If VIBE found a canonical foreign title (e.g., query was "요아소비 아이돌" -> "アイドル YOASOBI"),
        # also run a quick secondary LRCLIB lookup with the canonical title if LRCLIB returned nothing!
        if vibe_results and not lrc_results:
            top = vibe_results[0]
            clean_title = re.sub(r"\s*\(.*?\)", "", top.title).strip()
            canonical_q = f"{top.artist} {clean_title}".strip()
            if canonical_q.lower() != q.lower():
                lrc_results = self._safe_search_lrclib(canonical_q, limit=5)

        # Share high-res cover art across matching VIBE/LRCLIB candidates
        cover_by_artist: Dict[str, str] = {}
        for c in vibe_results:
            if c.cover_url:
                cover_by_artist[c.artist.lower()] = c.cover_url

        for c in lrc_results:
            if not c.cover_url and c.artist.lower() in cover_by_artist:
                c.cover_url = cover_by_artist[c.artist.lower()]

        # Combine and rank: prefer tracks WITH lyrics, higher credibility, sync support
        combined = [c for c in vibe_results if c.has_lyrics] + lrc_results
        # Include VIBE tracks without lyrics only if very few total results
        if len(combined) < 4:
            combined.extend([c for c in vibe_results if not c.has_lyrics])

        # Deduplicate near-identical entries from the same source
        seen = set()
        deduped: List[SearchCandidate] = []
        for c in combined:
            k = (c.source, _normalize_key(c.title, c.artist))
            if k in seen:
                continue
            seen.add(k)
            deduped.append(c)

        # Sort by credibility score descending while keeping VIBE official top match high
        deduped.sort(key=lambda c: (c.credibility_score, c.has_sync), reverse=True)

        # Enrich missing cover art for top 3 LRCLIB-only results in parallel
        need_art = [c for c in deduped[:4] if not c.cover_url]
        if need_art:
            with ThreadPoolExecutor(max_workers=len(need_art)) as pool:
                futs = {pool.submit(fetch_artwork_url, c.title, c.artist): c for c in need_art}
                for fut in as_completed(futs):
                    cand = futs[fut]
                    try:
                        url = fut.result()
                        if url:
                            cand.cover_url = url
                    except Exception:
                        pass

        return deduped[:14]

    def load_song(
        self,
        candidate: SearchCandidate,
        include_translation: bool = False,
    ) -> SongRecord:
        """Fetch full lyrics for a candidate and generate Korean pronunciation (+ optional translation)."""
        lines: List[LyricLine] = []
        has_sync = False
        credits: Dict[str, List[str]] = dict(candidate.credits)
        cover_url = candidate.cover_url

        if candidate.source == "NAVER VIBE":
            lines, has_sync, credits = fetch_vibe_lyrics(candidate)
            # Fallback to LRCLIB if VIBE lyric payload was unexpectedly empty
            if not lines:
                clean_title = re.sub(r"\s*\(.*?\)", "", candidate.title).strip()
                fallbacks = self._safe_search_lrclib(f"{candidate.artist} {clean_title}", limit=3)
                if fallbacks:
                    fb = fallbacks[0]
                    if fb.raw_synced_lyrics:
                        lines = parse_lrc_lyrics(fb.raw_synced_lyrics)
                        has_sync = True
                    elif fb.raw_plain_lyrics:
                        lines = parse_plain_lyrics(fb.raw_plain_lyrics)
        elif candidate.source == "LRCLIB":
            if candidate.raw_synced_lyrics:
                lines = parse_lrc_lyrics(candidate.raw_synced_lyrics)
                has_sync = bool(lines)
            if not lines and candidate.raw_plain_lyrics:
                lines = parse_plain_lyrics(candidate.raw_plain_lyrics)
                has_sync = False

        if not cover_url:
            cover_url = fetch_artwork_url(candidate.title, candidate.artist)

        engine = get_pronunciation_engine()
        detected_lang, lines = engine.enrich_lines(lines, lang_hint="AUTO")

        if include_translation and lines:
            engine.translate_lines_to_korean(lines, lang_hint=detected_lang)

        return SongRecord(
            title=candidate.title,
            artist=candidate.artist,
            album=candidate.album,
            language=detected_lang,
            duration_sec=candidate.duration_sec,
            cover_url=cover_url,
            source=candidate.source,
            source_id=candidate.source_id,
            credibility_label=candidate.credibility_label,
            has_sync=has_sync,
            credits=credits,
            lines=lines,
        )

    def fetch_translation_for_song(self, song: SongRecord) -> SongRecord:
        """Populate Korean translation lines on an existing SongRecord."""
        engine = get_pronunciation_engine()
        engine.translate_lines_to_korean(song.lines, lang_hint=song.language)
        return song

    @staticmethod
    def _safe_search_vibe(q: str, limit: int = 8) -> List[SearchCandidate]:
        try:
            return search_vibe(q, limit=limit)
        except Exception:
            return []

    @staticmethod
    def _safe_search_lrclib(q: str, limit: int = 8) -> List[SearchCandidate]:
        try:
            return search_lrclib(q, limit=limit)
        except Exception:
            return []


_SERVICE: Optional[LyricsResearchService] = None


def get_research_service() -> LyricsResearchService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = LyricsResearchService()
    return _SERVICE
