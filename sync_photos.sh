#!/bin/zsh
set -euo pipefail

REPO_DIR="$HOME/ig-studio"
STATE_DIR="$HOME/.ig-studio-state"
SEEN_FILE="$STATE_DIR/exported_ids.txt"
mkdir -p "$STATE_DIR" "$REPO_DIR/incoming"
touch "$SEEN_FILE"

cd "$REPO_DIR"
git pull --rebase --autostash

UUIDS=$(python3 "$REPO_DIR/scripts/find_photos.py")

if [ -z "$UUIDS" ]; then
  echo "No new photos found from 2024-08-24 onwards."
  exit 0
fi

echo "Exporting $(echo "$UUIDS" | wc -l | tr -d " ") into incoming/..."
osascript - "$UUIDS" << 'APPLESCRIPT'
on run argv
  set exportFolder to POSIX file "/Users/dalmond/ig-studio/incoming"
  set seenFile to "/Users/dalmond/.ig-studio-state/exported_ids.txt"
  set uuidList to paragraphs of (item 1 of argv)
  with timeout of 600 seconds
    tell application "Photos"
      repeat with u in uuidList
        if u is not "" then
          try
            export {media item id u} to exportFolder without using originals
            do shell script "echo " & quoted form of u & " >> " & quoted form of seenFile
          end try
        end if
      end repeat
    end tell
  end timeout
end run
APPLESCRIPT

git add incoming/
if ! git diff --cached --quiet; then
  git commit -m "Sync new Apple Photos to incoming/"
  git push
  echo "Synced and pushed new photos to GitHub."
else
  echo "No new photos to sync."
fi
