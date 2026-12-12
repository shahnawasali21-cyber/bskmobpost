#!/usr/bin/env bash
set -uo pipefail
CFG="$HOME/.android/avd/test.avd/config.ini"
[ -f "$CFG" ] || { echo "AVD config not found: $CFG"; exit 0; }
setkey() {
  if grep -q "^$1=" "$CFG"; then sed -i "s|^$1=.*|$1=$2|" "$CFG"; else echo "$1=$2" >> "$CFG"; fi
}
setkey hw.device.manufacturer "$DEVICE_MANUF"
setkey hw.device.name "$DEVICE_MARKET"
setkey hw.lcd.width "$SCREEN_W"
setkey hw.lcd.height "$SCREEN_H"
setkey hw.lcd.density "$SCREEN_DPI"
echo "== Patched AVD config =="
grep -E '^(hw.device|hw.lcd)' "$CFG"
