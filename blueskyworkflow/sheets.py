#!/usr/bin/env python3
"""Minimal Google Sheets helpers used by sheetsync.py and scripts/bsky_post.py.

ONLY USE THIS FILE IF YOU DO NOT ALREADY HAVE blueskyworkflow/sheets.py - if you do, keep yours.
(bsky_post.py imports `sheets`; to make that work from scripts/, the workflow sets PYTHONPATH.)

Env: GSHEET_SA_JSON (service-account JSON), SHEET_ID (the id in the sheet URL:
     https://docs.google.com/spreadsheets/d/<SHEET_ID>/edit) - or paste it into DEFAULT_SHEET_ID below.
The sheet must be shared with the service account's e-mail (Editor).
"""
import json, os, random, time
import gspread

DEFAULT_SHEET_ID = "1z0vvEOO8IVtwT38kM8Tkhvd81SaOMz6nU8HtvnHqoWQ"


def retry(fn, *a, tries=6, **kw):
    for i in range(tries):
        try:
            return fn(*a, **kw)
        except gspread.exceptions.APIError:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1) + random.random() * 3)


def open_book():
    gc = gspread.service_account_from_dict(json.loads(os.environ["GSHEET_SA_JSON"]))
    return retry(gc.open_by_key, os.environ.get("SHEET_ID") or DEFAULT_SHEET_ID)


def norm_user(u):
    return (u or "").strip().lower().lstrip("@")


def table(ws):
    """(lower-cased header list, data rows) - data row i is sheet row i + 2"""
    vals = retry(ws.get_all_values)
    if not vals:
        return [], []
    return [h.strip().lower() for h in vals[0]], vals[1:]


def col(ws, hdr, name):
    """1-based column number of a header; adds the header at the end if it does not exist"""
    if name in hdr:
        return hdr.index(name) + 1
    retry(ws.update_cell, 1, len(hdr) + 1, name)
    hdr.append(name)
    return len(hdr)
