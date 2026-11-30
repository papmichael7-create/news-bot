"""Короткий вертикальный ролик к новости: фото + заголовок + краткая подпись (для Клипов ВК)."""
import glob
import html
import io
import os
import random
import re
import shutil
import subprocess
import tempfile

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1080, 1920
SECONDS = 8
FPS = 30
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
ACCENT = (255, 196, 0)


def _font(bold, size):
    names = ["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"] if bold else ["DejaVuSans.ttf", "LiberationSans-Regular.ttf"]
    for n in names:
        for p in glob.glob(f"/usr/share/fonts/**/{n}", recursive=True):
            return ImageFont.truetype(p, size)
    raise RuntimeError("нет шрифта с кириллицей (DejaVu/Liberation)")


def _wrap(draw, text, font, width, max_lines):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and draw.textlength(lines[-1] + "…", font=font) > width:
            lines[-1] = lines[-1].rsplit(" ", 1)[0] if " " in lines[-1] else lines[-1][:-1]
        lines[-1] = lines[-1].rstrip(",.:;—- ") + "…"
    return lines


def summary(body, title="", limit=150):
    """Первое предложение текста поста, без HTML и хэштегов."""
    text = body.rpartition("\n\n#")[0] or body
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"\s+", " ", text).strip()
    sents = re.findall(r".+?(?:[.!?](?=\s|$)|$)", text) or [text]
    sents = [x.strip() for x in sents if x.strip()]
    s = sents[0]
    if title and len(sents) > 1:  # первое предложение почти повторяет заголовок — берём следующее
        tw = set(re.findall(r"\w+", title.lower()))
        sw = set(re.findall(r"\w+", s.lower()))
        if sw and len(tw & sw) / len(sw) > 0.6:
            s = sents[1]
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",.:;—- ") + "…"
    return s


def _rounded(img, r):
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, img.width - 1, img.height - 1], r, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def frame(photo, title, sub):
    """Один кадр 1080x1920: размытый фон, фото, заголовок, подпись, плашка 1AC."""
    photo = photo.convert("RGB")
    s = max(W / photo.width, H / photo.height)
    bg = photo.resize((int(photo.width * s) + 1, int(photo.height * s) + 1), Image.LANCZOS)
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(45))).enhance(0.38)
    d = ImageDraw.Draw(bg)

    margin, tw = 80, W - 160
    f_title, f_sub, f_tag = _font(True, 70), _font(False, 44), _font(True, 34)
    t_lines = _wrap(d, title, f_title, tw, 5)
    s_lines = _wrap(d, sub, f_sub, tw, 4) if sub and sub != title else []

    k = min(tw / photo.width, 820 / photo.height)
    pw, ph = int(photo.width * k), int(photo.height * k)
    card = _rounded(photo.resize((pw, ph), Image.LANCZOS), 28)

    tag_h, t_h, s_h = 50, len(t_lines) * 84, len(s_lines) * 58
    total = tag_h + 40 + t_h + 50 + ph + (50 + s_h if s_lines else 0)
    y = max(170, (H - 260 - total) // 2 + 60)  # снизу место под интерфейс клипов

    label = "1AC · НОВОСТИ ТЕХНИКИ"
    lw = d.textlength(label, font=f_tag)
    d.rounded_rectangle([margin, y, margin + lw + 40, y + tag_h], 12, fill=ACCENT)
    d.text((margin + 20, y + 7), label, font=f_tag, fill=(20, 20, 20))
    y += tag_h + 40
    for line in t_lines:
        d.text((margin, y), line, font=f_title, fill="white")
        y += 84
    y += 40
    bg.paste(card, ((W - pw) // 2, y), card)
    y += ph + 50
    for line in s_lines:
        d.text((margin, y), line, font=f_sub, fill=(225, 225, 225))
        y += 58
    return bg


CHORDS = [  # тёмный эмбиент: минорные аккорды в низком регистре (Гц), по два на ролик
    [(55.00, 82.41, 110.00, 130.81), (43.65, 65.41, 87.31, 103.83)],    # Am — Fm
    [(73.42, 110.00, 146.83, 174.61), (58.27, 87.31, 116.54, 138.59)],  # Dm — Bbm
    [(41.20, 61.74, 82.41, 98.00), (65.41, 98.00, 130.81, 155.56)],     # Em — Cm
    [(65.41, 98.00, 130.81, 155.56), (51.91, 77.78, 103.83, 123.47)],   # Cm — Abm
]


def _pad_expr(seconds=SECONDS):
    """Тихий синтезированный dark ambient: низкий гул с биениями и два минорных аккорда."""
    a, b = random.choice(CHORDS)
    half = seconds / 2

    def tone(f):  # основной тон + слегка расстроенный двойник (биения) + обертоны, чтобы было слышно на телефоне
        return (f"sin(2*PI*{f}*t)+0.6*sin(2*PI*{f + 0.35}*t)"
                f"+0.35*sin(4*PI*{f}*t)+0.15*sin(6*PI*{f}*t)")

    def chord(fs):
        return "+".join(tone(f) for f in fs)
    drone = f"0.8*sin(2*PI*{a[0] / 2}*t)"  # гул на октаву ниже основы
    return (f"0.035*(0.7+0.3*sin(2*PI*0.12*t))*({drone}+if(lt(t,{half}),{chord(a)},{chord(b)}))")


def _encode(img, out_path, seconds=SECONDS):
    """Кадр → mp4 с плавным наездом и тихим dark ambient."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("нет ffmpeg")
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "frame.png")
        img.save(png)
        n = seconds * FPS
        vf = (f"scale={W * 2}:{H * 2},zoompan=z='1+0.05*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              f":d={n}:s={W}x{H}:fps={FPS},fade=t=in:st=0:d=0.4,format=yuv420p")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", png,
               "-f", "lavfi", "-i", f"aevalsrc='{_pad_expr(seconds)}':s=44100:d={seconds}",
               "-vf", vf,
               "-af", f"lowpass=f=900,aecho=0.8:0.8:300|600:0.4|0.25,afade=t=in:d=1.5,"
                      f"afade=t=out:st={seconds - 2}:d=2,volume=2.5,aformat=channel_layouts=stereo",
               "-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
               "-c:a", "aac", "-b:a", "64k", "-shortest", "-movflags", "+faststart", out_path]
        subprocess.run(cmd, check=True, timeout=300)
    return out_path


def _photo(image_url):
    r = requests.get(image_url, headers={"User-Agent": UA}, timeout=30)
    r.raise_for_status()
    return Image.open(io.BytesIO(r.content))


def make_clip(image_url, title, body, out_path):
    """Ролик к новости: фото + заголовок + подпись. Возвращает путь к mp4."""
    return _encode(frame(_photo(image_url), title, summary(body, title)), out_path)


def _background(photo):
    photo = photo.convert("RGB")
    s = max(W / photo.width, H / photo.height)
    bg = photo.resize((int(photo.width * s) + 1, int(photo.height * s) + 1), Image.LANCZOS)
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    return ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(45))).enhance(0.3)


def digest_frame(photo, titles):
    """Кадр сводки: плашка, «Главное за неделю», список заголовков."""
    bg = _background(photo) if photo else Image.new("RGB", (W, H), (18, 18, 22))
    d = ImageDraw.Draw(bg)
    margin, tw = 80, W - 160
    f_head, f_item, f_tag = _font(True, 76), _font(False, 42), _font(True, 34)
    blocks = [_wrap(d, t, f_item, tw - 50, 2) for t in titles]
    items_h = sum(len(b) * 54 + 34 for b in blocks)
    total = 50 + 40 + 2 * 90 + 50 + items_h
    y = max(150, (H - 260 - total) // 2 + 60)
    label = "1AC · НОВОСТИ ТЕХНИКИ"
    lw = d.textlength(label, font=f_tag)
    d.rounded_rectangle([margin, y, margin + lw + 40, y + 50], 12, fill=ACCENT)
    d.text((margin + 20, y + 7), label, font=f_tag, fill=(20, 20, 20))
    y += 90
    for line in ("Главное", "за неделю"):
        d.text((margin, y), line, font=f_head, fill="white")
        y += 90
    y += 50
    for b in blocks:
        d.ellipse([margin, y + 18, margin + 16, y + 34], fill=ACCENT)
        for line in b:
            d.text((margin + 50, y), line, font=f_item, fill=(230, 230, 230))
            y += 54
        y += 34
    return bg


def make_digest_clip(image_url, titles, out_path):
    """Ролик-сводка недели (12 с). Фон — размытое фото главной новости, если оно есть."""
    photo = None
    if image_url:
        try:
            photo = _photo(image_url)
        except Exception:
            photo = None
    return _encode(digest_frame(photo, titles[:7]), out_path, seconds=12)
