#!/usr/bin/env bash
# File:   zh-flash.sh
# Brief:  Flash the ZigbeeHUB ESP32 controller on the raspberry from
#         firmware/dist artifacts (optionally at a given commit).
# Author: Mistress-Lukutar
# Date:   2026-12-23
# Version: v1.0.0
set -euo pipefail

REPO="${ZH_REPO:-$HOME/Synth-home}"
VENV="$HOME/.local/share/zh/esptool-venv"
ESPTOOL="$VENV/bin/esptool"
SERVICE="zigbeehub-webui.service"
TARGET_SHA="${1:-}"

log() { echo "$(date -Is) zh-flash: $*"; }

TMP_DIR=""
if [ -z "$TARGET_SHA" ]; then
    TARGET_SHA=$(git -C "$REPO" rev-parse HEAD)
    DIST_SRC="$REPO/firmware/dist"
else
    if ! git -C "$REPO" cat-file -e "$TARGET_SHA:firmware/dist/manifest.json" 2>/dev/null; then
        log "no firmware/dist/manifest.json at $TARGET_SHA - nothing to flash"
        exit 1
    fi
    # Extract the artifacts committed at $TARGET_SHA into a temp dir.
    TMP_DIR=$(mktemp -d)
    trap 'rm -rf "$TMP_DIR"' EXIT
    git -C "$REPO" archive "$TARGET_SHA" firmware/dist | tar -x -C "$TMP_DIR"
    DIST_SRC="$TMP_DIR/firmware/dist"
fi

MANIFEST="$DIST_SRC/manifest.json"
if [ ! -f "$MANIFEST" ]; then
    log "no firmware/dist/manifest.json at $TARGET_SHA - nothing to flash"
    exit 1
fi

# The artifacts are valid at $TARGET_SHA when the manifest commit is an
# ancestor of it and no firmware source changed in between (dist/ and the
# build script itself do not affect the binary).
MANIFEST_COMMIT=$(python3 -c "import json; print(json.load(open('$MANIFEST', encoding='utf-8-sig'))['commit'])")
if ! git -C "$REPO" merge-base --is-ancestor "$MANIFEST_COMMIT" "$TARGET_SHA" ||
   ! git -C "$REPO" diff --quiet "$MANIFEST_COMMIT" "$TARGET_SHA" -- firmware \
       ':(exclude)firmware/dist' ':(exclude)firmware/build_and_flash.ps1'; then
    log "dist artifacts are stale at $TARGET_SHA (built at $MANIFEST_COMMIT) - skipping flash"
    exit 1
fi

# Flatten the manifest layout into esptool offset/file argument pairs.
mapfile -t FLASH_FILES < <(python3 - "$MANIFEST" <<'PY'
import json
import sys

manifest = json.load(open(sys.argv[1], encoding='utf-8-sig'))
for item in manifest["files"]:
    print(item["offset"])
    print(item["path"])
PY
)

CHIP=$(python3 -c "import json; print(json.load(open('$MANIFEST', encoding='utf-8-sig')).get('chip', 'esp32c6'))")
PORT=$(python3 -c "import json; print(json.load(open('$MANIFEST', encoding='utf-8-sig')).get('port', '/dev/ttyACM0'))")

log "flashing $TARGET_SHA via $PORT (service stopped during flash)"
sudo -n systemctl stop "$SERVICE"
sleep 1
cd "$DIST_SRC"
"$ESPTOOL" --chip "$CHIP" -p "$PORT" write_flash \
    --flash-mode dio --flash-size 4MB --flash-freq 80m \
    "${FLASH_FILES[@]}"
log "flash done, restarting $SERVICE"
sudo -n systemctl restart "$SERVICE"