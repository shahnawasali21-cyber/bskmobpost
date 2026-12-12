#!/usr/bin/env bash
set -uo pipefail
NAME="${1:-bluesky_installed_icon}"
mkdir -p screenshots
adb shell input keyevent KEYCODE_WAKEUP
adb shell input keyevent 82
adb shell input keyevent KEYCODE_HOME
sleep 3
adb shell input swipe "$SWIPE_X" "$SWIPE_Y1" "$SWIPE_X" "$SWIPE_Y2" 300
sleep 4
adb exec-out screencap -p > "screenshots/${NAME}.png"
ls -l "screenshots/${NAME}.png"
