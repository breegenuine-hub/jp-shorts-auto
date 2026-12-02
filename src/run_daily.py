"""Daily orchestrator: schedule up to 2 sequential Shorts/day (morning + evening) -> render -> upload -> add to playlist -> update state."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from auto_words import append_days_if_low
from fetch_sheet import resolve_words_csv
from render import get_day_timing, get_day_words_limit, load_day_words, load_settings, render_day_video
from upload import compute_slot_publish_at, sync_all_uploaded_to_playlist, upload_scheduled_short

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


def is_slot_already_scheduled(uploaded: dict, target_date: date, slot_name: str) -> str | None:
    """Return existing day key if (target_date, slot_name) already has a video scheduled."""
    date_prefix = target_date.strftime("%Y-%m-%d")
    for d_key, info in uploaded.items():
        pub_kst = str(info.get("publish_at_kst", ""))
        if not pub_kst.startswith(date_prefix):
            continue
        recorded_slot = str(info.get("slot", "")).strip().lower()
        if recorded_slot:
            if recorded_slot == slot_name:
                return d_key
            continue
        # Infer slot from hour for legacy records without explicit "slot"
        parts = pub_kst.split()
        if len(parts) >= 2 and ":" in parts[1]:
            hour = int(parts[1].split(":")[0])
            inferred = "morning" if hour < 14 else "evening"
            if inferred == slot_name:
                return d_key
    return None


def get_configured_slots(cfg: dict) -> list[dict[str, str]]:
    slots = cfg.get("publish_slots_kst")
    if slots and isinstance(slots, list):
        return slots
    win = cfg.get("publish_window_kst", {"start": "07:00", "end": "07:45"})
    return [{"name": "morning", "start": win["start"], "end": win["end"]}]


def process_one_slot(
    cfg: dict,
    csv_path: Path,
    state: dict,
    slot: dict[str, str],
    target_date: date,
    explicit_day: int | None = None,
    dry_run: bool = False,
) -> None:
    uploaded = state.setdefault("uploaded_days", {})
    slot_name = slot["name"]

    if not dry_run and explicit_day is None:
        existing_day = is_slot_already_scheduled(uploaded, target_date, slot_name)
        if existing_day is not None:
            print(f"[{target_date} {slot_name}] Already scheduled (Day {existing_day}). Skipping.")
            return

    # Skip a slot whose window has already passed for today (when scheduling today automatically)
    now_kst = datetime.now(KST)
    if not dry_run and explicit_day is None and target_date == now_kst.date():
        eh, em = [int(x) for x in slot["end"].split(":")]
        win_end = datetime(target_date.year, target_date.month, target_date.day, eh, em, 0, tzinfo=KST)
        if win_end <= now_kst + timedelta(minutes=15):
            print(f"[{target_date} {slot_name}] Window ({slot['start']}~{slot['end']} KST) already passed for today. Skipping.")
            return

    day = explicit_day if explicit_day is not None else find_next_ready_day(csv_path, uploaded)
    if day is None:
        print("No pending ready Day left to upload. Add more days to words.csv or Google Sheets.")
        return

    if not dry_run and str(day) in uploaded:
        print(f"Day {day} was already uploaded (video_id={uploaded[str(day)].get('video_id')}). Skipping.")
        return

    words = load_day_words(csv_path, day, max_words=get_day_words_limit(cfg, day))
    out_mp4 = ROOT / "out" / f"day_{day:02d}.mp4"
    print(f"[{target_date} {slot_name}] Rendering Day {day:02d} ({words[0]['theme_ko']}, {len(words)} words)...")
    asyncio.run(render_day_video(day, csv_path, out_mp4, cfg))
    print(f"Rendered successfully: {out_mp4} ({out_mp4.stat().st_size / 1024:.1f} KB)")

    if dry_run:
        print("Dry-run enabled: skipping YouTube upload.")
        return

    pub_utc, pub_kst = compute_slot_publish_at(slot["start"], slot["end"], target_date_kst=target_date)
    res = upload_scheduled_short(out_mp4, cfg, words, publish_at_utc=pub_utc, publish_at_kst=pub_kst)
    ver_tag, _ = get_day_timing(cfg, day)
    entry = {
        "video_id": res["video_id"],
        "title": res["title"],
        "format_version": ver_tag,
        "slot": slot_name,
        "publish_at_kst": res["publish_at_kst"],
        "publish_at_utc": res["publish_at"],
        "uploaded_at_kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
    }
    if res.get("playlist_id"):
        entry["playlist_id"] = res["playlist_id"]
    uploaded[str(day)] = entry
    save_state(state)
    print(f"Updated {STATE_PATH} with Day {day:02d} ({slot_name} -> {res['publish_at_kst']})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run daily Japanese Shorts render + scheduled upload (2/day + playlist).")
    parser.add_argument("--day", type=int, default=None, help="Explicit Day number (default: next un-uploaded ready Day)")
    parser.add_argument(
        "--slot",
        choices=["both", "morning", "evening"],
        default="both",
        help="Which daily slot(s) to schedule (default: both)",
    )
    parser.add_argument(
        "--for-tomorrow",
        action="store_true",
        help="Schedule for tomorrow's KST date (recommended for nightly cron so GitHub Actions delays never miss morning)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Render MP4 only; skip YouTube upload and state update")
    parser.add_argument("--sync-playlist", action="store_true", help="Backfill all already-uploaded Day videos into the playlist")
    args = parser.parse_args()

    cfg = load_settings()
    state = load_state()
    uploaded = state.setdefault("uploaded_days", {})

    if args.sync_playlist:
        pl_id = sync_all_uploaded_to_playlist(cfg, uploaded)
        print(f"Playlist sync complete (playlist_id={pl_id})")
        return

    csv_path = resolve_words_csv()

    # Hands-free auto-refill: keep at least 6 pending days (3 days of 2/day buffer)
    if csv_path == (ROOT / "data" / "words.csv"):
        try:
            append_days_if_low(csv_path, uploaded, min_buffer_days=6, add_count=4)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] auto_words refill failed (continuing with existing CSV): {exc}")

    now_kst = datetime.now(KST)
    target_date = (now_kst + timedelta(days=1)).date() if args.for_tomorrow else now_kst.date()

    all_slots = get_configured_slots(cfg)
    if args.slot == "both":
        chosen_slots = all_slots if args.day is None else [all_slots[0]]
    else:
        chosen_slots = [s for s in all_slots if s["name"] == args.slot]
        if not chosen_slots:
            raise ValueError(f"Slot '{args.slot}' not found in publish_slots_kst")

    for slot in chosen_slots:
        process_one_slot(
            cfg=cfg,
            csv_path=csv_path,
            state=state,
            slot=slot,
            target_date=target_date,
            explicit_day=args.day,
            dry_run=args.dry_run,
        )


if __name__ == "__main__":
    main()
