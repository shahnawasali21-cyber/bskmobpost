#!/usr/bin/env python3
"""CSV helper for the Bluesky account workflows. Never prints passwords."""
import csv
import glob
import json
import os
import random
import re
import sys

CSV_PATH = os.environ.get("BSKY_CSV", "blueskyworkflow/bskyacc.csv")
BASE_FIELDS = ["password", "username", "status", "device"]
DEVICES = [
    "Infinix Smart 8 Plus", "Infinix Hot 40 Pro", "Infinix Note 30",
    "Samsung Galaxy S24 Ultra", "Samsung Galaxy S23", "Samsung Galaxy A54 5G",
    "Samsung Galaxy A15", "Samsung Galaxy M34 5G",
    "vivo V29", "vivo V27", "vivo Y36", "vivo Y27", "vivo X90 Pro",
]


def norm_status(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def is_done(row):
    return norm_status(row.get("status")) == "loggedin"


def is_blocked(row):
    """Failures that retrying cannot fix until the data is corrected."""
    n = norm_status(row.get("status"))
    return any(k in n for k in ("wrongpassword", "suspended", "2fa"))


def load():
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = [h.strip().lower() for h in (reader.fieldnames or []) if h]
        rows = []
        for raw in reader:
            row = {}
            for k, v in raw.items():
                if k is None:
                    continue
                row[k.strip().lower()] = (v or "").strip()
            if not row.get("username") and not row.get("password"):
                continue
            for k in BASE_FIELDS:
                row.setdefault(k, "")
            rows.append(row)
    extra = [h for h in header if h not in BASE_FIELDS]
    return rows, extra


def save(rows, extra):
    fields = BASE_FIELDS + extra
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def env_set(name, value):
    path = os.environ.get("GITHUB_ENV")
    if not path:
        return
    delim = "EOF_" + os.urandom(8).hex()
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{name}<<{delim}\n{value}\n{delim}\n")


def get_row(idx):
    rows, _ = load()
    if not 1 <= idx <= len(rows):
        sys.exit(f"row {idx} does not exist")
    return rows[idx - 1]


def cmd_pending(mode, limit, include_blocked):
    rows, _ = load()
    out, skipped = [], 0
    for i, r in enumerate(rows, 1):
        done = is_done(r)
        if mode == "loggedin":
            if done:
                out.append(i)
        else:
            if done:
                continue
            if is_blocked(r) and not include_blocked:
                skipped += 1
                continue
            out.append(i)
    if limit > 0:
        out = out[:limit]
    print(f"{len(rows)} account row(s), {len(out)} selected for mode '{mode}', "
          f"{skipped} skipped (wrong password / suspended / 2FA)", file=sys.stderr)
    print(json.dumps(out))


def cmd_get(idx):
    r = get_row(idx)
    print(f"::add-mask::{r['password']}")  # hides the password in all later log output
    env_set("BSKY_USER", r["username"])
    env_set("BSKY_PASS", r["password"])
    print(f"row {idx}: loaded (status='{r['status']}', device='{r['device']}')")


def cmd_device(idx, input_device):
    r = get_row(idx)
    dev = r.get("device", "")
    if dev not in DEVICES:
        if dev:
            print(f"WARNING: unknown device '{dev}' in CSV, choosing another")
        dev = input_device if input_device in DEVICES else random.choice(DEVICES)
    env_set("CHOICE", dev)
    print(f"row {idx}: device = {dev}")


def cmd_restoredevice(idx):
    r = get_row(idx)
    dev = r.get("device", "")
    if dev not in DEVICES:
        sys.exit(f"row {idx}: no valid device in the CSV, cannot find its backup")
    env_set("CHOICE", dev)
    print(f"row {idx}: device = {dev}")


def cmd_result(idx, status, device, outdir):
    r = get_row(idx)
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, f"result-{idx}.json"), "w", encoding="utf-8") as f:
        json.dump({"idx": idx, "username": r["username"], "status": status,
                   "device": device or r.get("device", "")}, f)
    print(f"row {idx}: result '{status}' recorded")


def cmd_apply(d):
    rows, extra = load()
    files = sorted(glob.glob(os.path.join(d, "**", "result-*.json"), recursive=True))
    changed = 0
    for p in files:
        with open(p, encoding="utf-8") as f:
            res = json.load(f)
        i = res["idx"]
        if not (1 <= i <= len(rows)) or rows[i - 1]["username"] != res["username"]:
            print(f"skip {p}: row {i} no longer matches the CSV")
            continue
        rows[i - 1]["status"] = res["status"]
        if res.get("device"):
            rows[i - 1]["device"] = res["device"]
        changed += 1
        print(f"row {i}: status={res['status']} device={rows[i - 1]['device']}")
    if changed:
        save(rows, extra)
    print(f"{changed} row(s) updated")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == "pending":
        mode, limit, include_blocked, i = "pending", 0, False, 0
        while i < len(a):
            if a[i] == "--mode":
                mode = a[i + 1]; i += 2
            elif a[i] == "--limit":
                try:
                    limit = int(a[i + 1] or 0)
                except ValueError:
                    limit = 0
                i += 2
            elif a[i] == "--include-blocked":
                include_blocked = True; i += 1
            else:
                i += 1
        cmd_pending(mode, limit, include_blocked)
    elif cmd == "get":
        cmd_get(int(a[0]))
    elif cmd == "device":
        cmd_device(int(a[0]), a[1] if len(a) > 1 else "random")
    elif cmd == "restoredevice":
        cmd_restoredevice(int(a[0]))
    elif cmd == "result":
        cmd_result(int(a[0]), a[1], a[2] if len(a) > 2 else "", a[3] if len(a) > 3 else "results")
    elif cmd == "apply":
        cmd_apply(a[0] if a else "results")
    else:
        sys.exit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
