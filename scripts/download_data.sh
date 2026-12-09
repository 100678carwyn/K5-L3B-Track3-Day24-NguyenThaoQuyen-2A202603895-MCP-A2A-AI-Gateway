#!/usr/bin/env sh
# Tải bộ case của bài Day 26 và giải nén vào thư mục gốc repo.
#   sh scripts/download_data.sh
# Cần: curl (hoặc wget), unzip, và sha256sum hoặc shasum.
set -eu

DATA_VERSION="v1"
ASSET="day26-cases-${DATA_VERSION}.zip"
SHA256="044202732154a06308149616d6823bb31b37e32ce8597c6d711e118787e441eb"
URL="https://github.com/VinUni-AI20k/K5-L3-Track3-Day26-MCP-A2A-AI-Gateway/releases/download/data-${DATA_VERSION}/${ASSET}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Tải ${ASSET} ..."
if command -v curl >/dev/null 2>&1; then
  curl -fL --retry 3 -o "$TMP/$ASSET" "$URL"
elif command -v wget >/dev/null 2>&1; then
  wget -q -O "$TMP/$ASSET" "$URL"
else
  echo "Cần curl hoặc wget." >&2; exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL="$(sha256sum "$TMP/$ASSET" | cut -d' ' -f1)"
else
  ACTUAL="$(shasum -a 256 "$TMP/$ASSET" | cut -d' ' -f1)"
fi
if [ "$ACTUAL" != "$SHA256" ]; then
  echo "Sai mã kiểm tra SHA-256 (tệp hỏng hoặc không đúng phiên bản): $ACTUAL" >&2; exit 1
fi

command -v unzip >/dev/null 2>&1 || { echo "Cần cài unzip." >&2; exit 1; }
unzip -oq "$TMP/$ASSET" -d "$ROOT"
echo "Đã giải nén vào $ROOT: case-set.json, inputs/, mock-data/world.json"

if command -v day26 >/dev/null 2>&1; then
  (cd "$ROOT" && day26 validate-inputs)
else
  echo "Kích hoạt .venv rồi chạy: day26 validate-inputs"
fi
