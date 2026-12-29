#!/bin/zsh
set -euo pipefail
REPO_DIR="$HOME/ig-studio"
cd "$REPO_DIR"
git pull --rebase --autostash >/dev/null 2>&1 || true

SHOULD_RUN=$(python3 - <<'PY'
import json, pathlib, datetime
cfg_path = pathlib.Path("docs/queue_config.json")
if not cfg_path.exists():
    print("NO"); raise SystemExit
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
now = datetime.datetime.now()
today_str = now.date().isoformat()

if cfg.get("lastPostedDate") != today_str:
    cfg["lastPostedDate"] = today_str
    cfg["postedToday"] = 0
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

posted_today = int(cfg.get("postedToday", 0))
per_day = max(1, int(cfg.get("postsPerDay", 2)))

if cfg.get("postNow"):
    print("NOW"); raise SystemExit

if not cfg.get("active"):
    print("NO"); raise SystemExit

if posted_today >= per_day:
    print("NO"); raise SystemExit

start = float(cfg.get("startHour", 9))
end = float(cfg.get("endHour", 21))
now_hr = now.hour + now.minute / 60.0
if not (start <= now_hr < end):
    print("NO"); raise SystemExit

interval_hrs = (end - start) / per_day
last_str = cfg.get("lastPostedAt") or ""
if last_str:
    last_dt = datetime.datetime.fromisoformat(last_str)
    if (now - last_dt).total_seconds() < interval_hrs * 3600 - 60:
        print("NO"); raise SystemExit

print("YES")
PY
)

if [ "$SHOULD_RUN" = "YES" ] || [ "$SHOULD_RUN" = "NOW" ]; then
  if "$REPO_DIR/post_next.sh"; then
    python3 - <<'PY'
import json, pathlib, datetime
cfg_path = pathlib.Path("docs/queue_config.json")
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
now = datetime.datetime.now()
today_str = now.date().isoformat()
if cfg.get("lastPostedDate") != today_str:
    cfg["postedToday"] = 0
cfg["postNow"] = False
cfg["lastPostedAt"] = now.isoformat()
cfg["lastPostedDate"] = today_str
cfg["postedToday"] = int(cfg.get("postedToday", 0)) + 1
cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
PY
    git add docs/queue_config.json && git commit -m "Record completed queue post" && git push >/dev/null 2>&1 || true
  else
    TOPIC="$(cat "$HOME/.igstudio_ntfy" 2>/dev/null || true)"
    if [ -n "$TOPIC" ]; then
      curl -fsS -d "IG Studio: post_next.sh failed — check /tmp/igstudio_queue.err" "https://ntfy.sh/$TOPIC" >/dev/null 2>&1 || true
    fi
  fi
fi
