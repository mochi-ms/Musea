"""Fast YouTube Innertube Search, Content-ID Music Resolver & Language-Aware Studio Master Matcher.

Uses YouTube's public WEB Innertube endpoints (~0.35s response, zero API keys):
1. Resolves vague, misspelled, anime, or Korean queries (e.g. '나루토 위아 파이팅 빌리버', '나루토 go',
   '진격의 거인 심장을 바쳐라') into exact official (artist, title, album) via YouTube Search +
   Content-ID Music Attribution cards (videoAttributeViewModel).
2. Finds exact Studio Master Art Tracks ('Provided to YouTube by ...') matching the active song's
   artist, title, language/version (e.g. Japanese 'ほうき星' vs Korean '혜성'), and duration for
   millisecond-accurate lyric synchronization.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import json
import re
import urllib.request
from typing import Dict, List, Optional, Tuple

from .models import SongRecord

RE_KANA = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")
RE_HANGUL = re.compile(r"[\uAC00-\uD7A3]")
RE_HANZI = re.compile(r"[\u4E00-\u9FFF]")
RE_LATIN = re.compile(r"[A-Za-z]")

# Common Korean <-> Original/Romanized artist aliases for accurate cross-script matching
ARTIST_ALIASES: Dict[str, List[str]] = {
    "윤하": ["younha", "ユンナ", "윤하"],
    "younha": ["younha", "ユンナ", "윤하"],
    "요아소비": ["yoasobi", "요아소비"],
    "yoasobi": ["yoasobi", "요아소비"],
    "요네즈 켄시": ["kenshi yonezu", "米津玄師", "요네즈", "yonezu"],
    "kenshi yonezu": ["kenshi yonezu", "米津玄師", "요네즈", "yonezu"],
    "아이유": ["iu", "아이유", "이지은"],
    "iu": ["iu", "아이유"],
    "로제": ["rosé", "rose", "로제", "bruno mars"],
    "rosé": ["rosé", "rose", "로제"],
    "방탄소년단": ["bts", "방탄소년단"],
    "bts": ["bts", "방탄소년단"],
    "에스파": ["aespa", "에스파"],
    "뉴진스": ["newjeans", "뉴진스"],
    "아이브": ["ive", "아이브"],
    "블랙핑크": ["blackpink", "블랙핑크"],
    "세븐틴": ["seventeen", "세븐틴"],
    "히게단": ["official hige dandism", "official髭男dism", "히게단", "hige dandism"],
    "official髭男dism": ["official hige dandism", "official髭男dism", "히게단", "hige dandism"],
    "플로우": ["flow", "플로우"],
    "flow": ["flow", "플로우"],
    "리사": ["lisa", "리사"],
    "lisa": ["lisa", "리사"],
    "아도": ["ado", "아도"],
    "ado": ["ado", "아도"],
    "아이묭": ["aimyon", "あいみょん", "아이묭"],
    "aimyon": ["aimyon", "あいみょん", "아이묭"],
    "바운디": ["vaundy", "바운디"],
    "미세스 그린 애플": ["mrs. green apple", "mrs green apple", "미세스"],
    "린킨 파크": ["linkin park", "린킨파크"],
    "찰리 푸스": ["charlie puth", "찰리푸스"],
    "브루노 마스": ["bruno mars", "브루노마스"],
    "백예린": ["yerin baek", "백예린"],
    "데이식스": ["day6", "데이식스"],
    "비비": ["bibi", "비비"],
}

BAD_TRACK_WORDS = (
    "cover", "커버", "piano", "피아노", "guitar", "기타", "tutorial", "lesson",
    "karaoke", "노래방", "tj", "금영", "ky", "instrumental", "inst", "mr", "반주",
    "1 hour", "1시간", "slowed", "reverb", "sped up", "nightcore", "8d",
    "reaction", "리액션", "fancam", "직캠", "dance practice", "안무",
    "music box", "오르골", "lullaby", "8-bit", "8bit", "remix", "리믹스",
    "live", "concert", "콘서트", "라이브", "tour", "dome", "stage", "무대",
    "shorts", "short", "tv size", "tv-size", "op ver", "short ver",
)


@dataclass
class YouTubeCandidate:
    """A scored YouTube track candidate for audio playback or song discovery."""

    video_id: str
    title: str
    channel: str
    duration_sec: float
    duration_text: str
    thumbnail_url: str = ""
    snippet: str = ""
    is_art_track: bool = False     # True when "Provided to YouTube by ..." studio master!
    score: float = 0.0
    match_note: str = ""

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


def _parse_dur_text(dur_text: str) -> float:
    if not dur_text or ":" not in dur_text:
        return 0.0
    try:
        parts = [int(p) for p in dur_text.strip().split(":")]
        if len(parts) == 2:
            return float(parts[0] * 60 + parts[1])
        if len(parts) == 3:
            return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    except ValueError:
        pass
    return 0.0


def _post_innertube(endpoint: str, payload: dict, hl: str = "en", gl: str = "KR", timeout: float = 7.0) -> dict:
    body = dict(payload)
    body["context"] = {
        "client": {
            "clientName": "WEB",
            "clientVersion": "2.20250101.00.00",
            "hl": hl,
            "gl": gl,
        }
    }
    req = urllib.request.Request(
        f"https://www.youtube.com/youtubei/v1/{endpoint}?prettyPrint=false",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
            "Origin": "https://www.youtube.com",
            "Referer": "https://www.youtube.com/",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def yt_innertube_search(query: str, limit: int = 10, hl: str = "en") -> List[YouTubeCandidate]:
    """Fast (~0.35s) YouTube video search via Innertube WEB API."""
    if not query.strip():
        return []
    try:
        data = _post_innertube("search", {"query": query.strip()}, hl=hl)
    except Exception:
        return []

    out: List[YouTubeCandidate] = []
    seen = set()

    def _walk(obj) -> None:
        if len(out) >= limit:
            return
        if isinstance(obj, dict):
            if "videoRenderer" in obj:
                vr = obj["videoRenderer"]
                vid = str(vr.get("videoId") or "")
                if not vid or vid in seen:
                    return
                title = "".join(r.get("text", "") for r in vr.get("title", {}).get("runs", []))
                ch = "".join(r.get("text", "") for r in vr.get("ownerText", {}).get("runs", []))
                dur_txt = str(vr.get("lengthText", {}).get("simpleText", "") or "")
                dur_sec = _parse_dur_text(dur_txt)
                if not title or dur_sec <= 0:
                    return
                thumbs = vr.get("thumbnail", {}).get("thumbnails", [])
                thumb = thumbs[-1].get("url", "") if thumbs else ""
                snip = ""
                snips = vr.get("detailedMetadataSnippets") or []
                if snips:
                    snip = "".join(
                        r.get("text", "")
                        for r in snips[0].get("snippetText", {}).get("runs", [])
                    )
                is_art = (
                    "provided to youtube" in snip.lower()
                    or "auto-generated by youtube" in snip.lower()
                    or ch.lower().endswith("- topic")
                )
                seen.add(vid)
                out.append(
                    YouTubeCandidate(
                        video_id=vid,
                        title=title.strip(),
                        channel=ch.strip(),
                        duration_sec=dur_sec,
                        duration_text=dur_txt,
                        thumbnail_url=thumb,
                        snippet=snip.strip(),
                        is_art_track=is_art,
                    )
                )
                return
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for v in obj:
                _walk(v)

    _walk(data)
    return out


def yt_extract_music_card(video_id: str) -> Optional[Tuple[str, str, str]]:
    """Extract official Content-ID music attribution (title, artist, album) from YouTube /next."""
    if not video_id:
        return None
    try:
        data = _post_innertube("next", {"videoId": video_id}, hl="en", timeout=6.0)
    except Exception:
        return None

    found: List[Tuple[str, str, str]] = []

    def _walk(obj) -> None:
        if found:
            return
        if isinstance(obj, dict):
            if "videoAttributeViewModel" in obj:
                va = obj["videoAttributeViewModel"]
                t = str(va.get("title") or "").strip()
                a = str(va.get("subtitle") or "").strip()
                alb = str((va.get("secondarySubtitle") or {}).get("content") or "").strip()
                if t and a:
                    found.append((t, a, alb))
                    return
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for v in obj:
                _walk(v)

    _walk(data)
    return found[0] if found else None


def parse_yt_title_to_artist_title(video_title: str, channel: str = "") -> Optional[Tuple[str, str]]:
    """Heuristic parser extracting (artist, title) from a YouTube music video title."""
    t = video_title.strip()
    # Strip emojis & bracketed noise like [가사/발음/해석], (Official Music Video), (4K 60fps), etc.
    t = re.sub(r"[\U00010000-\U0010FFFF\u2600-\u27BF]+", " ", t)
    t = re.sub(r"\[[^\]]*\]", " ", t)
    t = re.sub(r"【[^】]*】", " ", t)
    t = re.sub(
        r"\((?:official|music video|mv|m/v|audio|lyric|lyrics|hd|4k|60\s*fps|mad|pv|amv|full|tv\s*size|op|ed|ost)[^)]*\)",
        " ",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"\b(?:official\s+music\s+video|official\s+video|official\s+audio|music\s+video|special\s+anime\s+movie|m/v|mv)\b",
        " ",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"\s{2,}", " ", t).strip(" -|/:")

    # Pattern 1: Artist「Title」 or Artist『Title』
    m = re.search(r"([^「『|/:]+?)\s*[「『]([^」』]+)[」』]", t)
    if m:
        artist = m.group(1).strip(" -|:")
        title = m.group(2).strip()
        if artist and title:
            return artist, title

    # Pattern 2: Split on pipe segments and look for "Artist - Title"
    for seg in [s.strip() for s in t.split("|") if s.strip()]:
        if " - " in seg:
            left, right = seg.split(" - ", 1)
            left = re.sub(r"\([^)]*\)", "", left).strip()
            right = right.strip()
            if left and right and len(left) <= 40:
                return left, right

    # Fallback: use clean channel name if official
    ch = re.sub(r"\s*(?:-\s*Topic|Official\s*YouTube\s*Channel|OFFICIAL|VEVO)\s*$", "", channel, flags=re.IGNORECASE).strip()
    if ch and t:
        return ch, t
    return None


# ---------------------------------------------------------------------------
# Strict Multi-Factor Language-Aware Studio Master YouTube Matcher
# ---------------------------------------------------------------------------

def _normalize_tokens(text: str) -> List[str]:
    cleaned = re.sub(r"[^\w\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7A3]+", " ", text.lower())
    return [tok for tok in cleaned.split() if len(tok) >= 1]


def _artist_variants(artist: str) -> List[str]:
    """Expand artist into lowercase alias tokens (e.g. '윤하 (YOUNHA)' -> ['윤하', 'younha', 'ユンナ'])."""
    raw = artist.strip()
    variants = set()
    # Split multi-artist or parenthesized romanization: "로제 (ROSÉ)" -> "로제", "rosé"
    parts = re.split(r"[,&/·\(\)\[\]]+", raw)
    for p in parts:
        pl = p.strip().lower()
        if not pl:
            continue
        variants.add(pl)
        for alias in ARTIST_ALIASES.get(pl, []):
            variants.add(alias.lower())
    # Also strip spaces for Korean/English joined forms (e.g. "찰리푸스" <-> "charlie puth")
    for v in list(variants):
        compact = re.sub(r"\s+", "", v)
        if len(compact) >= 2:
            variants.add(compact)
    return [v for v in variants if len(v) >= 2]


def _detect_target_language(song: SongRecord) -> str:
    """Accurately determine the true audio version language from BOTH title and lyrics!

    Fixes cases like Younha's 'ほうき星 (Album Mix Ver.) 호우키보시(혜성)' where VIBE's syncLyric
    is written in Hangul pronunciation even though the song itself is Japanese!
    """
    t = song.title or ""
    t_low = t.lower()
    if RE_KANA.search(t) or any(k in t_low for k in ("japanese", "jp ver", "jpn", "일어", "일본어", "일본판")):
        return "JP"
    if any(k in t_low for k in ("korean ver", "kr ver", "kor ver", "한국어")):
        return "KR"
    if any(k in t_low for k in ("english ver", "eng ver", "영어")):
        return "EN"
    if song.language in ("JP", "EN", "KR", "ZH"):
        return song.language
    return "MIXED"


def _extract_primary_title_for_search(song: SongRecord, target_lang: str) -> str:
    """Keep the authentic script title (e.g. 'ほうき星' for JP, 'アイドル' for JP) rather than stripping wrongly."""
    t = (song.title or "").strip()
    if target_lang == "JP":
        # If title contains Japanese script alongside Korean subtitle, prioritize the Japanese core!
        # e.g. "ほうき星 (Album Mix Ver.) 호우키보시(혜성)" -> "ほうき星"
        # e.g. "アイドル (애니메이션 '최애의 아이' 1기 오프닝곡)" -> "アイドル"
        jp_chunks = re.findall(r"[\u3040-\u30FF\u4E00-\u9FFFー]+", t)
        if jp_chunks:
            jp_core = " ".join(jp_chunks).strip()
            if len(jp_core) >= 2:
                return jp_core
    # Remove Korean promotional parentheses like "(애니메이션 '최애의 아이' 1기 오프닝곡)"
    # while keeping meaningful version hints like "Japanese Ver" / "Acoustic"
    cleaned = re.sub(r"\s*[\(\[（【][^)\]）】]*(?:애니메이션|오프닝|엔딩|OST|From\s+[^)\]）】]+)[^)\]）】]*[\)\]）】]", "", t, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*[\(\[（【]\s*[\)\]）】]", "", cleaned).strip()
    return cleaned or t


def _primary_artist_for_search(artist: str, target_lang: str) -> str:
    """Pick clean primary artist name suitable for YouTube search."""
    a = artist.strip()
    # Extract romanized alias if present in parens: "로제 (ROSÉ)" -> "ROSÉ"
    m = re.search(r"\(([A-Za-z0-9\s\.\-&Éé]+)\)", a)
    if m and target_lang in ("EN", "JP", "MIXED"):
        return m.group(1).strip()
    # Primary artist before comma
    first = a.split(",")[0].strip()
    # Map Korean artist name to international name for Japanese/English songs (e.g. 윤하 -> Younha)
    if target_lang in ("JP", "EN"):
        aliases = ARTIST_ALIASES.get(first.lower())
        if aliases:
            for al in aliases:
                if RE_LATIN.search(al):
                    return al
    return first


def _score_youtube_candidate(
    cand: YouTubeCandidate,
    song: SongRecord,
    target_lang: str,
    core_title: str,
    artist_vars: List[str],
) -> Tuple[float, str]:
    """Strict 5-factor scorer preventing wrong-artist / wrong-language / MV-intro mismatches."""
    score = 0.0
    notes: List[str] = []

    title_low = cand.title.lower()
    ch_low = cand.channel.lower()
    snip_low = cand.snippet.lower()
    hay = f"{title_low} {ch_low} {snip_low}"
    hay_compact = re.sub(r"\s+", "", hay)

    # 1. Artist Match Verification (MANDATORY!)
    artist_matched = False
    for av in artist_vars:
        if av in hay or av in hay_compact:
            artist_matched = True
            break
    if artist_matched:
        score += 45.0
        # Extra bonus if artist is literally the channel name!
        if any(av in ch_low or av in re.sub(r"\s+", "", ch_low) for av in artist_vars):
            score += 22.0
    else:
        # Hard rejection penalty: NEVER pick an unrelated artist like BABYMONSTER!
        score -= 140.0

    # 2. Title Match Verification (MANDATORY!)
    core_low = core_title.lower().strip()
    full_clean = re.sub(r"\s*[\(\[（【].*?[\)\]）】]", "", song.title).strip().lower()
    title_tokens = [tok for tok in _normalize_tokens(core_title) if len(tok) >= 2 or RE_KANA.search(tok) or RE_HANZI.search(tok) or RE_HANGUL.search(tok)]
    if not title_tokens:
        title_tokens = _normalize_tokens(song.title)

    exact_title_hit = (core_low and core_low in title_low) or (full_clean and full_clean in title_low)
    token_hits = sum(1 for tok in title_tokens if tok in title_low)
    token_ratio = (token_hits / len(title_tokens)) if title_tokens else 0.0

    if exact_title_hit:
        score += 55.0
    elif token_ratio >= 0.6:
        score += 36.0 * token_ratio
    elif token_hits > 0:
        score += 14.0
    else:
        score -= 130.0

    # 3. Language / Version Alignment (Fixes Younha 'ほうき星' JP vs '혜성' KR!)
    cand_has_jp = bool(RE_KANA.search(cand.title) or RE_HANZI.search(cand.title))
    cand_has_kr = bool(RE_HANGUL.search(cand.title))
    cand_has_en = bool(RE_LATIN.search(cand.title))
    song_title_has_jp = bool(RE_KANA.search(song.title) or RE_HANZI.search(song.title))

    if target_lang == "JP":
        if cand_has_jp or any(k in hay for k in ("japanese", "jp ver", "일본어", "일어", "호우키보시")):
            score += 48.0
            notes.append("일본어 원곡")
        elif cand_has_kr and not cand_has_jp:
            # Pure Korean title for a Japanese song (e.g. '혜성' when user wants 'ほうき星'!)
            score -= 75.0
        elif song_title_has_jp and not cand_has_jp:
            # English version (e.g. 'Idol') when user opened Japanese 'アイドル'
            score -= 35.0
    elif target_lang == "KR":
        if cand_has_kr and not cand_has_jp:
            score += 42.0
        elif cand_has_jp and not cand_has_kr:
            score -= 65.0
        elif any(k in hay for k in ("japanese ver", "jp ver", "english ver")):
            score -= 55.0
    elif target_lang == "EN":
        if cand_has_en and not cand_has_jp and not cand_has_kr:
            score += 36.0
        elif cand_has_jp and not song_title_has_jp:
            score -= 40.0

    # 4. Studio Master Art Track Bonus vs MV / Live / Cover Penalties
    song_title_low = song.title.lower()
    if cand.is_art_track:
        score += 55.0
        notes.append("공식 마스터")
    elif "official audio" in title_low or "official" in ch_low:
        score += 18.0

    # Music Video slight penalty when Studio Master exists (MVs often have intros/skits!)
    if any(k in title_low for k in ("music video", "official mv", "m/v", " mv")) and not cand.is_art_track:
        score -= 16.0
        notes.append("MV")

    # Penalize covers / live / instrumental / slowed / TV-size unless user's track explicitly asks for it!
    for bad in BAD_TRACK_WORDS:
        if bad in title_low and bad not in song_title_low:
            score -= 55.0
            break

    # 5. Duration Sync Precision (critical for millisecond-accurate synced lyrics!)
    target_dur = song.duration_sec or 0.0
    if not target_dur and song.lines:
        timed = [l.time_sec for l in song.lines if l.time_sec is not None]
        if timed:
            target_dur = max(timed) + 6.0

    if target_dur > 20 and cand.duration_sec > 20:
        diff = abs(cand.duration_sec - target_dur)
        if diff <= 2.5:
            score += 42.0
            notes.append("싱크 최적")
        elif diff <= 5.5:
            score += 24.0
            notes.append("길이 일치")
        elif diff <= 11.0:
            score += 8.0
        elif diff > 25.0:
            score -= 35.0
    if cand.duration_sec < 45 or cand.duration_sec > 660:
        score -= 45.0

    return score, " · ".join(notes[:2])


def find_best_youtube_tracks(song: SongRecord, limit: int = 6) -> List[YouTubeCandidate]:
    """Search YouTube in parallel for Studio Master Art Tracks + Topic + Official Audio and rank strictly."""
    target_lang = _detect_target_language(song)
    core_title = _extract_primary_title_for_search(song, target_lang)
    primary_artist = _primary_artist_for_search(song.artist, target_lang)
    artist_vars = _artist_variants(song.artist)

    # Build 3 complementary high-precision queries
    queries = [
        f'"Provided to YouTube" {primary_artist} {core_title}',
        f'"{primary_artist}" "{core_title}" Topic',
    ]
    lang_hint = "japanese" if target_lang == "JP" and not RE_KANA.search(core_title) else ""
    queries.append(f"{primary_artist} {core_title} {lang_hint} official audio".strip())

    # If song title has Japanese core AND artist was Korean, also add Japanese/Korean original artist query
    if primary_artist.lower() != song.artist.split(",")[0].strip().lower():
        raw_artist = song.artist.split(",")[0].strip()
        queries.append(f'"Provided to YouTube" {raw_artist} {core_title}')

    all_cands: Dict[str, YouTubeCandidate] = {}
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        futs = [pool.submit(yt_innertube_search, q, 6) for q in queries]
        for fut in as_completed(futs):
            for c in fut.result():
                existing = all_cands.get(c.video_id)
                if existing is None or (c.is_art_track and not existing.is_art_track):
                    all_cands[c.video_id] = c

    ranked: List[YouTubeCandidate] = []
    for c in all_cands.values():
        sc, note = _score_youtube_candidate(c, song, target_lang, core_title, artist_vars)
        c.score = sc
        c.match_note = note
        ranked.append(c)

    ranked.sort(key=lambda x: x.score, reverse=True)
    return ranked[:limit]
