import os
import urllib.request
import urllib.error
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
PORT = int(os.environ.get("PORT", 8766))
ENV_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()


class StudioHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DOCS_DIR), **kwargs)

    def _proxy_github(self):
        gh_path = self.path[len("/api/"):]
        target_url = f"https://api.github.com/{gh_path}"
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len) if content_len > 0 else None

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "IG-Studio-Proxy",
        }
        client_auth = (self.headers.get("Authorization") or "").strip()
        if client_auth and not client_auth.endswith("undefined") and len(client_auth) > 15:
            headers["Authorization"] = client_auth
        elif ENV_TOKEN:
            headers["Authorization"] = f"Bearer {ENV_TOKEN}"

        if body:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(target_url, data=body, headers=headers, method=self.command)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_bytes = resp.read()
                self.send_response(resp.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(resp_bytes)
        except urllib.error.HTTPError as e:
            err_bytes = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(err_bytes)
        except Exception as e:
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"message": "{str(e)}"}}'.encode("utf-8"))

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._proxy_github()
        return super().do_GET()

    def do_PUT(self):
        if self.path.startswith("/api/"):
            return self._proxy_github()
        self.send_error(405)

    def do_DELETE(self):
        if self.path.startswith("/api/"):
            return self._proxy_github()
        self.send_error(405)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), StudioHandler)
    print(f"IG Studio running on http://0.0.0.0:{PORT}")
    server.serve_forever()
