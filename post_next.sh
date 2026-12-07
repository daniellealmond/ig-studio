#!/bin/zsh
set -euo pipefail

REPO_DIR="$HOME/ig-studio"
STAGE_DIR="$HOME/.ig-studio-state/stage"
mkdir -p "$STAGE_DIR"

cd "$REPO_DIR"
git pull --rebase --autostash

NEXT_ITEM=$(ls -1 "$REPO_DIR/approved" | grep -E '\.(jpg)$|_CAROUSEL$' | head -n 1 || true)
if [ -z "$NEXT_ITEM" ]; then
  echo "No approved posts waiting in approved/."
  exit 0
fi

rm -rf "$STAGE_DIR" && mkdir -p "$STAGE_DIR"
CAPTION=""
if [[ "$NEXT_ITEM" == *_CAROUSEL ]]; then
  cp "$REPO_DIR/approved/$NEXT_ITEM"/*.jpg "$STAGE_DIR/"
  [ -f "$REPO_DIR/approved/$NEXT_ITEM/caption.txt" ] && CAPTION=$(cat "$REPO_DIR/approved/$NEXT_ITEM/caption.txt")
else
  cp "$REPO_DIR/approved/$NEXT_ITEM" "$STAGE_DIR/"
  TXT_FILE="$REPO_DIR/approved/${NEXT_ITEM%.jpg}.txt"
  [ -f "$TXT_FILE" ] && CAPTION=$(cat "$TXT_FILE")
fi

echo "1/6 Staging $NEXT_ITEM..."
caffeinate -u -t 120 &
CAFF_PID=$!
sleep 1

RESULT=$(osascript << APPLESCRIPT
tell application "Safari"
  activate
  if (count of windows) = 0 then make new document
  set URL of current tab of front window to "https://www.instagram.com/"
end tell
delay 6

tell application "Safari"
  do JavaScript "
    (() => {
      const svg = document.querySelector('svg[aria-label=\"New post\"], svg[aria-label=\"Create\"]');
      if (svg) { (svg.closest('a, button, div[role=\"button\"]') || svg).click(); return 'clicked-svg'; }
      const el = [...document.querySelectorAll('a, button, div[role=\"button\"], span')].find(e => ['Create', 'New post'].includes(e.textContent.trim()));
      if (el) { (el.closest('a, button, div[role=\"button\"]') || el).click(); return 'clicked-text'; }
      return 'not-found';
    })();
  " in current tab of front window
end tell
delay 2

tell application "Safari"
  do JavaScript "
    (() => {
      const postEl = [...document.querySelectorAll('a, button, div[role=\"button\"], span')].find(e => e.textContent.trim() === 'Post');
      if (postEl) (postEl.closest('a, button, div[role=\"button\"]') || postEl).click();
    })();
  " in current tab of front window
end tell
delay 2

tell application "Safari"
  do JavaScript "
    (() => {
      const selBtn = [...document.querySelectorAll('button, div[role=\"button\"]')].find(e => e.textContent.includes('Select from computer'));
      if (selBtn) selBtn.click();
    })();
  " in current tab of front window
end tell
delay 2

tell application "System Events"
  keystroke "g" using {command down, shift down}
  delay 1
  keystroke "$STAGE_DIR"
  keystroke return
  delay 1
  keystroke "a" using {command down}
  delay 1
  keystroke return
end tell
delay 4

tell application "Safari"
  do JavaScript "
    (() => {
      const cropBtn = document.querySelector('svg[aria-label=\"Select crop\"]')?.closest('button, div[role=\"button\"]');
      if (cropBtn) cropBtn.click();
    })();
  " in current tab of front window
end tell
delay 1

tell application "Safari"
  do JavaScript "
    (() => {
      const origBtn = [...document.querySelectorAll('button, div[role=\"button\"], span')].find(e => ['Original', '4:5'].includes(e.textContent.trim()));
      if (origBtn) (origBtn.closest('button, div[role=\"button\"]') || origBtn).click();
    })();
  " in current tab of front window
end tell
delay 1

tell application "Safari"
  do JavaScript "
    (() => {
      const next1 = [...document.querySelectorAll('div[role=\"button\"], button')].find(e => e.textContent.trim() === 'Next');
      if (next1) next1.click();
    })();
  " in current tab of front window
end tell
delay 3

tell application "Safari"
  do JavaScript "
    (() => {
      const next2 = [...document.querySelectorAll('div[role=\"button\"], button')].find(e => e.textContent.trim() === 'Next');
      if (next2) next2.click();
    })();
  " in current tab of front window
end tell
delay 3
APPLESCRIPT
)

printf "%s" "$CAPTION" | pbcopy
SHARED=$(osascript << APPLESCRIPT
tell application "Safari"
  do JavaScript "
    (() => {
      const box = document.querySelector('div[aria-label=\"Write a caption...\"], div[role=\"textbox\"][contenteditable=\"true\"]');
      if (box) { box.focus(); box.click(); }
    })();
  " in current tab of front window
end tell
delay 1
tell application "System Events"
  keystroke "v" using {command down}
end tell
delay 2
tell application "Safari"
  do JavaScript "
    (() => {
      const shareBtn = [...document.querySelectorAll('div[role=\"button\"], button')].find(e => e.textContent.trim() === 'Share');
      if (shareBtn) shareBtn.click();
    })();
  " in current tab of front window
end tell
delay 10
tell application "Safari"
  return do JavaScript "
    document.body.innerText.includes('Post shared') || document.body.innerText.includes('Your post has been shared') ? 'CONFIRMED' : 'NOT_CONFIRMED';
  " in current tab of front window
end tell
APPLESCRIPT
)

kill $CAFF_PID >/dev/null 2>&1 || true

if [ "$SHARED" != "CONFIRMED" ]; then
  echo "Upload did not reach confirmation screen ($SHARED). Leaving $NEXT_ITEM safely in approved/."
  exit 1
fi

mkdir -p "$REPO_DIR/posted"
if [[ "$NEXT_ITEM" == *_CAROUSEL ]]; then
  mv "$REPO_DIR/approved/$NEXT_ITEM" "$REPO_DIR/posted/"
else
  mv "$REPO_DIR/approved/$NEXT_ITEM" "$REPO_DIR/posted/"
  [ -f "$REPO_DIR/approved/${NEXT_ITEM%.jpg}.txt" ] && mv "$REPO_DIR/approved/${NEXT_ITEM%.jpg}.txt" "$REPO_DIR/posted/"
fi

git add -A
git commit -m "Posted $NEXT_ITEM to Instagram"
git push
echo "Published and confirmed $NEXT_ITEM!"
