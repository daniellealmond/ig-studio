import pathlib
import math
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
CAROUSEL_POOL_DIR = Path("carousel_pool")
CAROUSEL_POOL_DIR.mkdir(parents=True, exist_ok=True)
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


def sanitize_emoji_caption(text: str) -> str:
    cleaned = "".join(ch for ch in (text or "") if ord(ch) > 0x2600 or ch in ("\u200d", "\ufe0f"))
    return cleaned.strip() or "✨"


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


def straighten_image(img: Image.Image, deg: float) -> Image.Image:
    deg = max(-5.0, min(5.0, float(deg or 0.0)))
    if abs(deg) < 0.15:
        return img
    w, h = img.size
    rad = math.radians(abs(deg))
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    # Largest axis-aligned inner rectangle with original aspect ratio
    scale = min(
        w / (w * cos_a + h * sin_a),
        h / (w * sin_a + h * cos_a),
    )
    rotated = img.rotate(deg, resample=Image.Resampling.BICUBIC, expand=False)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    left = (w - nw) // 2
    top = (h - nh) // 2
    return rotated.crop((left, top, left + nw, top + nh))


def smart_crop_aspect(img: Image.Image, target_w: int, target_h: int, focus_x: float = 0.5, focus_y: float = 0.5) -> Image.Image:
    w, h = img.size
    target_ratio = target_w / target_h
    cur_ratio = w / h
    fx = max(0.0, min(1.0, float(focus_x if focus_x is not None else 0.5)))
    fy = max(0.0, min(1.0, float(focus_y if focus_y is not None else 0.5)))
    if cur_ratio > target_ratio:
        crop_w = int(round(h * target_ratio))
        crop_h = h
        cx = int(round(fx * w))
        left = max(0, min(w - crop_w, cx - crop_w // 2))
        top = 0
    else:
        crop_w = w
        crop_h = int(round(w / target_ratio))
        cy = int(round(fy * h))
        left = 0
        top = max(0, min(h - crop_h, cy - crop_h // 2))
    cropped = img.crop((left, top, left + crop_w, top + crop_h))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def apply_grade_and_crop_3x4(img: Image.Image, meta: dict, target_w=1080, target_h=1440) -> Image.Image:
    img = straighten_image(img, meta.get("straighten_deg", 0.0))
    exp = float(meta.get("exposure", 0.12) or 0.12)
    warm = float(meta.get("warmth", 5) or 5)
    con = float(meta.get("contrast", 1.05) or 1.05)
    img = ImageEnhance.Brightness(img).enhance(max(0.6, min(1.5, 1.0 + exp * 0.35)))
    img = ImageEnhance.Contrast(img).enhance(max(0.75, min(1.4, con)))
    if abs(warm) > 0.5:
        r, g, b = img.split()
        r = r.point(lambda v: max(0, min(255, int(v + warm * 0.9))))
        b = b.point(lambda v: max(0, min(255, int(v - warm * 0.6))))
        img = Image.merge("RGB", (r, g, b))
    return smart_crop_aspect(
        img,
        target_w=target_w,
        target_h=target_h,
        focus_x=meta.get("focus_x", 0.5),
        focus_y=meta.get("focus_y", 0.5),
    )


def make_grid_pair_tiles(img: Image.Image, meta: dict) -> tuple[Image.Image, Image.Image]:
    # Produces two seamless side-by-side 3:4 tiles (total 6:4 = 3:2) for adjacent profile grid slots
    pano = apply_grade_and_crop_3x4(img, meta, target_w=2160, target_h=1440)
    left_tile = pano.crop((0, 0, 1080, 1440))
    right_tile = pano.crop((1080, 0, 2160, 1440))
    return left_tile, right_tile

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



def _dhash(img_path):
    try:
        with Image.open(img_path) as im:
            g = im.convert("L").resize((9, 8))
            px = list(g.getdata())
            bits = 0
            for row in range(8):
                for col in range(8):
                    bits = (bits << 1) | (1 if px[row*9 + col] > px[row*9 + col + 1] else 0)
            return bits
    except Exception:
        return None

def _is_visual_dup(img_path, known_hashes, max_dist=5):
    h = _dhash(img_path)
    if h is None:
        return False
    for kh in known_hashes:
        if (h ^ kh).bit_count() <= max_dist:
            return True
    known_hashes.append(h)
    return False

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

    seen_file = pathlib.Path(__file__).resolve().parent.parent / "seen_photos.txt"
    seen_stems = set(seen_file.read_text("utf-8").splitlines()) if seen_file.exists() else set()
    fresh_batch = []
    for dt, path in batch:
        if path.stem in seen_stems:
            print(f"Skipping already-seen {path.name}")
            path.unlink(missing_ok=True)
        else:
            seen_stems.add(path.stem)
            fresh_batch.append((dt, path))
    seen_file.write_text("\n".join(sorted(s for s in seen_stems if s)) + "\n", encoding="utf-8")
    batch = fresh_batch

    known_hashes = []
    for folder in ("pending", "approved", "carousel_pool", "processed_raw"):
        fp = pathlib.Path(__file__).resolve().parent.parent / folder
        if fp.exists():
            for existing in fp.iterdir():
                if existing.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    h = _dhash(existing)
                    if h is not None:
                        known_hashes.append(h)
    deduped_batch = []
    for dt, path in batch:
        if _is_visual_dup(path, known_hashes):
            print(f"Skipping visual duplicate {path.name}")
            path.unlink(missing_ok=True)
        else:
            deduped_batch.append((dt, path))
    batch = deduped_batch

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

    import json as _json
    for jf in sorted(CAROUSEL_POOL_DIR.glob("*.json")):
        try:
            saved = _json.loads(jf.read_text("utf-8"))
            img_p = ARCHIVE_RAW_DIR / saved["filename"]
            if img_p.exists():
                keepers.append((datetime.fromisoformat(saved["dt"]), img_p, saved["meta"]))
        except Exception:
            pass
    keepers.sort(key=lambda x: x[0])

    created_posts = 0
    i = 0
    while i < len(keepers):
        dt, path, meta = keepers[i]
        fmt = str(meta.get("format", "SINGLE")).upper()
        stamp = dt.strftime("%Y%m%d_%H%M%S")
        caption = sanitize_emoji_caption(meta.get("caption", ""))

        if fmt == "GRID_PAIR":
            with Image.open(ARCHIVE_RAW_DIR / path.name) as im1:
                left_tile, right_tile = make_grid_pair_tiles(im1, meta)
            # Right tile posts first so when Left tile posts next, Left sits to the left of Right on the 3-col grid
            right_tile.save(PENDING_DIR / f"{stamp}_PAIR_1_RIGHT.jpg", quality=94)
            (PENDING_DIR / f"{stamp}_PAIR_1_RIGHT.txt").write_text(caption, encoding="utf-8")
            left_tile.save(PENDING_DIR / f"{stamp}_PAIR_2_LEFT.jpg", quality=94)
            (PENDING_DIR / f"{stamp}_PAIR_2_LEFT.txt").write_text(caption, encoding="utf-8")
            created_posts += 2
            i += 1
            continue
        elif fmt == "CAROUSEL":
            group = [(dt, path, meta)]
            j = i + 1
            while j < len(keepers) and len(group) < 8:
                next_dt, next_path, next_meta = keepers[j]
                if str(next_meta.get("format", "")).upper() in ("CAROUSEL", "SINGLE"):
                    group.append((next_dt, next_path, next_meta))
                    j += 1
                else:
                    break

            if len(group) >= 2:
                folder = PENDING_DIR / f"{stamp}_CAROUSEL"
                folder.mkdir(parents=True, exist_ok=True)
                for slide_idx, (_, s_path, s_meta) in enumerate(group, start=1):
                    with Image.open(ARCHIVE_RAW_DIR / s_path.name) as im:
                        slide = apply_grade_and_crop_3x4(im, s_meta)
                        slide.save(folder / f"{slide_idx:02d}.jpg", format="JPEG", quality=92)
                    pool_json = CAROUSEL_POOL_DIR / f"{s_path.stem}.json"
                    if pool_json.exists():
                        pool_json.unlink()
                (folder / "caption.txt").write_text(caption, encoding="utf-8")
                created_posts += 1
                i = j
                continue
            else:
                pool_json = CAROUSEL_POOL_DIR / f"{path.stem}.json"
                pool_json.write_text(
                    _json.dumps({"dt": dt.isoformat(), "filename": path.name, "meta": meta}),
                    encoding="utf-8",
                )
                print(f"Held {path.name} in carousel_pool/ until another carousel photo arrives.")
                i += 1
                continue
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
