#!/usr/bin/env bash
# Writes server figures for the app's "Server and usage" page. The app only reads this file;
# it never runs commands itself. Run every 5 minutes from root's cron:
#   */5 * * * *  /opt/b2b-safety/app/deploy/server-stats.sh
set -euo pipefail
DATA_DIR=${DATA_DIR:-/var/lib/b2b-safety}
OUT=$DATA_DIR/server-stats.json
DOMAIN=${DOMAIN:-}

read -r disk_total disk_used disk_free < <(df -B1 --output=size,used,avail "$DATA_DIR" | tail -1)
files_bytes=$(du -sb "$DATA_DIR/files" 2>/dev/null | cut -f1 || echo 0)
mem_total=$(awk '/MemTotal/ {print $2*1024}' /proc/meminfo)
mem_avail=$(awk '/MemAvailable/ {print $2*1024}' /proc/meminfo)
cores=$(nproc)
load15=$(awk '{print $3}' /proc/loadavg)
uptime_s=$(awk '{print int($1)}' /proc/uptime)
cert_days=None
if [ -n "$DOMAIN" ]; then
  end=$(echo | timeout 10 openssl s_client -servername "$DOMAIN" -connect "$DOMAIN:443" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2 || true)
  [ -n "$end" ] && cert_days=$(( ( $(date -d "$end" +%s) - $(date +%s) ) / 86400 ))
fi
backup_at=None; backup_off=False
if [ -f "$DATA_DIR/backup-status.json" ]; then
  backup_at=$(python3 -c "import json;print(json.dumps(json.load(open('$DATA_DIR/backup-status.json'))['last_backup_at']))")
  backup_off=$(python3 -c "import json;print(bool(json.load(open('$DATA_DIR/backup-status.json'))['last_backup_offsite']))")
fi
python3 - "$OUT" <<PY
import json, sys
gb = lambda b: round(int(b) / 1e9, 1)
d = {
  "updated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
  "disk_total_gb": gb($disk_total), "disk_free_gb": gb($disk_free),
  "disk_used_pct": round(100 * $disk_used / $disk_total), "files_gb": gb($files_bytes),
  "mem_total_gb": gb($mem_total), "mem_used_gb": gb($mem_total - $mem_avail),
  "mem_used_pct": round(100 * ($mem_total - $mem_avail) / $mem_total),
  "cpu_load_pct": min(100, round(100 * $load15 / $cores)), "uptime_days": $uptime_s // 86400,
  "cert_days_left": $cert_days, "last_backup_at": $backup_at, "last_backup_offsite": $backup_off,
}
json.dump(d, open(sys.argv[1] + ".tmp", "w"))
PY
mv "$OUT.tmp" "$OUT"
chown b2b:b2b "$OUT" 2>/dev/null || true
