"""Daily orchestrator: pick next ready Day -> render MP4 -> upload scheduled Short -> update state."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from auto_words import append_days_if_low
from fetch_sheet import resolve_words_csv
from render import get_day_timing, get_day_words_limit, load_day_words, load_settings, render_day_video
from upload import upload_scheduled_short

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "state" / "uploaded.json"
KST = timezone(timedelta(hours=9))


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {"uploaded_days": {}}
    return json.loads(STATE_PATH.read_text(encoding="utf-8-sig"))


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def find_next_ready_day(csv_path: Path, uploaded_days: dict) -> int | None:
    ready_counts: dict[int, int] = {}
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if not row.get("day"):
                continue
            if row.get("status", "ready").strip().lower() != "ready":
                continue
            d = int(row["day"].strip())
            ready_counts[d] = ready_counts.get(d, 0) + 1

    for d in sorted(ready_counts.keys()):
        if str(d) not in uploaded_days and ready_counts[d] >= 1:
            return d
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Run daily Japanese Shorts render + scheduled upload.")
    parser.add_argument("--day", type=int, default=None, help="Explicit Day number (default: next un-uploaded ready Day)")
    parser.add_argument("--dry-run", action="store_true", help="Render MP4 only; skip YouTube upload and state update")
    args = parser.parse_args()

    cfg = load_settings()
    csv_path = resolve_words_csv()
    state = load_state()
    uploaded = state.setdefault("uploaded_days", {})

    # Hands-free auto-refill: if < 3 pending days remain and GEMINI_API_KEY is set, generate more days automatically
    if csv_path == (ROOT / "data" / "words.csv"):
        try:
            append_days_if_low(csv_path, uploaded, min_buffer_days=3, add_count=3)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] auto_words refill failed (continuing with existing CSV): {exc}")

    if not args.dry_run and args.day is None:
        today_kst = datetime.now(KST).strftime("%Y-%m-%d")
        for d_key, info in uploaded.items():
            pub_kst = str(info.get("publish_at_kst", ""))
            if pub_kst.startswith(today_kst):
                print(f"Day {d_key} is already scheduled for today ({pub_kst}). Skipping so only 1 Short publishes per day.")
                return

    day = args.day if args.day is not None else find_next_ready_day(csv_path, uploaded)
    if day is None:
        print("No pending ready Day left to upload. Add more days to words.csv or Google Sheets.")
        return

    if not args.dry_run and str(day) in uploaded:
        print(f"Day {day} was already uploaded (video_id={uploaded[str(day)].get('video_id')}). Skipping.")
        return

    words = load_day_words(csv_path, day, max_words=get_day_words_limit(cfg, day))
    out_mp4 = ROOT / "out" / f"day_{day:02d}.mp4"
    print(f"Rendering Day {day:02d} ({words[0]['theme_ko']}, {len(words)} words)...")
    asyncio.run(render_day_video(day, csv_path, out_mp4, cfg))
    print(f"Rendered successfully: {out_mp4} ({out_mp4.stat().st_size / 1024:.1f} KB)")

    if args.dry_run:
        print("Dry-run enabled: skipping YouTube upload.")
        return

    res = upload_scheduled_short(out_mp4, cfg, words)
    ver_tag, _ = get_day_timing(cfg, day)
    uploaded[str(day)] = {
        "video_id": res["video_id"],
        "title": res["title"],
        "format_version": ver_tag,
        "publish_at_kst": res["publish_at_kst"],
        "publish_at_utc": res["publish_at"],
        "uploaded_at_kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
    }
    save_state(state)
    print(f"Updated {STATE_PATH}")


if __name__ == "__main__":
    main()
