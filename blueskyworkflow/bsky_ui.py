#!/usr/bin/env python3
"""Bluesky login / session check over adb.

Usage: bsky_ui.py login [outdir]
Env:   BSKY_USER, BSKY_PASS (required), BSKY_SHOT (screenshot name, default logged_in.png)
Writes into outdir: login_status.txt ("logged in" or "failed - <reason>"), login_reason.txt,
a screenshot, focus.txt on failure, and redacted UI dumps in outdir/ui_dumps.
Never prints the password. If the app is already logged in (restored session) nothing is typed.
"""
import hashlib
import os
import re
import shlex
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

PKG = "xyz.blueskyweb.app"
USER = os.environ.get("BSKY_USER", "")
PASS = os.environ.get("BSKY_PASS", "")
SHOT = os.environ.get("BSKY_SHOT", "logged_in.png")
OUT = sys.argv[2] if len(sys.argv) > 2 else "screenshots"
DUMPS = os.path.join(OUT, "ui_dumps")
os.makedirs(DUMPS, exist_ok=True)

F3 = ("text", "content-desc", "resource-id")
FT = ("text", "content-desc")

TWOFA = r"2fa|two.factor|confirmation code|verification code|sign.?in code|code (has been )?sent"
ERR_PASSWORD = r"invalid (identifier|username)|incorrect (username|password|identifier)|invalid password|wrong password|identifier or password"
ERR_SUSPENDED = r"suspended|taken down|deactivated|account is disabled|has been banned"
ERR_RATE = r"rate limit|too many (requests|attempts)"
ERR_NET = r"network request failed|unable to (connect|contact)|could.?n.t connect|no internet|connection (error|failed)"
DISMISS = r"^(Skip|Not now|Maybe later|Close|Dismiss|Done|Got it|OK|Continue|Later|No thanks)$"
TABS = ["Home", "Search", "Notifications", "Profile", "Messages|Chat"]

MAX_ATTEMPTS = 3          # first try + 2 restarts of the app
NO_PROGRESS_SECS = 60     # screen unchanged this long -> restart the app
BLANK_SECS = 30           # app window almost empty this long -> restart the app
HARD_LIMIT_SECS = 660


def log(msg):
    print(f"[ui {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sh(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return r.stdout
    except subprocess.TimeoutExpired:
        return ""  # deliberately no traceback: it would print the command line


def screenshot(name):
    try:
        r = subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=60)
        with open(os.path.join(OUT, name), "wb") as f:
            f.write(r.stdout)
    except Exception as e:
        log(f"screenshot failed: {type(e).__name__}")


def keyboard_shown():
    out = sh("adb shell dumpsys input_method", 30)
    return "mInputShown=true" in out or "mIsInputViewShown=true" in out


def label(n):
    return " ".join([n.get("text", ""), n.get("content-desc", ""), n.get("resource-id", "")])


_saved = 0
_last_sig = None


def dump():
    """uiautomator dump -> list of node dicts. Saves a redacted copy when the screen changes."""
    global _saved, _last_sig
    for _ in range(3):
        sh("adb shell uiautomator dump /sdcard/ui.xml > /dev/null 2>&1", 40)
        xml = sh("adb exec-out cat /sdcard/ui.xml", 40)
        if "<hierarchy" in xml:
            try:
                root = ET.fromstring(xml)
            except ET.ParseError:
                time.sleep(1)
                continue
            nodes = [dict(n.attrib) for n in root.iter("node")]
            safe = xml.replace(PASS, "***") if PASS else xml
            with open(os.path.join(DUMPS, "last.xml"), "w", encoding="utf-8") as f:
                f.write(safe)
            sig = hashlib.md5("|".join(label(n) for n in nodes).encode("utf-8")).hexdigest()
            if sig != _last_sig and _saved < 60:
                _saved += 1
                with open(os.path.join(DUMPS, f"dump_{_saved:02d}.xml"), "w", encoding="utf-8") as f:
                    f.write(safe)
            _last_sig = sig
            return nodes
        time.sleep(1)
    return []


def find(nodes, pattern, fields=F3):
    rx = re.compile(pattern, re.I)
    return [n for n in nodes if any(rx.search(n.get(f, "") or "") for f in fields)]


def best(lst):
    clickable = [n for n in lst if n.get("clickable") == "true"]
    return (clickable or lst or [None])[0]


def center(n):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def tap(n):
    c = center(n)
    if c:
        sh(f"adb shell input tap {c[0]} {c[1]}")


def clear_field():
    sh("adb shell input keyevent KEYCODE_MOVE_END")
    sh("adb shell input keyevent " + " ".join(["67"] * 80))


def type_text(s):
    if not s:
        return
    payload = s.replace(" ", "%s")
    sh("adb shell " + shlex.quote("input text " + shlex.quote(payload)))


def launch():
    sh(f"adb shell monkey -p {PKG} -c android.intent.category.LAUNCHER 1")


def packages(nodes):
    return {n.get("package", "") for n in nodes}


def is_edit(n):
    return n.get("class", "").endswith("EditText")


def is_logged_in(nodes):
    hits = sum(1 for t in TABS if find(nodes, rf"^(?:{t})(?:,|\s|$)", FT))
    ids = find(nodes, r"bottomBar(Home|Search|Notifications|Profile|Messages)Btn", ("resource-id",))
    return hits >= 3 or len(ids) >= 2


def enter_text(node, value, verify):
    """Tap a field, clear it, type, and (for the username) check what ended up in it."""
    for _ in range(2):
        tap(node)
        time.sleep(1.0)
        clear_field()
        time.sleep(0.3)
        type_text(value)
        time.sleep(0.8)
        if not verify:
            return
        cur = dump()
        if any(is_edit(n) and n.get("password") != "true" and n.get("text", "") == value for n in cur):
            return
        log("username field does not match what was typed, retrying")


def tap_next():
    """Hide the keyboard (it can cover the button), then tap Next. Returns False if no button was found."""
    if keyboard_shown():
        sh("adb shell input keyevent 4")  # BACK closes the keyboard
        time.sleep(1.5)
    nodes = dump()
    btns = [n for n in find(nodes, r"^Next$|loginNextButton|^Sign in$|^Log in$|^Login$")
            if n.get("clickable") == "true" and not is_edit(n)]
    if btns:
        tap(btns[-1])
        return True
    return False


def finish(ok, tag, detail=""):
    screenshot(SHOT if ok else "login_failed.png")
    status = "logged in" if ok else f"failed - {tag}"
    with open(os.path.join(OUT, "login_status.txt"), "w") as f:
        f.write(status)
    with open(os.path.join(OUT, "login_reason.txt"), "w") as f:
        f.write(detail or tag)
    if not ok:
        with open(os.path.join(OUT, "focus.txt"), "w") as f:
            f.write(sh("adb shell dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'", 30))
    log(f"{status} ({detail or tag})")
    sys.exit(0 if ok else 1)


def new_flow():
    return dict(typed_user=False, typed_pass=False, next_tapped=False, submitted=False,
                submit_t=0.0, button_tried=False, net=0)


def login():
    if not USER or not PASS:
        finish(False, "credentials missing")
    sh("adb shell input keyevent KEYCODE_WAKEUP")
    sh("adb shell input keyevent 82")
    launch()
    time.sleep(6)

    t_start = time.time()
    S = new_flow()
    attempt = 1
    last_progress = time.time()
    prev_sig = None
    blank_since = None
    empty = 0
    stable = relaunches = dismissed = welcome_taps = 0

    def restart(reason):
        nonlocal attempt, last_progress, blank_since, empty, stable
        attempt += 1
        screenshot(f"stuck_{attempt - 1}.png")
        log(f"STALL ({reason}) - restart {attempt}/{MAX_ATTEMPTS}")
        if attempt > MAX_ATTEMPTS:
            finish(False, "timeout", f"stuck: {reason}")
        if keyboard_shown():
            sh("adb shell input keyevent 4")
        sh(f"adb shell am force-stop {PKG}")
        time.sleep(2)
        launch()
        time.sleep(8)
        S.clear()
        S.update(new_flow())
        last_progress = time.time()
        blank_since = None
        empty = 0
        stable = 0

    while time.time() - t_start < HARD_LIMIT_SECS:
        nodes = dump()
        if not nodes:
            empty += 1
            log(f"UI dump returned nothing ({empty})")
            if empty >= 5:
                restart("UI dump keeps failing")
            time.sleep(2)
            continue
        empty = 0

        global _last_sig
        if _last_sig != prev_sig:
            prev_sig = _last_sig
            last_progress = time.time()
            log(f"screen changed: {len(nodes)} nodes, packages={sorted(p for p in packages(nodes) if p)}")
        elif time.time() - last_progress > NO_PROGRESS_SECS:
            restart(f"screen unchanged for {NO_PROGRESS_SECS}s")
            continue

        pk = packages(nodes)

        # something other than Bluesky is on screen
        if PKG not in pk:
            btn = best(find(nodes, r"permission_allow_button|^Allow$|^While using the app$"))
            if btn:
                tap(btn); time.sleep(2); continue
            btn = best(find(nodes, r"^Wait$|aerr_wait"))
            if btn:
                tap(btn); time.sleep(2); continue
            relaunches += 1
            if relaunches > 6:
                finish(False, "app crashed", "Bluesky keeps leaving the foreground")
            log("Bluesky not in foreground, relaunching")
            launch(); time.sleep(6)
            continue

        # app window nearly empty (white screen)
        app_nodes = [n for n in nodes if n.get("package") == PKG]
        if len(app_nodes) <= 2:
            blank_since = blank_since or time.time()
            if time.time() - blank_since > BLANK_SECS:
                restart(f"blank screen for {BLANK_SECS}s")
                continue
        else:
            blank_since = None

        if is_logged_in(nodes):
            stable += 1
            if stable >= 2:
                finish(True, "ok", "fresh login" if S["typed_pass"] else "already logged in (session restored)")
            time.sleep(2)
            continue
        stable = 0

        # messages that end the attempt
        if find(nodes, TWOFA, FT):
            finish(False, "2FA required", "Bluesky asked for an email confirmation code")
        if find(nodes, ERR_SUSPENDED, FT):
            finish(False, "account suspended", "Bluesky reports the account as suspended / taken down")
        if find(nodes, ERR_RATE, FT):
            finish(False, "rate limited", "Bluesky is rate limiting logins")
        if S["submitted"] and find(nodes, ERR_PASSWORD, FT):
            finish(False, "wrong password", "Bluesky says the username or password is invalid")
        if S["submitted"] and find(nodes, ERR_NET, FT):
            S["net"] += 1
            if S["net"] >= 3:
                finish(False, "network error", "Bluesky could not reach its server")
            log("network error on screen, submitting again")
            time.sleep(6)
            sh("adb shell input keyevent 66")
            continue

        fields = [n for n in nodes if is_edit(n)]
        if fields:
            pw = [n for n in fields if n.get("password") == "true"]
            plain = [n for n in fields if n.get("password") != "true"]
            if plain and not S["typed_user"]:
                enter_text(plain[0], USER, verify=True)
                S["typed_user"] = True
                log("typed username")
                continue
            if pw and not S["typed_pass"]:
                enter_text(pw[0], PASS, verify=False)
                S["typed_pass"] = True
                log("typed password")
                continue
            if S["typed_user"] and not pw and not S["next_tapped"]:
                if not tap_next():
                    sh("adb shell input keyevent 66")
                S["next_tapped"] = True
                log("moved past the username step")
                time.sleep(2)
                continue
            if S["typed_user"] and S["typed_pass"] and not S["submitted"]:
                sh("adb shell input keyevent 66")   # keyboard 'done' submits the form
                S["submitted"] = True
                S["submit_t"] = time.time()
                log("submitted credentials with Enter")
                time.sleep(5)
                continue
            if S["submitted"] and not S["button_tried"] and time.time() - S["submit_t"] > 20:
                S["button_tried"] = True
                log("still on the form 20s after Enter, tapping the Next button")
                tap_next()
            time.sleep(3)
            continue

        # no text fields: welcome screen or a dialog
        sign = best(find(nodes, r"^Sign in$|signInButton"))
        if sign and welcome_taps < 6 and not S["submitted"]:
            welcome_taps += 1
            tap(sign)
            log("tapped Sign in")
            time.sleep(3)
            continue
        btn = best(find(nodes, DISMISS, FT))
        if btn and dismissed < 12:
            dismissed += 1
            tap(btn)
            log("dismissed a dialog")
            time.sleep(2)
            continue
        time.sleep(3)

    finish(False, "timeout", "hard time limit reached")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        login()
    else:
        sys.exit(__doc__)
