import os
import io
import json
import time
import base64
import shutil
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageEnhance, ImageOps, ExifTags

START_DATE = datetime(2024, 8, 24)
MAX_BATCH = 25
API_DELAY_SEC = 12  # Safe pacing for free Gemini Flash tier

STAGING_DIR = Path("staging")
PENDING_DIR = Path("pending")
ARCHIVE_RAW_DIR = Path("processed_raw")
PROMPT_FILE = Path("style_prompt.txt")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
PAGES_URL = os.environ.get("PAGES_URL", "").strip()

PREFERRED_MODELS = [
    "gemini-3.1-flash-lite-preview",
    "gemini-3-flash-preview",
]

for d in (STAGING_DIR, PENDING_DIR, ARCHIVE_RAW_DIR):
    d.mkdir(parents=True, exist_ok=True)


def discover_flash_models() -> list:
    models = list(PREFERRED_MODELS)
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for m in data.get("models", []):
                name = m.get("name", "").replace("models/", "")
                methods = m.get("supportedGenerationMethods", [])
                if "generateContent" in methods and "flash" in name and "image" not in name and "tts" not in name:
                    if name not in models:
                        models.append(name)
    except Exception:
        pass
    return models


def get_photo_date(img_path: Path) -> datetime:
    try:
        with Image.open(img_path) as img:
            exif = img._getexif() or {}
            for tag_id, val in exif.items():
                tag = ExifTags.TAGS.get(tag_id, tag_id)
                if tag in ("DateTimeOriginal", "DateTimeDigitized", "DateTime") and isinstance(val, str):
                    return datetime.strptime(val[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    name = img_path.stem
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(name[: len(datetime.now().strftime(fmt))], fmt)
        except Exception:
            continue
    return datetime.fromtimestamp(img_path.stat().st_mtime)


def call_gemini(img_bytes: bytes, style_prompt: str, models: list) -> dict:
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": style_prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                ]
            }
        ],
        "generationConfig": {"response_mime_type": "application/json"},
    }
    last_err = None
    for attempt in range(5):
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    return json.loads(text)
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="ignore")
                last_err = f"{model} -> HTTP {e.code}: {err_body[:180]}"
                if e.code in (404, 429, 500, 502, 503, 504):
                    continue
                raise RuntimeError(last_err)
        wait_sec = 5 * (attempt + 1)
        print(f"  -> All Flash models temporarily busy, retrying in {wait_sec}s (attempt {attempt + 2}/5)...")
        time.sleep(wait_sec)
    raise RuntimeError(last_err or "All Gemini models temporarily unavailable")


def apply_grade_and_crop_3x4(img: Image.Image, meta: dict, target_w=1080, target_h=1440) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("RGB")
    exp = float(meta.get("exposure", 0.0))
    con = float(meta.get("contrast", 1.0))
    warmth = float(meta.get("warmth", 0.0))

    if exp != 0.0:
        img = ImageEnhance.Brightness(img).enhance(max(0.5, min(1.6, 1.0 + exp * 0.4)))
    if con != 1.0:
        img = ImageEnhance.Contrast(img).enhance(max(0.7, min(1.5, con)))
    if warmth != 0.0:
        r, g, b = img.split()
        shift = int(max(-25, min(25, warmth * 1.2)))
        r = r.point(lambda i: max(0, min(255, i + shift)))
        b = b.point(lambda i: max(0, min(255, i - shift)))
        img = Image.merge("RGB", (r, g, b))

    return ImageOps.fit(img, (target_w, target_h), method=Image.Resampling.LANCZOS)


def make_diptych(img1: Image.Image, img2: Image.Image, meta1: dict, meta2: dict) -> Image.Image:
    left = apply_grade_and_crop_3x4(img1, meta1, target_w=534, target_h=1440)
    right = apply_grade_and_crop_3x4(img2, meta2, target_w=534, target_h=1440)
    canvas = Image.new("RGB", (1080, 1440), (255, 255, 255))
    canvas.paste(left, (0, 0))
    canvas.paste(right, (546, 0))
    return canvas


def notify_phone(new_count: int):
    if not NTFY_TOPIC or new_count <= 0:
        return
    headers = {
        "Title": f"IG Studio - {new_count} Post{'s' if new_count > 1 else ''} Ready",
        "Tags": "camera,sparkles",
    }
    if PAGES_URL:
        headers["Click"] = PAGES_URL
    msg = f"{new_count} curated travel post{'s' if new_count > 1 else ''} added to your pending folder. Tap to review."
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=msg.encode("utf-8"),
        headers=headers,
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print(f"ntfy alert failed: {e}")


def main():
    if not GEMINI_API_KEY:
        print("Missing GEMINI_API_KEY")
        return

    style_prompt = PROMPT_FILE.read_text(encoding="utf-8") if PROMPT_FILE.exists() else ""
    models = discover_flash_models()
    print(f"Available Flash models: {models}")

    exts = {".jpg", ".jpeg", ".png", ".webp"}
    candidates = []
    incoming_files = list(Path("incoming").iterdir()) if Path("incoming").exists() else []
    search_files = incoming_files + list(STAGING_DIR.iterdir()) + [
        p for p in Path(".").iterdir() if p.is_file()
    ]
    for p in search_files:
        if p.suffix.lower() in exts:
            dt = get_photo_date(p)
            if dt < START_DATE:
                print(f"Skipping pre-Aug-24-2024 photo: {p.name} ({dt.date()})")
                shutil.move(str(p), ARCHIVE_RAW_DIR / p.name)
                continue
            candidates.append((dt, p))

    candidates.sort(key=lambda x: x[0])
    batch = candidates[:MAX_BATCH]

    if not batch:
        print("No eligible photos found from Aug 24, 2024 onwards.")
        return

    keepers = []
    for idx, (dt, path) in enumerate(batch):
        print(f"[{idx+1}/{len(batch)}] Evaluating {path.name} ({dt.strftime('%Y-%m-%d')})...")
        try:
            with Image.open(path) as im:
                thumb = ImageOps.exif_transpose(im).convert("RGB")
                thumb.thumbnail((768, 768))
                buf = io.BytesIO()
                thumb.save(buf, format="JPEG", quality=80)
                decision = call_gemini(buf.getvalue(), style_prompt, models)

            if decision.get("keep"):
                print(f"  -> Kept ({decision.get('format', 'SINGLE')}): {decision.get('caption', '')}")
                keepers.append((dt, path, decision))
            else:
                print(f"  -> Rejected: {path.name}")
            shutil.move(str(path), ARCHIVE_RAW_DIR / path.name)
        except Exception as e:
            print(f"  -> Error on {path.name}: {e}")

        if idx < len(batch) - 1:
            time.sleep(API_DELAY_SEC)

    if not keepers:
        print("No keepers selected in this batch.")
        return

    created_posts = 0
    i = 0
    while i < len(keepers):
        dt, path, meta = keepers[i]
        fmt = str(meta.get("format", "SINGLE")).upper()
        stamp = dt.strftime("%Y%m%d_%H%M%S")
        caption = meta.get("caption", "").strip()

        if fmt == "DIPTYCH" and i + 1 < len(keepers) and str(keepers[i + 1][2].get("format", "")).upper() == "DIPTYCH":
            dt2, path2, meta2 = keepers[i + 1]
            with Image.open(ARCHIVE_RAW_DIR / path.name) as im1, Image.open(ARCHIVE_RAW_DIR / path2.name) as im2:
                out = make_diptych(im1, im2, meta, meta2)
                out_name = f"{stamp}_DIPTYCH.jpg"
                out.save(PENDING_DIR / out_name, format="JPEG", quality=92)
                (PENDING_DIR / f"{stamp}_DIPTYCH.txt").write_text(caption, encoding="utf-8")
            created_posts += 1
            i += 2

        elif fmt == "CAROUSEL":
            group = [(dt, path, meta)]
            j = i + 1
            while j < len(keepers) and len(group) < 8:
                next_dt, next_path, next_meta = keepers[j]
                if (next_dt - dt).total_seconds() <= 36 * 3600 and str(next_meta.get("format", "")).upper() in ("CAROUSEL", "SINGLE"):
                    group.append((next_dt, next_path, next_meta))
                    j += 1
                else:
                    break

            if len(group) >= 3:
                folder = PENDING_DIR / f"{stamp}_CAROUSEL"
                folder.mkdir(parents=True, exist_ok=True)
                for slide_idx, (_, s_path, s_meta) in enumerate(group, start=1):
                    with Image.open(ARCHIVE_RAW_DIR / s_path.name) as im:
                        slide = apply_grade_and_crop_3x4(im, s_meta)
                        slide.save(folder / f"{slide_idx:02d}.jpg", format="JPEG", quality=92)
                (folder / "caption.txt").write_text(caption, encoding="utf-8")
                created_posts += 1
                i = j
            else:
                with Image.open(ARCHIVE_RAW_DIR / path.name) as im:
                    out = apply_grade_and_crop_3x4(im, meta)
                    out.save(PENDING_DIR / f"{stamp}_SINGLE.jpg", format="JPEG", quality=92)
                    (PENDING_DIR / f"{stamp}_SINGLE.txt").write_text(caption, encoding="utf-8")
                created_posts += 1
                i += 1
        else:
            with Image.open(ARCHIVE_RAW_DIR / path.name) as im:
                out = apply_grade_and_crop_3x4(im, meta)
                out.save(PENDING_DIR / f"{stamp}_SINGLE.jpg", format="JPEG", quality=92)
                (PENDING_DIR / f"{stamp}_SINGLE.txt").write_text(caption, encoding="utf-8")
            created_posts += 1
            i += 1

    notify_phone(created_posts)


if __name__ == "__main__":
    main()
