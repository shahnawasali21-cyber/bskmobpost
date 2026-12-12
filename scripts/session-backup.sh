#!/usr/bin/env bash
# Saves ONLY the Bluesky app's private data (the logged-in session) from the running emulator.
# Output: session/bluesky-session.tar.zst  (a few MB instead of ~3 GB)
set -uo pipefail
source scripts/common.sh
PKG=xyz.blueskyweb.app
OUT=session/bluesky-session.tar.zst
mkdir -p session

adb root >/dev/null 2>&1; sleep 3
wait_ready || { log "ERROR: emulator not ready for session backup"; exit 1; }
adb shell am force-stop "$PKG"
adb shell sync
adb shell "ls /data/data/$PKG" >/dev/null 2>&1 || { log "ERROR: /data/data/$PKG not readable (is adb root working?)"; exit 1; }

log "app data before packing:"
adb shell "du -sk /data/data/$PKG/* 2>/dev/null" | tr -d '\r' | sort -rn | head -n 15

# cache dirs are rebuilt by the app and not needed for the login
adb exec-out "tar -cf - -C /data/data --exclude=$PKG/cache --exclude=$PKG/code_cache $PKG" | zstd -q -3 -f -o "$OUT"

SIZE="$(stat -c %s "$OUT" 2>/dev/null || echo 0)"
log "session archive: $SIZE bytes"
[ "$SIZE" -gt 2048 ] || { log "ERROR: session archive is empty/too small"; rm -f "$OUT"; exit 1; }
zstd -dc "$OUT" | tar -tf - | head -n 30
