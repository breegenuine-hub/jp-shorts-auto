"""Scheduled YouTube Shorts uploader via YouTube Data API v3."""

from __future__ import annotations

import json
import os
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
PLAYLIST_SCOPES = {
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
}


def load_credentials() -> Credentials:
    raw = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if raw:
        info = json.loads(raw)
        creds = Credentials.from_authorized_user_info(info)
    else:
        token_path = ROOT / "secrets" / "token.json"
        if not token_path.exists():
            raise FileNotFoundError(
                "Neither YOUTUBE_TOKEN_JSON env var nor secrets/token.json found. Run src/auth_once.py first."
            )
        creds = Credentials.from_authorized_user_file(str(token_path))

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return creds


def has_playlist_scope(creds: Credentials) -> bool:
    granted = set(creds.scopes or [])
    return bool(granted & PLAYLIST_SCOPES)


def ensure_playlist(youtube: Any, cfg: dict[str, Any]) -> str:
    """Return configured or title-matched playlist ID, creating a public playlist if needed."""
    up = cfg.get("upload", {})
    configured_id = str(up.get("playlist_id", "")).strip()
    if configured_id:
        return configured_id

    title = str(up.get("playlist_title", "왕초보 일본어 단어 퀴즈")).strip()
    desc = str(up.get("playlist_description", "")).strip()

    # Search existing channel playlists by exact title
    req = youtube.playlists().list(part="snippet", mine=True, maxResults=50)
    resp = req.execute()
    for item in resp.get("items", []):
        if item.get("snippet", {}).get("title", "").strip() == title:
            return item["id"]

    # Create new public playlist
    created = (
        youtube.playlists()
        .insert(
            part="snippet,status",
            body={
                "snippet": {"title": title, "description": desc, "defaultLanguage": "ko"},
                "status": {"privacyStatus": "public"},
            },
        )
        .execute()
    )
    pl_id = created["id"]
    print(f"Created playlist '{title}' (id={pl_id})")
    return pl_id


def add_video_to_playlist(youtube: Any, creds: Credentials, video_id: str, cfg: dict[str, Any]) -> str | None:
    """Add video_id to the series playlist if credentials have playlist permission."""
    if not has_playlist_scope(creds):
        print("[WARN] Playlist add skipped: token only has 'youtube.upload' scope. Re-run 'python src/auth_once.py' once to enable auto-playlist.")
        return None
    try:
        pl_id = ensure_playlist(youtube, cfg)
        # Avoid duplicate entries
        existing_ids: set[str] = set()
        page_token: str | None = None
        while True:
            resp = (
                youtube.playlistItems()
                .list(part="contentDetails", playlistId=pl_id, maxResults=50, pageToken=page_token)
                .execute()
            )
            for it in resp.get("items", []):
                vid = it.get("contentDetails", {}).get("videoId")
                if vid:
                    existing_ids.add(vid)
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        if video_id not in existing_ids:
            youtube.playlistItems().insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": pl_id,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
            ).execute()
            print(f"Added video_id={video_id} to playlist={pl_id}")
        else:
            print(f"video_id={video_id} already in playlist={pl_id}")
        return pl_id
    except HttpError as exc:
        print(f"[WARN] Playlist add failed (upload succeeded): {exc}")
        return None


def compute_slot_publish_at(
    start_kst: str,
    end_kst: str,
    target_date_kst: date | None = None,
) -> tuple[str, str]:
    """Pick a random publish time in [start_kst, end_kst] on target_date_kst (or today/tomorrow)."""
    sh, sm = [int(x) for x in start_kst.split(":")]
    eh, em = [int(x) for x in end_kst.split(":")]
    now_kst = datetime.now(KST)
    base_date = target_date_kst or now_kst.date()

    win_start = datetime(base_date.year, base_date.month, base_date.day, sh, sm, 0, tzinfo=KST)
    win_end = datetime(base_date.year, base_date.month, base_date.day, eh, em, 0, tzinfo=KST)

    if target_date_kst is None and win_end <= now_kst + timedelta(minutes=15):
        win_start += timedelta(days=1)
        win_end += timedelta(days=1)

    earliest = max(win_start, now_kst + timedelta(minutes=15))
    if earliest > win_end:
        chosen_kst = earliest
    else:
        total_mins = max(0, int((win_end - earliest).total_seconds() // 60))
        chosen_kst = earliest + timedelta(minutes=random.randint(0, total_mins))

    utc_iso = chosen_kst.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    kst_str = chosen_kst.strftime("%Y-%m-%d %H:%M KST")
    return utc_iso, kst_str


def compute_random_publish_at(start_kst: str = "07:00", end_kst: str = "07:45") -> tuple[str, str]:
    """Backwards-compatible helper for single-window scheduling."""
    return compute_slot_publish_at(start_kst, end_kst, target_date_kst=None)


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
            f"한글 발음과 그림 힌트로 쉽게 익히는 왕초보 일본어 Day {day:02d} ({theme_ko}) 편입니다.\n"
            f"마지막 복습 카드를 캡처해서 하루에 한 번씩 복습해 보세요!\n\n"
            f"[오늘의 {len(words)}단어 · 한글 발음]\n{word_lines}\n\n"
            f"{cta_txt}\n"
            f"#일본어 #왕초보일본어 #한글발음일본어 #일본여행일본어 {theme_tag} #shorts"
        )
        tags = list(cfg["upload"]["tags"]) + [theme_tag.lstrip("#"), theme_ko, "한글발음일본어", "일본여행일본어"]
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
    publish_at_kst: str | None = None,
) -> dict[str, str]:
    creds = load_credentials()
    youtube = build("youtube", "v3", credentials=creds)

    title, description, tags = build_metadata(cfg, words)
    win = cfg.get("publish_window_kst", {"start": "07:00", "end": "07:45"})
    if publish_at_utc:
        publish_at = publish_at_utc
        if publish_at_kst:
            pub_kst_readable = publish_at_kst
        else:
            dt_utc = datetime.fromisoformat(publish_at_utc.replace("Z", "+00:00"))
            pub_kst_readable = dt_utc.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
    else:
        publish_at, pub_kst_readable = compute_random_publish_at(win["start"], win["end"])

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
    print(f"Uploaded video_id={video_id} | publishAt={pub_kst_readable} ({publish_at}) | title={title}")
    playlist_id = add_video_to_playlist(youtube, creds, video_id, cfg)
    res = {
        "video_id": video_id,
        "publish_at": publish_at,
        "publish_at_kst": pub_kst_readable,
        "title": title,
    }
    if playlist_id:
        res["playlist_id"] = playlist_id
    return res


def sync_all_uploaded_to_playlist(cfg: dict[str, Any], uploaded_days: dict[str, Any]) -> str | None:
    """Backfill all already-uploaded Day videos into the series playlist in ascending Day order."""
    creds = load_credentials()
    if not has_playlist_scope(creds):
        raise PermissionError("Token does not have 'youtube' playlist scope. Run 'python src/auth_once.py' first.")
    youtube = build("youtube", "v3", credentials=creds)
    pl_id: str | None = None
    for d_key in sorted(uploaded_days.keys(), key=lambda x: int(x)):
        vid = uploaded_days[d_key].get("video_id")
        if vid:
            pl_id = add_video_to_playlist(youtube, creds, vid, cfg)
    return pl_id
