#!/usr/bin/env bash
# Nightly PostgreSQL + media backup. Usage: DATABASE_URL=postgres://... MEDIA_ROOT=... scripts/backup_db.sh [dest_dir]
set -euo pipefail
DEST="${1:-./backups}"; STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST"
pg_dump --format=custom --file="$DEST/db-$STAMP.dump" "$DATABASE_URL"
tar -czf "$DEST/media-$STAMP.tar.gz" -C "${MEDIA_ROOT:-./media}" .
find "$DEST" -type f -mtime +14 -delete   # keep 14 days
echo "Backup written to $DEST ($STAMP)"
