#!/usr/bin/env bash
# Nightly online SQLite backup for GrowPlay.
# Uses sqlite3's .backup, which is safe while the server is running.
# Usage: scripts/backup.sh   (env: GROWPLAY_DB, GROWPLAY_BACKUP_DIR, GROWPLAY_BACKUP_RETAIN_DAYS)
set -euo pipefail

DB="${GROWPLAY_DB:-/opt/growplay/growplay.db}"
DEST_DIR="${GROWPLAY_BACKUP_DIR:-/opt/growplay/backups}"
RETAIN_DAYS="${GROWPLAY_BACKUP_RETAIN_DAYS:-14}"

command -v sqlite3 >/dev/null 2>&1 || { echo "sqlite3 is required" >&2; exit 1; }
[ -f "$DB" ] || { echo "database not found: $DB" >&2; exit 1; }

mkdir -p "$DEST_DIR"
OUT="$DEST_DIR/growplay-$(date +%F).db"
TMP="$OUT.tmp"

rm -f "$TMP"
sqlite3 "$DB" ".backup '$TMP'"

# Only keep the file if it passes an integrity check.
if [ "$(sqlite3 "$TMP" "PRAGMA integrity_check;")" != "ok" ]; then
  rm -f "$TMP"
  echo "integrity check failed for backup of $DB" >&2
  exit 1
fi
mv "$TMP" "$OUT"

find "$DEST_DIR" -name 'growplay-*.db' -mtime +"$RETAIN_DAYS" -delete
echo "$OUT"
