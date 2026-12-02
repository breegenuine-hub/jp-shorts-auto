"""Cool Slate Minimal (1080x1920) YouTube Shorts renderer.

Generates:
  1. Intro cover (2.2s) — cool slate #F1F5F9 canvas, crisp white preview card, blue accent #2563EB
  2. 10 words x [Question (thin blue arc 3s -> 2s -> 1s) + Answer (blue highlighter underline + Japanese example & Korean translation)]
  3. 10-word Review card with deep navy CTA ("구독하고 매일 함께 일본어 공부해요!")

Requires: Pillow, edge-tts, ffmpeg (or imageio-ffmpeg), and CJK fonts (fonts-noto-cjk on Linux).
"""

from __future__ import annotations

import asyncio
import csv
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import edge_tts
from PIL import Image, ImageDraw, ImageFont

from kana_ko import kana_to_korean

ROOT = Path(__file__).resolve().parent.parent


def load_settings(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or (ROOT / "config" / "settings.json")
    with open(cfg_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_day_timing(cfg: dict[str, Any], day: int) -> tuple[str, dict[str, Any]]:
    """Return (version_tag, timing_dict) based on v2_start_day."""
    v2_start = int(cfg.get("v2_start_day", 1))
    if day < v2_start and "timing_v1" in cfg:
        return "v1", cfg["timing_v1"]
    if "timing_v2" in cfg:
        t2 = cfg["timing_v2"]
        return str(t2.get("version_tag", "v2")), t2
    return "v1", cfg["timing"]


def is_senior_day(cfg: dict[str, Any], day: int) -> bool:
    _, t_cfg = get_day_timing(cfg, day)
    return str(t_cfg.get("format_style", "")) == "senior"


def get_day_design(cfg: dict[str, Any], day: int) -> dict[str, Any]:
    if is_senior_day(cfg, day) and "design_senior" in cfg:
        return cfg["design_senior"]
    return cfg["design"]


def get_day_words_limit(cfg: dict[str, Any], day: int) -> int | None:
    _, t_cfg = get_day_timing(cfg, day)
    limit = t_cfg.get("words_per_video", cfg.get("words_per_video"))
    return int(limit) if limit is not None else None


def load_day_words(csv_path: Path, day: int, max_words: int | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            if not r.get("day"):
                continue
            if int(r["day"].strip()) == day and r.get("status", "ready").strip().lower() == "ready":
                kana_val = r["kana"].strip()
                pronun_raw = (r.get("pronun_ko") or "").strip()
                rows.append(
                    {
                        "day": int(r["day"].strip()),
                        "theme_tag": r["theme_tag"].strip(),
                        "theme_ko": r["theme_ko"].strip(),
                        "no": int(r["no"].strip()),
                        "ja": r["ja"].strip(),
                        "kana": kana_val,
                        "pronun_ko": pronun_raw or kana_to_korean(kana_val),
                        "ko": r["ko"].strip(),
                        "example_ja": r["example_ja"].strip(),
                        "example_ko": r["example_ko"].strip(),
                    }
                )
    rows.sort(key=lambda x: x["no"])
    if max_words is not None:
        rows = rows[:max_words]
        for idx, r in enumerate(rows, start=1):
            r["no"] = idx
    if not rows:
        raise ValueError(f"No ready words found for Day {day} in {csv_path}")
    return rows


def lookup_next_day_theme(csv_path: Path, day: int) -> tuple[int, str] | None:
    """Return (next_day, theme_ko) if day+1 exists in CSV, else None."""
    target = day + 1
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("day") and int(r["day"].strip()) == target:
                return target, r.get("theme_ko", "").strip()
    return None


def find_font_path(bold: bool = True, prefer_jp: bool = False) -> str:
    """Resolve a CJK font path on Ubuntu (GitHub Actions) or Windows."""
    linux_bold = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    ]
    linux_reg = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    win_jp = [
        "C:/Windows/Fonts/YuGothB.ttc" if bold else "C:/Windows/Fonts/YuGothM.ttc",
        "C:/Windows/Fonts/meiryob.ttc" if bold else "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
    ]
    win_kr = [
        "C:/Windows/Fonts/malgunbd.ttf" if bold else "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/NotoSansKR-VF.ttf",
    ]
    candidates = (linux_bold if bold else linux_reg) + (win_jp if prefer_jp else win_kr) + win_kr + win_jp
    for p in candidates:
        if os.path.exists(p):
            return p
    raise FileNotFoundError(
        "No CJK font found. On Ubuntu install 'fonts-noto-cjk'; on Windows ensure Malgun/YuGothic exists."
    )


def get_font(size: int, bold: bool = True, prefer_jp: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(find_font_path(bold=bold, prefer_jp=prefer_jp), size=size)


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int = 32,
    bold: bool = True,
    prefer_jp: bool = False,
) -> ImageFont.FreeTypeFont:
    size = start_size
    while size >= min_size:
        font = get_font(size, bold=bold, prefer_jp=prefer_jp)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        size = max(min_size, int(size * 0.92))
        if size == min_size:
            return get_font(min_size, bold=bold, prefer_jp=prefer_jp)
    return get_font(min_size, bold=bold, prefer_jp=prefer_jp)


def draw_centered_text(
    draw: ImageDraw.ImageDraw,
    center_x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: str,
) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    draw.text((center_x - w / 2, y - bbox[1]), text, font=font, fill=fill)
    return w, h


def paste_optional_character(img: Image.Image, cfg: dict[str, Any]) -> None:
    char_cfg = cfg.get("character", {})
    if not char_cfg.get("enabled_if_exists", True):
        return
    char_path = ROOT / char_cfg.get("path", "assets/character.png")
    if not char_path.exists():
        return
    char_img = Image.open(char_path).convert("RGBA")
    target_w = int(char_cfg.get("width", 220))
    ratio = target_w / char_img.width
    target_h = int(char_img.height * ratio)
    char_img = char_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    x = int(char_cfg.get("margin_left", 76))
    y = img.height - int(char_cfg.get("margin_bottom", 280)) - target_h
    img.alpha_composite(char_img, dest=(x, y))


def draw_pronun_pill(
    draw: ImageDraw.ImageDraw,
    cx: int,
    y: int,
    pronun_ko: str,
    d: dict[str, Any],
    max_width: int = 860,
    font_size: int = 66,
) -> int:
    """Draw a high-contrast warm amber pill for Korean pronunciation (senior mode). Returns pill height."""
    label = f"[ {pronun_ko} ]"
    f = fit_font(draw, label, max_width - 72, font_size, 38, bold=True)
    bb = draw.textbbox((0, 0), label, font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    pad_x, pad_y = 40, 20
    pw, ph = tw + pad_x * 2, th + pad_y * 2
    draw.rounded_rectangle(
        (cx - pw / 2, y, cx + pw / 2, y + ph),
        radius=ph // 2,
        fill=d.get("pronun_bg", "#FEF3C7"),
        outline=d.get("pronun_border", "#F59E0B"),
        width=4,
    )
    draw_centered_text(draw, cx, y + pad_y, label, f, d.get("pronun_text", "#92400E"))
    return ph


def load_clean_illustration(path: Path, max_w: int, max_h: int) -> Image.Image:
    """Load a pre-rendered PNG illustration and make its light cream/white backdrop transparent."""
    im = Image.open(path).convert("RGBA")
    scale = min(max_w / im.width, max_h / im.height)
    nw, nh = int(im.width * scale), int(im.height * scale)
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    px = im.load()
    for y in range(nh):
        for x in range(nw):
            r, g, b, a = px[x, y]
            if r > 245 and g > 244 and b > 238:
                px[x, y] = (r, g, b, 0)
    return im


def draw_senior_split_top(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    cfg: dict[str, Any],
    word: dict[str, Any],
    total: int,
    timer_ratio: float | None = None,
) -> int:
    """Draw the FIXED sage-green top panel (header + word illustration + Japanese word) + split line.

    During Quiz, `timer_ratio` (1.0 -> 0.0) renders a smooth shrinking green countdown bar right on the split line.
    During Answer, `timer_ratio=None` draws a clean subtle divider line.
    Returns split_y.
    """
    day = word["day"]
    d = get_day_design(cfg, day)
    W = d["width"]
    sx, st = d["safe_x"], d["safe_top"]
    cx = W // 2
    split_y = int(d.get("split_y", 890))
    top_bg = d.get("top_bg", "#EEF5F0")
    top_muted = d.get("text_top_muted", "#4B6353")
    split_border = d.get("split_border", "#D1E3D6")

    # Fixed sage-green top panel
    draw.rectangle((0, 0, W, split_y), fill=top_bg)

    # Split boundary: live shrinking countdown bar during Quiz, clean subtle rule during Answer
    if timer_ratio is not None:
        bar_h = 12
        draw.rectangle((0, split_y - bar_h // 2, W, split_y + bar_h // 2), fill=split_border)
        clamped = max(0.0, min(1.0, float(timer_ratio)))
        fill_w = int(W * clamped)
        if fill_w > 0:
            draw.rectangle((0, split_y - bar_h // 2, fill_w, split_y + bar_h // 2), fill=d["accent"])
    else:
        draw.rectangle((0, split_y - 2, W, split_y + 2), fill=split_border)

    # Minimal 1-line header inside top panel
    f_hdr = get_font(38, bold=True)
    draw.text((sx, st), f"DAY {day:02d} · {word['theme_ko']}", font=f_hdr, fill=top_muted)
    rt = f"{word['no']} / {total}"
    rb = draw.textbbox((0, 0), rt, font=f_hdr)
    draw.text((W - sx - (rb[2] - rb[0]), st), rt, font=f_hdr, fill=d["accent"])

    # Word picture hint (seamlessly blended onto sage-green top)
    word_illus = ROOT / "assets" / "words" / f"d{day:02d}_{word['no']:02d}.png"
    if not word_illus.exists():
        alt_illus = ROOT / "assets" / "words" / f"{word['kana']}.png"
        word_illus = alt_illus if alt_illus.exists() else word_illus

    if word_illus.exists():
        im = load_clean_illustration(word_illus, 320, 220)
        img.alpha_composite(im, dest=(cx - im.width // 2, st + 94))
        wy = st + 412
    else:
        wy = st + 290

    if word["kana"] != word["ja"]:
        draw_centered_text(draw, cx, wy - 68, word["kana"], get_font(46, bold=True, prefer_jp=True), top_muted)
    f_ja = fit_font(draw, word["ja"], W - sx * 2 - 20, 168, 78, bold=True, prefer_jp=True)
    draw_centered_text(draw, cx, wy, word["ja"], f_ja, d["text_main"])
    return split_y


def draw_senior_minimal_header(
    draw: ImageDraw.ImageDraw,
    cfg: dict[str, Any],
    day: int,
    theme_ko: str,
    current_no: int,
    total: int,
) -> None:
    """Minimal single-line senior header + thin progress bar (replaces top/bottom pills)."""
    d = get_day_design(cfg, day)
    sx = d["safe_x"]
    y = d["safe_top"] + 8
    W = d["width"]

    left_txt = f"DAY {day:02d} · {theme_ko}"
    f_hdr = get_font(38, bold=True)
    draw.text((sx, y), left_txt, font=f_hdr, fill="#6B7280")

    right_txt = f"{current_no} / {total}"
    rb = draw.textbbox((0, 0), right_txt, font=f_hdr)
    draw.text((W - sx - (rb[2] - rb[0]), y), right_txt, font=f_hdr, fill=d["accent"])

    # Thin progress bar below header
    bar_y = y + 64
    bar_h = 8
    bar_w = W - sx * 2
    draw.rounded_rectangle((sx, bar_y, sx + bar_w, bar_y + bar_h), radius=4, fill="#E8E2D5")
    fill_w = max(16, int(bar_w * (current_no / max(1, total))))
    draw.rounded_rectangle((sx, bar_y, sx + fill_w, bar_y + bar_h), radius=4, fill=d["accent"])


def draw_slate_quiz_header(
    draw: ImageDraw.ImageDraw,
    cfg: dict[str, Any],
    theme_tag: str,
    day: int,
) -> None:
    senior = is_senior_day(cfg, day)
    d = get_day_design(cfg, day)
    sx = d["safe_x"]
    y = d["safe_top"] + 16
    W = d["width"]

    # Left soft-blue hashtag badge
    f_tag = get_font(44 if senior else 40, bold=True)
    tb = draw.textbbox((0, 0), theme_tag, font=f_tag)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    pad_x, pad_y = (32, 18) if senior else (28, 16)
    draw.rounded_rectangle(
        (sx, y, sx + tw + pad_x * 2, y + th + pad_y * 2),
        radius=22,
        fill=d["accent_soft"],
    )
    draw.text((sx + pad_x, y + pad_y - tb[1]), theme_tag, font=f_tag, fill=d["accent"])

    # Right DAY 01 label
    day_label = f"DAY {day:02d}"
    f_day = get_font(44 if senior else 40, bold=True)
    db = draw.textbbox((0, 0), day_label, font=f_day)
    dw, dh = db[2] - db[0], db[3] - db[1]
    day_color = "#475569" if senior else "#94A3B8"
    draw.text((W - sx - dw, y + pad_y + (th - dh) // 2 - db[1]), day_label, font=f_day, fill=day_color)


def draw_bottom_counter_pill(
    draw: ImageDraw.ImageDraw,
    cfg: dict[str, Any],
    current_no: int,
    total: int,
    day: int = 1,
) -> None:
    senior = is_senior_day(cfg, day)
    d = get_day_design(cfg, day)
    cx = d["width"] // 2
    y = d["height"] - d["safe_bottom"] - 86
    txt = f"{current_no:02d} / {total:02d}"
    f = get_font(44 if senior else 40, bold=True)
    bb = draw.textbbox((0, 0), txt, font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    pw, ph = tw + 74, th + 34
    pill_bg = "#EDE7DB" if senior else "#F1F5F9"
    pill_fg = "#374151" if senior else "#64748B"
    draw.rounded_rectangle((cx - pw / 2, y, cx + pw / 2, y + ph), radius=ph // 2, fill=pill_bg)
    draw_centered_text(draw, cx, y + 17, txt, f, pill_fg)


def render_intro_card(cfg: dict[str, Any], words: list[dict[str, Any]], out_png: Path) -> None:
    day = words[0]["day"]
    senior = is_senior_day(cfg, day)
    d = get_day_design(cfg, day)
    W, H = d["width"], d["height"]
    sx, st, sb = d["safe_x"], d["safe_top"], d["safe_bottom"]
    cx = W // 2
    first = words[0]

    img = Image.new("RGBA", (W, H), d["intro_bg"])
    draw = ImageDraw.Draw(img)

    if senior:
        # Candidate 2: Sage Poster + Big Circular Spotlight Illustration (high legibility on mobile grid)
        top_bg = d.get("top_bg", "#EEF5F0")
        deep_g = d.get("cta_bg", "#14532D")
        split_border = d.get("split_border", "#D1E3D6")

        img = Image.new("RGBA", (W, H), top_bg)
        draw = ImageDraw.Draw(img)

        # Top solid deep-green ribbon pill ("왕초보 일본어  DAY 09")
        pill_txt = f"{cfg['channel_name']}  DAY {day:02d}"
        f_p = get_font(52, bold=True)
        pb = draw.textbbox((0, 0), pill_txt, font=f_p)
        pw, ph = (pb[2] - pb[0]) + 96, (pb[3] - pb[1]) + 46
        py = 220
        draw.rounded_rectangle((cx - pw // 2, py, cx + pw // 2, py + ph), radius=ph // 2, fill=deep_g)
        draw_centered_text(draw, cx, py + 23, pill_txt, f_p, "#FFFFFF")

        # Huge bold theme title
        f_theme = fit_font(draw, first["theme_ko"], W - sx * 2, 132, 76, bold=True)
        draw_centered_text(draw, cx, 390, first["theme_ko"], f_theme, d["text_main"])

        # Mint-highlighted "필수 단어 8개"
        sub_txt = f"필수 단어 {len(words)}개"
        f_s = get_font(104, bold=True)
        sb_box = draw.textbbox((0, 0), sub_txt, font=f_s)
        sw, sh = sb_box[2] - sb_box[0], sb_box[3] - sb_box[1]
        sy = 575
        draw.rounded_rectangle((cx - sw // 2 - 28, sy + int(sh * 0.54), cx + sw // 2 + 28, sy + sh + 16), radius=14, fill="#BBF7D0")
        draw_centered_text(draw, cx, sy, sub_txt, f_s, d["accent"])

        # White circular spotlight + Giant Theme Illustration
        r = 290
        icy = 1090
        draw.ellipse((cx - r, icy - r, cx + r, icy + r), fill="#FFFFFF", outline=split_border, width=6)
        theme_key = first["theme_tag"].lstrip("#").strip()
        illus_path = ROOT / "assets" / "themes" / f"{theme_key}.png"
        if not illus_path.exists():
            illus_path = ROOT / "assets" / "themes" / "default.png"
        if illus_path.exists():
            illus = load_clean_illustration(illus_path, 520, 360)
            img.alpha_composite(illus, dest=(cx - illus.width // 2, icy - illus.height // 2 - 6))
        else:
            f_word = fit_font(draw, first["ja"], 460, 148, 72, bold=True, prefer_jp=True)
            draw_centered_text(draw, cx, icy - 70, first["ja"], f_word, d["text_main"])

        # Bottom bold tagline
        draw_centered_text(draw, cx, 1455, "한글 발음 · 3초 퀴즈", get_font(56, bold=True), deep_g)
    else:
        # Original v1 cover
        badge_txt = f"{cfg['series_prefix']} DAY {day:02d}"
        f_badge = get_font(42, bold=True)
        bb = draw.textbbox((0, 0), badge_txt, font=f_badge)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        dot_r = 10
        bw = tw + 96 + dot_r * 2
        bh = th + 38
        by = st + 110
        bx0 = cx - bw / 2
        draw.rounded_rectangle((bx0, by, bx0 + bw, by + bh), radius=bh // 2, fill="#FFFFFF", outline="#E2E8F0", width=3)
        dot_cx = bx0 + 44
        dot_cy = by + bh / 2
        draw.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=d["accent"])
        draw.text((dot_cx + 26, by + (bh - th) / 2 - bb[1]), badge_txt, font=f_badge, fill="#475569")

        draw_centered_text(draw, cx, by + bh + 66, d["intro_subtitle"], get_font(78, bold=True), d["text_main"])
        draw_centered_text(draw, cx, by + bh + 178, f"{len(words)}개", get_font(164, bold=True), d["accent"])

        cbox = (sx, st + 640, W - sx, st + 1120)
        draw.rounded_rectangle((cbox[0], cbox[1] + 10, cbox[2], cbox[3] + 10), radius=40, fill="#E2E8F0")
        draw.rounded_rectangle(cbox, radius=40, fill="#FFFFFF", outline="#E2E8F0", width=3)

        if first["kana"] != first["ja"]:
            draw_centered_text(draw, cx, cbox[1] + 64, first["kana"], get_font(46, bold=False, prefer_jp=True), "#94A3B8")
        f_word = fit_font(draw, first["ja"], (cbox[2] - cbox[0]) - 100, 152, 72, bold=True, prefer_jp=True)
        draw_centered_text(draw, cx, cbox[1] + 150, first["ja"], f_word, d["text_main"])
        draw_centered_text(draw, cx, cbox[1] + 360, d["intro_cta"], get_font(48, bold=True), d["accent"])

        tag_line = f"{first['theme_tag']} · {first['theme_ko']}"
        draw_centered_text(draw, cx, H - sb - 110, tag_line, get_font(44, bold=True), "#64748B")

    paste_optional_character(img, cfg)
    img.convert("RGB").save(out_png)


def render_quiz_card(
    cfg: dict[str, Any],
    word: dict[str, Any],
    total: int,
    countdown: int,
    out_png: Path,
    timer_ratio: float | None = None,
) -> None:
    day = word["day"]
    senior = is_senior_day(cfg, day)
    d = get_day_design(cfg, day)
    W, H = d["width"], d["height"]
    sx, st = d["safe_x"], d["safe_top"]
    cx = W // 2

    img = Image.new("RGBA", (W, H), d["page_bg"])
    draw = ImageDraw.Draw(img)

    if senior:
        # FIXED sage-green top panel + smoothly shrinking green countdown bar right on split_y=890
        if timer_ratio is None:
            _, day_timing = get_day_timing(cfg, day)
            max_cnt = max(1, int(day_timing.get("countdown_seconds", 3)))
            timer_ratio = countdown / float(max_cnt)
        split_y = draw_senior_split_top(img, draw, cfg, word, total, timer_ratio=timer_ratio)

        # Bottom white zone: ultra-clean calm "?" placeholder (no heavy circle ring or redundant seconds)
        draw_centered_text(draw, cx, split_y + 240, "?", get_font(168, bold=True), "#D1E3D6")
    else:
        draw_slate_quiz_header(draw, cfg, word["theme_tag"], day)
        word_y = st + 420
        if word["kana"] != word["ja"]:
            draw_centered_text(draw, cx, word_y - 84, word["kana"], get_font(50, bold=False, prefer_jp=True), "#94A3B8")
        f_ja = fit_font(draw, word["ja"], W - sx * 2 - 40, 168, 76, bold=True, prefer_jp=True)
        _, ja_h = draw_centered_text(draw, cx, word_y, word["ja"], f_ja, d["text_main"])

        draw_centered_text(draw, cx, word_y + ja_h + 76, "뜻은?", get_font(52, bold=True), "#94A3B8")

        ring_r = 112
        ring_w = 11
        cy = word_y + ja_h + 320
        bbox = (cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r)
        draw.ellipse(bbox, outline="#E2E8F0", width=ring_w)
        _, day_timing = get_day_timing(cfg, day)
        max_cnt = max(1, int(day_timing.get("countdown_seconds", 3)))
        sweep = int(360 * (countdown / float(max_cnt)))
        draw.arc(bbox, start=-90, end=-90 + sweep, fill=d["accent"], width=ring_w)

        num_str = str(countdown)
        unit_str = "s"
        f_num = get_font(96, bold=True)
        f_unit = get_font(52, bold=True)
        nb = draw.textbbox((0, 0), num_str, font=f_num)
        ub = draw.textbbox((0, 0), unit_str, font=f_unit)
        nw, nh = nb[2] - nb[0], nb[3] - nb[1]
        uw, uh = ub[2] - ub[0], ub[3] - ub[1]
        total_w = nw + 6 + uw
        start_x = cx - total_w / 2
        draw.text((start_x, cy - nh / 2 - nb[1]), num_str, font=f_num, fill=d["accent"])
        draw.text((start_x + nw + 6, cy + nh / 2 - uh - ub[1] - 4), unit_str, font=f_unit, fill=d["accent"])
        draw_bottom_counter_pill(draw, cfg, word["no"], total, day=day)

    paste_optional_character(img, cfg)
    img.convert("RGB").save(out_png)


def render_answer_card(
    cfg: dict[str, Any],
    word: dict[str, Any],
    total: int,
    out_png: Path,
) -> None:
    day = word["day"]
    senior = is_senior_day(cfg, day)
    d = get_day_design(cfg, day)
    W, H = d["width"], d["height"]
    sx, st = d["safe_x"], d["safe_top"]
    cx = W // 2
    inner_w = W - sx * 2

    img = Image.new("RGBA", (W, H), d["page_bg"])
    draw = ImageDraw.Draw(img)

    if senior:
        # FIXED sage-green top panel — 100% identical to Quiz so picture + Japanese stay rock-solid!
        split_y = draw_senior_split_top(img, draw, cfg, word, total)

        # Bottom white zone: Pronunciation -> Highlighted Korean Meaning -> Thin Divider -> Example
        pronun_y = split_y + 78
        f_pr = fit_font(draw, word["pronun_ko"], inner_w - 40, 64, 42, bold=True)
        _, pr_h = draw_centered_text(draw, cx, pronun_y, word["pronun_ko"], f_pr, d["accent"])

        ans_y = pronun_y + pr_h + 52
        f_ans = fit_font(draw, word["ko"], inner_w - 40, 118, 64, bold=True)
        ab = draw.textbbox((0, 0), word["ko"], font=f_ans)
        aw, ah = ab[2] - ab[0], ab[3] - ab[1]
        hl_pad = 30
        hl_top = ans_y + int(ah * 0.54)
        hl_bot = ans_y + ah + 14
        draw.rounded_rectangle((cx - aw / 2 - hl_pad, hl_top, cx + aw / 2 + hl_pad, hl_bot), radius=12, fill=d["highlight"])
        draw_centered_text(draw, cx, ans_y, word["ko"], f_ans, d["text_main"])

        div_y = hl_bot + 72
        draw.line((cx - 220, div_y, cx + 220, div_y), fill="#E2E8F0", width=3)

        f_ex_ja = fit_font(draw, word["example_ja"], inner_w - 20, 54, 34, bold=True, prefer_jp=True)
        _, ex_jh = draw_centered_text(draw, cx, div_y + 52, word["example_ja"], f_ex_ja, "#1F2937")

        f_ex_ko = fit_font(draw, word["example_ko"], inner_w - 20, 44, 30, bold=False)
        draw_centered_text(draw, cx, div_y + 52 + ex_jh + 28, word["example_ko"], f_ex_ko, d["text_muted"])
    else:
        draw_slate_quiz_header(draw, cfg, word["theme_tag"], day)
        word_y = st + 350
        if word["kana"] != word["ja"]:
            draw_centered_text(draw, cx, word_y - 80, word["kana"], get_font(48, bold=False, prefer_jp=True), "#94A3B8")
        f_ja = fit_font(draw, word["ja"], inner_w - 40, 158, 72, bold=True, prefer_jp=True)
        _, ja_h = draw_centered_text(draw, cx, word_y, word["ja"], f_ja, d["text_main"])

        ans_y = word_y + ja_h + 115
        f_ans = fit_font(draw, word["ko"], inner_w - 80, 92, 52, bold=True)
        ab = draw.textbbox((0, 0), word["ko"], font=f_ans)
        aw, ah = ab[2] - ab[0], ab[3] - ab[1]
        hl_pad = 24
        hl_top = ans_y + int(ah * 0.56)
        hl_bot = ans_y + ah + 12
        draw.rounded_rectangle((cx - aw / 2 - hl_pad, hl_top, cx + aw / 2 + hl_pad, hl_bot), radius=10, fill=d["highlight"])
        draw_centered_text(draw, cx, ans_y, word["ko"], f_ans, d["text_main"])

        ex_top = hl_bot + 72
        ex_box = (sx, ex_top, W - sx, ex_top + 250)
        draw.rounded_rectangle(ex_box, radius=32, fill=d["example_bg"], outline=d["example_border"], width=3)

        f_ex_ja = fit_font(draw, word["example_ja"], inner_w - 80, 54, 34, bold=True, prefer_jp=True)
        draw_centered_text(draw, cx, ex_top + 54, word["example_ja"], f_ex_ja, d["text_main"])

        f_ex_ko = fit_font(draw, word["example_ko"], inner_w - 80, 44, 30, bold=False)
        draw_centered_text(draw, cx, ex_top + 148, word["example_ko"], f_ex_ko, d["text_muted"])
        draw_bottom_counter_pill(draw, cfg, word["no"], total, day=day)

    paste_optional_character(img, cfg)
    img.convert("RGB").save(out_png)


def render_review_card(
    cfg: dict[str, Any],
    words: list[dict[str, Any]],
    out_png: Path,
    next_day_info: tuple[int, str] | None = None,
) -> None:
    day = words[0]["day"]
    senior = is_senior_day(cfg, day)
    d = get_day_design(cfg, day)
    W, H = d["width"], d["height"]
    sx, st, sb = d["safe_x"], d["safe_top"], d["safe_bottom"]
    cx = W // 2

    img = Image.new("RGBA", (W, H), d["page_bg"])
    draw = ImageDraw.Draw(img)

    # Crisp dark-underlined header
    hy = st + 16
    left_txt = f"DAY {day:02d} 전체 복습"
    right_txt = d["review_hint"]
    f_left = get_font(50 if senior else 46, bold=True)
    f_right = get_font(40 if senior else 38, bold=True)
    draw.text((sx, hy), left_txt, font=f_left, fill=d["text_main"])
    rb = draw.textbbox((0, 0), right_txt, font=f_right)
    draw.text((W - sx - (rb[2] - rb[0]), hy + 8), right_txt, font=f_right, fill=d["accent"])
    line_y = hy + 82
    draw.line((sx, line_y, W - sx, line_y), fill=d["text_main"], width=5)

    cta_h = 114 if senior else 110
    cta_top = H - sb - cta_h - 6
    teaser_h = 72 if next_day_info else 0
    teaser_gap = 18 if next_day_info else 0
    teaser_top = cta_top - teaser_gap - teaser_h

    list_top = line_y + (34 if senior else (56 if len(words) <= 6 else 28))
    list_bottom = (teaser_top if next_day_info else cta_top) - 24
    row_step = (list_bottom - list_top) / max(len(words), 1)

    if senior:
        f_no = get_font(38, bold=True)
        for idx, w in enumerate(words):
            y = int(list_top + idx * row_step)
            no_str = f"{w['no']:02d}"
            draw.text((sx, y + 18), no_str, font=f_no, fill="#9CA3AF")

            x_word = sx + 74
            # Top line: Japanese word (large bold)
            f_jp = fit_font(draw, w["ja"], 520, 48, 34, bold=True, prefer_jp=True)
            draw.text((x_word, y + 2), w["ja"], font=f_jp, fill=d["text_main"])
            # Second line: clean blue Korean pronunciation (matches Answer screen one-point accent)
            f_pr = fit_font(draw, w["pronun_ko"], 520, 36, 26, bold=True)
            draw.text((x_word, y + 60), w["pronun_ko"], font=f_pr, fill=d["accent"])

            # Right-aligned big Korean meaning
            ko_font = fit_font(draw, w["ko"], 360, 48, 32, bold=True)
            kob = draw.textbbox((0, 0), w["ko"], font=ko_font)
            ko_h = kob[3] - kob[1]
            draw.text((W - sx - (kob[2] - kob[0]), y + int((row_step - 16 - ko_h) / 2) - kob[1]), w["ko"], font=ko_font, fill=d["text_main"])

            if idx < len(words) - 1:
                sep_y = int(y + row_step - 10)
                draw.line((sx, sep_y, W - sx, sep_y), fill="#ECE6DA", width=2)
    else:
        compact = len(words) <= 6
        f_no = get_font(44 if compact else 34, bold=True)
        f_kana = get_font(56 if compact else 42, bold=True, prefer_jp=True)
        f_kanji = get_font(36 if compact else 28, bold=False, prefer_jp=True)

        for idx, w in enumerate(words):
            y = int(list_top + idx * row_step)
            no_str = f"{w['no']:02d}"
            draw.text((sx, y + (10 if compact else 6)), no_str, font=f_no, fill=d["accent"])

            x_word = sx + (88 if compact else 70)
            draw.text((x_word, y), w["kana"], font=f_kana, fill=d["text_main"])
            if w["ja"] != w["kana"]:
                kb = draw.textbbox((0, 0), w["kana"], font=f_kana)
                draw.text((x_word + (kb[2] - kb[0]) + 18, y + (16 if compact else 11)), w["ja"], font=f_kanji, fill="#94A3B8")

            ko_font = fit_font(draw, w["ko"], 360, 48 if compact else 38, 28, bold=True)
            kob = draw.textbbox((0, 0), w["ko"], font=ko_font)
            draw.text((W - sx - (kob[2] - kob[0]), y + (6 if compact else 4)), w["ko"], font=ko_font, fill="#334155")

            if idx < len(words) - 1:
                sep_y = int(y + row_step - (22 if compact else 10))
                draw.line((sx, sep_y, W - sx, sep_y), fill="#F1F5F9", width=2)

    # Next-day series teaser strip (boosts subscription conversion)
    if next_day_info:
        next_d, next_theme = next_day_info
        tbox = (sx, teaser_top, W - sx, teaser_top + teaser_h)
        teaser_outline = d.get("split_border", "#D1E3D6") if senior else "#BFDBFE"
        draw.rounded_rectangle(tbox, radius=20, fill=d["accent_soft"], outline=teaser_outline, width=3 if senior else 2)
        teaser_txt = f"내일 DAY {next_d:02d} 예고 · {next_theme} →"
        f_teaser = fit_font(draw, teaser_txt, (tbox[2] - tbox[0]) - 56, 38 if senior else 36, 26, bold=True)
        tb = draw.textbbox((0, 0), teaser_txt, font=f_teaser)
        th = tb[3] - tb[1]
        draw_centered_text(draw, cx, teaser_top + (teaser_h - th) // 2, teaser_txt, f_teaser, d["accent"])

    # Deep navy CTA button
    cta_box = (sx, cta_top, W - sx, cta_top + cta_h)
    draw.rounded_rectangle(cta_box, radius=26, fill=d["cta_bg"])
    cta_text = d["review_cta"]
    f_cta = fit_font(draw, cta_text, (cta_box[2] - cta_box[0]) - 64, 42 if senior else 40, 28, bold=True)
    cb = draw.textbbox((0, 0), cta_text, font=f_cta)
    ch = cb[3] - cb[1]
    draw_centered_text(draw, cx, cta_top + (cta_h - ch) // 2, cta_text, f_cta, "#FFFFFF")

    img.convert("RGB").save(out_png)


def make_tone_wav(out_wav: Path, freq_hz: float, duration_sec: float, volume: float = 0.22, second_freq: float | None = None) -> None:
    sr = 44100
    n_samples = int(sr * duration_sec)
    with wave.open(str(out_wav), "w") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sr
            env = min(1.0, t / 0.01) * math.exp(-t * 6.5)
            f = freq_hz if (second_freq is None or t < duration_sec * 0.42) else second_freq
            val = math.sin(2.0 * math.pi * f * t) * volume * env
            s = max(-32767, min(32767, int(val * 32767)))
            frames += struct.pack("<hh", s, s)
        wf.writeframes(bytes(frames))


def make_silence_wav(out_wav: Path, duration_sec: float) -> None:
    sr = 44100
    n_samples = max(1, int(sr * duration_sec))
    with wave.open(str(out_wav), "w") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00\x00\x00" * n_samples)


def get_ffmpeg_exe() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise FileNotFoundError(
            "ffmpeg not found on PATH. Install ffmpeg or 'pip install imageio-ffmpeg'."
        ) from exc


def run_ffmpeg(args: list[str]) -> None:
    cmd = [get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *args]
    subprocess.run(cmd, check=True)


def get_wav_duration(wav_path: Path) -> float:
    with wave.open(str(wav_path), "r") as wf:
        return wf.getnframes() / float(wf.getframerate())


async def synth_tts_trimmed(text: str, voice: str, rate: str, out_wav: Path, tmp_dir: Path) -> float:
    raw_mp3 = tmp_dir / f"raw_{out_wav.stem}.mp3"
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
            await comm.save(str(raw_mp3))
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            await asyncio.sleep(1.2 * (attempt + 1))
    else:
        raise RuntimeError(f"TTS failed after 3 attempts for '{text}': {last_err}")

    run_ffmpeg(
        [
            "-i",
            str(raw_mp3),
            "-af",
            "areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_silence=0.03:start_threshold=-45dB",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
    )
    dur = get_wav_duration(out_wav)
    if dur < 0.15:
        run_ffmpeg(["-i", str(raw_mp3), "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav)])
        dur = get_wav_duration(out_wav)
    return dur


def pad_wav_to_duration(src_wav: Path, dst_wav: Path, target_sec: float) -> float:
    actual = get_wav_duration(src_wav)
    if actual >= target_sec:
        shutil.copyfile(src_wav, dst_wav)
        return actual
    pad_sec = target_sec - actual
    sil = dst_wav.with_name(f"sil_{dst_wav.name}")
    make_silence_wav(sil, pad_sec)
    lst = dst_wav.with_suffix(".txt")
    lst.write_text(f"file '{src_wav.as_posix()}'\nfile '{sil.as_posix()}'\n", encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(dst_wav)])
    return target_sec


def day_to_eng_ko(day: int) -> str:
    ones = {
        1: "원", 2: "투", 3: "쓰리", 4: "포", 5: "파이브",
        6: "식스", 7: "세븐", 8: "에잇", 9: "나인", 10: "텐",
        11: "일레븐", 12: "트웰브", 13: "서틴", 14: "포틴", 15: "피프틴",
        16: "식스틴", 17: "세븐틴", 18: "에이틴", 19: "나인틴",
    }
    tens = {20: "트웬티", 30: "서티", 40: "포티", 50: "피프티", 60: "식스티", 70: "세븐티", 80: "에이티", 90: "나인티"}
    if day in ones:
        return ones[day]
    if day in tens:
        return tens[day]
    if 21 <= day <= 99:
        t, o = divmod(day, 10)
        return f"{tens[t * 10]} {ones[o]}"
    return str(day)


async def render_day_video(day: int, csv_path: Path, out_mp4: Path, cfg: dict[str, Any] | None = None) -> Path:
    cfg = cfg or load_settings()
    words = load_day_words(csv_path, day, max_words=get_day_words_limit(cfg, day))
    version_tag, t_cfg = get_day_timing(cfg, day)
    senior = is_senior_day(cfg, day)
    design_cfg = get_day_design(cfg, day)
    show_teaser = bool(t_cfg.get("show_next_day_teaser", False))
    next_day_info = lookup_next_day_theme(csv_path, day) if show_teaser else None
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tts_cfg = cfg["tts"]
    if senior:
        ja_rate = tts_cfg.get("ja_rate_senior", "-12%")
        ko_rate = tts_cfg.get("ko_rate_senior", "-3%")
    else:
        ja_rate = tts_cfg.get("ja_rate", "+0%")
        ko_rate = tts_cfg.get("ko_rate_v1", "+5%") if version_tag == "v1" else tts_cfg.get("ko_rate", "+8%")
    skip_intro = bool(t_cfg.get("skip_intro", False))
    countdown_n = max(1, int(t_cfg.get("countdown_seconds", 3)))
    read_example_ja = bool(t_cfg.get("read_example_ja", False))
    speak_ja_on_quiz = bool(t_cfg.get("speak_ja_on_quiz", False))
    print(
        f"[render] Day {day:02d} using format {version_tag} "
        f"(senior={senior}, words={len(words)}, skip_intro={skip_intro}, "
        f"countdown={countdown_n}s, quiz_ja={speak_ja_on_quiz}, read_example={read_example_ja}, teaser={show_teaser})"
    )

    with tempfile.TemporaryDirectory(prefix=f"jp_day_{day:02d}_") as td:
        tmp = Path(td)
        frames_dir = tmp / "frames"
        audio_dir = tmp / "audio"
        frames_dir.mkdir()
        audio_dir.mkdir()

        video_entries: list[tuple[Path, float]] = []
        audio_files: list[Path] = []

        ding_wav = audio_dir / "sfx_ding.wav"
        make_tone_wav(ding_wav, 784.0, 0.24, volume=0.19, second_freq=1046.5)

        # 1. Optional Intro cover
        if not skip_intro:
            intro_png = frames_dir / "00_intro.png"
            render_intro_card(cfg, words, intro_png)
            intro_tts = audio_dir / "00_intro_raw.wav"
            if senior:
                intro_text = f"왕초보 일본어, {words[0]['theme_ko']} 편!"
            else:
                intro_text = f"왕초보 일본어 단어, 데이 {day_to_eng_ko(day)}!"
            await synth_tts_trimmed(intro_text, tts_cfg["ko_voice"], ko_rate, intro_tts, tmp)
            intro_wav = audio_dir / "00_intro.wav"
            intro_dur = pad_wav_to_duration(intro_tts, intro_wav, max(t_cfg.get("intro_sec", 2.2), get_wav_duration(intro_tts) + 0.25))
            video_entries.append((intro_png, intro_dur))
            audio_files.append(intro_wav)

        # 2. Each word: countdown -> Answer (ding + JA + KO + optional example JA)
        total = len(words)
        short_gap = audio_dir / "sfx_gap.wav"
        make_silence_wav(short_gap, 0.22 if (version_tag == "v1" or senior) else 0.16)
        step_silence = audio_dir / "sfx_step_silence.wav"
        make_silence_wav(step_silence, t_cfg["countdown_step_sec"])

        hook_wav: Path | None = None
        if skip_intro:
            hook_raw = audio_dir / "00_hook_raw.wav"
            hook_text = f"왕초보 데이 {day_to_eng_ko(day)}, 이 단어 무슨 뜻?"
            await synth_tts_trimmed(hook_text, tts_cfg["ko_voice"], ko_rate, hook_raw, tmp)
            hook_wav = hook_raw

        for w in words:
            n = w["no"]
            counts = list(range(countdown_n, 0, -1))

            # Pre-synthesize Japanese word so it can be played on both Quiz (senior mode) and Answer
            ja_raw = audio_dir / f"{n:02d}_ja_raw.wav"
            await synth_tts_trimmed(w["kana"], tts_cfg["ja_voice"], ja_rate, ja_raw, tmp)

            if n == 1 and hook_wav is not None:
                total_q1_dur = max(countdown_n * t_cfg["countdown_step_sec"], get_wav_duration(hook_wav) + 0.2)
                q1_wav = audio_dir / "01_q_hook.wav"
                pad_wav_to_duration(hook_wav, q1_wav, total_q1_dur)
                per_frame = total_q1_dur / countdown_n
                for cnt in counts:
                    qc_png = frames_dir / f"{n:02d}_q{cnt}.png"
                    render_quiz_card(cfg, w, total, cnt, qc_png)
                    video_entries.append((qc_png, per_frame))
                audio_files.append(q1_wav)
            elif speak_ja_on_quiz:
                # Speak slow Japanese word at the start of the 3s quiz countdown so seniors hear + read pronunciation
                q_dur = max(countdown_n * t_cfg["countdown_step_sec"], get_wav_duration(ja_raw) + 1.15)
                q_wav = audio_dir / f"{n:02d}_q_ja.wav"
                pad_wav_to_duration(ja_raw, q_wav, q_dur)
                per_frame = q_dur / countdown_n
                for cnt in counts:
                    qc_png = frames_dir / f"{n:02d}_q{cnt}.png"
                    render_quiz_card(cfg, w, total, cnt, qc_png)
                    video_entries.append((qc_png, per_frame))
                audio_files.append(q_wav)
            else:
                for cnt in counts:
                    qc_png = frames_dir / f"{n:02d}_q{cnt}.png"
                    render_quiz_card(cfg, w, total, cnt, qc_png, timer_ratio=cnt / float(countdown_n))
                    video_entries.append((qc_png, t_cfg["countdown_step_sec"]))
                    audio_files.append(step_silence)

            ans_png = frames_dir / f"{n:02d}_ans.png"
            render_answer_card(cfg, w, total, ans_png)

            m_num_ko = re.match(r"^\d+\s*\(([^)]+)\)$", w["ko"].strip())
            if m_num_ko:
                ko_clean = m_num_ko.group(1).strip()
            else:
                ko_clean = re.sub(r"\s*\([^)]*\)", "", w["ko"]).replace("·", ",").strip()
            ko_raw = audio_dir / f"{n:02d}_ko_raw.wav"
            await synth_tts_trimmed(ko_clean, tts_cfg["ko_voice"], ko_rate, ko_raw, tmp)

            combo_parts = [ding_wav, ja_raw, short_gap, ko_raw]
            if read_example_ja and w.get("example_ja"):
                ex_raw = audio_dir / f"{n:02d}_ex_raw.wav"
                ex_rate = tts_cfg.get("ja_example_rate", "+10%")
                await synth_tts_trimmed(w["example_ja"], tts_cfg["ja_voice"], ex_rate, ex_raw, tmp)
                combo_parts.extend([short_gap, ex_raw])

            ans_combo = audio_dir / f"{n:02d}_ans_combo.wav"
            combo_list = audio_dir / f"{n:02d}_combo.txt"
            combo_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in combo_parts) + "\n", encoding="utf-8")
            run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(combo_list), "-c", "copy", str(ans_combo)])

            ans_wav = audio_dir / f"{n:02d}_ans.wav"
            ans_target = get_wav_duration(ans_combo) + t_cfg["answer_extra_sec"]
            ans_dur = pad_wav_to_duration(ans_combo, ans_wav, ans_target)
            video_entries.append((ans_png, ans_dur))
            audio_files.append(ans_wav)

        # 3. Review card (v2 adds automatic Next-Day series teaser)
        rev_png = frames_dir / "99_review.png"
        render_review_card(cfg, words, rev_png, next_day_info=next_day_info)
        rev_raw = audio_dir / "99_rev_raw.wav"
        if next_day_info:
            next_d, next_theme = next_day_info
            rev_voice_text = f"내일 데이 {day_to_eng_ko(next_d)}는 {next_theme} 편! " + design_cfg["review_cta"]
        else:
            rev_voice_text = design_cfg["review_cta"]
        await synth_tts_trimmed(rev_voice_text, tts_cfg["ko_voice"], ko_rate, rev_raw, tmp)
        rev_wav = audio_dir / "99_rev.wav"
        rev_dur = pad_wav_to_duration(rev_raw, rev_wav, max(t_cfg["review_sec"], get_wav_duration(rev_raw) + 0.6))
        video_entries.append((rev_png, rev_dur))
        audio_files.append(rev_wav)

        # Concat audio
        a_list = tmp / "audio_concat.txt"
        a_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in audio_files) + "\n", encoding="utf-8")
        full_wav = tmp / "full_audio.wav"
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(a_list), "-c", "copy", str(full_wav)])

        # Concat video frames
        v_lines: list[str] = []
        for png, dur in video_entries:
            v_lines.append(f"file '{png.as_posix()}'")
            v_lines.append(f"duration {dur:.4f}")
        v_lines.append(f"file '{video_entries[-1][0].as_posix()}'")
        v_list = tmp / "video_concat.txt"
        v_list.write_text("\n".join(v_lines) + "\n", encoding="utf-8")

        fps = cfg["design"]["fps"]
        run_ffmpeg(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(v_list),
                "-i",
                str(full_wav),
                "-vf",
                f"fps={fps},format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "21",
                "-threads",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "44100",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ]
        )

    return out_mp4


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Render a Cool Slate Minimal Japanese Shorts MP4.")
    parser.add_argument("--day", type=int, required=True, help="Day number in words.csv")
    parser.add_argument("--csv", type=Path, default=ROOT / "data" / "words.csv", help="Path to words CSV")
    parser.add_argument("--out", type=Path, default=None, help="Output MP4 path")
    args = parser.parse_args()

    out_path = args.out or (ROOT / "out" / f"day_{args.day:02d}.mp4")
    result = asyncio.run(render_day_video(args.day, args.csv, out_path))
    print(f"Rendered: {result} ({result.stat().st_size / 1024:.1f} KB)")
