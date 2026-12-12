#!/usr/bin/env python3
"""Fallback login for a restored Bluesky session that turned out to be signed out.

When the saved session is dead the app starts on its 'noSessionView' (Create account / Sign in) and
'Sign in' leads to the 'Select account' list. bsky_ui.py got stuck there, so this script finishes the job:
  Sign in -> tap the saved account (chooseAccountBtn-<user>) -> type the password -> Next -> wait for the feed.

Usage: bsky_relogin.py <out_dir>          Env: BSKY_USER, GSHEET_SA_JSON
The password is read from the Credentials tab of the Google Sheet and is never printed.
Exit 0 = logged in (and screenshots/login_status.txt is set to 'logged in'), 1 = failed.
"""
import os, re, subprocess, sys, time
import xml.etree.ElementTree as ET

PKG = "xyz.blueskyweb.app"
OUT = sys.argv[1] if len(sys.argv) > 1 else "screenshots"
USER = os.environ.get("BSKY_USER", "").strip().lstrip("@")
os.makedirs(OUT, exist_ok=True)


def log(*a):
    print("[relogin]", *a, flush=True)


def adb(*args, timeout=60):
    return subprocess.run(["adb", *args], capture_output=True, text=True, timeout=timeout).stdout


def dump(save=None):
    for _ in range(3):
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml", timeout=40)
        x = adb("exec-out", "cat", "/sdcard/ui.xml", timeout=20)
        if "<hierarchy" in x:
            if save:
                open(f"{OUT}/{save}.xml", "w", encoding="utf-8").write(x)
            try:
                return ET.fromstring(x[x.index("<hierarchy"):])
            except ET.ParseError:
                pass
        time.sleep(1)
    return None


def snap(name):
    with open(f"{OUT}/{name}.png", "wb") as f:
        f.write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)
    return dump(name)


def find(root, pat, fields=("text", "content-desc", "resource-id")):
    if root is None:
        return []
    rx = re.compile(pat, re.I)
    return [n for n in root.iter("node") if any(rx.search(n.get(f) or "") for f in fields)]


def tap(n):
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
    adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))


def type_text(text):
    special = set("\\'\"`$&|;<>()*?~!#{}[]^%")
    for i in range(0, len(text), 20):
        chunk = "".join("\\" + c if c in special else c for c in text[i:i + 20]).replace(" ", "%s")
        adb("shell", "input", "text", chunk)


def password_for(user):
    import sheets
    book = sheets.open_book()
    ws = sheets.retry(book.worksheet, "Credentials")
    hdr, rows = sheets.table(ws)
    for r in rows:
        if sheets.norm_user(sheets.cell(r, hdr, "username")) == sheets.norm_user(user):
            return sheets.cell(r, hdr, "password")
    return ""


def clear_field():
    adb("shell", "input", "keyevent", "KEYCODE_MOVE_END")
    for _ in range(3):
        adb("shell", "input", "keyevent", "--longpress", *(["KEYCODE_DEL"] * 12))


def main():
    if not USER:
        log("BSKY_USER not set"); return 1
    pw = password_for(USER)
    if not pw:
        log("no password found in the Credentials tab for", USER); return 1

    adb("shell", "am", "force-stop", PKG)
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(8)

    end, last_action, typed_user, typed_pw, picked = time.time() + 180, "", False, False, False
    while time.time() < end:
        root = dump()
        if root is None:
            time.sleep(2); continue

        if find(root, r"composeFAB|bottomBarHomeBtn", fields=("resource-id",)):
            snap("relogin_ok")
            log("logged in")
            open(f"{OUT}/login_status.txt", "w").write("logged in")
            open(f"{OUT}/login_reason.txt", "w").write("re-logged in with password (saved session was signed out)")
            return 0

        err = find(root, r"invalid identifier or password|incorrect|wrong password|too many|rate limit|suspended|deactivated|takendown|2fa|confirmation code", fields=("text", "content-desc"))
        if err:
            snap("relogin_error")
            log("login error on screen:", (err[0].get("text") or err[0].get("content-desc") or "")[:100])
            return 1

        pwd_box = find(root, r"loginPasswordInput", fields=("resource-id",))
        usr_box = find(root, r"loginUsernameInput", fields=("resource-id",))
        edits = find(root, r"EditText", fields=("class",))
        if not pwd_box and len(edits) >= 2:                      # id fallback: 2nd text box = password
            usr_box, pwd_box = [edits[0]], [edits[1]]
        elif not pwd_box and len(edits) == 1 and picked:
            pwd_box = edits

        if pwd_box and not typed_pw:
            if usr_box and not typed_user and USER.lower() not in (usr_box[0].get("text") or "").lower():
                tap(usr_box[0]); time.sleep(1); clear_field(); type_text(USER); time.sleep(1)
            typed_user = True
            tap(pwd_box[0]); time.sleep(1)
            type_text(pw)
            typed_pw = True
            time.sleep(1)
            snap("relogin_typed")
            nxt = find(root, r"loginNextButton|^(next|sign in)$", fields=("resource-id", "text", "content-desc"))
            nxt = [n for n in nxt if n.get("clickable") == "true"] or nxt
            if nxt:
                tap(nxt[0])
            else:
                adb("shell", "input", "keyevent", "66")       # Enter submits the form
            time.sleep(6)
            continue

        acct = find(root, r"chooseAccountBtn-" + re.escape(USER), fields=("resource-id",)) \
            or find(root, r"^Sign in as " + re.escape(USER), fields=("content-desc",))
        if acct and not picked:
            log("tapping saved account", USER)
            snap("relogin_choose")
            tap(acct[0]); picked = True; time.sleep(4)
            continue

        other = find(root, r"chooseAddAccountBtn", fields=("resource-id",))
        if other and picked is False and not acct:               # account not listed -> 'Other account'
            tap(other[0]); picked = True; time.sleep(4); continue

        sign_in = find(root, r"^signInButton$", fields=("resource-id",))
        if sign_in:
            if last_action == "signin":                          # tapped already, still here -> wait longer
                time.sleep(3)
            tap(sign_in[0]); last_action = "signin"; time.sleep(4)
            continue
        time.sleep(2)

    snap("relogin_timeout")
    log("timed out")
    return 1


if __name__ == "__main__":
    sys.exit(main())
