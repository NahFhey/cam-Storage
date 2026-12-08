#!/bin/bash
# CAM Tracking Kiosk - database backup, safe while the server is running.
#
# Uses SQLite's online backup API (a plain `cp` of a live database can copy
# a half-written state). Keeps the newest $KEEP backups.
#
# Usage: ./backup_db.sh            (run nightly from cron, see INSTALL_RASPBERRY_PI.md)
# Overridable: CAM_DB_PATH, CAM_DRAWINGS_DIR, BACKUP_DIR, KEEP

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
DB_PATH="${CAM_DB_PATH:-$APP_DIR/cam_tracking.db}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/cam-backups}"
KEEP="${KEEP:-30}"
DRAWINGS_DIR="${CAM_DRAWINGS_DIR:-$(dirname "$DB_PATH")/drawings}"

if [ ! -f "$DB_PATH" ]; then
    echo "ERROR: database not found: $DB_PATH" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR" || exit 1
BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd)"
PREVIOUS="$(find "$BACKUP_DIR" -maxdepth 1 -name 'cam_tracking_*.db' -printf '%T@ %p\n' | sort -rn | head -n 1 | cut -d' ' -f2-)"
TARGET="$BACKUP_DIR/cam_tracking_$(date +%Y%m%d_%H%M%S_%N).db"

python3 - "$DB_PATH" "$TARGET" <<'EOF' || exit 1
import sqlite3
import sys

source = sqlite3.connect(sys.argv[1])
target = sqlite3.connect(sys.argv[2])
with target:
    source.backup(target)
ok = target.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
target.close()
source.close()
if not ok:
    sys.exit("ERROR: backup failed its integrity check")
EOF

if [ -d "$DRAWINGS_DIR" ]; then
    PREVIOUS_DRAWINGS=""
    if [ -n "$PREVIOUS" ]; then
        PREVIOUS_DRAWINGS="${PREVIOUS%.db}.drawings"
    fi
    if command -v rsync >/dev/null 2>&1; then
        LINK_ARGS=()
        if [ -n "$PREVIOUS" ] && [ -d "$PREVIOUS_DRAWINGS" ]; then
            LINK_ARGS=(--link-dest="$PREVIOUS_DRAWINGS")
        fi
        rsync -a --checksum "${LINK_ARGS[@]}" "$DRAWINGS_DIR/" "${TARGET%.db}.drawings/" || exit 1
    else
        python3 - "$DRAWINGS_DIR" "${TARGET%.db}.drawings" "$PREVIOUS_DRAWINGS" <<'EOF' || exit 1
import filecmp
import os
from pathlib import Path
import shutil
import sys

source, target = map(Path, sys.argv[1:3])
previous = Path(sys.argv[3]) if sys.argv[3] else None

def copy_or_link(src, dst):
    old = previous / Path(src).relative_to(source) if previous else None
    if old and old.is_file() and not old.is_symlink() and filecmp.cmp(src, old, shallow=False) and (
            os.stat(src).st_mode, os.stat(src).st_mtime_ns) == (old.stat().st_mode, old.stat().st_mtime_ns):
        os.link(old, dst)
        return dst
    return shutil.copy2(src, dst)

shutil.copytree(source, target, copy_function=copy_or_link, symlinks=True)
EOF
    fi
else
    mkdir "${TARGET%.db}.drawings" || exit 1
fi

echo "Backed up to $TARGET"

# Remove all but the newest $KEEP backups
find "$BACKUP_DIR" -maxdepth 1 -name 'cam_tracking_*.db' -printf '%T@ %p\n' \
    | sort -rn | tail -n +"$((KEEP + 1))" | cut -d' ' -f2- | while IFS= read -r old_backup; do
        rm -rf -- "${old_backup%.db}.drawings"
        rm -f -- "$old_backup"
    done
