"""Scheduled YouTube Shorts uploader via YouTube Data API v3."""

from __future__ import annotations

import json
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def load_credentials() -> Credentials:
    raw = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if raw:
        info = json.loads(raw)
        creds = Credentials.from_authorized_user_info(info, SCOPES)
    else:
        token_path = ROOT / "secrets" / "token.json"
        if not token_path.exists():
            raise FileNotFoundError(
                "Neither YOUTUBE_TOKEN_JSON env var nor secrets/token.json found. Run src/auth_once.py first."
            )
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return creds


def compute_random_publish_at(start_kst: str = "06:00", end_kst: str = "08:00") -> tuple[str, str]:
    """Pick a random publish time between start_kst and end_kst (inclusive).

    Returns (utc_iso_z, kst_readable).
    If the window has already passed (or < 15 min remains) today, schedules for tomorrow.
    """
    sh, sm = [int(x) for x in start_kst.split(":")]
    eh, em = [int(x) for x in end_kst.split(":")]
    now_kst = datetime.now(KST)

    win_start = now_kst.replace(hour=sh, minute=sm, second=0, microsecond=0)
    win_end = now_kst.replace(hour=eh, minute=em, second=0, microsecond=0)
    if win_end <= now_kst + timedelta(minutes=15):
        win_start += timedelta(days=1)
        win_end += timedelta(days=1)

    earliest = max(win_start, now_kst + timedelta(minutes=15))
    total_mins = max(0, int((win_end - earliest).total_seconds() // 60))
    offset_mins = random.randint(0, total_mins)
    chosen_kst = earliest + timedelta(minutes=offset_mins)
    utc_iso = chosen_kst.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    kst_str = chosen_kst.strftime("%Y-%m-%d %H:%M KST")
    return utc_iso, kst_str


def build_metadata(cfg: dict[str, Any], words: list[dict[str, Any]]) -> tuple[str, str, list[str]]:
    day = words[0]["day"]
    theme_ko = words[0]["theme_ko"]
    theme_tag = words[0]["theme_tag"]
    v2_start = int(cfg.get("v2_start_day", 999))
    is_senior = day >= v2_start and str(cfg.get("timing_v2", {}).get("format_style", "")) == "senior"

    if is_senior:
        title = f"왕초보 Day {day:02d} 일본어 단어 {len(words)}개｜{theme_ko} (한글 발음) #shorts"
        word_lines = "\n".join(
            f"{w['no']}. {w['ja']} [{w.get('pronun_ko', w['kana'])}] - {w['ko']} / 예: {w['example_ja']} ({w['example_ko']})"
            for w in words
        )
        cta_txt = cfg.get("design_senior", cfg["design"])["review_cta"]
        description = (
            f"큰 글씨와 한글 발음으로 천천히 따라 읽는 왕초보 일본어 Day {day:02d} ({theme_ko}) 편입니다.\n"
            f"히라가나를 몰라도 소리 내어 따라 읽고, 마지막 복습 카드를 캡처해서 크게 보세요!\n\n"
            f"[오늘의 {len(words)}단어 · 한글 발음]\n{word_lines}\n\n"
            f"{cta_txt}\n"
            f"#일본어 #왕초보일본어 #한글발음일본어 #일본여행일본어 {theme_tag} #shorts"
        )
        tags = list(cfg["upload"]["tags"]) + [theme_tag.lstrip("#"), theme_ko, "한글발음일본어", "큰글씨일본어", "시니어일본어"]
    else:
        title = f"왕초보 Day {day:02d} 일본어 단어 {len(words)}개｜{theme_ko} #shorts"
        word_lines = "\n".join(
            f"{w['no']}. {w['ja']} ({w['kana']}) - {w['ko']} / 예: {w['example_ja']} ({w['example_ko']})"
            for w in words
        )
        description = (
            f"하루 {len(words)}단어, 3초 퀴즈로 외우는 왕초보 일본어 Day {day:02d} ({theme_ko}) 편입니다.\n"
            f"마지막 복습 카드를 캡처해서 하루에 한 번씩 눈으로 훑어보세요!\n\n"
            f"[오늘의 {len(words)}단어]\n{word_lines}\n\n"
            f"{cfg['design']['review_cta']}\n"
            f"#일본어 #왕초보일본어 #일본어단어 {theme_tag} #shorts"
        )
        tags = list(cfg["upload"]["tags"]) + [theme_tag.lstrip("#"), theme_ko]
    return title, description, tags


def upload_scheduled_short(
    mp4_path: Path,
    cfg: dict[str, Any],
    words: list[dict[str, Any]],
    publish_at_utc: str | None = None,
) -> dict[str, str]:
    creds = load_credentials()
    youtube = build("youtube", "v3", credentials=creds)

    title, description, tags = build_metadata(cfg, words)
    win = cfg.get("publish_window_kst", {"start": "06:00", "end": "08:00"})
    if publish_at_utc:
        publish_at = publish_at_utc
        publish_at_kst = publish_at_utc
    else:
        publish_at, publish_at_kst = compute_random_publish_at(win["start"], win["end"])

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags,
            "categoryId": cfg["upload"].get("category_id", "27"),
            "defaultLanguage": cfg["upload"].get("default_language", "ko"),
            "defaultAudioLanguage": cfg["upload"].get("default_audio_language", "ja"),
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(mp4_path), mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=True)
    response = None
    while response is None:
        _, response = request.next_chunk()

    video_id = response["id"]
    print(f"Uploaded video_id={video_id} | publishAt={publish_at_kst} ({publish_at}) | title={title}")
    return {"video_id": video_id, "publish_at": publish_at, "publish_at_kst": publish_at_kst, "title": title}
