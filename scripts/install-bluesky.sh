#!/usr/bin/env bash
set -uo pipefail
source scripts/common.sh
mkdir -p screenshots

wait_ready || { log "ERROR: emulator not ready"; exit 1; }
log "emulator ready"
log "Android SDK level: $(adb shell getprop ro.build.version.sdk | tr -d '\r')"
DEVICE_ABIS="$(adb shell getprop ro.product.cpu.abilist | tr -d '\r')"
log "Device ABI list: $DEVICE_ABIS"

FIRST="$(find apk/bluesky -type f -name '*.apk' | head -n1)"
[ -n "$FIRST" ] || { log "ERROR: no apk found"; find apk; exit 1; }
APKDIR="$(dirname "$FIRST")"
mapfile -t APKS < <(ls "$APKDIR"/*.apk)
log "installing ${#APKS[@]} apk file(s)"
log "CPU splits in zip:"
ls "$APKDIR" | grep -i -E 'x86|arm' || log "  (none named x86/arm)"

if [ "${#APKS[@]}" -eq 1 ]; then
  adb install -r -g "${APKS[0]}" || { log "ERROR: adb install failed"; exit 1; }
else
  adb install-multiple -r -g "${APKS[@]}" || { log "ERROR: adb install-multiple failed (device ABIs: $DEVICE_ABIS)"; exit 1; }
fi

adb shell pm list packages | tr -d '\r' | grep -i -E 'bluesky|bsky' | tee screenshots/bluesky_package.txt
[ -s screenshots/bluesky_package.txt ] || { log "ERROR: Bluesky not installed"; exit 1; }
log "Bluesky installed"

wait_pm 90 || log "WARNING: pm slow after install"
sleep 10
bash scripts/shot.sh bluesky_installed_icon
