"""Multi-Source Authoritative Lyrics & YouTube-Anchored Song Research Engine (v3.0).

Research pipeline running in parallel:
1. NAVER VIBE Official Music DB (Korean queries, K-pop, licensed JP/EN official synced lyrics & credits)
2. LRCLIB Open Global Synced Lyrics DB (huge anime, J-pop, rock, global synced LRC catalog)
3. YouTube Smart Song Resolver (Innertube WEB Search + Content-ID Music Attribution cards!)
   -> Resolves vague, anime, or misspelled Korean queries (e.g. '나루토 위아 파이팅 빌리버',
      '나루토 go', '진격의 거인 심장을 바쳐라') into canonical (artist, title) and cross-queries
      LRCLIB + VIBE for official synced lyrics!
4. iTunes / Deezer Official Metadata & High-Res Album Cover Enrichment
5. Lyrics.ovh fallback if all primary lyric DBs miss an obscure track
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

from .models import LyricLine, SearchCandidate, SongRecord
from .pronunciation import RE_HANGUL, RE_HANZI, RE_KANA, RE_LATIN, get_pronunciation_engine
from .youtube_search import (
    parse_yt_title_to_artist_title,
    yt_extract_music_card,
    yt_innertube_search,
)

USER_AGENT_LYRA = "LyraLyricsStudio/2.1 (https://github.com/mochi-ms/Musea)"
USER_AGENT_WEB = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Junk/tribute/karaoke indicators that should NEVER outrank real official tracks with lyrics
JUNK_COVER_KEYWORDS = (
    "anime collection", "tribute", "karaoke", "music box", "lullaby",
    "8-bit", "8bit", "ringtone", "piano version", "piano cover",
    "guitar cover", "performed by", "made famous by", "originally performed",
    "instrumental", "(inst.)", "(mr)", "off vocal", "karaoke version",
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
    if not sync_text:
        return []
    lines: List[LyricLine] = []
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
    lines: List[LyricLine] = []
    prev_blank = False
    for raw in plain_text.splitlines():
        cleaned = raw.strip()
        if not cleaned:
            if lines and not prev_blank:
                lines.append(LyricLine(text=""))
                prev_blank = True
            continue
        lines.append(LyricLine(text=cleaned))
        prev_blank = False
    while lines and not lines[-1].text:
        lines.pop()
    return lines


def _parse_playtime(play_time: str) -> float:
    if not play_time or ":" not in str(play_time):
        return 0.0
    try:
        parts = str(play_time).split(":")
        return float(int(parts[0]) * 60 + int(parts[1]))
    except Exception:
        return 0.0


def _is_junk_cover(title: str, artist: str, album: str, user_query: str) -> bool:
    hay = f"{title} {artist} {album}".lower()
    q_low = user_query.lower()
    for kw in JUNK_COVER_KEYWORDS:
        if kw in hay and kw not in q_low:
            return True
    return False


# ---------------------------------------------------------------------------
# Source 1: NAVER VIBE Official Catalog
# ---------------------------------------------------------------------------

def search_vibe(query: str, limit: int = 8) -> List[SearchCandidate]:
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

        is_junk = _is_junk_cover(title, artists, album, query)
        score = 98 if has_lyric else 45
        if is_junk:
            score -= 48

        candidates.append(
            SearchCandidate(
                source="NAVER VIBE",
                source_id=tid,
                title=title,
                artist=artists or "Unknown Artist",
                album=album,
                duration_sec=duration,
                cover_url=cover_url,
                has_sync=has_lyric,
                has_lyrics=has_lyric,
                credibility_score=score,
                credibility_label="NAVER VIBE 공식 DB" if not is_junk else "VIBE 커버/연주",
            )
        )
    return candidates


def fetch_vibe_lyrics(candidate: SearchCandidate) -> Tuple[List[LyricLine], bool, Dict[str, List[str]], str]:
    """Fetch official lyrics, synced timestamps, credits, and raw plain text hint from VIBE."""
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
            return lines, True, credits, plain_raw

    if plain_raw:
        lines = parse_plain_lyrics(plain_raw)
        if lines:
            return lines, False, credits, plain_raw

    return [], False, credits, plain_raw


# ---------------------------------------------------------------------------
# Source 2: LRCLIB Open Authoritative Synced Lyrics Database
# ---------------------------------------------------------------------------

def search_lrclib(query: str, limit: int = 10, user_query: str = "") -> List[SearchCandidate]:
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
        body = synced or plain

        # Prefer authentic native-script Japanese/Korean lyrics over romanized-only duplicates
        has_native_cjk = bool(RE_KANA.search(body) or RE_HANGUL.search(body))
        is_junk = _is_junk_cover(title, artist, album, user_query or query)
        is_remix_or_anniv = any(
            k in title.lower()
            for k in ("anniversary", "remix", "live", "tv size", "short ver", "karaoke", "acoustic")
        ) and not any(k in (user_query or query).lower() for k in ("anniversary", "remix", "live", "acoustic"))

        is_messy_yt_rip = any(
            k in f"{title} {artist}".lower()
            for k in ("official music video", "official video", "music video", "「", "『")
        ) or (len(artist) > 36 and title.lower() == artist.lower())

        score = 93 if has_sync else 83
        if has_native_cjk:
            score += 3
        if is_messy_yt_rip:
            score -= 10
        if is_remix_or_anniv:
            score -= 9
        if is_junk:
            score -= 45
        if dur < 65:
            score -= 12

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
                credibility_score=score,
                credibility_label="LRCLIB 공식 싱크 DB" if has_sync else "LRCLIB 가사 DB",
                raw_plain_lyrics=plain,
                raw_synced_lyrics=synced,
            )
        )
        if len(candidates) >= limit:
            break
    return candidates


# ---------------------------------------------------------------------------
# Source 3: YouTube Content-ID Canonical Song Resolver (Solves Anime/Vague Queries!)
# ---------------------------------------------------------------------------

def resolve_canonical_songs_via_youtube(query: str) -> List[Tuple[str, str, str]]:
    """Use YouTube Search + Content-ID Music Cards to resolve vague/anime/misspelled queries
    like '나루토 위아 파이팅 빌리버' or '나루토 go' into official (artist, title, thumb).
    """
    yt_hits = yt_innertube_search(query, limit=6, hl="ko")
    if not yt_hits:
        return []

    resolved: List[Tuple[str, str, str]] = []
    seen = set()

    # Check YouTube official Content-ID music card on top 4 videos in parallel!
    with ThreadPoolExecutor(max_workers=4) as pool:
        fut_map = {pool.submit(yt_extract_music_card, c.video_id): c for c in yt_hits[:4]}
        for fut in as_completed(fut_map):
            cand = fut_map[fut]
            card = fut.result()
            if card:
                title, artist, _album = card
                key = f"{artist.lower()}|{title.lower()}"
                if key not in seen:
                    seen.add(key)
                    resolved.append((artist, title, cand.thumbnail_url))

    # Also extract clean (artist, title) from top 3 video titles as backup
    for cand in yt_hits[:3]:
        parsed = parse_yt_title_to_artist_title(cand.title, cand.channel)
        if parsed:
            artist, title = parsed
            key = f"{artist.lower()}|{title.lower()}"
            if key not in seen and len(title) <= 60:
                seen.add(key)
                resolved.append((artist, title, cand.thumbnail_url))

    return resolved[:4]


# ---------------------------------------------------------------------------
# Source 4: High-Res Album Cover & Fallback Plain Lyrics (iTunes / Deezer / Lyrics.ovh)
# ---------------------------------------------------------------------------

def fetch_artwork_url(title: str, artist: str) -> str:
    clean_title = re.sub(r"\s*[\(\[（【].*?[\)\]）】]", "", title).strip() or title
    q = urllib.parse.quote(f"{artist} {clean_title}".strip())

    for country in ("US", "JP"):
        try:
            data = _http_get_json(
                f"https://itunes.apple.com/search?term={q}&entity=song&limit=2&country={country}",
                timeout=4.0,
            )
            results = data.get("results") or []
            if results:
                art = results[0].get("artworkUrl100", "")
                if art:
                    return art.replace("100x100bb", "600x600bb")
        except Exception:
            pass

    try:
        data = _http_get_json(f"https://api.deezer.com/search?q={q}&limit=2", timeout=4.0)
        items = data.get("data") or []
        if items:
            alb = items[0].get("album") or {}
            return alb.get("cover_big") or alb.get("cover_medium") or ""
    except Exception:
        pass

    return ""


def fetch_lyrics_ovh_fallback(artist: str, title: str) -> List[LyricLine]:
    """Final lightweight fallback for plain English/global lyrics."""
    clean_t = re.sub(r"\s*[\(\[（【].*?[\)\]）】]", "", title).strip() or title
    clean_a = artist.split(",")[0].strip()
    if not clean_a or not clean_t:
        return []
    try:
        url = f"https://api.lyrics.ovh/v1/{urllib.parse.quote(clean_a)}/{urllib.parse.quote(clean_t)}"
        data = _http_get_json(url, timeout=5.0)
        raw = str(data.get("lyrics") or "").strip()
        if raw:
            # Strip occasional "Paroles de la chanson ..." header
            raw = re.sub(r"^Paroles de la chanson[^\n]*\n+", "", raw)
            return parse_plain_lyrics(raw)
    except Exception:
        pass
    return []


# ---------------------------------------------------------------------------
# Unified YouTube-Anchored Multi-Source Research Orchestrator (v3.0)
# ---------------------------------------------------------------------------

def _normalize_key(title: str, artist: str) -> str:
    t = re.sub(r"[\s\(\)\[\]「」『』\-_.,!?'\"~]+", "", title.lower())
    a = re.sub(r"[\s\(\)\[\]\-_.,!?'\"~]+", "", artist.lower())
    return f"{t[:24]}|{a[:16]}"


class LyricsResearchService:
    """YouTube-anchored multi-source lyrics discovery, normalization & pronunciation orchestrator."""

    def search(self, query: str) -> List[SearchCandidate]:
        q = query.strip()
        if not q:
            return []

        # Stage 1: Query VIBE + LRCLIB + YouTube Content-ID Resolver in parallel!
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_vibe = pool.submit(self._safe_search_vibe, q)
            f_lrc = pool.submit(self._safe_search_lrclib, q, 8, q)
            f_yt = pool.submit(self._safe_resolve_yt, q)
            vibe_results = f_vibe.result()
            lrc_results = f_lrc.result()
            yt_canonical = f_yt.result()

        # Stage 2: Canonical Cross-Lookup!
        # Whenever YouTube Content-ID (or VIBE) resolved a real (artist, title), query LRCLIB & VIBE with it!
        # This turns '나루토 위아 파이팅 빌리버' / '나루토 go' -> 'FLOW Go!!!' -> full official synced lyrics!
        secondary_queries: List[Tuple[str, str]] = []
        seen_sq = set()

        for artist, title, _thumb in yt_canonical[:3]:
            sq = f"{artist} {title}".strip()
            k = sq.lower()
            if k not in seen_sq and k != q.lower():
                seen_sq.add(k)
                secondary_queries.append((artist, title))

        # Also expand top VIBE track (e.g. '요아소비 아이돌' -> 'YOASOBI アイドル')
        for vc in vibe_results[:1]:
            if vc.has_lyrics and vc.credibility_score >= 80:
                ct = re.sub(r"\s*\(.*?\)", "", vc.title).strip()
                sq = f"{vc.artist} {ct}".strip()
                if sq.lower() not in seen_sq and sq.lower() != q.lower():
                    seen_sq.add(sq.lower())
                    secondary_queries.append((vc.artist, ct))

        extra_lrc: List[SearchCandidate] = []
        extra_vibe: List[SearchCandidate] = []
        if secondary_queries:
            with ThreadPoolExecutor(max_workers=6) as pool:
                lrc_futs = [
                    pool.submit(self._safe_search_lrclib, f"{a} {t}", 6, q)
                    for a, t in secondary_queries[:3]
                ]
                vibe_futs = [
                    pool.submit(self._safe_search_vibe, f"{a} {t}", 4)
                    for a, t in secondary_queries[:2]
                ]
                for fut in lrc_futs:
                    for c in fut.result():
                        # Boost canonical YouTube-resolved synced tracks!
                        c.credibility_score += 3
                        extra_lrc.append(c)
                for fut in vibe_futs:
                    extra_vibe.extend(fut.result())

        all_vibe = vibe_results + extra_vibe
        all_lrc = lrc_results + extra_lrc

        # Share cover art across matching artists
        cover_by_artist: Dict[str, str] = {}
        for c in all_vibe:
            if c.cover_url and c.credibility_score >= 70:
                cover_by_artist[c.artist.lower()] = c.cover_url

        for c in all_lrc:
            if not c.cover_url and c.artist.lower() in cover_by_artist:
                c.cover_url = cover_by_artist[c.artist.lower()]

        # Combine and strictly prefer tracks WITH real lyrics!
        with_lyrics = [c for c in all_vibe if c.has_lyrics] + all_lrc
        combined = list(with_lyrics)
        if len(combined) < 3:
            combined.extend([c for c in all_vibe if not c.has_lyrics])

        # Deduplicate keeping highest credibility version per (source, title, artist)
        best_map: Dict[Tuple[str, str], SearchCandidate] = {}
        for c in combined:
            k = (c.source, _normalize_key(c.title, c.artist))
            prev = best_map.get(k)
            if prev is None or c.credibility_score > prev.credibility_score:
                best_map[k] = c

        deduped = list(best_map.values())
        deduped.sort(key=lambda c: (c.has_lyrics, c.credibility_score, c.has_sync), reverse=True)

        # Enrich crisp high-res square cover art for top 5 candidates lacking artwork
        need_art = [c for c in deduped[:5] if not c.cover_url]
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
        """Fetch full synced/plain lyrics with automatic multi-source fallback and accurate language detection."""
        lines: List[LyricLine] = []
        has_sync = False
        credits: Dict[str, List[str]] = dict(candidate.credits)
        cover_url = candidate.cover_url
        plain_lang_hint_text = ""

        if candidate.source == "NAVER VIBE":
            lines, has_sync, credits, plain_raw = fetch_vibe_lyrics(candidate)
            plain_lang_hint_text = plain_raw

            # Special VIBE enhancement (e.g. Younha 'ほうき星'):
            # If VIBE's syncLyric was stored in Korean Hangul pronunciation while the song is Japanese
            # (plain_raw or title contains Japanese Kana), check if LRCLIB has native Japanese synced lyrics
            # OR pair VIBE's Japanese plain lines with its timed pronunciation!
            if lines and has_sync and (RE_KANA.search(candidate.title) or RE_KANA.search(plain_raw)):
                sync_joined = " ".join(l.text for l in lines[:12])
                if RE_HANGUL.search(sync_joined) and not RE_KANA.search(sync_joined):
                    # Try pairing with original Japanese lines from VIBE plain_raw or LRCLIB!
                    jp_plain_lines = [
                        ln.strip()
                        for ln in plain_raw.splitlines()
                        if ln.strip() and (RE_KANA.search(ln) or RE_HANZI.search(ln))
                    ]
                    # VIBE often alternates Kanji line + Hiragana reading line; filter to Kanji/mixed originals
                    # if half of jp_plain_lines match len(lines)
                    kanji_only = [ln for ln in jp_plain_lines if RE_HANZI.search(ln) or not re.fullmatch(r"[\u3040-\u309F\s・、。？！?!…]+", ln)]
                    paired_src = None
                    if abs(len(kanji_only) - len(lines)) <= 3:
                        paired_src = kanji_only
                    elif abs(len(jp_plain_lines) - len(lines)) <= 3:
                        paired_src = jp_plain_lines

                    if paired_src:
                        for i, ln in enumerate(lines):
                            if i < len(paired_src):
                                ln.pronunciation = ln.text  # Keep VIBE's official Korean pronunciation!
                                ln.text = paired_src[i]     # Restore authentic Japanese Kanji/Kana original!
                    else:
                        # Otherwise try LRCLIB for Japanese synced lyrics of same track
                        jp_core = " ".join(re.findall(r"[\u3040-\u30FF\u4E00-\u9FFFー]+", candidate.title))
                        if jp_core:
                            fb_lrc = self._safe_search_lrclib(jp_core, 4, jp_core)
                            for fb in fb_lrc:
                                if fb.raw_synced_lyrics and RE_KANA.search(fb.raw_synced_lyrics):
                                    parsed_fb = parse_lrc_lyrics(fb.raw_synced_lyrics)
                                    if parsed_fb:
                                        lines = parsed_fb
                                        has_sync = True
                                        break

            # Fallback if VIBE lyrics were empty
            if not lines:
                clean_title = re.sub(r"\s*[\(\[（【].*?[\)\]）】]", "", candidate.title).strip()
                fallbacks = self._safe_search_lrclib(f"{candidate.artist} {clean_title}", 4, candidate.title)
                if not fallbacks and clean_title:
                    # Try YouTube Content-ID recovery for cover/ambiguous tracks!
                    yt_rec = self._safe_resolve_yt(f"{candidate.title} {candidate.artist}")
                    if yt_rec:
                        fallbacks = self._safe_search_lrclib(f"{yt_rec[0][0]} {yt_rec[0][1]}", 4, candidate.title)
                if fallbacks:
                    fb = fallbacks[0]
                    if fb.raw_synced_lyrics:
                        lines = parse_lrc_lyrics(fb.raw_synced_lyrics)
                        has_sync = bool(lines)
                    elif fb.raw_plain_lyrics:
                        lines = parse_plain_lyrics(fb.raw_plain_lyrics)
                        has_sync = False

        elif candidate.source == "LRCLIB":
            if candidate.raw_synced_lyrics:
                lines = parse_lrc_lyrics(candidate.raw_synced_lyrics)
                has_sync = bool(lines)
            if not lines and candidate.raw_plain_lyrics:
                lines = parse_plain_lyrics(candidate.raw_plain_lyrics)
                has_sync = False

        # Ultimate fallback: Lyrics.ovh
        if not lines:
            lines = fetch_lyrics_ovh_fallback(candidate.artist, candidate.title)
            has_sync = False

        if not cover_url:
            cover_url = fetch_artwork_url(candidate.title, candidate.artist)

        # Accurate Language Detection: inspect title + plain_raw + lyric lines!
        title_low = candidate.title.lower()
        lang_hint = "AUTO"
        if RE_KANA.search(candidate.title) or RE_KANA.search(plain_lang_hint_text) or any(
            k in title_low for k in ("japanese", "jp ver", "일본어", "일어")
        ):
            lang_hint = "JP"

        engine = get_pronunciation_engine()
        detected_lang, lines = engine.enrich_lines(lines, lang_hint=lang_hint)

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
    def _safe_search_lrclib(q: str, limit: int = 8, user_query: str = "") -> List[SearchCandidate]:
        try:
            return search_lrclib(q, limit=limit, user_query=user_query)
        except Exception:
            return []

    @staticmethod
    def _safe_resolve_yt(q: str) -> List[Tuple[str, str, str]]:
        try:
            return resolve_canonical_songs_via_youtube(q)
        except Exception:
            return []


_SERVICE: Optional[LyricsResearchService] = None


def get_research_service() -> LyricsResearchService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = LyricsResearchService()
    return _SERVICE
