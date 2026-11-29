"""16:9 Weekly Review Long-Form (1920x1080) Renderer & Thumbnail Generator.

Compiles 7 days (70 beginner Japanese words) into a relaxing ~7-minute
listen-and-repeat ("흘려듣기") study video with chapter cards, Japanese/Korean
TTS repetition, example sentences, YouTube chapter timestamps, and a 1280x720 thumbnail.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from render import (
    ROOT,
    draw_centered_text,
    fit_font,
    get_ffmpeg_exe,
    get_font,
    get_wav_duration,
    load_day_words,
    load_settings,
    make_silence_wav,
    make_tone_wav,
    pad_wav_to_duration,
    run_ffmpeg,
    synth_tts_trimmed,
)

W, H = 1920, 1080


def fmt_timestamp(sec: float) -> str:
    s = int(round(sec))
    m, s = divmod(s, 60)
    return f"{m:02d}:{s:02d}"


def render_intro_16x9(week: int, day_groups: list[tuple[int, str, list[dict]]], out_png: Path) -> None:
    img = Image.new("RGB", (W, H), "#F1F5F9")
    draw = ImageDraw.Draw(img)
    cx = W // 2

    # White centered hero card
    cbox = (180, 110, W - 180, H - 110)
    draw.rounded_rectangle((cbox[0], cbox[1] + 12, cbox[2], cbox[3] + 12), radius=52, fill="#E2E8F0")
    draw.rounded_rectangle(cbox, radius=52, fill="#FFFFFF", outline="#E2E8F0", width=4)

    # Top blue pill
    badge = f"토코토코 일본어 · WEEK {week:02d}"
    f_b = get_font(40, True)
    bb = draw.textbbox((0, 0), badge, font=f_b)
    bw, bh = bb[2] - bb[0] + 84, bb[3] - bb[1] + 34
    by = 190
    draw.rounded_rectangle((cx - bw / 2, by, cx + bw / 2, by + bh), radius=bh // 2, fill="#EFF6FF")
    draw_centered_text(draw, cx, by + 16, badge, f_b, "#2563EB")

    # Main title
    total_words = sum(len(ws) for _, _, ws in day_groups)
    draw_centered_text(draw, cx, 310, f"왕초보 일본어 {week}주차 총복습", get_font(86, True), "#0F172A")

    # Huge blue word count with highlighter accent
    num_txt = f"필수 단어 {total_words}개 흘려듣기"
    f_num = get_font(74, True)
    nb = draw.textbbox((0, 0), num_txt, font=f_num)
    nw, nh = nb[2] - nb[0], nb[3] - nb[1]
    draw.rounded_rectangle((cx - nw / 2 - 26, 448 + int(nh * 0.58), cx + nw / 2 + 26, 448 + nh + 12), radius=12, fill="#BFDBFE")
    draw_centered_text(draw, cx, 448, num_txt, f_num, "#0F172A")

    # Topic pills row
    themes = "  ·  ".join(theme for _, theme, _ in day_groups)
    f_th = fit_font(draw, themes, W - 480, 38, 26, True)
    draw_centered_text(draw, cx, 610, themes, f_th, "#475569")

    # Bottom study flow hint
    hint_box = (460, 730, W - 460, 845)
    draw.rounded_rectangle(hint_box, radius=28, fill="#F8FAFC", outline="#E2E8F0", width=3)
    draw_centered_text(
        draw,
        cx,
        766,
        "일본어 발음 → 한국어 뜻 → 한 번 더 듣기 → 실전 예문",
        get_font(36, True),
        "#2563EB",
    )

    img.save(out_png)


def render_chapter_16x9(day: int, theme_ko: str, theme_tag: str, count: int, out_png: Path) -> None:
    img = Image.new("RGB", (W, H), "#0F172A")
    draw = ImageDraw.Draw(img)
    cx = W // 2

    # Accent pill
    pill = f"CHAPTER  ·  DAY {day:02d}"
    f_p = get_font(38, True)
    pb = draw.textbbox((0, 0), pill, font=f_p)
    pw, ph = pb[2] - pb[0] + 80, pb[3] - pb[1] + 34
    py = 330
    draw.rounded_rectangle((cx - pw / 2, py, cx + pw / 2, py + ph), radius=ph // 2, fill="#1E293B", outline="#334155", width=3)
    draw_centered_text(draw, cx, py + 16, pill, f_p, "#60A5FA")

    draw_centered_text(draw, cx, 455, f"{theme_ko} {count}개", get_font(108, True), "#FFFFFF")
    draw_centered_text(draw, cx, 625, f"{theme_tag} · 소리 내어 따라 읽어보세요", get_font(42, False), "#94A3B8")
    img.save(out_png)


def render_word_16x9(
    word: dict[str, Any],
    global_idx: int,
    global_total: int,
    out_png: Path,
) -> None:
    img = Image.new("RGB", (W, H), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    cx = W // 2

    # Top full-width thin progress bar
    prog_w = int(W * (global_idx / float(max(global_total, 1))))
    draw.rectangle((0, 0, W, 12), fill="#F1F5F9")
    draw.rectangle((0, 0, prog_w, 12), fill="#2563EB")

    # Header bar
    sx = 110
    hy = 58
    tag_txt = f"DAY {word['day']:02d}  ·  {word['theme_ko']}"
    f_tag = get_font(36, True)
    tb = draw.textbbox((0, 0), tag_txt, font=f_tag)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    draw.rounded_rectangle((sx, hy, sx + tw + 56, hy + th + 30), radius=20, fill="#EFF6FF")
    draw.text((sx + 28, hy + 15 - tb[1]), tag_txt, font=f_tag, fill="#2563EB")

    cnt_txt = f"{global_idx:02d} / {global_total:02d}"
    f_cnt = get_font(38, True)
    cb = draw.textbbox((0, 0), cnt_txt, font=f_cnt)
    draw.text((W - sx - (cb[2] - cb[0]), hy + 14 - cb[1]), cnt_txt, font=f_cnt, fill="#94A3B8")

    # Center Word & Meaning
    word_y = 250
    if word["kana"] != word["ja"]:
        draw_centered_text(draw, cx, word_y - 72, word["kana"], get_font(48, False, prefer_jp=True), "#94A3B8")
    f_ja = fit_font(draw, word["ja"], W - 320, 176, 92, True, prefer_jp=True)
    _, ja_h = draw_centered_text(draw, cx, word_y, word["ja"], f_ja, "#0F172A")

    # Korean meaning with cool-blue highlighter underline
    ans_y = word_y + ja_h + 62
    f_ko = fit_font(draw, word["ko"], W - 400, 86, 52, True)
    kb = draw.textbbox((0, 0), word["ko"], font=f_ko)
    kw, kh = kb[2] - kb[0], kb[3] - kb[1]
    draw.rounded_rectangle(
        (cx - kw / 2 - 26, ans_y + int(kh * 0.56), cx + kw / 2 + 26, ans_y + kh + 10),
        radius=12,
        fill="#BFDBFE",
    )
    draw_centered_text(draw, cx, ans_y, word["ko"], f_ko, "#0F172A")

    # Spacious bottom example box
    ex_top = 690
    ex_box = (220, ex_top, W - 220, ex_top + 250)
    draw.rounded_rectangle(ex_box, radius=34, fill="#F8FAFC", outline="#E2E8F0", width=3)

    f_ex_ja = fit_font(draw, word["example_ja"], (ex_box[2] - ex_box[0]) - 120, 58, 36, True, prefer_jp=True)
    draw_centered_text(draw, cx, ex_top + 52, word["example_ja"], f_ex_ja, "#0F172A")

    f_ex_ko = fit_font(draw, word["example_ko"], (ex_box[2] - ex_box[0]) - 120, 44, 30, False)
    draw_centered_text(draw, cx, ex_top + 148, word["example_ko"], f_ex_ko, "#64748B")

    # Subtle bottom-right brand watermark
    wm = "토코토코 일본어"
    f_wm = get_font(28, True)
    wb = draw.textbbox((0, 0), wm, font=f_wm)
    draw.text((W - sx - (wb[2] - wb[0]), H - 62 - wb[1]), wm, font=f_wm, fill="#CBD5E1")

    img.save(out_png)


def render_outro_16x9(week: int, total_words: int, cta_text: str, out_png: Path) -> None:
    img = Image.new("RGB", (W, H), "#F1F5F9")
    draw = ImageDraw.Draw(img)
    cx = W // 2

    cbox = (220, 140, W - 220, H - 140)
    draw.rounded_rectangle((cbox[0], cbox[1] + 12, cbox[2], cbox[3] + 12), radius=52, fill="#E2E8F0")
    draw.rounded_rectangle(cbox, radius=52, fill="#FFFFFF", outline="#E2E8F0", width=4)

    draw_centered_text(draw, cx, 260, f"WEEK {week:02d} · {total_words}단어 완주 축하드려요!", get_font(74, True), "#0F172A")
    draw_centered_text(draw, cx, 395, "매일 아침 6~8시 쇼츠로 10단어씩 먼저 만나고,", get_font(44, False), "#475569")
    draw_centered_text(draw, cx, 465, "주말에는 총복습 영상으로 귀에 쏙쏙 익혀보세요!", get_font(44, False), "#475569")

    cta_box = (420, 620, W - 420, 760)
    draw.rounded_rectangle(cta_box, radius=34, fill="#0F172A")
    f_cta = fit_font(draw, cta_text, (cta_box[2] - cta_box[0]) - 80, 48, 32, True)
    cb = draw.textbbox((0, 0), cta_text, font=f_cta)
    ch = cb[3] - cb[1]
    draw_centered_text(draw, cx, 620 + (140 - ch) // 2, cta_text, f_cta, "#FFFFFF")

    img.save(out_png)


def render_thumbnail_1280x720(week: int, total_words: int, duration_min: int, out_png: Path) -> None:
    """High-CTR 1280x720 YouTube long-form thumbnail matching Cool Slate brand."""
    TW, TH = 1280, 720
    img = Image.new("RGB", (TW, TH), "#0F172A")
    draw = ImageDraw.Draw(img)

    # Subtle blue accent glow card on right
    rcard = (760, 74, 1210, 646)
    draw.rounded_rectangle(rcard, radius=40, fill="#1E293B", outline="#334155", width=4)

    # Preview word list inside right card
    samples = [
        ("01", "りんご", "사과"),
        ("02", "歩く", "걷다"),
        ("03", "ねこ", "고양이"),
        ("04", "あか", "빨강"),
        ("05", "そら", "하늘"),
        ("06", "ありがとう", "고마워"),
    ]
    y = 122
    for no, ja, ko in samples:
        draw.text((806, y + 6), no, font=get_font(30, True), fill="#60A5FA")
        draw.text((866, y), ja, font=get_font(38, True, prefer_jp=True), fill="#FFFFFF")
        kb = draw.textbbox((0, 0), ko, font=get_font(32, True))
        draw.text((1166 - (kb[2] - kb[0]), y + 4), ko, font=get_font(32, True), fill="#CBD5E1")
        y += 82

    # Left hero zone
    lx = 74
    # Yellow high-contrast pill
    pill = f"왕초보 일본어 {week}주차 총복습"
    f_p = get_font(34, True)
    pb = draw.textbbox((0, 0), pill, font=f_p)
    draw.rounded_rectangle((lx, 84, lx + (pb[2] - pb[0]) + 56, 152), radius=34, fill="#FDE047")
    draw.text((lx + 28, 102 - pb[1]), pill, font=f_p, fill="#0F172A")

    # Giant 2-line punchy text
    draw.text((lx, 196), f"딱 {duration_min}분!", font=get_font(124, True), fill="#60A5FA")
    draw.text((lx, 344), f"필수 단어 {total_words}개", font=get_font(94, True), fill="#FFFFFF")

    # Bottom value bar
    draw.rounded_rectangle((lx, 496, 690, 586), radius=24, fill="#2563EB")
    draw_centered_text(draw, (lx + 690) // 2, 520, "틀어놓고 외우는 흘려듣기", get_font(40, True), "#FFFFFF")

    draw.text((lx, 622), "토코토코 일본어 · DAY 01~07", font=get_font(30, True), fill="#94A3B8")
    img.save(out_png)


async def render_weekly_video(
    week: int = 1,
    start_day: int = 1,
    end_day: int = 7,
    csv_path: Path | None = None,
    out_mp4: Path | None = None,
) -> dict[str, Any]:
    cfg = load_settings()
    csv_file = csv_path or (ROOT / "data" / "words.csv")
    out_path = out_mp4 or (ROOT / "out" / f"week_{week:02d}_review.mp4")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tts_cfg = cfg["tts"]

    day_groups: list[tuple[int, str, list[dict]]] = []
    for d in range(start_day, end_day + 1):
        ws = load_day_words(csv_file, d, max_words=cfg.get("words_per_video", 10))
        day_groups.append((d, ws[0]["theme_ko"], ws))

    total_words = sum(len(ws) for _, _, ws in day_groups)
    chapters: list[tuple[float, str]] = []
    cur_sec = 0.0

    with tempfile.TemporaryDirectory(prefix=f"jp_week_{week:02d}_") as td:
        tmp = Path(td)
        frames_dir = tmp / "frames"
        audio_dir = tmp / "audio"
        frames_dir.mkdir()
        audio_dir.mkdir()

        video_entries: list[tuple[Path, float]] = []
        audio_files: list[Path] = []

        gap_short = audio_dir / "gap_short.wav"
        gap_mid = audio_dir / "gap_mid.wav"
        chime_wav = audio_dir / "chime.wav"
        make_silence_wav(gap_short, 0.32)
        make_silence_wav(gap_mid, 0.55)
        make_tone_wav(chime_wav, 659.25, 0.30, volume=0.16, second_freq=880.0)

        # 1. Intro
        chapters.append((0.0, f"인트로 ({week}주차 {total_words}단어 총복습)"))
        intro_png = frames_dir / "000_intro.png"
        render_intro_16x9(week, day_groups, intro_png)
        intro_raw = audio_dir / "000_intro_raw.wav"
        intro_txt = f"토코토코 일본어 {week}주차 총복습! 왕초보 필수 단어 {total_words}개, 편하게 들으면서 따라해 보세요."
        await synth_tts_trimmed(intro_txt, tts_cfg["ko_voice"], "+2%", intro_raw, tmp)
        intro_wav = audio_dir / "000_intro.wav"
        intro_dur = pad_wav_to_duration(intro_raw, intro_wav, max(3.5, get_wav_duration(intro_raw) + 0.6))
        video_entries.append((intro_png, intro_dur))
        audio_files.append(intro_wav)
        cur_sec += intro_dur

        # 2. Chapters + Words
        g_idx = 0
        for d, theme_ko, ws in day_groups:
            chapters.append((cur_sec, f"Day {d:02d} {theme_ko} ({len(ws)}단어)"))
            ch_png = frames_dir / f"ch_{d:02d}.png"
            render_chapter_16x9(d, theme_ko, ws[0]["theme_tag"], len(ws), ch_png)

            ch_raw = audio_dir / f"ch_{d:02d}_raw.wav"
            await synth_tts_trimmed(f"데이 {d}, {theme_ko}!", tts_cfg["ko_voice"], "+4%", ch_raw, tmp)
            ch_combo = audio_dir / f"ch_{d:02d}_combo.wav"
            ch_list = audio_dir / f"ch_{d:02d}.txt"
            ch_list.write_text(f"file '{chime_wav.as_posix()}'\nfile '{ch_raw.as_posix()}'\n", encoding="utf-8")
            run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(ch_list), "-c", "copy", str(ch_combo)])
            ch_wav = audio_dir / f"ch_{d:02d}.wav"
            ch_dur = pad_wav_to_duration(ch_combo, ch_wav, max(2.2, get_wav_duration(ch_combo) + 0.45))
            video_entries.append((ch_png, ch_dur))
            audio_files.append(ch_wav)
            cur_sec += ch_dur

            for w in ws:
                g_idx += 1
                w_png = frames_dir / f"w_{g_idx:03d}.png"
                render_word_16x9(w, g_idx, total_words, w_png)

                ja1 = audio_dir / f"w_{g_idx:03d}_ja1.wav"
                ko1 = audio_dir / f"w_{g_idx:03d}_ko1.wav"
                ex1 = audio_dir / f"w_{g_idx:03d}_ex1.wav"

                await synth_tts_trimmed(w["kana"], tts_cfg["ja_voice"], "+0%", ja1, tmp)
                await synth_tts_trimmed(w["ko"].replace("·", ","), tts_cfg["ko_voice"], "+3%", ko1, tmp)
                await synth_tts_trimmed(w["example_ja"], tts_cfg["ja_voice"], "+0%", ex1, tmp)

                # Pattern: JA -> gap -> KO -> gap -> JA (repeat!) -> gap -> Example JA -> tail
                w_combo = audio_dir / f"w_{g_idx:03d}_combo.wav"
                w_list = audio_dir / f"w_{g_idx:03d}.txt"
                parts = [ja1, gap_short, ko1, gap_short, ja1, gap_short, ex1, gap_mid]
                w_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in parts) + "\n", encoding="utf-8")
                run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(w_list), "-c", "copy", str(w_combo)])
                w_dur = get_wav_duration(w_combo)

                video_entries.append((w_png, w_dur))
                audio_files.append(w_combo)
                cur_sec += w_dur

            print(f"[weekly] Prepared Day {d:02d} ({theme_ko}) — cumulative {fmt_timestamp(cur_sec)}")

        # 3. Outro
        chapters.append((cur_sec, "마무리 & 구독 안내"))
        outro_png = frames_dir / "999_outro.png"
        render_outro_16x9(week, total_words, cfg["design"]["review_cta"], outro_png)
        outro_raw = audio_dir / "999_outro_raw.wav"
        outro_txt = f"{week}주차 {total_words}단어 모두 완주하셨습니다! " + cfg["design"]["review_cta"]
        await synth_tts_trimmed(outro_txt, tts_cfg["ko_voice"], "+2%", outro_raw, tmp)
        outro_wav = audio_dir / "999_outro.wav"
        outro_dur = pad_wav_to_duration(outro_raw, outro_wav, max(4.5, get_wav_duration(outro_raw) + 0.8))
        video_entries.append((outro_png, outro_dur))
        audio_files.append(outro_wav)
        cur_sec += outro_dur

        # Concat audio
        a_list = tmp / "audio_all.txt"
        a_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in audio_files) + "\n", encoding="utf-8")
        full_wav = tmp / "full_audio.wav"
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(a_list), "-c", "copy", str(full_wav)])

        # Concat video frames (1920x1080, 24fps is crisp & fast for study slides)
        v_lines: list[str] = []
        for png, dur in video_entries:
            v_lines.append(f"file '{png.as_posix()}'")
            v_lines.append(f"duration {dur:.4f}")
        v_lines.append(f"file '{video_entries[-1][0].as_posix()}'")
        v_list = tmp / "video_all.txt"
        v_list.write_text("\n".join(v_lines) + "\n", encoding="utf-8")

        print(f"[weekly] Encoding 1920x1080 MP4 ({fmt_timestamp(cur_sec)})...")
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
                "fps=24,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-threads",
                "4",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "44100",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
        )

    duration_min = max(1, int(round(cur_sec / 60.0)))
    thumb_path = out_path.with_name(f"week_{week:02d}_thumb.png")
    render_thumbnail_1280x720(week, total_words, duration_min, thumb_path)

    chapter_lines = "\n".join(f"{fmt_timestamp(ts)} {label}" for ts, label in chapters)
    title = f"딱 {duration_min}분! 왕초보 일본어 필수 단어 {total_words}개 총복습 (1주차 흘려듣기｜Day 01~07)"
    desc = (
        f"출근길·등굣길·잠들기 전 틀어놓고 듣는 왕초보 일본어 {week}주차 {total_words}단어 총복습 영상입니다!\n"
        f"[일본어 발음 → 한국어 뜻 → 일본어 한 번 더 → 실전 예문] 순서로 귀에 쏙쏙 들어오게 구성했습니다.\n\n"
        f"📌 타임스탬프 (챕터)\n{chapter_lines}\n\n"
        f"{cfg['design']['review_cta']}\n"
        f"#왕초보일본어 #일본어단어 #일본어흘려듣기 #일본어독학 #기초일본어 #토코토코일본어"
    )
    meta_path = out_path.with_name(f"week_{week:02d}_metadata.txt")
    meta_path.write_text(f"[제목]\n{title}\n\n[설명]\n{desc}\n", encoding="utf-8")

    return {
        "mp4": str(out_path),
        "thumbnail": str(thumb_path),
        "metadata": str(meta_path),
        "duration_sec": round(cur_sec, 1),
        "duration_str": fmt_timestamp(cur_sec),
        "total_words": total_words,
        "title": title,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Render 16:9 Weekly Review Long-Form MP4.")
    parser.add_argument("--week", type=int, default=1)
    parser.add_argument("--start-day", type=int, default=1)
    parser.add_argument("--end-day", type=int, default=7)
    args = parser.parse_args()

    res = asyncio.run(render_weekly_video(args.week, args.start_day, args.end_day))
    print(json.dumps(res, ensure_ascii=False, indent=2))
