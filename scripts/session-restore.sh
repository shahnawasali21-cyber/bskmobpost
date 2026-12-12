#!/usr/bin/env bash
# Runs inside android-emulator-runner on a FRESH emulator:
# install Bluesky -> spoof device -> put the saved session back -> check it is still logged in
# -> (optional) post the videos of the creator assigned to this account.
set -uo pipefail
source scripts/common.sh
mkdir -p screenshots
PKG=xyz.blueskyweb.app
ARCHIVE=session/bluesky-session.tar.zst
[ -s "$ARCHIVE" ] || { echo "ABORT: $ARCHIVE missing"; exit 1; }

bash scripts/install-bluesky.sh 2>&1 | tee screenshots/install_log.txt
[ "${PIPESTATUS[0]}" -eq 0 ] || { echo "ABORT: Bluesky install failed"; exit 1; }

bash scripts/set-model.sh "$DEVICE_MODEL" "$DEVICE_BRAND" "$DEVICE_MANUF" "$DEVICE_BUILD" "$DEVICE_PNAME" "$DEVICE_CODE" "$DEVICE_MARKET" 2>&1 | tee screenshots/set_model_log.txt
[ "${PIPESTATUS[0]}" -eq 0 ] || { echo "ABORT: spoof failed"; exit 1; }
GOT="$(adb shell getprop ro.product.model | tr -d '\r')"
[ "$GOT" = "$DEVICE_MODEL" ] || { echo "ABORT: model is '$GOT', expected '$DEVICE_MODEL'"; exit 1; }
echo "$GOT" > screenshots/model_after_restore.txt

adb shell wm size "${SCREEN_W}x${SCREEN_H}"
adb shell wm density "${SCREEN_DPI}"

# --- put the saved app data back ---
adb root >/dev/null 2>&1; sleep 3
wait_ready || { echo "ABORT: emulator not ready after adb root"; exit 1; }
adb shell am force-stop "$PKG"
UID_NEW="$(adb shell stat -c %u "/data/data/$PKG" | tr -d '\r')"
[ -n "$UID_NEW" ] || { echo "ABORT: cannot read app uid"; exit 1; }
log "app uid on this emulator: $UID_NEW"

zstd -dc "$ARCHIVE" > /tmp/session.tar
adb push /tmp/session.tar /data/local/tmp/session.tar
adb shell "rm -rf /data/data/$PKG/* && tar -xf /data/local/tmp/session.tar -C /data/data && rm -f /data/local/tmp/session.tar" \
  || { echo "ABORT: extracting session failed"; exit 1; }
adb shell "chown -R $UID_NEW:$UID_NEW /data/data/$PKG && restorecon -R /data/data/$PKG"
adb shell sync
log "session restored into /data/data/$PKG"

python3 blueskyworkflow/bsky_ui.py login screenshots
RC=$?
echo "session check: $(cat screenshots/login_reason.txt 2>/dev/null)"

# saved session was signed out (app shows 'Select account' / 'Sign in') -> log in again with the password
if [ "$RC" -ne 0 ]; then
  log "bsky_ui.py login failed ($(cat screenshots/login_status.txt 2>/dev/null)) - trying password re-login"
  mkdir -p screenshots/first_attempt && cp -f screenshots/login_*.txt screenshots/*.png screenshots/first_attempt/ 2>/dev/null || true
  if PYTHONPATH=blueskyworkflow python3 blueskyworkflow/bsky_relogin.py screenshots 2>&1 | tee screenshots/relogin_log.txt; [ "${PIPESTATUS[0]}" -eq 0 ]; then
    RC=0
  fi
fi

# --- post videos (does NOT change the login result written for the CSV) ---
if [ "$RC" -eq 0 ] && [ "${POST_VIDEOS:-true}" = "true" ]; then
  log "posting videos for ${BSKY_USER:-?}"
  PYTHONPATH=blueskyworkflow python3 blueskyworkflow/bsky_post.py screenshots 2>&1 | tee screenshots/post_log.txt || true
fi

# --- save the session back to Mega, so the NEXT run restores tokens that are still valid ---
# (Bluesky rotates login tokens: the copy in the old backup can stop working once the app has refreshed them)
if [ "$RC" -eq 0 ] && [ "${SAVE_SESSION:-true}" = "true" ] && [ -n "${BACKUP_NAME:-}" ] && command -v rclone >/dev/null 2>&1; then
  adb shell am force-stop "$PKG"; sleep 2
  adb shell "rm -f /data/local/tmp/new-session.tar && tar -cf /data/local/tmp/new-session.tar -C /data/data --exclude=$PKG/cache --exclude=$PKG/code_cache $PKG"
  adb pull /data/local/tmp/new-session.tar /tmp/new-session.tar >/dev/null 2>&1
  adb shell rm -f /data/local/tmp/new-session.tar
  zstd -q -T0 -f /tmp/new-session.tar -o session/new-session.tar.zst 2>/dev/null
  if [ "$(stat -c %s session/new-session.tar.zst 2>/dev/null || echo 0)" -gt 50000 ]; then
    rclone copyto session/bluesky-session.tar.zst "${RCLONE_REMOTE}:${MEGA_BACKUP_DIR}/${BACKUP_NAME}.prev" --retries 3 || true
    if rclone copyto session/new-session.tar.zst "${RCLONE_REMOTE}:${MEGA_BACKUP_DIR}/${BACKUP_NAME}" --retries 5; then
      log "session saved back to Mega as '${BACKUP_NAME}' (old one kept as .prev)"
    else
      log "WARNING: could not save the session back to Mega"
    fi
  else
    log "WARNING: new session archive missing/too small - Mega backup left unchanged"
  fi
fi

adb shell am force-stop "$PKG"
exit $RC
