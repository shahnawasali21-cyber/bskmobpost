#!/usr/bin/env python3
"""Use the Google Sheet 'Credentials' tab as the account list instead of a CSV committed to GitHub.

The existing csvtool.py keeps doing the work (pending / get / device / result / apply) on
blueskyworkflow/bskyacc.csv. This file only moves data between the sheet and that local CSV:

  sheetsync.py pull   Credentials tab  ->  blueskyworkflow/bskyacc.csv   (run first in every job)
  sheetsync.py push   bskyacc.csv      ->  Credentials tab status + device columns, matched by USERNAME
                                           (run after `csvtool.py apply`; nothing is committed to git)

The CSV gets password, username, status, device, plus the profile columns display_name, bio,
avatar, bio_link when they exist in the sheet (header spelling is flexible: "Bio Link" = bio_link).
push only ever changes status and device (never password / profile columns), and never writes an
empty value.

Env: GSHEET_SA_JSON (the service-account JSON secret), SHEET_ID (optional)
"""
import csv, sys
import gspread
import sheets

CSV = "blueskyworkflow/bskyacc.csv"
COLS = ["password", "username", "status", "device"]
PROFILE_COLS = ["display_name", "bio", "avatar", "bio_link"]


def raw(row, hdr, name):
    i = hdr.index(name)
    return row[i] if i < len(row) else ""


def canon(h):
    return (h or "").strip().lower().replace(" ", "_").replace("-", "_")


def profile_headers(hdr):
    """[(canonical_name, actual_header_in_sheet)] for the profile columns that exist"""
    found = {}
    for h in hdr:
        c = canon(h)
        if c in PROFILE_COLS and c not in found:
            found[c] = h
    return [(c, found[c]) for c in PROFILE_COLS if c in found]


def build_rows(hdr, rows, extras=()):
    """sheet rows -> [[password, username, status, device, *extras]] (blank-username rows skipped)"""
    out = []
    for r in rows:
        user = raw(r, hdr, "username").strip()
        if not user:
            continue
        base = [raw(r, hdr, "password"), user, raw(r, hdr, "status").strip(), raw(r, hdr, "device").strip()]
        out.append(base + [raw(r, hdr, actual).strip() for _, actual in extras])
    return out


def compute_updates(hdr, srows, csv_rows, colnum):
    """cells to change in the sheet: [(sheet_row, column_number, new_value)]"""
    where = {}
    for i, r in enumerate(srows):
        u = sheets.norm_user(raw(r, hdr, "username"))
        if u:
            where.setdefault(u, i)
    updates = []
    for c in csv_rows:
        i = where.get(sheets.norm_user(c.get("username")))
        if i is None:
            continue
        for name in ("status", "device"):
            new = (c.get(name) or "").strip()
            if new and new != raw(srows[i], hdr, name).strip():
                updates.append((i + 2, colnum[name], new))
    return updates


def credentials_ws():
    return sheets.retry(sheets.open_book().worksheet, "Credentials")


def pull():
    ws = credentials_ws()
    hdr, rows = sheets.table(ws)
    missing = [c for c in COLS if c not in hdr]
    if missing:
        sys.exit(f"Credentials tab is missing column(s): {', '.join(missing)} (found: {hdr})")
    extras = profile_headers(hdr)
    data = build_rows(hdr, rows, extras)
    with open(CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLS + [c for c, _ in extras])
        w.writerows(data)
    print(f"pulled {len(data)} account(s) from the Credentials tab -> {CSV} "
          f"(profile columns: {[c for c, _ in extras] or 'none found'})")


def push():
    with open(CSV, newline="", encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    ws = credentials_ws()
    hdr, srows = sheets.table(ws)
    colnum = {name: sheets.col(ws, hdr, name) for name in ("status", "device")}
    ups = compute_updates(hdr, srows, csv_rows, colnum)
    if ups:
        sheets.retry(ws.batch_update, [{"range": gspread.utils.rowcol_to_a1(r, c), "values": [[v]]} for r, c, v in ups])
    print(f"pushed {len(ups)} changed cell(s) to the Credentials tab")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "pull":
        pull()
    elif cmd == "push":
        push()
    else:
        sys.exit(__doc__)
