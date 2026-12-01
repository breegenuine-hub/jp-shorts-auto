"""Convert Japanese Hiragana/Katakana readings into senior-friendly Korean pronunciation."""

from __future__ import annotations

# Katakana -> Hiragana offset (0x30A1..0x30F6 -> 0x3041..0x3096)
def _kata_to_hira(text: str) -> str:
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


DIGRAPHS: dict[str, str] = {
    "きゃ": "캬", "きゅ": "큐", "きょ": "쿄",
    "しゃ": "샤", "しゅ": "슈", "しょ": "쇼", "しぇ": "셰",
    "ちゃ": "차", "ちゅ": "추", "ちょ": "초", "ちぇ": "체",
    "にゃ": "냐", "にゅ": "뉴", "にょ": "뇨",
    "ひゃ": "햐", "ひゅ": "휴", "ひょ": "효",
    "みゃ": "먀", "みゅ": "뮤", "みょ": "묘",
    "りゃ": "랴", "りゅ": "류", "りょ": "료",
    "ぎゃ": "갸", "ぎゅ": "규", "ぎょ": "교",
    "じゃ": "자", "じゅ": "주", "じょ": "조", "じぇ": "제",
    "ぢゃ": "자", "ぢゅ": "주", "ぢょ": "조",
    "びゃ": "뱌", "びゅ": "뷰", "びょ": "뵤",
    "ぴゃ": "퍄", "ぴゅ": "퓨", "ぴょ": "표",
    "ふぁ": "파", "ふぃ": "피", "ふぇ": "페", "ふぉ": "포",
    "てぃ": "티", "でぃ": "디", "とぅ": "투", "どぅ": "두",
    "うぃ": "위", "うぇ": "웨", "うぉ": "워",
    "ゔぁ": "바", "ゔぃ": "비", "ゔぇ": "베", "ゔぉ": "보",
    "つぁ": "차", "つぃ": "치", "つぇ": "체", "つぉ": "초",
}

MONOGRAPHS: dict[str, str] = {
    "あ": "아", "い": "이", "う": "우", "え": "에", "お": "오",
    "か": "카", "き": "키", "く": "쿠", "け": "케", "こ": "코",
    "さ": "사", "し": "시", "す": "스", "せ": "세", "そ": "소",
    "た": "타", "ち": "치", "つ": "츠", "て": "테", "と": "토",
    "な": "나", "に": "니", "ぬ": "누", "ね": "네", "の": "노",
    "は": "하", "ひ": "히", "ふ": "후", "へ": "헤", "ほ": "호",
    "ま": "마", "み": "미", "む": "무", "め": "메", "も": "모",
    "や": "야", "ゆ": "유", "よ": "요",
    "ら": "라", "り": "리", "る": "루", "れ": "레", "ろ": "로",
    "わ": "와", "を": "오",
    "が": "가", "ぎ": "기", "ぐ": "구", "げ": "게", "ご": "고",
    "ざ": "자", "じ": "지", "ず": "즈", "ぜ": "제", "ぞ": "조",
    "だ": "다", "ぢ": "지", "づ": "즈", "で": "데", "ど": "도",
    "ば": "바", "び": "비", "ぶ": "부", "べ": "베", "ぼ": "보",
    "ぱ": "파", "ぴ": "피", "ぷ": "푸", "ぺ": "페", "ぽ": "포",
    "ぁ": "아", "ぃ": "이", "ぅ": "우", "ぇ": "에", "ぉ": "오",
    "ゃ": "야", "ゅ": "유", "ょ": "요",
    "ゔ": "부",
}

# Hangul syllable helpers for adding batchim (ㄴ=4, ㅅ=19)
_HANGUL_BASE = 0xAC00
_HANGUL_END = 0xD7A3


def _add_batchim(syllable: str, jong_idx: int) -> str:
    if not syllable:
        return syllable
    code = ord(syllable)
    if _HANGUL_BASE <= code <= _HANGUL_END:
        offset = code - _HANGUL_BASE
        if offset % 28 == 0:
            return chr(code + jong_idx)
    return syllable


def kana_to_korean(kana: str) -> str:
    """Convert Japanese kana reading into intuitive Korean pronunciation."""
    hira = _kata_to_hira(kana.strip())
    result: list[str] = []
    i = 0
    n = len(hira)

    while i < n:
        ch = hira[i]

        # Long vowel mark ー -> soft hyphen/elongation
        if ch == "ー":
            if result:
                result.append("-")
            i += 1
            continue

        # Small tsu (っ): attach ㅅ batchim to previous Hangul syllable
        if ch == "っ":
            if result:
                result[-1] = _add_batchim(result[-1], 19)  # ㅅ
            i += 1
            continue

        # Moraic N (ん): attach ㄴ batchim to previous Hangul syllable
        if ch == "ん":
            if result:
                result[-1] = _add_batchim(result[-1], 4)  # ㄴ
            else:
                result.append("응")
            i += 1
            continue

        # Digraphs (2-char combos like きゃ, しょ, ふぁ)
        if i + 1 < n and hira[i : i + 2] in DIGRAPHS:
            result.append(DIGRAPHS[hira[i : i + 2]])
            i += 2
            continue

        # Monographs
        if ch in MONOGRAPHS:
            result.append(MONOGRAPHS[ch])
            i += 1
            continue

        # Keep punctuation / spaces / separators cleanly
        if ch in (" ", "・", "·", "、", "。", "！", "？", "~", "-"):
            result.append(" " if ch in (" ", "・", "·") else ch)
        i += 1

    return "".join(result).strip()
