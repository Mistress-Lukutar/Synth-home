#!/usr/bin/env bash
# File:   zh-deploy.sh
# Brief:  Raspberry auto-deploy: pull master, rebuild WebUI on changes and
#         flash the ESP32 controller when firmware artifacts changed.
#         Usage: zh-deploy.sh [--force] [commit-sha]
# Author: Mistress-Lukutar
# Date:   2026-12-23
# Version: v1.0.0
set -euo pipefail

REPO_DIR="$HOME/Synth-home"
WEBUI="$REPO_DIR/WebUI"
BIN_DIR="$HOME/bin"
SERVICE="zigbeehub-webui.service"

FORCE=0
TARGET_SHA=""
for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        *) TARGET_SHA="$arg" ;;
    esac
done

# Self-update from the repo: the timer runs ~/bin/zh-deploy.sh, the repo
# deploy/ directory is the source of truth for both scripts.
for script in zh-deploy.sh zh-flash.sh; do
    if [ -f "$REPO_DIR/deploy/$script" ] &&
       ! cmp -s "$REPO_DIR/deploy/$script" "$BIN_DIR/$script"; then
        cp "$REPO_DIR/deploy/$script" "$BIN_DIR/$script"
        chmod +x "$BIN_DIR/$script"
        if [ "$script" = "zh-deploy.sh" ]; then
            echo "$(date -Is) self-update: re-exec $BIN_DIR/$script $*"
            exec "$BIN_DIR/$script" "$@"
        fi
    fi
done

cd "$WEBUI"
git fetch -q origin master

if [ -n "$TARGET_SHA" ]; then
    # Explicit commit (re-run after an error or a rollback): the mirror must
    # stay clean so the reset cannot discard local edits.
    if [ -n "$(git status --porcelain)" ]; then
        echo "$(date -Is) refusing to reset: local changes present" >&2
        exit 1
    fi
    # Diff against the current mirror state: a rollback must rebuild whatever
    # differs, not just what the target commit touched.
    CHANGED=$(git diff --name-only HEAD "$TARGET_SHA")
    git reset -q --hard "$TARGET_SHA"
    echo "$(date -Is) deploying to explicit commit $TARGET_SHA (force=$FORCE)"
    echo "$CHANGED"
else
    LOCAL=$(git rev-parse HEAD)
    REMOTE=$(git rev-parse origin/master)
    if [ "$LOCAL" = "$REMOTE" ] && [ "$FORCE" -eq 0 ]; then
        exit 0
    fi
    CHANGED=$(git diff --name-only "$LOCAL" "$REMOTE")
    echo "$(date -Is) deploying $LOCAL -> $REMOTE (force=$FORCE)"
    echo "$CHANGED"
    git pull -q --ff-only origin master
fi

# The Pi network is flaky enough that single-shot pip/npm runs abort the
# whole deploy; retry a few times before giving up.
run_with_retry() {
    local attempt
    for attempt in 1 2 3; do
        if "$@"; then
            return 0
        fi
        echo "$(date -Is) step failed (attempt $attempt/3), retrying: $*" >&2
        sleep 5
    done
    return 1
}

# Reinstall dependencies when packaging changed
if [ "$FORCE" -eq 1 ] || echo "$CHANGED" | grep -q "WebUI/pyproject.toml"; then
    run_with_retry "$WEBUI/.venv/bin/pip" install -q -e "$WEBUI"
fi

# Run DB migrations when alembic versions changed
if echo "$CHANGED" | grep -q "WebUI/alembic/"; then
    (cd "$WEBUI" && "$WEBUI/.venv/bin/alembic" upgrade head)
fi

# Rebuild frontend when its sources changed
if [ "$FORCE" -eq 1 ] || echo "$CHANGED" | grep -qE "WebUI/frontend/"; then
    run_with_retry bash -c "cd '$WEBUI/frontend' && npm ci --no-audit --no-fund && npm run build"
fi

# Flash the controller when firmware (or its dist artifacts) changed; zh-flash
# skips by itself when firmware/dist does not match the deployed commit.
if [ "$FORCE" -eq 1 ] || echo "$CHANGED" | grep -qE "^firmware/"; then
    if ! "$BIN_DIR/zh-flash.sh" "$TARGET_SHA"; then
        echo "$(date -Is) flash step failed (details above), continuing" >&2
    fi
fi

sudo -n systemctl restart "$SERVICE"
echo "$(date -Is) redeploy done"