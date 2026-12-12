#!/usr/bin/env bash
set -uo pipefail
source scripts/common.sh

MODEL="${1:-Infinix Smart 8 Plus}"
BRAND="${2:-Infinix}"
MANUF="${3:-INFINIX}"
BUILD="${4:-X6526-H894A-U-GL-240115V1}"
PNAME="${5:-X6526-GL}"
CODE="${6:-Infinix-X6526}"
MARKET="${7:-$MODEL}"
FP="${BRAND}/${PNAME}/${CODE}:13/TP1A.220624.014/${BUILD}:user/release-keys"

echo "== Patching: $MARKET / $MODEL / $BRAND / $MANUF / build $BUILD / $PNAME / $CODE =="

cat > /tmp/patch.sh <<EOF
for f in \$(find /system /system_ext /product /vendor /odm -maxdepth 3 -type f -name build.prop 2>/dev/null); do
  sed -i -E \\
    -e 's|^(ro\.product\.([a-z_]+\.)?model)=.*|\1=${MODEL}|' \\
    -e 's|^(ro\.product\.([a-z_]+\.)?brand)=.*|\1=${BRAND}|' \\
    -e 's|^(ro\.product\.([a-z_]+\.)?manufacturer)=.*|\1=${MANUF}|' \\
    -e 's|^(ro\.product\.([a-z_]+\.)?name)=.*|\1=${PNAME}|' \\
    -e 's|^(ro\.product\.([a-z_]+\.)?device)=.*|\1=${CODE}|' \\
    -e 's|^(ro\.product\.([a-z_]+\.)?marketname)=.*|\1=${MARKET}|' \\
    -e 's|^(ro\.build\.display\.id)=.*|\1=${BUILD}|' \\
    -e 's|^(ro\.build\.fingerprint)=.*|\1=${FP}|' \\
    -e 's|^(ro\.build\.description)=.*|\1=${PNAME}-user 13 TP1A.220624.014 ${BUILD} release-keys|' \\
    "\$f"
  grep -H -E '^ro\.product\.([a-z_]+\.)?(model|brand|manufacturer|name|device|marketname)=|^ro\.build\.(display\.id|fingerprint)=' "\$f"
done
grep -q '^ro\.product\.marketname=' /system/build.prop || echo "ro.product.marketname=${MARKET}" >> /system/build.prop
EOF

adb root; sleep 3
adb disable-verity
adb reboot
wait_ready || exit 1
adb root; sleep 3
adb remount || { echo "remount failed"; exit 1; }

adb push /tmp/patch.sh /data/local/tmp/patch.sh
echo "== Files patched =="
adb shell sh /data/local/tmp/patch.sh

adb reboot
wait_ready || exit 1

echo "== Result =="
adb shell getprop ro.product.model
adb shell getprop ro.product.brand
adb shell getprop ro.product.manufacturer
adb shell getprop ro.product.name
adb shell getprop ro.product.device
adb shell getprop ro.build.display.id
