log() { echo "[$(date -u +%H:%M:%S)] $*"; }

boot_completed() { [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; }

wait_boot_completed() {
  local t0=$SECONDS
  until boot_completed; do
    (( SECONDS - t0 > ${1:-420} )) && return 1
    sleep 2
  done
  return 0
}

wait_pm() {
  local tries=0
  until adb shell pm list packages 2>&1 | grep -q '^package:'; do
    tries=$((tries + 1))
    (( tries >= ${1:-90} )) && return 1
    sleep 1
  done
  return 0
}

wait_device() {
  local n=0
  until [ "$(adb get-state 2>/dev/null | tr -d '\r')" = "device" ]; do
    n=$((n + 1))
    if (( n > 150 )); then log "device never came back"; adb devices; return 1; fi
    if (( n % 30 == 0 )); then
      log "still not online after $((n * 2))s, restarting adb server"
      adb kill-server >/dev/null 2>&1; adb start-server >/dev/null 2>&1
    fi
    sleep 2
  done
  return 0
}

wait_ready() {
  wait_device || return 1
  wait_boot_completed 420 || { log "boot_completed never reached 1"; adb devices; return 1; }
  wait_pm 90 || { log "package manager never answered"; return 1; }
  return 0
}
