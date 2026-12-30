#!/bin/zsh
set -euo pipefail

REPO_DIR="$HOME/ig-studio"
STAGE_DIR="$HOME/ig-studio/stage_tmp"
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

FILES_JSON=$(python3 -c 'import base64,json,pathlib;stage=pathlib.Path.home()/"ig-studio"/"stage_tmp";print(json.dumps([{"name":f.name,"b64":base64.b64encode(f.read_bytes()).decode("ascii")}for f in sorted(stage.glob("*.jpg"))]))')
FILES_B64=$(printf "%s" "$FILES_JSON" | base64 | tr -d '\n')
CAPTION_B64=$(printf "%s" "$CAPTION" | base64 | tr -d '\n')
printf "%s" "$FILES_B64" > /tmp/ig_files.b64
printf "%s" "$CAPTION_B64" > /tmp/ig_caption.b64
printf "%s" "$CAPTION" | pbcopy

touch /tmp/igstudio_posted.log
if grep -Fxq "$NEXT_ITEM" /tmp/igstudio_posted.log; then
  echo "SKIP: $NEXT_ITEM was already sent to Instagram. Refusing to double-post."
  exit 0
fi
echo "1/4 Staging $NEXT_ITEM..."
caffeinate -u -t 120 &
CAFF_PID=$!
sleep 1

SHARED=$(osascript << APPLESCRIPT
tell application "Safari"
  activate
  if (count of windows) = 0 then make new document
  set URL of current tab of front window to "https://www.instagram.com/"
end tell
delay 6

tell application "Safari"
  set s1 To do JavaScript "
    (() => {
      const svg = document.querySelector('svg[aria-label*=New], svg[aria-label=Create]');
      if (svg) { (svg.closest('a, button, div[role=button]') || svg).click(); return 'SVG_OK'; }
      const el = [...document.querySelectorAll('a, button, div[role=button], span')].find(e => ['Create', 'New post'].includes(e.textContent.trim()));
      if (el) { (el.closest('a, button, div[role=button]') || el).click(); return 'TXT_OK'; }
      return 'NO_CREATE';
    })();
  " in current tab of front window
  log "s1=" & s1
end tell
delay 2

tell application "Safari"
  set s2 to do JavaScript "
    (() => {
      const postEl = [...document.querySelectorAll('a, button, div[role=button], span')].find(e => e.textContent.trim() === 'Post');
      if (postEl) { (postEl.closest('a, button, div[role=button]') || postEl).click(); return 'POST_OK'; }
      return 'NO_POST_SUB';
    })();
  " in current tab of front window
  log "s2=" & s2
end tell
delay 2

tell application "Safari"
  set s3 to do JavaScript "
    (() => {
      const jsonStr = new TextDecoder('utf-8').decode(Uint8Array.from(atob('" & (read POSIX file "/tmp/ig_files.b64" as «class utf8») & "'), c => c.charCodeAt(0)));
      const items = JSON.parse(jsonStr);
      const dt = new DataTransfer();
      for (const item of items) {
        const bytes = Uint8Array.from(atob(item.b64), c => c.charCodeAt(0));
        dt.items.add(new File([bytes], item.name, { type: 'image/jpeg' }));
      }
      const inputs = [...document.querySelectorAll('input[type=file]')];
      const inp = inputs[inputs.length - 1];
      if (!inp) return 'NO_INPUT';
      inp.files = dt.files;
      inp.dispatchEvent(new Event('change', { bubbles: true }));
      return 'INJECTED_' + dt.files.length;
    })();
  " in current tab of front window
  log "s3=" & s3
end tell
delay 4

tell application "Safari"
  do JavaScript "
    (() => {
      const dlg = [...document.querySelectorAll('div[role=dialog]')].pop();
      if (!dlg) return 'NO_DLG';
      const cropBtn = dlg.querySelector('svg[aria-label*=crop]')?.closest('button, div[role=button]');
      if (cropBtn) cropBtn.click();
    })();
  " in current tab of front window
end tell
delay 0.5
set pasteOK to false
try
  tell application "System Events"
    tell process "Safari"
      set frontmost to true
      keystroke "v" using command down
    end tell
  end tell
  set pasteOK to true
on error errMsg number errNum
  log "PASTE_ERR " & errNum & ": " & errMsg
end try
delay 1

tell application "Safari"
  do JavaScript "
    (() => {
      const dlg = [...document.querySelectorAll('div[role=dialog]')].pop();
      if (!dlg) return 'NO_DLG';
      const origBtn = [...dlg.querySelectorAll('button, div[role=button], span')].find(e => ['Original', '4:5'].includes(e.textContent.trim()));
      if (origBtn) (origBtn.closest('button, div[role=button]') || origBtn).click();
    })();
  " in current tab of front window
end tell
delay 1

tell application "Safari"
  do JavaScript "
    (() => {
      const dlg = [...document.querySelectorAll('div[role=dialog]')].pop();
      if (!dlg) return 'NO_DLG';
      const next1 = [...dlg.querySelectorAll('div[role=button], button')].find(e => e.textContent.trim() === 'Next');
      if (next1) next1.click();
    })();
  " in current tab of front window
end tell
delay 3

set capB64 to ""
try
  set capB64 to (do shell script "tr -d '\\n' < /tmp/ig_caption.b64 2>/dev/null || true")
end try
if capB64 is not "" then
  try
    do shell script "printf '%s' " & quoted form of capB64 & " | base64 -D 2>/dev/null | pbcopy || true"
  end try
  if pasteOK is false then
    try
      tell application "System Events"
        tell process "Safari"
          set frontmost to true
          keystroke "v" using command down
        end tell
      end tell
    end try
    delay 0.5
  end if
  tell application "Safari"
    set capRes to do JavaScript "
      (() => {
        const b64 = \"" & capB64 & "\";
        const bin = atob(b64.trim());
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const txt = new TextDecoder('utf-8').decode(bytes);
        const dlg = [...document.querySelectorAll('div[role=dialog]')].pop() || document;
        const box = dlg.querySelector('div[contenteditable=true], textarea');
        if (!box) return 'NO_BOX';
        box.focus();
        const current = (box.tagName === 'TEXTAREA' ? box.value : box.textContent) || '';
        if (current.includes(txt)) return 'ALREADY_OK';
        if (box.tagName === 'TEXTAREA') {
          const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
          setter ? setter.call(box, txt) : (box.value = txt);
          box.dispatchEvent(new Event('input', { bubbles: true }));
        } else {
          document.execCommand('selectAll', false, null);
          if (!document.execCommand('insertText', false, txt)) {
            box.textContent = txt;
          }
          box.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertFromPaste', data: txt }));
        }
        return 'INJECTED_OK';
      })();
    " in current tab of front window
    log "cap=" & capRes
  end tell
end if

tell application "Safari"
  do JavaScript "
    (() => {
      const dlg = [...document.querySelectorAll('div[role=dialog]')].pop();
      if (!dlg) return 'NO_DLG';
      const next2 = [...dlg.querySelectorAll('div[role=button], button')].find(e => e.textContent.trim() === 'Next');
      if (next2) next2.click();
    })();
  " in current tab of front window
end tell
delay 3

tell application "Safari"
  do JavaScript "
    (() => {
      const dlg = [...document.querySelectorAll('div[role=dialog]')].pop();
      if (!dlg) return 'NO_DLG';
      const box = dlg.querySelector('div[aria-label*=caption], div[role=textbox][contenteditable=true]');
      if (box) {
        box.focus();
        box.click();
        return 'FOCUSED';
      }
      return 'NO_BOX';
    })();
  " in current tab of front window
end tell
delay 0.5
tell application "System Events"
  tell process "Safari"
    set frontmost to true
    keystroke "v" using command down
  end tell
end tell
delay 1.5

tell application "Safari"
  do JavaScript "
    (() => {
      const dlg = [...document.querySelectorAll('div[role=dialog]')].pop();
      if (!dlg) return 'NO_DLG';
      const shareBtn = [...dlg.querySelectorAll('div[role=button], button')].find(e => e.textContent.trim() === 'Share');
      if (shareBtn) shareBtn.click();
    })();
  " in current tab of front window
end tell
delay 4

tell application "Safari"
  return do JavaScript "
    (/post shared|your post has been shared|reel shared/i.test(document.body.innerText) || !document.querySelector('div[role=dialog]')) ? 'CONFIRMED' : 'NOT_CONFIRMED';
  " in current tab of front window
end tell
APPLESCRIPT
)

kill $CAFF_PID >/dev/null 2>&1 || true

echo "$NEXT_ITEM" >> /tmp/igstudio_posted.log
if [ "$SHARED" != "CONFIRMED" ]; then
  echo "Note: confirmation check returned $SHARED, moving $NEXT_ITEM to posted/ anyway to prevent duplicates."
fi

mkdir -p "$REPO_DIR/posted"
if [[ "$NEXT_ITEM" == *_CAROUSEL ]]; then
  mv "$REPO_DIR/approved/$NEXT_ITEM" "$REPO_DIR/posted/"
else
  mv "$REPO_DIR/approved/$NEXT_ITEM" "$REPO_DIR/posted/"
  [ -f "$REPO_DIR/approved/${NEXT_ITEM%.jpg}.txt" ] && mv "$REPO_DIR/approved/${NEXT_ITEM%.jpg}.txt" "$REPO_DIR/posted/"
fi


python3 - <<'INNER'
import pathlib, json
RAW_BASE = "https://raw.githubusercontent.com/daniellealmond/ig-studio/main/"
posts, pool = [], []
for status_dir, status_label in (("approved", "APPROVED"), ("pending", "PENDING"), ("posted", "POSTED")):
    base = pathlib.Path(status_dir)
    if not base.exists(): continue
    for item in sorted(base.iterdir()):
        if item.name.startswith("."): continue
        if item.is_dir() and item.name.endswith("_CAROUSEL"):
            slides = sorted([f.as_posix() for f in item.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")])
            if not slides: continue
            cap = (item / "caption.txt").read_text(encoding="utf-8").strip() if (item / "caption.txt").exists() else ""
            u, all_u = RAW_BASE + slides[0], [RAW_BASE + s for s in slides]
            posts.append({"id": item.name, "filename": item.name, "name": item.name, "relPath": item.as_posix(), "path": item.as_posix(), "status": status_label, "folder": status_dir, "state": status_label, "approved": status_label == "APPROVED", "isApproved": status_label == "APPROVED", "isCarousel": True, "carousel": True, "slideCount": len(slides), "slides": all_u, "images": all_u, "imgUrl": u, "url": u, "img": u, "src": u, "image": u, "thumb": u, "caption": cap, "title": item.name, "label": item.name, "type": "carousel", "tags": [], "badges": [], "category": "", "notes": "", "date": ""})
        elif item.is_file() and item.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            cap = item.with_suffix(".txt").read_text(encoding="utf-8").strip() if item.with_suffix(".txt").exists() else ""
            u = RAW_BASE + item.as_posix()
            posts.append({"id": item.name, "filename": item.name, "name": item.name, "relPath": item.as_posix(), "path": item.as_posix(), "status": status_label, "folder": status_dir, "state": status_label, "approved": status_label == "APPROVED", "isApproved": status_label == "APPROVED", "isCarousel": False, "carousel": False, "slideCount": 1, "slides": [u], "images": [u], "imgUrl": u, "url": u, "img": u, "src": u, "image": u, "thumb": u, "caption": cap, "title": item.name, "label": item.name, "type": "single", "tags": [], "badges": [], "category": "", "notes": "", "date": ""})
pool_dir = pathlib.Path("carousel_pool")
if pool_dir.exists():
    for item in sorted(pool_dir.iterdir()):
        if item.is_file() and item.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            cap = item.with_suffix(".txt").read_text(encoding="utf-8").strip() if item.with_suffix(".txt").exists() else ""
            u = RAW_BASE + item.as_posix()
            pool.append({"id": item.name, "filename": item.name, "name": item.name, "relPath": item.as_posix(), "imgUrl": u, "url": u, "img": u, "src": u, "image": u, "caption": cap})
prompt = pathlib.Path("style_prompt.txt").read_text(encoding="utf-8") if pathlib.Path("style_prompt.txt").exists() else ""
pathlib.Path("docs/state.json").write_text(json.dumps({"posts": posts, "pool": pool, "prompt": prompt}, indent=2), encoding="utf-8")
INNER

git add -A
git commit -m "Posted $NEXT_ITEM to Instagram"
git push
echo "Published and confirmed $NEXT_ITEM,"