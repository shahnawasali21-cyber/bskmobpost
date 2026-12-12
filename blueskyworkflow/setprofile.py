#!/usr/bin/env python3
"""Set a Bluesky profile from the Google Sheet row: avatar, display name, bio, bio link, pronouns.

Runs on the runner AFTER the emulator login succeeded and BEFORE the session backup is packed.
Uses the AT Protocol directly (no UI automation). Standard library only
(Pillow is used if present, to shrink big avatars). rclone must be configured (the workflow does this).

Env:
  BSKY_USER            handle / email of the account (set by csvtool.py get)
  BSKY_PASS            password (falls back to BSKY_PASSWORD, then the sheet's password column)
  PRONOUNS             default "she/her"
  PROFILE_CSV          optional path to the pulled Credentials CSV (auto-detected otherwise)
  RCLONE_REMOTE        rclone remote name for Mega (default "mega")
  MEGA_AVATAR_DIR      optional Mega folder to search for avatars (default: whole Mega drive)
Sheet columns used (case-insensitive):
  display_name  -> profile Name
  bio           -> profile bio (description)
  avatar        -> file name like pic123.png / pic123.jpg, searched on Mega (a full http URL also works)
  bio_link      -> link appended to the bio (Bluesky has no separate link field)
Empty cells are skipped, so nothing existing is blanked out.
"""
import csv
import glob
import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

LOG = "screenshots/profile_log.txt"
STATUS = "screenshots/profile_status.txt"
UA = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
MAX_BLOB = 950_000  # Bluesky avatar limit is 1,000,000 bytes
REMOTE = os.environ.get("RCLONE_REMOTE", "mega")
AVATAR_DIR = os.environ.get("MEGA_AVATAR_DIR", "").strip().strip("/")


def log(msg):
    print(msg, flush=True)
    os.makedirs("screenshots", exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


def finish(status, code=0):
    os.makedirs("screenshots", exist_ok=True)
    with open(STATUS, "w", encoding="utf-8") as f:
        f.write(status)
    log("profile status: " + status)
    sys.exit(code)


def http(method, url, body=None, headers=None, raw=False):
    h = {"User-Agent": UA}
    h.update(headers or {})
    data = None
    if body is not None:
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            payload = r.read()
            return payload if raw else json.loads(payload or b"{}")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read())
        except Exception:
            err = {}
        raise RuntimeError(f"{err.get('error', 'HTTP')} {e.code}: {err.get('message', '')}".strip())


def pick(row, *names):
    for n in names:
        v = row.get(n, "")
        if v:
            return v
    return ""


def norm_key(k):
    return (k or "").strip().lower().replace(" ", "_").replace("-", "_")


def find_row(user):
    """Merge ALL rows for this account from ALL csv files (non-empty values win, first file first),
    so a CSV without the profile columns can't hide the one that has them."""
    paths = [os.environ.get("PROFILE_CSV", "")] + sorted(glob.glob("blueskyworkflow/*.csv")) \
        + sorted(glob.glob("*.csv")) + sorted(glob.glob("**/*.csv", recursive=True))
    u = (user or "").strip().lower()
    merged, seen, found = {}, set(), False
    for p in paths:
        if not p or not os.path.isfile(p) or os.path.abspath(p) in seen:
            continue
        seen.add(os.path.abspath(p))
        try:
            with open(p, newline="", encoding="utf-8-sig") as f:
                rd = csv.DictReader(f)
                headers = [norm_key(h) for h in (rd.fieldnames or [])]
                log(f"csv {p}: columns={headers}")
                for row in rd:
                    row = {norm_key(k): (v or "").strip() for k, v in row.items() if k is not None}
                    if u and any(str(v).lower() == u for v in row.values()):
                        found = True
                        for k, v in row.items():
                            if v and not merged.get(k):
                                merged[k] = v
        except Exception as e:
            log(f"csv {p}: unreadable ({e})")
    return merged if found else None


def rclone(*args, timeout=600):
    return subprocess.run(["rclone", *args], capture_output=True, text=True, timeout=timeout)


def fetch_from_mega(name):
    """Search Mega for a file called `name` (case-insensitive, any folder) and return its bytes."""
    name = name.strip().strip("/")
    base = os.path.basename(name).lower()
    root = f"{REMOTE}:{AVATAR_DIR}" if AVATAR_DIR else f"{REMOTE}:"
    remote_path = None

    # a path given in the cell is tried first
    if "/" in name:
        r = rclone("lsf", f"{REMOTE}:{name}", "--files-only", timeout=120)
        if r.returncode == 0 and r.stdout.strip():
            remote_path = name

    if not remote_path:
        log(f"searching Mega for '{base}' under {root} ...")
        r = rclone("lsf", root, "-R", "--files-only", "--fast-list", timeout=600)
        if r.returncode != 0:
            raise RuntimeError("mega listing failed: " + (r.stderr.strip()[-200:] or "unknown"))
        hits = [p for p in r.stdout.splitlines() if os.path.basename(p).lower() == base]
        if not hits:
            raise RuntimeError(f"'{base}' not found on Mega")
        hits.sort(key=lambda p: (p.count("/"), p))  # shallowest first
        remote_path = (AVATAR_DIR + "/" if AVATAR_DIR else "") + hits[0]
        if len(hits) > 1:
            log(f"{len(hits)} files named '{base}', using {remote_path}")
    log(f"found on Mega: {remote_path}")

    with tempfile.TemporaryDirectory() as td:
        dest = os.path.join(td, os.path.basename(remote_path))
        r = rclone("copyto", f"{REMOTE}:{remote_path}", dest, "--retries", "3", timeout=600)
        if r.returncode != 0 or not os.path.isfile(dest):
            raise RuntimeError("mega download failed: " + (r.stderr.strip()[-200:] or "unknown"))
        with open(dest, "rb") as f:
            return f.read()


def shrink(img_bytes):
    """Return (bytes, mime). Re-encode with Pillow when too big or unsupported."""
    mime = None
    if img_bytes[:3] == b"\xff\xd8\xff":
        mime = "image/jpeg"
    elif img_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
    if mime and len(img_bytes) <= MAX_BLOB:
        return img_bytes, mime
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError("avatar is too big or not jpeg/png and Pillow is not installed")
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    side = min(im.size)  # square centre crop
    l, t = (im.width - side) // 2, (im.height - side) // 2
    im = im.crop((l, t, l + side, t + side))
    for size, q in ((1000, 90), (800, 85), (640, 80), (512, 75), (400, 70)):
        out = io.BytesIO()
        im.resize((min(size, side), min(size, side))).save(out, "JPEG", quality=q)
        if out.tell() <= MAX_BLOB:
            return out.getvalue(), "image/jpeg"
    raise RuntimeError("could not shrink avatar under 1 MB")


def build_bio(bio, link):
    """Bio (max 256 chars) with the link on its own last line; the bio text is trimmed, never the link."""
    link = link.strip()
    if not link:
        return bio[:256]
    if link.lower() in bio.lower():
        return bio[:256]
    room = 256 - len(link) - 1
    if room <= 0:
        return link[:256]
    if not bio:
        return link
    return bio[:room].rstrip() + "\n" + link


def main():
    user = os.environ.get("BSKY_USER", "").strip()
    if not user:
        finish("skipped - BSKY_USER not set", 1)
    row = find_row(user)
    if not row:
        finish("skipped - account row not found in sheet CSV", 1)

    password = os.environ.get("BSKY_PASS") or os.environ.get("BSKY_PASSWORD") or row.get("password", "")
    if not password:
        finish("failed - no password available", 1)

    display_name = pick(row, "display_name", "displayname", "name")
    bio = pick(row, "bio")
    avatar = pick(row, "avatar", "avatar_url", "avatar_file")
    bio_link = pick(row, "bio_link", "biolink", "link")
    pronouns = os.environ.get("PRONOUNS", "she/her")
    log(f"row found. display_name={'yes' if display_name else 'no'} bio={'yes' if bio else 'no'} "
        f"avatar={'yes' if avatar else 'no'} bio_link={'yes' if bio_link else 'no'}")

    # 1) log in over the API (separate from the emulator session; does not log the app out)
    try:
        s = http("POST", "https://bsky.social/xrpc/com.atproto.server.createSession",
                 {"identifier": user, "password": password})
    except RuntimeError as e:
        finish(f"failed - api login: {e}", 1)
    jwt, did = s["accessJwt"], s["did"]
    pds = "https://bsky.social"
    for svc in (s.get("didDoc") or {}).get("service", []):
        if svc.get("id", "").endswith("#atproto_pds"):
            pds = svc["serviceEndpoint"].rstrip("/")
    auth = {"Authorization": "Bearer " + jwt}
    log(f"api login ok ({did}) pds={pds}")

    # 2) existing profile record (keep banner, pinned post, labels ...)
    record, swap = {"$type": "app.bsky.actor.profile"}, None
    try:
        q = urllib.parse.urlencode({"repo": did, "collection": "app.bsky.actor.profile", "rkey": "self"})
        cur = http("GET", f"{pds}/xrpc/com.atproto.repo.getRecord?{q}", headers=auth)
        record, swap = cur["value"], cur.get("cid")
        record.setdefault("$type", "app.bsky.actor.profile")
    except RuntimeError as e:
        log(f"no existing profile record ({e}); creating one")

    # 3) avatar: URL -> download directly, otherwise a file name -> search + download from Mega
    failed_avatar = False
    if avatar:
        try:
            if avatar.lower().startswith(("http://", "https://")):
                img = http("GET", avatar, raw=True)
            else:
                img = fetch_from_mega(avatar)
            img, mime = shrink(img)
            up = http("POST", f"{pds}/xrpc/com.atproto.repo.uploadBlob", img,
                      headers=dict(auth, **{"Content-Type": mime}))
            record["avatar"] = up["blob"]
            log(f"avatar uploaded ({len(img)} bytes, {mime})")
        except Exception as e:
            log(f"avatar FAILED: {e}")
            failed_avatar = True

    # 4) text fields (limits: name 64, bio 256, pronouns 20 characters)
    if display_name:
        record["displayName"] = display_name[:64]
    if bio or bio_link:
        record["description"] = build_bio(bio, bio_link)
    if pronouns:
        record["pronouns"] = pronouns[:20]

    # 5) save
    body = {"repo": did, "collection": "app.bsky.actor.profile", "rkey": "self", "record": record}
    if swap:
        body["swapRecord"] = swap
    try:
        http("POST", f"{pds}/xrpc/com.atproto.repo.putRecord", body, headers=auth)
    except RuntimeError as e:
        finish(f"failed - save profile: {e}", 1)
    log("profile record saved")

    # 6) verify
    try:
        p = http("GET", "https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile?actor=" + did)
        log(f"verify: name='{p.get('displayName','')}' avatar={'yes' if p.get('avatar') else 'no'} "
            f"bio_len={len(p.get('description',''))} pronouns='{p.get('pronouns','')}'")
    except Exception as e:
        log(f"verify skipped: {e}")

    finish("profile saved - avatar failed" if failed_avatar else "profile saved", 0)


if __name__ == "__main__":
    main()
