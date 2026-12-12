#!/usr/bin/env bash
set -uo pipefail
source scripts/common.sh
mkdir -p screenshots

if ! bash scripts/install-bluesky.sh 2>&1 | tee screenshots/install_log.txt; then
  echo "ABORT: Bluesky install failed"; exit 1
fi

if ! bash scripts/set-model.sh "$DEVICE_MODEL" "$DEVICE_BRAND" "$DEVICE_MANUF" "$DEVICE_BUILD" "$DEVICE_PNAME" "$DEVICE_CODE" "$DEVICE_MARKET" 2>&1 | tee screenshots/set_model_log.txt; then
  echo "ABORT: spoof failed"; exit 1
fi
GOT="$(adb shell getprop ro.product.model | tr -d '\r')"
if [ "$GOT" != "$DEVICE_MODEL" ]; then
  echo "ABORT: model is '$GOT', expected '$DEVICE_MODEL'"; exit 1
fi

adb shell wm size "${SCREEN_W}x${SCREEN_H}"
adb shell wm density "${SCREEN_DPI}"

adb shell pm list packages | tr -d '\r' | grep -i -E 'bluesky|bsky' > screenshots/bluesky_package_after_spoof.txt || true
if ! grep -q 'xyz.blueskyweb.app' screenshots/bluesky_package_after_spoof.txt; then
  echo "ABORT: Bluesky missing after spoof"; exit 1
fi
bash scripts/shot.sh bluesky_after_spoof

# login (BSKY_USER / BSKY_PASS come from the CSV row)
if python3 blueskyworkflow/bsky_ui.py login screenshots; then
  echo "login OK: $(cat screenshots/login_reason.txt)"
else
  echo "ABORT: $(cat screenshots/login_status.txt 2>/dev/null) - $(cat screenshots/login_reason.txt 2>/dev/null)"; exit 1
fi

# make sure the session is written to disk before it is packed
adb shell am force-stop xyz.blueskyweb.app
adb shell sync
sleep 5

# save ONLY the logged-in app data (not the whole emulator)
if ! bash scripts/session-backup.sh 2>&1 | tee screenshots/session_backup_log.txt; then
  echo "ABORT: session backup failed"; exit 1
fi
echo "run-all finished OK"
