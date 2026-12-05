"""Multilingual Korean Pronunciation (한국어 발음) & Translation Engine for Lyra.

Supports:
- Japanese (Kanji + Kyujitai + Hiragana + Katakana) -> Natural singable Hangul via MeCab UniDic-lite
- English (Pop/Lyric Slang + 134K CMUDict ARPAbet + OOV fallback) -> Natural singable Hangul
- Chinese Mandarin (Hanzi) -> Pinyin -> Natural singable Hangul via pypinyin
- Mixed-language lyrics (e.g., K-pop KR+EN, J-pop JP+EN)
- Fast batch Korean translation via public Google Translate endpoint
"""

from __future__ import annotations

import re
import threading
import urllib.parse
import urllib.request
import json
from typing import Dict, List, Optional, Tuple

from .models import LyricLine

# ---------------------------------------------------------------------------
# Hangul Unicode Composition Helpers
# ---------------------------------------------------------------------------

CHOSEONG = [
    "ㄱ", "ㄲ", "ㄴ", "ㄷ", "ㄸ", "ㄹ", "ㅁ", "ㅂ", "ㅃ",
    "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅉ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ",
]
JUNGSEONG = [
    "ㅏ", "ㅐ", "ㅑ", "ㅒ", "ㅓ", "ㅔ", "ㅕ", "ㅖ", "ㅗ", "ㅘ", "ㅙ",
    "ㅚ", "ㅛ", "ㅜ", "ㅝ", "ㅞ", "ㅟ", "ㅠ", "ㅡ", "ㅢ", "ㅣ",
]
JONGSEONG = [
    "", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ",
    "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ", "ㅅ", "ㅆ", "ㅇ", "ㅈ",
    "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ",
]

CHO_IDX = {c: i for i, c in enumerate(CHOSEONG)}
JUNG_IDX = {v: i for i, v in enumerate(JUNGSEONG)}
JONG_IDX = {t: i for i, t in enumerate(JONGSEONG)}


def compose_hangul(cho: str, jung: str, jong: str = "") -> str:
    """Compose a single Hangul syllable block."""
    c = CHO_IDX.get(cho, CHO_IDX["ㅇ"])
    v = JUNG_IDX.get(jung, JUNG_IDX["ㅡ"])
    t = JONG_IDX.get(jong, 0)
    return chr(0xAC00 + (c * 21 + v) * 28 + t)


def attach_batchim(text: str, jong: str) -> Optional[str]:
    """Attach a batchim (final consonant) to the last Hangul syllable if it has none."""
    if not text or jong not in JONG_IDX:
        return None
    last = text[-1]
    code = ord(last)
    if 0xAC00 <= code <= 0xD7A3:
        offset = code - 0xAC00
        if offset % 28 == 0:
            new_char = chr(code + JONG_IDX[jong])
            return text[:-1] + new_char
    return None


# ---------------------------------------------------------------------------
# Script Detection Helpers
# ---------------------------------------------------------------------------

RE_HANGUL = re.compile(r"[\uAC00-\uD7A3\u1100-\u11FF\u3130-\u318F]")
RE_KANA = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u31F0-\u31FF\uFF65-\uFF9F]")
RE_HANZI = re.compile(r"[\u4E00-\u9FFF\u3400-\u4DBF\uF900-\uFAFF]")
RE_LATIN = re.compile(r"[A-Za-z]")


def detect_song_language(lines: List[str]) -> str:
    """Detect primary language of a song from its lyric lines."""
    joined = "\n".join(lines)
    kr = len(RE_HANGUL.findall(joined))
    kana = len(RE_KANA.findall(joined))
    hanzi = len(RE_HANZI.findall(joined))
    en = len(RE_LATIN.findall(joined))
    total = kr + kana + hanzi + en
    if total == 0:
        return "KR"

    # Japanese almost always has Hiragana/Katakana alongside Kanji
    if kana >= 6 or (kana >= 2 and hanzi >= 2):
        if kr > total * 0.25:
            return "MIXED"
        return "JP"
    if hanzi > 12 and kana == 0 and kr < hanzi:
        return "ZH"
    if kr >= total * 0.55:
        return "KR" if en < total * 0.15 else "MIXED"
    if en >= total * 0.55:
        return "EN" if kr < total * 0.15 else "MIXED"
    if kr > 0:
        return "MIXED"
    return "EN"


def needs_pronunciation(line: str) -> bool:
    """Return True if a lyric line contains non-Korean scripts that benefit from Hangul pronunciation."""
    return bool(RE_KANA.search(line) or RE_HANZI.search(line) or RE_LATIN.search(line))


# ---------------------------------------------------------------------------
# Kyujitai / Traditional Variant Kanji -> Modern Japanese Shinjitai Map
# (Korean lyric databases like VIBE/Melon frequently use Kyujitai forms!)
# ---------------------------------------------------------------------------

KYUJITAI_MAP = str.maketrans({
    "歸": "帰", "拂": "払", "戾": "戻", "敎": "教", "隱": "隠", "繪": "絵",
    "澤": "沢", "櫻": "桜", "氣": "気", "國": "国", "學": "学", "聲": "声",
    "聽": "聴", "晝": "昼", "變": "変", "戀": "恋", "殘": "残", "淺": "浅",
    "壞": "壊", "懷": "懐", "滿": "満", "來": "来", "實": "実", "寶": "宝",
    "眞": "真", "藥": "薬", "樂": "楽", "龍": "竜", "廣": "広", "關": "関",
    "點": "点", "黑": "黒", "萬": "万", "與": "与", "兩": "両", "亂": "乱",
    "傳": "伝", "假": "仮", "價": "価", "兒": "児", "圓": "円", "圖": "図",
    "團": "団", "壓": "圧", "壽": "寿", "對": "対", "專": "専", "將": "将",
    "應": "応", "戲": "戯", "戰": "戦", "數": "数", "斷": "断", "舊": "旧",
    "會": "会", "條": "条", "榮": "栄", "樣": "様", "權": "権", "歡": "歓",
    "步": "歩", "歲": "歳", "歷": "歴", "濟": "済", "濱": "浜", "燒": "焼",
    "爭": "争", "爲": "為", "獨": "独", "獻": "献", "獸": "獣", "當": "当",
    "發": "発", "盡": "尽", "碎": "砕", "禮": "礼", "稱": "称", "穩": "穏",
    "粹": "粋", "絲": "糸", "經": "経", "總": "総", "續": "続", "纖": "繊",
    "轉": "転", "輕": "軽", "辭": "辞", "邊": "辺", "遲": "遅", "鐵": "鉄",
    "錢": "銭", "錄": "録", "靜": "静", "顏": "顔", "顯": "顕", "餘": "余",
    "驛": "駅", "驅": "駆", "驗": "験", "體": "体", "髮": "髪", "黨": "党",
    "默": "黙", "齊": "斉", "齒": "歯", "齡": "齢", "涙": "涙", "戶": "戸",
    "晚": "晩", "步": "歩", "毎": "毎", "靑": "青", "黃": "黄", "覺": "覚",
    "觀": "観", "譯": "訳", "讀": "読", "讓": "譲", "讚": "賛", "賣": "売",
    "賴": "頼", "踐": "践", "蹤": "踪", "醉": "酔", "釋": "釈", "鎭": "鎮",
    "險": "険", "隨": "随", "雜": "雑", "難": "難", "雙": "双", "靈": "霊",
    "靜": "静", "響": "響", "願": "願", "風": "風", "飛": "飛", "飮": "飲",
    "飾": "飾", "館": "館", "騷": "騒", "鬪": "闘", "鹽": "塩", "麥": "麦",
    "點": "点", "齋": "斎", "龜": "亀", "濕": "湿", "渴": "渇", "溫": "温",
    "盜": "盗", "祈": "祈", "禍": "禍", "福": "福", "禪": "禅", "突": "突",
    "窗": "窓", "絕": "絶", "綠": "緑", "緣": "縁", "縱": "縦", "繪": "絵",
    "繩": "縄", "繫": "繋", "觸": "触", "證": "証", "譽": "誉", "豐": "豊",
    "貓": "猫", "贊": "賛", "贈": "贈", "踊": "踊", "軀": "躯", "迴": "回",
    "逃": "逃", "遙": "遥", "遞": "逓", "醉": "酔", "錄": "録", "鍵": "鍵",
    "鎖": "鎖", "鏡": "鏡", "開": "開", "閉": "閉", "陷": "陥", "隆": "隆",
    "離": "離", "雲": "雲", "霧": "霧", "露": "露", "響": "響", "頭": "頭",
})

# ---------------------------------------------------------------------------
# Katakana -> Natural Korean Singable Hangul Mapping
# ---------------------------------------------------------------------------

KATA_DIGRAPHS: Dict[str, str] = {
    "キャ": "캬", "キュ": "큐", "キョ": "쿄", "キェ": "켸",
    "シャ": "샤", "シュ": "슈", "ショ": "쇼", "シェ": "셰",
    "チャ": "차", "チュ": "추", "チョ": "초", "チェ": "체",
    "ニャ": "냐", "ニュ": "뉴", "ニョ": "뇨", "ニェ": "녜",
    "ヒャ": "햐", "ヒュ": "휴", "ヒョ": "효", "ヒェ": "혜",
    "ミャ": "먀", "ミュ": "뮤", "ミョ": "묘", "ミェ": "몌",
    "リャ": "랴", "リュ": "류", "リョ": "료", "リェ": "례",
    "ギャ": "갸", "ギュ": "규", "ギョ": "교", "ギェ": "계",
    "ジャ": "자", "ジュ": "주", "ジョ": "조", "ジェ": "제",
    "ヂャ": "자", "ヂュ": "주", "ヂョ": "조",
    "ビャ": "뱌", "ビュ": "뷰", "ビョ": "뵤", "ビェ": "볘",
    "ピャ": "퍄", "ピュ": "퓨", "ピョ": "표", "ピェ": "폐",
    "ファ": "파", "フィ": "피", "フェ": "페", "フォ": "포", "フュ": "퓨",
    "ヴァ": "바", "ヴィ": "비", "ヴェ": "베", "ヴォ": "보", "ヴュ": "뷰",
    "ウィ": "위", "ウェ": "웨", "ウォ": "워",
    "ティ": "티", "トゥ": "투", "テュ": "튜",
    "ディ": "디", "ドゥ": "두", "デュ": "듀",
    "ツァ": "차", "ツィ": "치", "ツェ": "체", "ツォ": "초",
    "クァ": "콰", "クィ": "퀴", "クェ": "퀘", "クォ": "쿼",
    "グァ": "과", "グィ": "귀", "グェ": "궤", "グォ": "궈",
    "イェ": "예",
}

KATA_SINGLE: Dict[str, str] = {
    "ア": "아", "イ": "이", "ウ": "우", "エ": "에", "オ": "오",
    "カ": "카", "キ": "키", "ク": "쿠", "ケ": "케", "コ": "코",
    "サ": "사", "シ": "시", "ス": "스", "セ": "세", "ソ": "소",
    "タ": "타", "チ": "치", "ツ": "츠", "テ": "테", "ト": "토",
    "ナ": "나", "ニ": "니", "ヌ": "누", "ネ": "네", "ノ": "노",
    "ハ": "하", "ヒ": "히", "フ": "후", "ヘ": "헤", "ホ": "호",
    "マ": "마", "ミ": "미", "ム": "무", "メ": "메", "モ": "모",
    "ヤ": "야", "ユ": "유", "ヨ": "요",
    "ラ": "라", "リ": "리", "ル": "루", "レ": "레", "ロ": "로",
    "ワ": "와", "ヰ": "이", "ヱ": "에", "ヲ": "오",
    "ガ": "가", "ギ": "기", "グ": "구", "ゲ": "게", "ゴ": "고",
    "ザ": "자", "ジ": "지", "ズ": "즈", "ゼ": "제", "ゾ": "조",
    "ダ": "다", "ヂ": "지", "ヅ": "즈", "デ": "데", "ド": "도",
    "バ": "바", "ビ": "비", "ブ": "부", "ベ": "베", "ボ": "보",
    "パ": "파", "ピ": "피", "プ": "푸", "ペ": "페", "ポ": "포",
    "ヴ": "브",
    "ァ": "아", "ィ": "이", "ゥ": "우", "ェ": "에", "ォ": "오",
    "ャ": "야", "ュ": "유", "ョ": "요", "ヮ": "와",
}

# Soft consonant softening inside words (optional natural feel kept clear & consistent)
LABIAL_KATA = set("パピプペポバビブベボマミムメモ")


def hira_to_kata(text: str) -> str:
    """Convert Hiragana characters to Katakana."""
    out = []
    for ch in text:
        code = ord(ch)
        if 0x3041 <= code <= 0x3096:
            out.append(chr(code + 0x60))
        else:
            out.append(ch)
    return "".join(out)


def katakana_to_hangul(kata: str) -> str:
    """Convert Katakana reading string into natural singable Korean Hangul."""
    kata = hira_to_kata(kata)
    res = ""
    i = 0
    n = len(kata)
    while i < n:
        ch = kata[i]

        # Long vowel mark ー: skip redundant mark for clean natural Hangul (e.g., ストーリー -> 스토리)
        if ch == "ー":
            i += 1
            continue

        # Sokuon ッ (geminate consonant): attach ㅅ batchim to preceding syllable
        if ch == "ッ":
            attached = attach_batchim(res, "ㅅ")
            if attached is not None:
                res = attached
            i += 1
            continue

        # Moraic nasal ン: attach ㅁ before labials (p/b/m) or ㄴ otherwise
        if ch == "ン":
            next_ch = kata[i + 1] if i + 1 < n else ""
            batchim = "ㅁ" if next_ch in LABIAL_KATA else "ㄴ"
            attached = attach_batchim(res, batchim)
            if attached is not None:
                res = attached
            else:
                res += "응"
            i += 1
            continue

        # Two-char combinations (palatalized / loanword kana)
        if i + 1 < n and kata[i : i + 2] in KATA_DIGRAPHS:
            res += KATA_DIGRAPHS[kata[i : i + 2]]
            i += 2
            continue

        # Single kana
        if ch in KATA_SINGLE:
            res += KATA_SINGLE[ch]
            i += 1
            continue

        # Passthrough punctuation / unknown
        res += ch
        i += 1

    return res


# ---------------------------------------------------------------------------
# English Pop/Lyric Slang Lexicon + ARPAbet -> Hangul Composer
# ---------------------------------------------------------------------------

ENGLISH_SINGING_LEXICON: Dict[str, str] = {
    "i": "아이", "i'm": "아임", "i'll": "아일", "i've": "아이브", "i'd": "아이드",
    "you": "유", "you're": "유어", "you'll": "유울", "you've": "유브", "you'd": "유드",
    "your": "유어", "yours": "유어즈", "yourself": "유어셀프",
    "he": "히", "he's": "히즈", "he'll": "힐", "she": "쉬", "she's": "쉬즈",
    "we": "위", "we're": "위어", "we'll": "윌", "we've": "위브",
    "they": "데이", "they're": "데어", "they'll": "데일", "they've": "데이브",
    "it": "잇", "it's": "잇츠", "its": "잇츠",
    "my": "마이", "me": "미", "mine": "마인", "myself": "마이셀프",
    "our": "아워", "us": "어스", "his": "히즈", "him": "힘", "her": "허", "them": "뎀", "their": "데어",
    "the": "더", "a": "어", "an": "언", "to": "투", "of": "오브", "in": "인", "on": "온",
    "at": "앳", "for": "포", "from": "프롬", "by": "바이", "with": "위드", "without": "위다웃",
    "and": "앤", "or": "오어", "but": "벗", "so": "쏘", "if": "이프", "as": "애즈",
    "is": "이즈", "are": "아", "was": "워즈", "were": "워", "be": "비", "been": "빈", "being": "비잉",
    "am": "앰", "do": "두", "does": "더즈", "did": "디드", "done": "던",
    "have": "해브", "has": "해즈", "had": "해드",
    "don't": "돈트", "doesn't": "더즌트", "didn't": "디든트",
    "can't": "캔트", "couldn't": "쿠든트", "won't": "원트", "wouldn't": "우든트",
    "shouldn't": "슈든트", "isn't": "이즌트", "aren't": "아런트", "wasn't": "워즌트",
    "haven't": "해븐트", "hasn't": "해즌트", "ain't": "에인트",
    "that": "댓", "that's": "댓츠", "this": "디스", "these": "디즈", "those": "도즈",
    "there": "데어", "there's": "데어즈", "here": "히어", "here's": "히어즈",
    "what": "왓", "what's": "왓츠", "when": "웬", "where": "웨어", "who": "후", "who's": "후즈", "why": "와이", "how": "하우",
    "let": "렛", "let's": "렛츠", "lemme": "레미", "gimme": "기미",
    "gonna": "거너", "wanna": "워너", "gotta": "가타", "kinda": "카인다", "sorta": "소타",
    "outta": "아우타", "tryna": "트라이나", "finna": "피나", "imma": "아마", "ima": "아마",
    "cause": "커즈", "'cause": "커즈", "cuz": "커즈", "coz": "커즈", "'round": "라운드", "'til": "틸", "'em": "엠",
    "ya": "야", "y'all": "욜", "yeah": "예", "yea": "예", "yep": "옙", "nah": "나", "nope": "놉",
    "oh": "오", "ooh": "우", "oooh": "우우", "ah": "아", "ahh": "아", "uh": "어", "uh-huh": "어허",
    "mm": "음", "mmm": "음", "hmm": "흠", "hey": "헤이", "ayy": "에이", "ay": "에이",
    "whoa": "워", "woah": "워", "wow": "와우", "la": "라", "da": "다", "na": "나", "ha": "하",
    "baby": "베이비", "babe": "베이브", "love": "러브", "lovely": "러블리", "lover": "러버",
    "heart": "하트", "soul": "소울", "mind": "마인드", "eyes": "아이즈", "eye": "아이",
    "night": "나이트", "tonight": "투나잇", "light": "라이트", "bright": "브라이트", "right": "라잇",
    "all": "올", "always": "올웨이즈", "never": "네버", "ever": "에버", "forever": "포에버",
    "just": "저스트", "only": "온리", "really": "리얼리", "every": "에브리", "everything": "에브리띵",
    "nothing": "낫띵", "something": "썸띵", "anything": "애니띵", "someone": "썸원", "everyone": "에브리원",
    "now": "나우", "know": "노우", "knew": "뉴", "no": "노", "not": "낫", "too": "투", "two": "투",
    "one": "원", "more": "모어", "most": "모스트", "much": "머치", "many": "매니",
    "like": "라이크", "look": "룩", "feel": "필", "feeling": "필링", "fall": "폴", "falling": "폴링",
    "call": "콜", "calling": "콜링", "make": "메이크", "take": "테이크", "give": "기브", "get": "겟",
    "got": "갓", "go": "고", "going": "고잉", "gone": "곤", "come": "컴", "coming": "커밍",
    "stay": "스테이", "away": "어웨이", "day": "데이", "way": "웨이", "say": "세이", "play": "플레이",
    "time": "타임", "life": "라이프", "world": "월드", "girl": "걸", "boy": "보이", "man": "맨",
    "dream": "드림", "dreams": "드림즈", "star": "스타", "stars": "스타즈", "sky": "스카이",
    "fire": "파이어", "water": "워터", "rain": "레인", "sun": "썬", "moon": "문",
    "game": "게임", "start": "스타트", "stop": "스톱", "name": "네임", "same": "세임",
    "attention": "어텐션", "sorry": "쏘리", "honey": "허니", "darling": "달링", "angel": "엔젤",
    "alone": "얼론", "home": "홈", "hold": "홀드", "kiss": "키스", "miss": "미스", "wish": "위시",
    "please": "플리즈", "thank": "땡큐", "thanks": "땡스", "good": "굿", "better": "베러", "best": "베스트",
    "bad": "배드", "crazy": "크레이지", "beautiful": "뷰티풀", "sweet": "스윗", "true": "트루",
    "want": "원트", "need": "니드", "think": "띵크", "tell": "텔", "hear": "히어", "see": "씨",
    "keep": "킵", "hold": "홀드", "run": "런", "dance": "댄스", "sing": "싱", "song": "송",
    "music": "뮤직", "beat": "비트", "party": "파티", "hands": "핸즈", "hand": "핸드",
    "back": "백", "down": "다운", "up": "업", "out": "아웃", "over": "오버", "under": "언더",
    "into": "인투", "onto": "온투", "around": "어라운드", "through": "쓰루", "about": "어바웃",
    "before": "비포", "after": "애프터", "again": "어게인", "still": "스틸", "even": "이븐",
    "could": "쿠드", "would": "우드", "should": "슈드", "will": "윌", "can": "캔", "may": "메이", "might": "마이트",
    "must": "머스트", "ok": "오케이", "okay": "오케이", "yes": "예스", "goodbye": "굿바이", "bye": "바이",
    "hello": "헬로우", "hi": "하이", "super": "슈퍼", "nova": "노바", "supernova": "슈퍼노바",
    "idol": "아이돌", "dirt": "더트", "throwin'": "스로인", "runnin'": "러닌", "lovin'": "러빈",
    "feelin'": "필린", "nothin'": "낫띵", "somethin'": "썸띵", "talkin'": "토킨", "walkin'": "워킨",
    "lookin'": "루킨", "waitin'": "웨이틴", "thinkin'": "띵킨", "dreamin'": "드리민", "tryin'": "트라인",
    "cryin'": "크라인", "flyin'": "플라인", "dancin'": "댄신", "singin'": "싱인", "comin'": "커민",
    "goin'": "고인", "doin'": "두인", "bein'": "비인", "havin'": "해빈", "makin'": "메이킨",
    "takin'": "테이킨", "givin'": "기빈", "gettin'": "게린", "fallin'": "폴린", "callin'": "콜린",
    "holdin'": "홀딘", "playin'": "플레인", "stayin'": "스테인", "sayin'": "세인", "movin'": "무빈",
    "shawty": "쇼티", "lil": "릴", "bro": "브로", "yo": "요", "uhh": "어",
}

# ARPAbet Vowel -> (first_jungseong, optional_extra_syllable)
ARPA_VOWELS: Dict[str, Tuple[str, str]] = {
    "AA": ("ㅏ", ""),
    "AE": ("ㅐ", ""),
    "AH": ("ㅓ", ""),
    "AO": ("ㅗ", ""),
    "AW": ("ㅏ", "우"),
    "AY": ("ㅏ", "이"),
    "EH": ("ㅔ", ""),
    "ER": ("ㅓ", ""),
    "EY": ("ㅔ", "이"),
    "IH": ("ㅣ", ""),
    "IY": ("ㅣ", ""),
    "OW": ("ㅗ", "우"),
    "OY": ("ㅗ", "이"),
    "UH": ("ㅜ", ""),
    "UW": ("ㅜ", ""),
}

# ARPAbet Consonant -> Korean Choseong (onset)
ARPA_ONSET: Dict[str, str] = {
    "P": "ㅍ", "B": "ㅂ", "T": "ㅌ", "D": "ㄷ", "K": "ㅋ", "G": "ㄱ",
    "F": "ㅍ", "V": "ㅂ", "TH": "ㅅ", "DH": "ㄷ", "S": "ㅅ", "Z": "ㅈ",
    "SH": "ㅅ", "ZH": "ㅈ", "HH": "ㅎ", "CH": "ㅊ", "JH": "ㅈ",
    "M": "ㅁ", "N": "ㄴ", "NG": "ㅇ", "L": "ㄹ", "R": "ㄹ",
    "W": "ㅇ", "Y": "ㅇ",
}

# W + vowel glide combinations
W_GLIDE = {
    "ㅏ": "ㅘ", "ㅐ": "ㅙ", "ㅓ": "ㅝ", "ㅔ": "ㅞ", "ㅗ": "ㅝ", "ㅣ": "ㅟ", "ㅜ": "ㅜ",
}
# Y + vowel glide combinations
Y_GLIDE = {
    "ㅏ": "ㅑ", "ㅐ": "ㅒ", "ㅓ": "ㅕ", "ㅔ": "ㅖ", "ㅗ": "ㅛ", "ㅜ": "ㅠ", "ㅣ": "ㅣ",
}
# SH / CH / JH before vowels like AH/AO/UW sound more natural as 샤/슈/쇼/셔 or 시
SH_GLIDE = {"ㅏ": "ㅑ", "ㅓ": "ㅕ", "ㅗ": "ㅛ", "ㅜ": "ㅠ", "ㅔ": "ㅖ"}

# Coda rendering when consonant has no following vowel
# Value: (batchim_char_or_empty, standalone_syllable_fallback)
ARPA_CODA: Dict[str, Tuple[str, str]] = {
    "M": ("ㅁ", "음"),
    "N": ("ㄴ", "은"),
    "NG": ("ㅇ", "응"),
    "L": ("ㄹ", "을"),
    "R": ("", ""),         # r-colored coda mostly absorbed into vowel in Korean pop singing
    "P": ("", "프"),
    "B": ("", "브"),
    "T": ("", "트"),
    "D": ("", "드"),
    "K": ("", "크"),
    "G": ("", "그"),
    "F": ("", "프"),
    "V": ("", "브"),
    "TH": ("", "스"),
    "DH": ("", "드"),
    "S": ("", "스"),
    "Z": ("", "즈"),
    "SH": ("", "시"),
    "ZH": ("", "지"),
    "CH": ("", "치"),
    "JH": ("", "지"),
    "HH": ("", "흐"),
    "W": ("", "우"),
    "Y": ("", "이"),
}

# Stop consonants that can be crisp batchim before another consonant (e.g., act -> 액트, stop -> 스톱)
BATCHIM_BEFORE_CONS = {"P": "ㅂ", "K": "ㄱ", "T": "ㅅ", "B": "ㅂ", "G": "ㄱ"}


def arpabet_to_hangul(phones: List[str]) -> str:
    """Convert an ARPAbet phoneme list (from CMUDict) into natural singable Hangul."""
    clean = [re.sub(r"[012]$", "", p) for p in phones]
    n = len(clean)
    out = ""
    i = 0

    while i < n:
        p = clean[i]

        # Direct vowel without onset consonant
        if p in ARPA_VOWELS:
            v, extra = ARPA_VOWELS[p]
            out += compose_hangul("ㅇ", v) + extra
            i += 1
            continue

        # Consonant + W/Y glide + Vowel (e.g. TW + EH -> 트웨, KW + IH -> 퀴)
        if p in ("W", "Y") and i + 1 < n and clean[i + 1] in ARPA_VOWELS:
            v, extra = ARPA_VOWELS[clean[i + 1]]
            gv = (W_GLIDE if p == "W" else Y_GLIDE).get(v, v)
            out += compose_hangul("ㅇ", gv) + extra
            i += 2
            continue

        # Consonant followed by Vowel
        if i + 1 < n and clean[i + 1] in ARPA_VOWELS:
            v, extra = ARPA_VOWELS[clean[i + 1]]
            cho = ARPA_ONSET.get(p, "ㅇ")
            if p == "SH" and v in SH_GLIDE:
                v = SH_GLIDE[v]
            out += compose_hangul(cho, v) + extra
            i += 2
            continue

        # Consonant followed by Y + Vowel (e.g. M + Y + UW -> 뮤, K + Y + UW -> 큐)
        if i + 2 < n and clean[i + 1] == "Y" and clean[i + 2] in ARPA_VOWELS:
            v, extra = ARPA_VOWELS[clean[i + 2]]
            gv = Y_GLIDE.get(v, v)
            cho = ARPA_ONSET.get(p, "ㅇ")
            out += compose_hangul(cho, gv) + extra
            i += 3
            continue

        # Consonant followed by W + Vowel (e.g. K + W + IH -> 퀴, S + W + IY -> 스위)
        if i + 2 < n and clean[i + 1] == "W" and clean[i + 2] in ARPA_VOWELS:
            v, extra = ARPA_VOWELS[clean[i + 2]]
            gv = W_GLIDE.get(v, v)
            if p in ("K", "G", "T", "D"):
                cho = ARPA_ONSET[p]
                out += compose_hangul(cho, gv) + extra
                i += 3
                continue

        # Otherwise: Consonant coda or consonant cluster member
        # Special case: T + S at end of word -> 츠 (e.g. cats -> 캣츠, lets -> 렛츠)
        if p == "T" and i + 1 < n and clean[i + 1] == "S":
            attached = attach_batchim(out, "ㅅ")
            if attached is not None:
                out = attached + "츠"
            else:
                out += "츠"
            i += 2
            continue

        # Special case: D + Z at end -> 즈
        if p == "D" and i + 1 < n and clean[i + 1] == "Z":
            out += "즈"
            i += 2
            continue

        batchim, fallback = ARPA_CODA.get(p, ("", ""))

        # If this is a nasal/liquid coda (M/N/NG/L), attach as batchim to previous syllable!
        if batchim:
            attached = attach_batchim(out, batchim)
            if attached is not None:
                out = attached
            else:
                # Word-initial L/R/M/N before another consonant
                out += fallback
            i += 1
            continue

        # Stop consonant before another consonant inside a word: attach batchim if clean!
        if p in BATCHIM_BEFORE_CONS and i + 1 < n and clean[i + 1] not in ARPA_VOWELS:
            if out and i > 0:
                attached = attach_batchim(out, BATCHIM_BEFORE_CONS[p])
                if attached is not None:
                    out = attached
                    i += 1
                    continue

        if fallback:
            out += fallback
        i += 1

    return out


# Lightweight OOV English rule-based phonetic fallback
OOV_DIGRAPHS = [
    ("tion", "션"), ("sion", "션"), ("tch", "치"), ("igh", "아이"),
    ("ough", "오우"), ("eigh", "에이"), ("sh", "시"), ("ch", "치"),
    ("th", "스"), ("ph", "프"), ("wh", "워"), ("ck", "크"), ("ng", "ㅇ"),
    ("qu", "쿼"), ("ee", "이"), ("ea", "이"), ("oo", "우"), ("ou", "아우"),
    ("ow", "오우"), ("ai", "에이"), ("ay", "에이"), ("oi", "오이"), ("oy", "오이"),
    ("au", "오"), ("aw", "오"), ("ie", "이"), ("ei", "에이"), ("er", "어"),
    ("ir", "어"), ("ur", "어"), ("ar", "아"), ("or", "오"), ("ll", "ㄹ"),
]
OOV_SINGLE = {
    "a": "아", "b": "브", "c": "크", "d": "드", "e": "에", "f": "프", "g": "그",
    "h": "흐", "i": "이", "j": "지", "k": "크", "l": "ㄹ", "m": "ㅁ", "n": "ㄴ",
    "o": "오", "p": "프", "q": "크", "r": "르", "s": "스", "t": "트", "u": "어",
    "v": "브", "w": "우", "x": "스", "y": "이", "z": "즈",
}
OOV_ONSET = {
    "b": "ㅂ", "c": "ㅋ", "d": "ㄷ", "f": "ㅍ", "g": "ㄱ", "h": "ㅎ", "j": "ㅈ",
    "k": "ㅋ", "l": "ㄹ", "m": "ㅁ", "n": "ㄴ", "p": "ㅍ", "r": "ㄹ", "s": "ㅅ",
    "t": "ㅌ", "v": "ㅂ", "z": "ㅈ",
}
OOV_VOWEL = {"a": "ㅏ", "e": "ㅔ", "i": "ㅣ", "o": "ㅗ", "u": "ㅜ", "y": "ㅣ"}


def english_oov_to_hangul(word: str) -> str:
    """Fallback phonetic Hangul transcription for English words not in CMUDict."""
    w = word.lower().strip("'")
    if not w:
        return ""
    if len(w) > 2 and w.endswith("e") and w[-2] not in "aeiouy":
        w = w[:-1]
    out = ""
    i = 0
    n = len(w)
    while i < n:
        matched = False
        for dg, rep in OOV_DIGRAPHS:
            if w.startswith(dg, i):
                if rep in ("ㅇ", "ㄹ"):
                    att = attach_batchim(out, rep)
                    out = att if att else out + ("응" if rep == "ㅇ" else "을")
                else:
                    out += rep
                i += len(dg)
                matched = True
                break
        if matched:
            continue
        ch = w[i]
        if ch in OOV_ONSET and i + 1 < n and w[i + 1] in OOV_VOWEL:
            out += compose_hangul(OOV_ONSET[ch], OOV_VOWEL[w[i + 1]])
            i += 2
            continue
        if ch in ("m", "n", "l"):
            jm = {"m": "ㅁ", "n": "ㄴ", "l": "ㄹ"}[ch]
            att = attach_batchim(out, jm)
            out = att if att else out + OOV_SINGLE[ch]
        elif ch in OOV_SINGLE:
            out += OOV_SINGLE[ch]
        i += 1
    return out


# ---------------------------------------------------------------------------
# Mandarin Pinyin -> Korean Hangul Mapping
# ---------------------------------------------------------------------------

PINYIN_INITIALS = [
    ("zh", "ㅈ"), ("ch", "ㅊ"), ("sh", "ㅅ"),
    ("b", "ㅂ"), ("p", "ㅍ"), ("m", "ㅁ"), ("f", "ㅍ"),
    ("d", "ㄷ"), ("t", "ㅌ"), ("n", "ㄴ"), ("l", "ㄹ"),
    ("g", "ㄱ"), ("k", "ㅋ"), ("h", "ㅎ"),
    ("j", "ㅈ"), ("q", "ㅊ"), ("x", "ㅅ"),
    ("r", "ㄹ"), ("z", "ㅈ"), ("c", "ㅊ"), ("s", "ㅅ"),
    ("y", "ㅇ"), ("w", "ㅇ"),
]

PINYIN_FINALS: Dict[str, Tuple[str, str, str]] = {
    # final: (jungseong, jongseong, extra_syllable)
    "iang": ("ㅑ", "ㅇ", ""), "iong": ("ㅛ", "ㅇ", ""), "uang": ("ㅘ", "ㅇ", ""),
    "ueng": ("ㅝ", "ㅇ", ""), "ang": ("ㅏ", "ㅇ", ""), "eng": ("ㅓ", "ㅇ", ""),
    "ing": ("ㅣ", "ㅇ", ""), "ong": ("ㅗ", "ㅇ", ""), "ian": ("ㅣ", "", "엔"),
    "iao": ("ㅑ", "", "오"), "uai": ("ㅘ", "", "이"), "uan": ("ㅘ", "ㄴ", ""),
    "van": ("ㅟ", "", "엔"), "üan": ("ㅟ", "", "엔"),
    "ai": ("ㅏ", "", "이"), "ei": ("ㅔ", "", "이"), "ao": ("ㅏ", "", "오"),
    "ou": ("ㅓ", "", "우"), "an": ("ㅏ", "ㄴ", ""), "en": ("ㅓ", "ㄴ", ""),
    "er": ("ㅓ", "ㄹ", ""), "ia": ("ㅑ", "", ""), "ie": ("ㅖ", "", ""),
    "in": ("ㅣ", "ㄴ", ""), "iu": ("ㅠ", "", ""), "ua": ("ㅘ", "", ""),
    "uo": ("ㅝ", "", ""), "ui": ("ㅞ", "", "이"), "un": ("ㅜ", "ㄴ", ""),
    "ue": ("ㅞ", "", ""), "ve": ("ㅞ", "", ""), "üe": ("ㅞ", "", ""),
    "vn": ("ㅟ", "ㄴ", ""), "ün": ("ㅟ", "ㄴ", ""),
    "a": ("ㅏ", "", ""), "o": ("ㅗ", "", ""), "e": ("ㅓ", "", ""),
    "i": ("ㅣ", "", ""), "u": ("ㅜ", "", ""), "v": ("ㅟ", "", ""), "ü": ("ㅟ", "", ""),
}

PINYIN_WHOLE: Dict[str, str] = {
    "zhi": "즈", "chi": "츠", "shi": "스", "ri": "르",
    "zi": "즈", "ci": "츠", "si": "스",
    "yi": "이", "wu": "우", "yu": "위",
    "ye": "예", "yue": "위에", "yuan": "위엔", "yin": "인", "yun": "윈", "ying": "잉",
    "ya": "야", "yao": "야오", "you": "요우", "yan": "옌", "yang": "양", "yong": "용",
    "wa": "와", "wo": "워", "wai": "와이", "wei": "웨이", "wan": "완", "wen": "원", "wang": "왕",
    "er": "얼", "ni": "니", "wo": "워", "ta": "타", "de": "더", "le": "러", "me": "머",
}


def pinyin_syllable_to_hangul(syl: str) -> str:
    s = syl.lower().strip()
    if not s:
        return ""
    if s in PINYIN_WHOLE:
        return PINYIN_WHOLE[s]
    cho = "ㅇ"
    rest = s
    for ini, c in PINYIN_INITIALS:
        if s.startswith(ini):
            cho = c
            rest = s[len(ini):]
            break
    if not rest:
        return compose_hangul(cho, "ㅡ")
    if rest in PINYIN_FINALS:
        v, t, extra = PINYIN_FINALS[rest]
        return compose_hangul(cho, v, t) + extra
    return s


# ---------------------------------------------------------------------------
# Unified Pronunciation Engine (Lazy Thread-Safe Loader)
# ---------------------------------------------------------------------------

class PronunciationEngine:
    """Thread-safe multilingual Korean pronunciation and translation engine."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tagger = None
        self._tagger_ready = False
        self._cmudict: Optional[Dict[str, List[List[str]]]] = None
        self._cmudict_ready = False
        self._pypinyin = None
        self._pypinyin_ready = False

    def _ensure_japanese(self) -> None:
        if self._tagger_ready:
            return
        with self._lock:
            if self._tagger_ready:
                return
            try:
                import fugashi
                self._tagger = fugashi.Tagger()
            except Exception:
                self._tagger = None
            self._tagger_ready = True

    def _ensure_cmudict(self) -> None:
        if self._cmudict_ready:
            return
        with self._lock:
            if self._cmudict_ready:
                return
            try:
                import cmudict
                self._cmudict = cmudict.dict()
            except Exception:
                self._cmudict = {}
            self._cmudict_ready = True

    def _ensure_pypinyin(self) -> None:
        if self._pypinyin_ready:
            return
        with self._lock:
            if self._pypinyin_ready:
                return
            try:
                import pypinyin
                self._pypinyin = pypinyin
            except Exception:
                self._pypinyin = None
            self._pypinyin_ready = True

    # ---- English ----

    def transcribe_english_word(self, word: str) -> str:
        """Convert a single English token (including contractions/slang) to Korean Hangul."""
        if not word:
            return ""
        # Handle hyphenated words like "uh-huh" or "non-stop"
        low = word.lower().replace("’", "'")
        if low in ENGLISH_SINGING_LEXICON:
            return ENGLISH_SINGING_LEXICON[low]
        if "-" in low:
            parts = [self.transcribe_english_word(p) for p in low.split("-") if p]
            return " ".join(parts)

        self._ensure_cmudict()
        cmu = self._cmudict or {}

        # Direct CMUDict lookup
        key = low.strip("'")
        if key in ENGLISH_SINGING_LEXICON:
            return ENGLISH_SINGING_LEXICON[key]
        if key in cmu:
            return arpabet_to_hangul(cmu[key][0])

        # Handle informal -in' (runnin', throwin', singin')
        if low.endswith("in'"):
            ing_form = low[:-1] + "g"
            if ing_form in cmu:
                phones = list(cmu[ing_form][0])
                if phones and phones[-1] == "NG":
                    phones[-1] = "N"
                return arpabet_to_hangul(phones)

        # Handle possessive 's
        if key.endswith("'s") and len(key) > 2:
            base = key[:-2]
            base_kr = self.transcribe_english_word(base)
            return base_kr + "즈"

        # Handle plural/3rd-person -s or -es
        if key.endswith("s") and len(key) > 3 and key[:-1] in cmu:
            return arpabet_to_hangul(cmu[key[:-1]][0]) + "즈"

        # Fallback OOV phonetic rules
        return english_oov_to_hangul(key)

    def transcribe_english_segment(self, text: str) -> str:
        """Transcribe an English text segment into natural Korean Hangul."""
        def _repl(m: re.Match) -> str:
            tok = m.group(0)
            return self.transcribe_english_word(tok)

        return re.sub(r"['’]?[A-Za-z]+(?:['’\-][A-Za-z]+)*['’]?", _repl, text)

    # ---- Japanese ----

    def transcribe_japanese_segment(self, text: str) -> str:
        """Transcribe a Japanese lyric line/segment into clean, phrase-spaced Hangul."""
        normalized = text.translate(KYUJITAI_MAP)
        self._ensure_japanese()
        if self._tagger is None:
            return katakana_to_hangul(normalized)

        # Split out embedded Latin words so English inside J-pop uses CMUDict!
        tokens_out: List[str] = []
        current_chunk = ""

        # Process contiguous non-Latin vs Latin chunks
        for seg in re.split(r"([A-Za-z]+(?:['’\-][A-Za-z]+)*['’]?)", normalized):
            if not seg:
                continue
            if RE_LATIN.fullmatch(seg[0]):
                if current_chunk:
                    tokens_out.append(current_chunk)
                    current_chunk = ""
                tokens_out.append(self.transcribe_english_segment(seg))
                continue

            words = self._tagger(seg)
            for w in words:
                surf = w.surface
                if not surf.strip():
                    if current_chunk:
                        tokens_out.append(current_chunk)
                        current_chunk = ""
                    continue

                pos1 = getattr(w.feature, "pos1", "") or ""
                kana = getattr(w.feature, "kana", None)
                pron = getattr(w.feature, "pron", None)

                # Punctuation / symbols
                if pos1 in ("補助記号", "記号") or surf in "「」『』（）()、。？！?!・…♪♡★〜~":
                    if current_chunk:
                        tokens_out.append(current_chunk)
                        current_chunk = ""
                    if surf in "?!？！":
                        if tokens_out:
                            tokens_out[-1] += surf
                    continue

                # Determine optimal reading in Katakana
                if pos1 == "助詞":
                    # Particles: は->ワ, へ->エ, を->オ (pron gives exact spoken form)
                    reading = pron or kana or surf
                elif kana and kana != "*":
                    # Prefer kana over pron for clean singing vowels (e.g. 今日->キョウ->쿄우/쿄, そう->ソウ->소우)
                    # except when surf is pure Katakana loanword
                    if re.fullmatch(r"[\u30A0-\u30FFー]+", surf):
                        reading = surf
                    else:
                        reading = kana
                elif pron and pron != "*":
                    reading = pron
                else:
                    reading = surf

                kr = katakana_to_hangul(reading)
                if not kr:
                    continue

                # Natural Korean phrase grouping (bunsetsu spacing):
                # Attach particles (助詞), auxiliaries (助動詞), suffixes (接尾辞) to previous word!
                if pos1 in ("助詞", "助動詞", "接尾辞") and current_chunk:
                    current_chunk += kr
                else:
                    if current_chunk:
                        tokens_out.append(current_chunk)
                    current_chunk = kr

            if current_chunk:
                tokens_out.append(current_chunk)
                current_chunk = ""

        # Clean up spacing
        result = " ".join(t for t in tokens_out if t).strip()
        result = re.sub(r"\s+([?!？！])", r"\1", result)
        return result

    # ---- Chinese ----

    def transcribe_chinese_segment(self, text: str) -> str:
        """Transcribe Mandarin Chinese Hanzi into Korean Hangul via PyPinyin."""
        self._ensure_pypinyin()
        if self._pypinyin is None:
            return text
        from pypinyin import Style, lazy_pinyin
        pinyins = lazy_pinyin(text, style=Style.NORMAL, errors="default")
        out: List[str] = []
        for p in pinyins:
            if re.fullmatch(r"[A-Za-züv]+", p):
                out.append(pinyin_syllable_to_hangul(p))
            elif p.strip():
                out.append(p)
        return " ".join(out).strip()

    # ---- Unified Line & Song Processor ----

    def transcribe_line(self, line: str, lang_hint: str = "AUTO") -> str:
        """Generate Korean pronunciation for a single lyric line."""
        stripped = line.strip()
        if not stripped:
            return ""
        if not needs_pronunciation(stripped):
            return ""

        has_kana = bool(RE_KANA.search(stripped))
        has_hanzi = bool(RE_HANZI.search(stripped))
        has_latin = bool(RE_LATIN.search(stripped))
        has_kr = bool(RE_HANGUL.search(stripped))

        # Japanese line (or JP song with Kanji-only line)
        if has_kana or (has_hanzi and lang_hint == "JP"):
            if has_kr:
                # Mixed Korean + Japanese
                parts = re.split(r"([\uAC00-\uD7A3]+)", stripped)
                return "".join(
                    p if RE_HANGUL.search(p) else self.transcribe_japanese_segment(p)
                    for p in parts
                ).strip()
            return self.transcribe_japanese_segment(stripped)

        # Chinese line
        if has_hanzi and lang_hint == "ZH":
            return self.transcribe_chinese_segment(stripped)

        # Pure or Mixed English + Korean line
        if has_latin and not has_hanzi:
            out = self.transcribe_english_segment(stripped)
            # Clean redundant spaces
            return re.sub(r"\s{2,}", " ", out).strip()

        # Ambiguous Hanzi line without Kana: default to Japanese if JP hint else Chinese
        if has_hanzi:
            return self.transcribe_chinese_segment(stripped)

        return ""

    def enrich_lines(self, lines: List[LyricLine], lang_hint: str = "AUTO") -> Tuple[str, List[LyricLine]]:
        """Detect language and populate Korean pronunciation on all lyric lines."""
        detected = lang_hint if lang_hint != "AUTO" else detect_song_language([l.text for l in lines])
        for line in lines:
            if not line.pronunciation and line.text.strip():
                line.pronunciation = self.transcribe_line(line.text, lang_hint=detected)
        return detected, lines

    def translate_lines_to_korean(self, lines: List[LyricLine], lang_hint: str = "AUTO") -> List[LyricLine]:
        """Batch-translate non-Korean lyric lines into natural Korean via public Google Translate."""
        indices_to_translate: List[int] = []
        texts_to_translate: List[str] = []

        for idx, line in enumerate(lines):
            t = line.text.strip()
            if not t or line.translation:
                continue
            # Skip purely Korean lines
            if not needs_pronunciation(t):
                continue
            indices_to_translate.append(idx)
            texts_to_translate.append(t)

        if not texts_to_translate:
            return lines

        sl = {"JP": "ja", "EN": "en", "ZH": "zh-CN"}.get(lang_hint, "auto")

        # Batch in chunks of 22 lines to stay well under URL limits and keep alignment crisp
        chunk_size = 22
        for start in range(0, len(texts_to_translate), chunk_size):
            chunk_texts = texts_to_translate[start : start + chunk_size]
            chunk_indices = indices_to_translate[start : start + chunk_size]
            joined = "\n".join(chunk_texts)
            try:
                url = (
                    "https://translate.googleapis.com/translate_a/single"
                    f"?client=gtx&sl={sl}&tl=ko&dt=t&q={urllib.parse.quote(joined)}"
                )
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                translated_full = "".join(seg[0] for seg in payload[0] if seg and seg[0])
                translated_lines = translated_full.split("\n")
                for i, line_idx in enumerate(chunk_indices):
                    if i < len(translated_lines):
                        tr = translated_lines[i].strip()
                        if tr and tr != lines[line_idx].text.strip():
                            lines[line_idx].translation = tr
            except Exception:
                # Gracefully continue if offline or rate-limited
                continue

        return lines


# Global singleton instance
_ENGINE: Optional[PronunciationEngine] = None


def get_pronunciation_engine() -> PronunciationEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = PronunciationEngine()
    return _ENGINE
