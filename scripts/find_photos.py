def _norm_ids(raw_lines):
    out = set()
    for line in raw_lines:
        s = line.strip()
        if s:
            out.add(s)
            out.add(s.split("/")[0])
    return out

import datetime, pathlib, shutil, sqlite3, tempfile

seen = _norm_ids((pathlib.Path.home() / ".ig-studio-state/exported_ids.txt").read_text().splitlines())
db = pathlib.Path.home() / "Pictures/Photos Library.photoslibrary/database/Photos.sqlite"
tmp = pathlib.Path(tempfile.gettempdir()) / "photos_ro.sqlite"
shutil.copy2(db, tmp)
for ext in ("-wal", "-shm"):
    s = pathlib.Path(db.as_posix() + ext)
    if s.exists(): shutil.copy2(s, pathlib.Path(tmp.as_posix() + ext))

conn = sqlite3.connect(tmp)
cols = [r1l[1] for r1l in conn.execute("PRAGMA table_info(ZASSET)").fetchall()]
cutoff = (datetime.datetime(2024, 8, 24, 0, 0, 0, tzinfo=datetime.timezone.utc) - datetime.datetime(2001, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)).total_seconds()
where = ["ZKIND = 0", "ZTRASHEDSTATE = 0", "ZHIDDEN = 0", f"ZDATECREATED >= {cutoff}"]
if "ZISDETECTEDSCREENSHOT" in cols: where.append("ZISDETECTEDSCREENSHOT = 0")
if "ZKINDSUBTYPE" in cols: where.append("ZKINDSUBTYPE != 10")
q = "SELECT ZUUID, ZFILENAME FROM ZASSET WHERE " + " AND ".join(where) + " ORDER BY ZDATECREATED ASC"
picked = []
for uuid, fname in conn.execute(q):
    if uuid in seen or not uuid: continue
    fn = (fname or "").lower()
    if fn.endswith(".png") or "screenshot" in fn: continue
    picked.append(f"{uuid}/L0/001")
    if len(picked) >= 15: break
print("\n".join(picked))
