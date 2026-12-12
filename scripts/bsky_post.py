#!/usr/bin/env python3
"""Single-file Bluesky poster: PostPlan + Settings tabs, Mega via rclone, posting on the emulator.

Per post:  claim a PostPlan row (Status = claimed|user|token, written BEFORE downloading) ->
           rclone download from Mega to a temp file -> push to emulator -> Bluesky composer ->
           Post -> Status = posted -> move the file on Mega to the done folder -> delete temp files.

PostPlan tab : File Name | Caption | Hashtags | Status        (Status blank = available)
Settings tab : Setting | Value | Notes   (images_percent, videos_percent, posts_per_account)
               created with defaults if missing.

Usage:  bsky_post.py <out_dir>
Env:    BSKY_USER, GSHEET_SA_JSON, MAX_VIDEOS (max posts; 0 = Settings posts_per_account),
        RETRY_FAILED, RCLONE_REMOTE (mega), MEGA_POST_DIR (postmedia), MEGA_DONE_DIR (postmedia_posted),
        RUN_TOKEN, SHEET_ID (only if you do not have sheets.py next to this file)
Extra commands:  bsky_post.py --settings   |   bsky_post.py --counts
"""
import json, os, posixpath, random, re, subprocess, sys, time, glob
import xml.etree.ElementTree as ET
import gspread

# ---------------------------------------------------------------- config
PKG = "xyz.blueskyweb.app"
OUT = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "screenshots"
USER = os.environ.get("BSKY_USER", "")
MAX_POSTS = int(os.environ.get("MAX_VIDEOS", "0") or 0)
RETRY_FAILED = os.environ.get("RETRY_FAILED", "false") == "true"
REMOTE = os.environ.get("RCLONE_REMOTE", "mega")
SRC_DIR = os.environ.get("MEGA_POST_DIR", "postmedia")
DONE_DIR = os.environ.get("MEGA_DONE_DIR", "postmedia_posted")
TOKEN = os.environ.get("RUN_TOKEN") or f"{os.environ.get('GITHUB_RUN_ID', 'local')}-{os.getpid()}"
POSTPLAN_TAB, SETTINGS_TAB = "PostPlan", "Settings"
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")
DEFAULT_SETTINGS = [
    ["images_percent", "30", "Share of posts that are images (only the ratio to videos_percent matters)"],
    ["videos_percent", "70", "Share of posts that are videos"],
    ["posts_per_account", "5", "Posts per account per run (the workflow input max_videos overrides this when not 0)"],
]
LIMIT = 300                       # Bluesky post text limit
MAX_BYTES = 95 * 1024 * 1024      # Bluesky video limit is 100 MB
IMG_MAX = 950 * 1000              # Bluesky image limit is ~1 MB
MAX_CONSECUTIVE_FAILS = 3
PHONE = {"video": "/sdcard/Movies/post.mp4", "image": "/sdcard/Pictures/post.jpg"}


def log(*a):
    print("[post]", *a, flush=True)


# ================================================================ Google Sheet: PostPlan + Settings
try:                                   # reuse your existing sheets.py if it is next to this file
    import sheets
    open_book = sheets.open_book
except Exception:
    def open_book():
        gc = gspread.service_account_from_dict(json.loads(os.environ["GSHEET_SA_JSON"]))
        return gc.open_by_key(os.environ["SHEET_ID"])


def canon(h):
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def retry(fn, *a, tries=6, **kw):
    for i in range(tries):
        try:
            return fn(*a, **kw)
        except gspread.exceptions.APIError:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1) + random.random() * 3)


def kind_of(name):
    n = (name or "").lower()
    return "image" if n.endswith(IMAGE_EXT) else "video" if n.endswith(VIDEO_EXT) else ""


def _to_int(v, default):
    try:
        return max(0, int(float(str(v).strip().rstrip("%"))))
    except (ValueError, TypeError):
        return default


def load_settings():
    book = open_book()
    try:
        ws = retry(book.worksheet, SETTINGS_TAB)
    except gspread.WorksheetNotFound:
        ws = retry(book.add_worksheet, SETTINGS_TAB, 20, 3)
        retry(ws.update, range_name="A1", values=[["Setting", "Value", "Notes"]] + DEFAULT_SETTINGS)
        log("created the Settings tab with default values")
    raw = {}
    for r in retry(ws.get_all_values)[1:]:
        if r and r[0].strip():
            raw[canon(r[0])] = r[1] if len(r) > 1 else ""
    return {"images_percent": _to_int(raw.get("images_percent"), 30),
            "videos_percent": _to_int(raw.get("videos_percent"), 70),
            "posts_per_account": _to_int(raw.get("posts_per_account"), 5)}


def plan_types(n, images_percent, videos_percent):
    """['image','video',...] of length n split by the percentages, shuffled"""
    total = images_percent + videos_percent
    if n <= 0 or total <= 0:
        return []
    n_img = round(n * images_percent / total)
    kinds = ["image"] * n_img + ["video"] * (n - n_img)
    random.shuffle(kinds)
    return kinds


def _read_plan():
    ws = retry(open_book().worksheet, POSTPLAN_TAB)
    vals = retry(ws.get_all_values)
    if not vals:
        sys.exit("PostPlan tab is empty")
    col = {}
    for i, h in enumerate(vals[0]):
        col.setdefault(canon(h), i + 1)
    missing = [c for c in ("file_name", "status") if c not in col]
    if missing:
        sys.exit(f"PostPlan tab is missing column(s): {missing} (found: {vals[0]})")
    return ws, vals, col


def _get(vals, i, c):
    if not c:
        return ""
    r = vals[i]
    return (r[c - 1] if c - 1 < len(r) else "").strip()


def is_open(status):
    s = canon(status)
    return s in ("", "pending", "new", "todo") or (RETRY_FAILED and s == "failed")


def claim(kind):
    """Write 'claimed|user|token' into Status of one open row of this kind, read it back to be sure no
    parallel job took the same row. Returns a dict or None."""
    mark = f"claimed|{USER}|{TOKEN}"
    for _ in range(8):
        ws, vals, col = _read_plan()
        cands = [i for i in range(1, len(vals))
                 if kind_of(_get(vals, i, col["file_name"])) == kind and is_open(_get(vals, i, col["status"]))]
        if not cands:
            return None
        i = random.choice(cands[:10])            # random among the first 10 so parallel jobs rarely collide
        row = i + 1
        if not is_open(retry(ws.cell, row, col["status"]).value or ""):
            continue                             # somebody took it in the meantime
        retry(ws.update_cell, row, col["status"], mark)
        time.sleep(3 + random.random() * 2)
        if (retry(ws.cell, row, col["status"]).value or "").strip() == mark:
            return {"row": row, "kind": kind, "file_name": _get(vals, i, col["file_name"]),
                    "caption": _get(vals, i, col.get("caption")), "hashtags": _get(vals, i, col.get("hashtags"))}
    return None


def set_status(row, status):
    ws, _, col = _read_plan()
    retry(ws.update_cell, row, col["status"], status)


def counts():
    _, vals, col = _read_plan()
    out = {"image": 0, "video": 0}
    for i in range(1, len(vals)):
        k = kind_of(_get(vals, i, col["file_name"]))
        if k and is_open(_get(vals, i, col["status"])):
            out[k] += 1
    return out


# ================================================================ adb / ui helpers
def adb(*args, timeout=60):
    return subprocess.run(["adb", *args], capture_output=True, text=True, timeout=timeout).stdout


def shot(name):
    with open(f"{OUT}/{name}.png", "wb") as f:
        f.write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)


def dump(save_as=None):
    for _ in range(3):
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml", timeout=40)
        x = adb("exec-out", "cat", "/sdcard/ui.xml", timeout=20)
        if "<hierarchy" in x:
            if save_as:
                open(f"{OUT}/{save_as}.xml", "w", encoding="utf-8").write(x)
            try:
                return ET.fromstring(x[x.index("<hierarchy"):])
            except ET.ParseError:
                pass
        time.sleep(1)
    return None


def snap(name):
    shot(name)
    return dump(name)


def find(root, pat, fields=("text", "content-desc", "resource-id")):
    if root is None:
        return []
    rx = re.compile(pat, re.I)
    return [n for n in root.iter("node") if any(rx.search(n.get(f) or "") for f in fields)]


def center(n):
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
    return (x1 + x2) // 2, (y1 + y2) // 2


def tap(n):
    x, y = center(n)
    adb("shell", "input", "tap", str(x), str(y))


def wait_for(pat, timeout=30, **kw):
    end = time.time() + timeout
    while time.time() < end:
        root = dump()
        hits = find(root, pat, **kw)
        if hits:
            return hits
        allow_permissions(root)
        time.sleep(1.5)
    return []


def allow_permissions(root):
    for n in find(root, r"permission_allow_(foreground_button|all_button)|^Allow$|^While using the app$"):
        tap(n)
        time.sleep(1)
        return True
    return False


def list_buttons(root):
    seen = []
    for n in (root.iter("node") if root is not None else []):
        d, t, i = n.get("content-desc"), n.get("text"), n.get("resource-id")
        if (d or t or i) and n.get("clickable") == "true":
            seen.append(f"desc={d!r} text={t!r} id={i!r}")
    log("clickable elements on screen:\n    " + "\n    ".join(seen[:40]))


# ================================================================ caption
def ascii_clean(s):
    s = (s or "").replace("\r", "").replace("@", "")
    return re.sub(r"[ \t]+", " ", s.encode("ascii", "ignore").decode()).strip()


def norm_tags(raw):
    out = []
    for t in re.split(r"[,\s]+", ascii_clean(raw)):
        t = "#" + re.sub(r"[^\w]", "", t.lstrip("#"))
        if len(t) > 1 and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return out


def build_caption(text, tags_raw):
    d = ascii_clean(text).replace("\n", " ")
    tags = norm_tags(tags_raw)
    join = lambda d, g: "\n\n".join(x for x in (d, " ".join(g)) if x)
    c = join(d, tags)
    if len(c) <= LIMIT:
        return c
    room = LIMIT - len(join("", tags)) - 2
    c = join(d[:room - 3].rstrip() + "...", tags) if room > 20 else join("", tags)
    while len(c) > LIMIT and tags:
        tags.pop()
        c = join("", tags)
    return c[:LIMIT]


def type_text(text):
    special = set("\\'\"`$&|;<>()*?~!#{}[]^%")
    for li, line in enumerate(text.split("\n")):
        if li:
            adb("shell", "input", "keyevent", "66")
        for i in range(0, len(line), 30):
            chunk = "".join("\\" + ch if ch in special else ch for ch in line[i:i + 30]).replace(" ", "%s")
            adb("shell", "input", "text", chunk)


# ================================================================ Mega (rclone) + media prep
def clear_media():
    for old in glob.glob("media/*"):
        try:
            os.remove(old)
        except OSError:
            pass


def mega_download(item):
    clear_media()
    name = item["file_name"].strip().strip("/")
    local = os.path.join("media", "src_" + posixpath.basename(name))
    r = subprocess.run(["rclone", "copyto", f"{REMOTE}:{SRC_DIR}/{name}", local, "--retries", "5"],
                       capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or not os.path.exists(local):
        raise RuntimeError("rclone download failed: " + (r.stderr or r.stdout)[-300:])
    log(f"downloaded from Mega: {name} ({os.path.getsize(local) / 1e6:.1f} MB)")
    return local


def ffmpeg(args, timeout):
    return subprocess.run(["ffmpeg", "-y", *args], capture_output=True, timeout=timeout)


def prep_video(src):
    out = "media/post.mp4"
    if src.lower().endswith(".mp4") and os.path.getsize(src) <= MAX_BYTES:
        os.replace(src, out)
        return out
    ffmpeg(["-i", src, "-vf", "scale=-2:720", "-c:v", "libx264", "-crf", "30",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out], 900)
    if os.path.exists(out) and os.path.getsize(out) < MAX_BYTES:
        return out
    raise RuntimeError("video could not be converted to an mp4 under 100 MB")


def prep_image(src):
    out = "media/post.jpg"
    for q in (3, 6, 10, 15, 22):        # lower number = better quality; stop at the first that fits
        ffmpeg(["-i", src, "-vf", "scale='min(2048,iw)':-2", "-frames:v", "1", "-q:v", str(q), out], 120)
        if os.path.exists(out) and os.path.getsize(out) <= IMG_MAX:
            return out
    raise RuntimeError("image still larger than ~1 MB after compression")


def mega_move_done(item):
    name = item["file_name"].strip().strip("/")
    r = subprocess.run(["rclone", "moveto", f"{REMOTE}:{SRC_DIR}/{name}", f"{REMOTE}:{DONE_DIR}/{name}",
                        "--retries", "5"], capture_output=True, text=True, timeout=300)
    if r.returncode == 0:
        log(f"moved on Mega: {SRC_DIR}/{name} -> {DONE_DIR}/{name}")
    else:
        log("WARNING: could not move file on Mega (status is already 'posted'):", (r.stderr or r.stdout)[-200:])


def push_media(path, kind):
    adb("shell", "rm", "-rf", "/sdcard/Movies/*", "/sdcard/Pictures/*", "/sdcard/DCIM/*", "/sdcard/Download/*.mp4")
    dst = PHONE[kind]
    adb("shell", "mkdir", "-p", posixpath.dirname(dst))
    adb("push", path, dst, timeout=300)
    adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", f"file://{dst}")
    time.sleep(4)


def cleanup():
    clear_media()
    for dst in PHONE.values():
        adb("shell", "rm", "-f", dst)
        adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", f"file://{dst}")


# ================================================================ the actual post
def composer_nodes(root):
    """Only nodes INSIDE the composer (descendants of composePostView); the feed stays in the tree behind it."""
    if root is None:
        return []
    comp = next((n for n in root.iter("node") if "composePostView" in (n.get("resource-id") or "")), None)
    if comp is None:
        return []
    return [n for n in comp.iter("node") if n is not comp]


def comp_find(root, pat, fields=("text", "content-desc", "resource-id"), skip_edit=True):
    rx = re.compile(pat, re.I)
    return [n for n in composer_nodes(root)
            if not (skip_edit and "EditText" in (n.get("class") or ""))
            and any(rx.search(n.get(f) or "") for f in fields)]


def pick_file_in_picker(idx, fname):
    """Tap the ROW of the pushed file (post.mp4 / post.jpg), not the small 'Preview' icon."""
    hits = wait_for(rf"^{re.escape(fname)}$|icon_thumbnail|documentsui:id/item_root", 25, fields=("text", "resource-id"))
    if not hits:
        root = snap(f"fail_{idx}_picker")
        list_buttons(root)
        raise RuntimeError(f"file picker shows no {fname}")
    snap(f"step_{idx}_3_picker")
    pick = (next((n for n in hits if (n.get("text") or "").lower() == fname.lower()), None)
            or next((n for n in hits if "item_root" in (n.get("resource-id") or "")), None) or hits[0])
    log("picking file:", pick.get("text") or pick.get("resource-id"))
    tap(pick)
    for _ in range(3):
        time.sleep(3)
        root = dump()
        if not find(root, r"documentsui|providers\.media|photopicker", fields=("resource-id", "package")):
            return
        confirm = find(root, r"^(open|select|done|add)$|action_menu_select|button_add", fields=("text", "content-desc", "resource-id"))
        if confirm:
            log("confirming selection:", confirm[0].get("text") or confirm[0].get("resource-id"))
            tap(confirm[0])
        else:
            x, y = center(pick)
            adb("shell", "input", "swipe", str(x), str(y), str(x), str(y), "800")
    root = snap(f"fail_{idx}_picker_stuck")
    list_buttons(root)
    raise RuntimeError(f"file picker did not close after selecting {fname}")


def media_attached(root, kind):
    mb = comp_find(root, r"openMediaBtn", fields=("resource-id",))
    if kind == "video":
        vid = comp_find(root, r"remove.{0,15}(video|media)|^video\b|video preview|play video|\.mp4")
        return bool((mb and mb[0].get("enabled") == "false") or vid)
    return bool(comp_find(root, r"remove.{0,20}(image|photo|media)|\balt\b|alt text|image preview|selected image|post\.jpg"))


def post_one(item, idx):
    kind = item["kind"]
    caption = build_caption(item["caption"], item["hashtags"])
    log("caption:", repr(caption[:120]))
    src = mega_download(item)
    path = prep_video(src) if kind == "video" else prep_image(src)
    push_media(path, kind)
    fname = posixpath.basename(PHONE[kind])
    adb("shell", "am", "force-stop", PKG)
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(6)

    fab = wait_for(r"composeFAB|^New post$|^Compose new post$", 45, fields=("content-desc", "resource-id"))
    if not fab:
        snap(f"fail_{idx}_home")
        raise RuntimeError("home screen / New post button not found")
    tap(fab[0]); time.sleep(3)

    box = wait_for(r"composerTextInput", 20, fields=("resource-id",))
    if not box:
        snap(f"fail_{idx}_composer")
        raise RuntimeError("composer text box not found")
    snap(f"step_{idx}_1_composer")
    if caption:
        tap(box[0]); time.sleep(1)
        type_text(caption)
        time.sleep(1)

    media = wait_for(r"openMediaBtn|^Add media to post$", 15, fields=("resource-id", "content-desc"))
    if not media:
        root = snap(f"fail_{idx}_toolbar")
        list_buttons(root)
        raise RuntimeError("'Add media to post' button not found")
    snap(f"step_{idx}_2_composer_typed")
    tap(media[0]); time.sleep(3)

    pick_file_in_picker(idx, fname)

    # the media MUST be attached before Post, otherwise the post goes out as text only
    end, attached = time.time() + 90, False
    while time.time() < end:
        root = dump()
        if composer_nodes(root) and media_attached(root, kind):
            attached = True
            break
        time.sleep(2)
    if not attached:
        root = snap(f"fail_{idx}_not_attached")
        list_buttons(root)
        raise RuntimeError(f"{kind} did not attach to the composer")
    log(f"{kind} attached")

    end, post_btn = time.time() + 300, None
    while time.time() < end:
        root = dump()
        busy = comp_find(root, r"processing|uploading|compressing")
        pb = comp_find(root, r"composerPublishBtn", fields=("resource-id",))
        if pb and pb[0].get("enabled") == "true" and not busy:
            post_btn = pb[0]; break
        time.sleep(3)
    if not post_btn:
        root = snap(f"fail_{idx}_notready")
        list_buttons(root)
        raise RuntimeError("Post button never became ready (media still processing or rejected)")
    snap(f"step_{idx}_4_before_post")
    tap(post_btn)

    err_pat = r"something went wrong|couldn't|could not|verify your email|failed to|upload failed|too large|too long|not allowed"
    end = time.time() + 180
    while time.time() < end:
        time.sleep(4)
        root = dump()
        if not composer_nodes(root):
            snap(f"step_{idx}_5_posted")
            return
        err = comp_find(root, err_pat)
        if err:
            snap(f"fail_{idx}_error")
            raise RuntimeError("Bluesky error after Post: " + (err[0].get("text") or err[0].get("content-desc") or "")[:120])
    snap(f"fail_{idx}_timeout")
    raise RuntimeError("composer did not close after Post")


def main():
    if "--settings" in sys.argv:
        print(load_settings()); return 0
    if "--counts" in sys.argv:
        print(counts()); return 0
    if not USER:
        log("BSKY_USER not set"); return 1
    os.makedirs(OUT, exist_ok=True)
    os.makedirs("media", exist_ok=True)
    for p in ("READ_MEDIA_VIDEO", "READ_MEDIA_IMAGES", "READ_EXTERNAL_STORAGE", "POST_NOTIFICATIONS"):
        adb("shell", "pm", "grant", PKG, f"android.permission.{p}")

    cfg = load_settings()
    img_pct, vid_pct = cfg["images_percent"], cfg["videos_percent"]
    n = MAX_POSTS or cfg["posts_per_account"]
    kinds = plan_types(n, img_pct, vid_pct)
    log(f"{USER}: images {img_pct}% / videos {vid_pct}%, {n} post(s) -> "
        f"{kinds.count('image')} image(s), {kinds.count('video')} video(s)")
    if not kinds:
        log("nothing to post (check the Settings tab)"); return 0

    summary = {"user": USER, "posted": 0, "failed": 0, "images": 0, "videos": 0}
    fails = 0
    for i, kind in enumerate(kinds, 1):
        item = claim(kind)
        if not item:                                   # this kind is used up -> use the other if its % > 0
            other = "video" if kind == "image" else "image"
            if (vid_pct if other == "video" else img_pct) > 0:
                item = claim(other)
        if not item:
            log("no open images/videos left in PostPlan"); break
        log(f"[{i}/{len(kinds)}] claimed row {item['row']}: {item['file_name']} ({item['kind']})")
        try:
            post_one(item, i)
            set_status(item["row"], "posted")
            summary["posted"] += 1
            summary["images" if item["kind"] == "image" else "videos"] += 1
            fails = 0
            log("POSTED")
            mega_move_done(item)
        except Exception as e:
            log("FAILED:", e)
            try:
                set_status(item["row"], "failed")
            except Exception as e2:
                log("could not write failed status:", e2)
            summary["failed"] += 1
            fails += 1
        finally:
            cleanup()
        if fails >= MAX_CONSECUTIVE_FAILS:
            log(f"{fails} failures in a row - stopping this account"); break
    json.dump(summary, open(f"{OUT}/post_summary.json", "w"))
    log("summary", summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
