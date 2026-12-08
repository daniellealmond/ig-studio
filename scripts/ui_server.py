import re
import threading
GIT_LOCK = threading.Lock()
import json
import os
import pathlib
import shutil
import subprocess
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

ROOT_DIR = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT_DIR / "docs"
PORT = int(os.environ.get("PORT", 8768))


def record_editorial_feedback(note: str, action: str = "REJECT"):
    note = (note or "").strip()
    if not note:
        return
    mem = ROOT_DIR / "editorial_memory.txt"
    existing = mem.read_text("utf-8").splitlines() if mem.exists() else []
    entry = f"- [{action}] {note}"
    if entry not in existing:
        existing.append(entry)
        mem.write_text("\n".join(existing[-40:]) + "\n", encoding="utf-8")


def git_sync(msg: str):
    try:
        subprocess.run(["git", "add", "-A"], cwd=ROOT_DIR, check=False)
        subprocess.run(["git", "commit", "-m", msg], cwd=ROOT_DIR, check=False)
        subprocess.run(["git", "push"], cwd=ROOT_DIR, check=False)
    except Exception:
        pass


def list_carousel_pool():
    pool_dir = ROOT_DIR / "carousel_pool"
    if not pool_dir.exists():
        return []
    items = []
    for jf in sorted(pool_dir.glob("*.json")):
        try:
            data = json.loads(jf.read_text("utf-8"))
            fn = data.get("filename", "")
            if (pool_dir / fn).exists():
                items.append({
                    "id": jf.stem,
                    "dt": data.get("dt", ""),
                    "filename": fn,
                    "imgUrl": f"/repo/carousel_pool/{fn}",
                    "caption": data.get("meta", {}).get("caption", ""),
                })
        except Exception:
            pass
    return items


class StudioHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DOCS_DIR), **kwargs)

    def _send_json(self, code: int, payload):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/local/state"):
            with GIT_LOCK:
                subprocess.run(["git", "pull", "--rebase", "--autostash"], cwd=ROOT_DIR, check=False)
            posts = []
            for folder, status in [("approved", "APPROVED"), ("pending", "PENDING")]:
                p = ROOT_DIR / folder
                if not p.exists():
                    continue
                for entry in sorted(p.iterdir()):
                    if entry.is_file() and entry.suffix.lower() == ".jpg":
                        txt = entry.with_suffix(".txt")
                        caption = txt.read_text("utf-8") if txt.exists() else ""
                        posts.append({
                            "status": status,
                            "type": "file",
                            "name": entry.name,
                            "relPath": f"{folder}/{entry.name}",
                            "slides": [f"/repo/{folder}/{entry.name}"],
                            "caption": caption,
                        })
                    elif entry.is_dir() and entry.name.endswith("_CAROUSEL"):
                        slides = sorted([s for s in entry.iterdir() if s.suffix.lower() == ".jpg"])
                        if slides:
                            txt = entry / "caption.txt"
                            caption = txt.read_text("utf-8") if txt.exists() else ""
                            posts.append({
                                "status": status,
                                "type": "dir",
                                "name": entry.name,
                                "relPath": f"{folder}/{entry.name}",
                                "slides": [f"/repo/{folder}/{entry.name}/{s.name}" for s in slides],
                                "caption": caption,
                            })
            prompt_file = ROOT_DIR / "style_prompt.txt"
            prompt_text = prompt_file.read_text("utf-8") if prompt_file.exists() else ""
            return self._send_json(200, {"posts": posts, "prompt": prompt_text, "pool": list_carousel_pool()})

        if self.path.startswith("/repo/"):
            rel = unquote(self.path[len("/repo/"):].split("?")[0])
            target = (ROOT_DIR / rel).resolve()
            if ROOT_DIR in target.parents and target.is_file():
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg" if target.suffix.lower() == ".jpg" else "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_error(404)
            return

        return super().do_GET()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        if self.path == "/local/reorder":
            order = payload.get("order", [])
            with GIT_LOCK:
                for idx, item in enumerate(order):
                    folder = ROOT / item.get("status", "pending")
                    old_id = item.get("id", "")
                    if not old_id:
                        continue
                    clean_name = re.sub(r"^\d{3}_", "", old_id)
                    new_id = f"{idx+1:03d}_{clean_name}"
                    if old_id == new_id:
                        continue
                    old_p = folder / old_id
                    new_p = folder / new_id
                    if old_p.exists():
                        old_p.rename(new_p)
                    if old_id.endswith(".jpg"):
                        old_t = folder / (old_id[:-4] + ".txt")
                        new_t = folder / (new_id[:-4] + ".txt")
                        if old_t.exists():
                            old_t.rename(new_t)
                _git_sync("Reorder grid posts")
            return self._json({"ok": True})
        if self.path == "/local/prompt":
            (ROOT_DIR / "style_prompt.txt").write_text(data.get("prompt", ""), encoding="utf-8")
            git_sync("Update style_prompt.txt from IG Studio")
            return self._send_json(200, {"ok": True})

        if self.path == "/local/caption":
            rel = data["relPath"]
            target = ROOT_DIR / rel
            txt = (target / "caption.txt") if target.is_dir() else target.with_suffix(".txt")
            txt.write_text(data.get("caption", ""), encoding="utf-8")
            git_sync(f"Update caption for {target.name}")
            return self._send_json(200, {"ok": True})

        if self.path == "/local/approve":
            rel = data["relPath"]
            src = ROOT_DIR / rel
            approved_dir = ROOT_DIR / "approved"
            approved_dir.mkdir(exist_ok=True)
            if src.is_file():
                src.rename(approved_dir / src.name)
                txt = src.with_suffix(".txt")
                if txt.exists():
                    txt.unlink()
                (approved_dir / f"{src.stem}.txt").write_text(data.get("caption", ""), encoding="utf-8")
            elif src.is_dir():
                dest = approved_dir / src.name
                src.rename(dest)
                (dest / "caption.txt").write_text(data.get("caption", ""), encoding="utf-8")
            git_sync(f"Approve {src.name}")
            return self._send_json(200, {"ok": True})

        if self.path == "/local/hold":
            rel = str(data.get("relPath") or "").lstrip("/")
            src = ROOT_DIR / rel
            if not src.exists() and rel:
                src = ROOT_DIR / "pending" / Path(rel).name
            if not src.exists():
                return self._send_json(404, {"ok": False, "error": f"Not found: {rel}"})
            pool_dir = ROOT_DIR / "carousel_pool"
            pool_dir.mkdir(parents=True, exist_ok=True)
            target_img = src if src.is_file() else next(sorted(src.glob("*.jpg")), None)
            if not target_img or not target_img.exists():
                return self._send_json(400, {"ok": False, "error": "No image found"})
            dest_name = f"{src.stem}_{target_img.name}" if src.is_dir() else src.name
            shutil.copy2(target_img, pool_dir / dest_name)
            cap_file = (src / "caption.txt") if src.is_dir() else src.with_suffix(".txt")
            cap = cap_file.read_text("utf-8").strip() if cap_file.exists() else ""
            (pool_dir / f"{Path(dest_name).stem}.json").write_text(
                json.dumps({"dt": datetime.now().isoformat(), "filename": dest_name, "meta": {"format": "CAROUSEL", "caption": cap}}),
                encoding="utf-8",
            )
            if src.is_dir():
                shutil.rmtree(src)
            else:
                src.unlink(missing_ok=True)
                src.with_suffix(".txt").unlink(missing_ok=True)
            git_sync(f"Hold {dest_name} for carousel")
            return self._send_json(200, {"ok": True, "held": dest_name})

        if self.path == "/local/assemble-carousel":
            ids = data.get("ids", [])
            pool_dir = ROOT_DIR / "carousel_pool"
            pend_dir = ROOT_DIR / "pending"
            pend_dir.mkdir(parents=True, exist_ok=True)
            chosen = [pool_dir / f"{i}.json" for i in ids if (pool_dir / f"{i}.json").exists()]
            if len(chosen) >= 2:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                folder = pend_dir / f"{stamp}_CAROUSEL"
                folder.mkdir(parents=True, exist_ok=True)
                first_cap = ""
                for idx, jf in enumerate(chosen, start=1):
                    info = json.loads(jf.read_text("utf-8"))
                    if idx == 1:
                        first_cap = info.get("meta", {}).get("caption", "")
                    fn = info.get("filename", "")
                    if (pool_dir / fn).exists():
                        shutil.move(str(pool_dir / fn), str(folder / f"{idx:02d}.jpg"))
                    jf.unlink(missing_ok=True)
                (folder / "caption.txt").write_text(first_cap, encoding="utf-8")
                git_sync(f"Assemble carousel {folder.name}")
            return self._send_json(200, {"ok": True})

                if self.path == "/local/reorder":
            order = payload.get("order", [])
            with GIT_LOCK:
                for idx, item in enumerate(order):
                    folder = ROOT / item.get("status", "pending")
                    old_id = item.get("id", "")
                    if not old_id:
                        continue
                    clean_name = re.sub(r"^\d{3}_", "", old_id)
                    new_id = f"{idx+1:03d}_{clean_name}"
                    if old_id == new_id:
                        continue
                    old_p = folder / old_id
                    new_p = folder / new_id
                    if old_p.exists():
                        old_p.rename(new_p)
                    if old_id.endswith(".jpg"):
                        old_t = folder / (old_id[:-4] + ".txt")
                        new_t = folder / (new_id[:-4] + ".txt")
                        if old_t.exists():
                            old_t.rename(new_t)
                _git_sync("Reorder grid posts")
            return self._json({"ok": True})

        if self.path == "/local/reorder":
            order = payload.get("order", [])
            with GIT_LOCK:
                for idx, item in enumerate(order):
                    folder = ROOT / item.get("status", "pending")
                    old_id = item.get("id", "")
                    if not old_id:
                        continue
                    clean_name = re.sub(r"^\d{3}_", "", old_id)
                    new_id = f"{idx+1:03d}_{clean_name}"
                    if old_id == new_id:
                        continue
                    old_p = folder / old_id
                    new_p = folder / new_id
                    if old_p.exists():
                        old_p.rename(new_p)
                    if old_id.endswith(".jpg"):
                        old_t = folder / (old_id[:-4] + ".txt")
                        new_t = folder / (new_id[:-4] + ".txt")
                        if old_t.exists():
                            old_t.rename(new_t)
                _git_sync("Reorder grid posts")
            return self._json({"ok": True})
        if self.path == "/local/reject":
            rel = data["relPath"]
            src = ROOT_DIR / rel
            if src.is_file():
                src.unlink(missing_ok=True)
                src.with_suffix(".txt").unlink(missing_ok=True)
            elif src.is_dir():
                for child in src.iterdir():
                    child.unlink(missing_ok=True)
                src.rmdir()
            git_sync(f"Reject {src.name}")
            return self._send_json(200, {"ok": True})

        self.send_error(404)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), StudioHandler)
    print(f"IG Studio running on http://0.0.0.0:{PORT}")
    server.serve_forever()
