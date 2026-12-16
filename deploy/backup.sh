#!/usr/bin/env bash
# Nightly encrypted backup: database dump + photos/PDFs, kept 14 days locally,
# and copied off the server with rclone if a remote called "offsite" is set up.
# Run as root from cron:  10 2 * * *  /opt/b2b-safety/app/deploy/backup.sh
set -euo pipefail
DATA_DIR=/var/lib/b2b-safety
OUT=/var/backups/b2b-safety
PASS_FILE=/root/.b2b-backup-pass   # make with: openssl rand -base64 32 > /root/.b2b-backup-pass && chmod 600 /root/.b2b-backup-pass
STATUS=$DATA_DIR/backup-status.json
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$OUT"
umask 077

sudo -u postgres pg_dump -Fc b2b \
  | gpg --batch --yes --pinentry-mode loopback --passphrase-file "$PASS_FILE" --symmetric --cipher-algo AES256 \
  -o "$OUT/db-$STAMP.dump.gpg"
tar -C "$DATA_DIR" -cz files \
  | gpg --batch --yes --pinentry-mode loopback --passphrase-file "$PASS_FILE" --symmetric --cipher-algo AES256 \
  -o "$OUT/files-$STAMP.tgz.gpg"
find "$OUT" -type f -mtime +14 -delete

OFFSITE=false
if command -v rclone >/dev/null && rclone listremotes 2>/dev/null | grep -q '^offsite:'; then
  rclone copy "$OUT" offsite:b2b-safety-backups --max-age 25h && OFFSITE=true
fi
printf '{"last_backup_at": "%s", "last_backup_offsite": %s}\n' "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" "$OFFSITE" > "$STATUS"
chown b2b:b2b "$STATUS"
echo "Backup done: $STAMP (offsite: $OFFSITE)"
# Restore test (do this every quarter): see DEPLOY.md, "Restore a backup".
