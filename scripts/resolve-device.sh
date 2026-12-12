#!/usr/bin/env bash
# needs CHOICE (and optional BUILD_OVERRIDE); appends device profile vars to $GITHUB_ENV
case "$CHOICE" in
  "Infinix Smart 8 Plus")     P="Infinix Smart 8 Plus|Infinix Smart 8 Plus|Infinix|INFINIX|X6526-H894A-U-GL-240115V1|X6526-GL|Infinix-X6526|720|1612|270" ;;
  "Infinix Hot 40 Pro")       P="Infinix Hot 40 Pro|Infinix Hot 40 Pro|Infinix|INFINIX|X6837-H8917ABCD-U-GL-240102V1|X6837-GL|Infinix-X6837|1080|2460|400" ;;
  "Infinix Note 30")          P="Infinix Note 30|Infinix Note 30|Infinix|INFINIX|X6833B-H8915-U-GL-231010V1|X6833B-GL|Infinix-X6833B|1080|2460|400" ;;
  "Samsung Galaxy S24 Ultra") P="Galaxy S24 Ultra|SM-S928B|samsung|samsung|UP1A.231005.007.S928BXXU1AXBA|e3qxxx|e3q|1080|2340|420" ;;
  "Samsung Galaxy S23")       P="Galaxy S23|SM-S911B|samsung|samsung|TP1A.220624.014.S911BXXU2BWLA|dm1qxxx|dm1q|1080|2340|420" ;;
  "Samsung Galaxy A54 5G")    P="Galaxy A54 5G|SM-A546E|samsung|samsung|TP1A.220624.014.A546EXXU5CXA1|a54xnsxx|a54x|1080|2340|400" ;;
  "Samsung Galaxy A15")       P="Galaxy A15|SM-A155F|samsung|samsung|UP1A.231005.007.A155FXXU2AXB1|a15xx|a15|1080|2340|400" ;;
  "Samsung Galaxy M34 5G")    P="Galaxy M34 5G|SM-M346B|samsung|samsung|TP1A.220624.014.M346BXXU3AWK1|m34xnsxx|m34x|1080|2340|400" ;;
  "vivo V29")                 P="vivo V29|V2250|vivo|vivo|V2250_A_1.9.12.1|V2250|V2250|1080|2400|400" ;;
  "vivo V27")                 P="vivo V27|V2231|vivo|vivo|V2231_A_1.8.6.3|V2231|V2231|1080|2400|400" ;;
  "vivo Y36")                 P="vivo Y36|V2247|vivo|vivo|V2247_A_1.5.10.2|V2247|V2247|1080|2408|400" ;;
  "vivo Y27")                 P="vivo Y27|V2249|vivo|vivo|V2249_A_1.4.8.1|V2249|V2249|1080|2388|400" ;;
  "vivo X90 Pro")             P="vivo X90 Pro|V2242|vivo|vivo|V2242_A_1.9.7.4|V2242|V2242|1080|2400|420" ;;
  *) echo "Unknown device: $CHOICE"; exit 1 ;;
esac
IFS='|' read -r MARKET MODEL BRAND MANUF BUILD PNAME CODE W H D <<< "$P"
if [ -n "${BUILD_OVERRIDE:-}" ]; then BUILD="$BUILD_OVERRIDE"; fi
{
  echo "DEVICE_MARKET=$MARKET"
  echo "DEVICE_MODEL=$MODEL"
  echo "DEVICE_BRAND=$BRAND"
  echo "DEVICE_MANUF=$MANUF"
  echo "DEVICE_BUILD=$BUILD"
  echo "DEVICE_PNAME=$PNAME"
  echo "DEVICE_CODE=$CODE"
  echo "SCREEN_W=$W"
  echo "SCREEN_H=$H"
  echo "SCREEN_DPI=$D"
  echo "SWIPE_X=$((W/2))"
  echo "SWIPE_Y1=$((H*92/100))"
  echo "SWIPE_Y2=$((H*25/100))"
} >> "$GITHUB_ENV"
echo "Selected: $CHOICE (build: $BUILD)"
