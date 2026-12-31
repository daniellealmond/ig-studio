import json
import pathlib

RAW_BASE = "https://raw.githubusercontent.com/daniellealmond/ig-studio/main/"
state_path = pathlib.Path("docs/state.json")
existing = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"posts": [], "pool": [], "prompt": ""}

existing_by_rp = {}
for p in existing.get("posts", []):
    if isinstance(p, dict):
        rp = p.get("relPath") or p.get("path")
        if rp:
            existing_by_rp[rp] = p

disk_posts = {}
for status_dir, status_label in (("approved", "APPROVED"), ("pending", "PENDING"), ("posted", "POSTED")):
    base = pathlib.Path(status_dir)
    if not base.exists():
        continue
    for item in sorted(base.iterdir()):
        if item.name.startswith("."):
            continue
        if item.is_dir() and item.name.endswith("_CAROUSEL"):
            slides = sorted([f.as_posix() for f in item.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")])
            if not slides:
                continue
            cap = (item / "caption.txt").read_text(encoding="utf-8").strip() if (item / "caption.txt").exists() else ""
            u, all_u = RAW_BASE + slides[0], [RAW_BASE + s for s in slides]
            disk_posts[item.as_posix()] = {
                "id": item.name, "filename": item.name, "name": item.name,
                "relPath": item.as_posix(), "path": item.as_posix(),
                "status": status_label, "folder": status_dir, "state": status_label,
                "approved": status_label == "APPROVED", "isApproved": status_label == "APPROVED",
                "posted": status_label == "POSTED", "isPosted": status_label == "POSTED",
                "isCarousel": True, "carousel": True, "slideCount": len(slides),
                "slides": all_u, "images": all_u, "imgUrl": u, "url": u, "img": u,
                "src": u, "image": u, "thumb": u, "caption": cap, "title": item.name,
                "label": item.name, "type": "carousel", "tags": [], "badges": [],
                "category": "", "notes": "", "date": ""
            }
        elif item.is_file() and item.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            cap = item.with_suffix(".txt").read_text(encoding="utf-8").strip() if item.with_suffix(".txt").exists() else ""
            u = RAW_BASE + item.as_posix()
            disk_posts[item.as_posix()] = {
                "id": item.name, "filename": item.name, "name": item.name,
                "relPath": item.as_posix(), "path": item.as_posix(),
                "status": status_label, "folder": status_dir, "state": status_label,
                "approved": status_label == "APPROVED", "isApproved": status_label == "APPROVED",
                "posted": status_label == "POSTED", "isPosted": status_label == "POSTED",
                "isCarousel": False, "carousel": False, "slideCount": 1,
                "slides": [u], "images": [u], "imgUrl": u, "url": u, "img": u,
                "src": u, "image": u, "thumb": u, "caption": cap, "title": item.name,
                "label": item.name, "type": "single", "tags": [], "badges": [],
                "category": "", "notes": "", "date": ""
            }

merged_posts = []
seen = set()

for p in existing.get("posts", []):
    rp = p.get("relPath") or p.get("path")
    if rp in disk_posts:
        entry = dict(disk_posts[rp])
        # Preserve any extra metadata (like postedAt/timestamp) from existing record
        for k in ("postedAt", "publishedAt", "scheduledFor"):
            if p.get(k) and not entry.get(k):
                entry[k] = p[k]
        merged_posts.append(entry)
        seen.add(rp)

for rp, p in disk_posts.items():
    if rp not in seen:
        merged_posts.append(p)
        seen.add(rp)

saved_order = existing.get("order") or []
if saved_order:
    rank = {k: i for i, k in enumerate(saved_order)}
    merged_posts.sort(
        key=lambda item: rank.get(item.get("relPath") or item.get("path") or "", len(rank))
    )
existing["posts"] = merged_posts
existing["order"] = [
    item.get("relPath") or item.get("path") or ""
    for item in merged_posts
    if (item.get("relPath") or item.get("path"))
]
state_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
print(f"=== SYNCED STATE.JSON: {len(merged_posts)} posts ===")
