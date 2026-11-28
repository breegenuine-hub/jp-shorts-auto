"""Sync words from a published Google Sheets CSV URL if configured, otherwise use local data/words.csv."""

from __future__ import annotations

import csv
import io
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_COLS = {"day", "theme_tag", "theme_ko", "no", "ja", "kana", "ko", "example_ja", "example_ko", "status"}


def validate_csv_text(text: str) -> list[str]:
    warnings: list[str] = []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    cols = set(reader.fieldnames or [])
    missing = REQUIRED_COLS - cols
    if missing:
        raise ValueError(f"CSV missing required columns: {sorted(missing)}")

    seen_ja: dict[str, int] = {}
    day_counts: dict[int, int] = {}
    for idx, row in enumerate(reader, start=2):
        if not row.get("day"):
            continue
        day = int(row["day"].strip())
        ja = row["ja"].strip()
        day_counts[day] = day_counts.get(day, 0) + 1
        if ja in seen_ja and seen_ja[ja] != day:
            warnings.append(f"Duplicate word '{ja}' in Day {seen_ja[ja]} and Day {day} (row {idx})")
        else:
            seen_ja[ja] = day
    for d, cnt in sorted(day_counts.items()):
        if cnt != 10:
            warnings.append(f"Day {d} has {cnt} words (expected 10)")
    return warnings


def resolve_words_csv() -> Path:
    url = os.environ.get("SHEET_CSV_URL", "").strip()
    local_csv = ROOT / "data" / "words.csv"
    if not url:
        warnings = validate_csv_text(local_csv.read_text(encoding="utf-8-sig"))
        for w in warnings:
            print(f"[WARN] {w}")
        return local_csv

    print(f"Downloading words CSV from SHEET_CSV_URL...")
    req = urllib.request.Request(url, headers={"User-Agent": "jp-shorts-auto/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        text = resp.read().decode("utf-8-sig")

    warnings = validate_csv_text(text)
    for w in warnings:
        print(f"[WARN] {w}")

    synced = ROOT / "out" / "words_synced.csv"
    synced.parent.mkdir(parents=True, exist_ok=True)
    synced.write_text(text, encoding="utf-8")
    print(f"Synced Google Sheet to {synced}")
    return synced


if __name__ == "__main__":
    p = resolve_words_csv()
    print(f"Using CSV: {p}")
