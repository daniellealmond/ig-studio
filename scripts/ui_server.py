import pathlib
from datetime import datetime
import shutil
import base64
import json
import os
import subprocess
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
    mem = pathlib.Path("editorial_memory.txt") if "pathlib" in globals() else __import__("pathlib").Path("editorial_memory.txt")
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
            subprocess.run(["git", "pull", "--rebase"], cwd=ROOT_DIR, check=False)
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
            return self._send_json(200, {"posts": posts, "prompt": prompt_text})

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
