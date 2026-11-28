"""Hands-free beginner Japanese word generator using the free Gemini API.

Automatically appends a new Day (10 unique beginner words + kana + Korean meaning + example_ja + example_ko)
to data/words.csv whenever remaining un-uploaded Days fall below the threshold.
Uses only Python stdlib (urllib.request) — no extra dependencies needed.
"""

from __future__ import annotations

import csv
import json
import os
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TOPIC_CYCLE = [
    ("#기초숫자", "기초 숫자 · 개수"),
    ("#시간요일", "시간 · 요일"),
    ("#가족사람", "가족 · 사람"),
    ("#신체얼굴", "신체 · 얼굴"),
    ("#집방물건", "집 · 방 물건"),
    ("#음식음료", "음식 · 음료"),
    ("#옷소품", "옷 · 패션 소품"),
    ("#일본카페", "일본 카페 주문"),
    ("#일본편의점", "일본 편의점 필수"),
    ("#일본식당", "일본 식당 주문"),
    ("#일본전철", "전철 · 길찾기"),
    ("#일본쇼핑", "쇼핑 · 면세"),
    ("#일본호텔", "호텔 · 숙소"),
    ("#공항입국", "공항 · 입국"),
    ("#기초동사2", "필수 동사 2편"),
    ("#감정기분", "감정 · 기분"),
    ("#취미여가", "취미 · 여가"),
    ("#위치방향", "위치 · 방향"),
    ("#계절바다", "계절 · 바닷가"),
    ("#병원약국", "병원 · 약국 기초"),
    ("#학교공부", "학교 · 공부"),
    ("#교통탈것", "탈것 · 이동"),
    ("#야채식재료", "채소 · 식재료"),
    ("#디저트간식", "디저트 · 간식"),
    ("#기초형용사2", "필수 형용사 2편"),
    ("#일상회화", "매일 쓰는 짧은 표현"),
]


def read_existing_csv(csv_path: Path) -> tuple[int, set[str]]:
    max_day = 0
    used_ja: set[str] = set()
    if not csv_path.exists():
        return 0, used_ja
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if not row.get("day"):
                continue
            d = int(row["day"].strip())
            if d > max_day:
                max_day = d
            ja = row.get("ja", "").strip()
            if ja:
                used_ja.add(ja)
    return max_day, used_ja


def _has_hangul(s: str) -> bool:
    return bool(re.search(r"[\uAC00-\uD7A3]", s))


def _has_kana(s: str) -> bool:
    return bool(re.search(r"[\u3040-\u309F\u30A0-\u30FF]", s))


def call_gemini_generate_day(day: int, theme_tag: str, theme_ko: str, used_ja: set[str], api_key: str) -> list[dict]:
    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    model_candidates = ([env_model] if env_model else []) + [
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
    ]

    recent_used = sorted(used_ja)[-250:]
    prompt = f"""너는 한국인 대상 왕초보 일본어(JLPT N5 기초) 단어장 작가다.
Day {day} 주제 '{theme_ko}' ({theme_tag})에 맞는 왕초보 일본어 단어 12개(중복 여유분 포함)를 JSON 배열로만 출력하라.

규칙:
1. 순수 JSON 배열만 반환 (마크다운 코드블록·설명 금지).
2. 각 객체 키: "ja", "kana", "ko", "example_ja", "example_ko"
3. 난이도: 완전 왕초보(JLPT N5 최빈출). 1~3번은 아주 쉬운 단어, 4~7번 핵심, 8~12번 실전 단어.
4. "ja"와 "kana"는 반드시 일본어만 작성 (한글 절대 금지). 외래어는 가타카나, 한자어는 "kana"에 히라가나 표기.
5. "example_ja"는 반드시 100% 일본어 문장(15자 이내, 한글 절대 금지, 해당 단어 포함).
6. "ko"(10자 이내)와 "example_ko"는 자연스러운 한국어.
7. 아래 기존 사용 단어와 중복 금지:
{", ".join(recent_used)}
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.35,
            "responseMimeType": "application/json",
        },
    }
    body = json.dumps(payload).encode("utf-8")
    last_err: Exception | None = None

    for model in model_candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text, flags=re.MULTILINE).strip()
            items = json.loads(raw_text)
            if not isinstance(items, list):
                raise ValueError("Response is not a JSON list")

            cleaned: list[dict] = []
            seen_local: set[str] = set()
            for it in items:
                ja = str(it.get("ja", "")).strip()
                kana = str(it.get("kana", "")).strip()
                ko = str(it.get("ko", "")).strip()
                ex_ja = str(it.get("example_ja", "")).strip()
                ex_ko = str(it.get("example_ko", "")).strip()
                if not (ja and kana and ko and ex_ja and ex_ko):
                    continue
                # Strict language sanity checks
                if _has_hangul(ja) or _has_hangul(kana) or _has_hangul(ex_ja):
                    continue
                if not _has_kana(kana) or not _has_kana(ex_ja):
                    continue
                if not _has_hangul(ko) or not _has_hangul(ex_ko):
                    continue
                if ja in used_ja or ja in seen_local:
                    continue
                seen_local.add(ja)
                cleaned.append(
                    {
                        "day": day,
                        "theme_tag": theme_tag,
                        "theme_ko": theme_ko,
                        "no": len(cleaned) + 1,
                        "ja": ja,
                        "kana": kana,
                        "ko": ko,
                        "example_ja": ex_ja,
                        "example_ko": ex_ko,
                        "status": "ready",
                    }
                )
                if len(cleaned) == 10:
                    break

            if len(cleaned) < 10:
                raise ValueError(f"Only {len(cleaned)} valid words passed strict JP/KR validation")
            print(f"[auto_words] Model '{model}' succeeded with 10 validated words.")
            return cleaned
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            print(f"[auto_words] Model '{model}' failed ({exc}), trying fallback...")

    raise RuntimeError(f"All Gemini models failed: {last_err}")


def append_days_if_low(csv_path: Path, uploaded_days: dict, min_buffer_days: int = 3, add_count: int = 3) -> int:
    """If fewer than min_buffer_days of un-uploaded ready Days remain, generate add_count new Days via Gemini API."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return 0

    ready_days: set[int] = set()
    if csv_path.exists():
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("day") and row.get("status", "ready").strip().lower() == "ready":
                    ready_days.add(int(row["day"].strip()))

    pending = [d for d in ready_days if str(d) not in uploaded_days]
    if len(pending) >= min_buffer_days:
        return 0

    max_day, used_ja = read_existing_csv(csv_path)
    added = 0
    fieldnames = ["day", "theme_tag", "theme_ko", "no", "ja", "kana", "ko", "example_ja", "example_ko", "status"]

    for i in range(add_count):
        next_day = max_day + 1 + i
        theme_tag, theme_ko = TOPIC_CYCLE[(next_day - 8) % len(TOPIC_CYCLE)]
        print(f"[auto_words] Generating Day {next_day:02d} ({theme_ko}) via Gemini API...")
        new_rows = call_gemini_generate_day(next_day, theme_tag, theme_ko, used_ja, api_key)
        for r in new_rows:
            used_ja.add(r["ja"])

        with open(csv_path, "a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writerows(new_rows)
        added += 1
        print(f"[auto_words] Appended Day {next_day:02d} ({len(new_rows)} words) to {csv_path}")

    return added


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate new beginner Japanese days into data/words.csv via Gemini API.")
    parser.add_argument("--add", type=int, default=1, help="Number of days to generate right now")
    args = parser.parse_args()

    csv_file = ROOT / "data" / "words.csv"
    added_n = append_days_if_low(csv_file, uploaded_days={}, min_buffer_days=99999, add_count=args.add)
    print(f"Added {added_n} day(s).")
