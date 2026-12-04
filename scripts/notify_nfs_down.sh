#!/usr/bin/env bash
# Email when the NFS share the runs publish to (/mnt/jbod_localdisk) goes down while a
# run is in progress, and once more when it comes back.
#
# A run dir (<staging>/<instrument>/xR*) is in progress when it has .auto_launched
# (cron started `pixi run all`) but is missing .published_ok or one of the HPC3 backup
# markers, or when it holds .post_publish.lock. A held host-wide .pipeline_all.lock also
# counts. With no run in progress the script exits without checking anything.
#
# One DOWN email per outage (state file $STATE_DIR/.nfs_down.state), one reminder after
# REMIND_AFTER_MIN minutes, one "back up" email listing runs that still need a manual
# `pixi run publish` (a failed publish is not retried by cron).
#
# Cron calls the copy in /staging/nextcloud/testing_illumina/.src (every 5 min):
#   */5 * * * * /staging/nextcloud/testing_illumina/.src/notify_nfs_down.sh >> /staging/nextcloud/testing_illumina/.src/notify_nfs_down.log 2>&1  # nfs-watch
#
# Addresses come from the environment, loaded from $STAGING_ROOT/.env and ~/.env
# (never hardcoded here):
#   NFS_WATCH_TO    recipient (required)
#   NFS_WATCH_CC    cc (optional; one address unless send_email.py splits lists)
#   NFS_WATCH_FROM  sender (optional; defaults to EMAIL_SENDER, which must match
#                   the GMAIL_APP_PASSWORD account)
#
# Overridable for testing: NFS_MOUNT, STAGING_ROOT, STATE_DIR, SEND_EMAIL_PY,
# SEND_EMAIL_DRY_RUN=1 (send_email.py prints instead of sending).

set -uo pipefail

NFS_MOUNT="${NFS_MOUNT:-/mnt/jbod_localdisk}"
NFS_PROBE="${NFS_PROBE:-$NFS_MOUNT/nextshare}"
STAGING_ROOT="${STAGING_ROOT:-/staging/nextcloud/testing_illumina}"
STATE_DIR="${STATE_DIR:-$STAGING_ROOT/.src}"
SEND_EMAIL_PY="${SEND_EMAIL_PY:-$STAGING_ROOT/.src/send_email.py}"
REMIND_AFTER_MIN="${REMIND_AFTER_MIN:-120}"

STATE="$STATE_DIR/.nfs_down.state"
REMINDED="$STATE_DIR/.nfs_down.reminded"

# Same secret loading as notify_staging_deletable.sh: GMAIL_APP_PASSWORD lives in ~/.env.
set -a
for f in "$STAGING_ROOT/.env" "$HOME/.env"; do [ -f "$f" ] && . "$f"; done
set +a

log() { echo "$(date '+%F %T') $*"; }

SENDER="${NFS_WATCH_FROM:-${EMAIL_SENDER:-}}"
RECIPIENT="${NFS_WATCH_TO:-}"
CC="${NFS_WATCH_CC:-$SENDER}"
if [ -z "$SENDER" ] || [ -z "$RECIPIENT" ]; then
  log "ERROR: set NFS_WATCH_TO and NFS_WATCH_FROM (or EMAIL_SENDER) in $STAGING_ROOT/.env or ~/.env"
  exit 1
fi

lock_held() {  # true if another process holds an flock on $1
  [ -f "$1" ] || return 1
  ! flock -n "$1" true 2>/dev/null
}

# Active runs, one "<run_id>: <what it is waiting on>" line each.
active_runs() {
  local d id missing
  shopt -s nullglob
  for d in "$STAGING_ROOT"/*/xR*/; do
    d="${d%/}"; id="$(basename "$d")"
    [ -f "$d/.auto_launched" ] || continue
    missing=()
    [ -f "$d/.published_ok" ] || missing+=(publish)
    [ -f "$d/.post_raw_backup.done" ] || missing+=(raw_backup)
    [ -f "$d/.post_processed_backup.done" ] || missing+=(processed_backup)
    lock_held "$d/.post_publish.lock" && missing+=("backup in progress")
    [ ${#missing[@]} -gt 0 ] && echo "$id: waiting on ${missing[*]}"
  done
  lock_held "$STAGING_ROOT/.pipeline_all.lock" && echo "(pixi run all in progress: .pipeline_all.lock held)"
}

# Runs whose publish failed: started but never published. Cron won't retry these.
unpublished_runs() {
  local d
  shopt -s nullglob
  for d in "$STAGING_ROOT"/*/xR*/; do
    d="${d%/}"
    [ -f "$d/.auto_launched" ] && [ ! -f "$d/.published_ok" ] && echo "$d"
  done
}

nfs_ok() {
  mountpoint -q "$NFS_MOUNT" 2>/dev/null || [ -n "${NFS_SKIP_MOUNTPOINT:-}" ] || return 1
  timeout 15 stat -f "$NFS_PROBE" >/dev/null 2>&1
}

html_list() { sed 's/&/\&amp;/g; s/</\&lt;/g; s/^/<li><code>/; s/$/<\/code><\/li>/'; }

send() {  # subject, html body
  local body; body="$(mktemp "${TMPDIR:-/tmp}/nfs_watch_XXXXXX.html")"
  printf '%s\n' "$2" > "$body"
  local rc=0
  python3 "$SEND_EMAIL_PY" "$SENDER" "$RECIPIENT" "$1" "$body" none "$CC" || rc=$?
  rm -f "$body"
  return $rc
}

server="$(findmnt -n -o SOURCE "$NFS_MOUNT" 2>/dev/null | cut -d: -f1)"

if nfs_ok; then
  [ -f "$STATE" ] || exit 0
  since="$(cat "$STATE")"
  mins=$(( ( $(date +%s) - $(date -d "$since" +%s 2>/dev/null || date +%s) ) / 60 ))
  pending="$(unpublished_runs)"
  todo="<p>No run is waiting on a manual publish.</p>"
  if [ -n "$pending" ]; then
    todo="<p>These runs started but never published. Cron will not retry them. In each:</p>
<pre>pixi run publish &amp;&amp; touch .published_ok</pre><ul>$(echo "$pending" | html_list)</ul>"
  fi
  if send "[BCL Convert] NFS $NFS_MOUNT back up (down ${mins}m)" \
"<html><body style=\"font-family:Arial,sans-serif;font-size:14px\">
<p><b>$NFS_MOUNT</b> is responding again (down since $since, about ${mins} min).</p>
$todo</body></html>"; then
    rm -f "$STATE" "$REMINDED"
    log "UP after ${mins}m; recovery email sent"
  else
    log "UP after ${mins}m; recovery email FAILED, will retry"
  fi
  exit 0
fi

# Mount is down. Only alert while a run is in progress.
runs="$(active_runs)"
[ -n "$runs" ] || exit 0

if [ -f "$STATE" ]; then
  [ -f "$REMINDED" ] && exit 0
  since="$(cat "$STATE")"
  mins=$(( ( $(date +%s) - $(date -d "$since" +%s 2>/dev/null || date +%s) ) / 60 ))
  [ "$mins" -ge "$REMIND_AFTER_MIN" ] || exit 0
  subject="[BCL Convert] NFS $NFS_MOUNT STILL DOWN (${mins}m)"
  first=0
else
  since="$(date '+%F %T')"
  subject="[BCL Convert] NFS $NFS_MOUNT DOWN (runs: $(echo "$runs" | grep -o '^xR[^:]*' | paste -sd, -))"
  first=1
fi

dmesg_tail="$(dmesg 2>/dev/null | grep -i 'nfs' | tail -5)"
ping_out="n/a"
[ -n "$server" ] && ping_out="$(ping -c1 -W2 "$server" 2>&1 | tail -2)"

if send "$subject" \
"<html><body style=\"font-family:Arial,sans-serif;font-size:14px\">
<p><b>$NFS_MOUNT</b> (${server:-unknown server}) is not responding on $(hostname) since $since.
Publish (rsync to the share) and the processed backup will fail until it is back.</p>
<p>Runs in progress:</p><ul>$(echo "$runs" | html_list)</ul>
<p>ping ${server:-}:</p><pre>${ping_out//</&lt;}</pre>
<p>dmesg (nfs):</p><pre>${dmesg_tail:-not readable}</pre>
<p>When the mount is back you get another email listing any run that needs
<code>pixi run publish &amp;&amp; touch .published_ok</code>.</p>
</body></html>"; then
  if [ "$first" -eq 1 ]; then echo "$since" > "$STATE"; log "DOWN; alert sent ($runs)"
  else touch "$REMINDED"; log "STILL DOWN; reminder sent"; fi
else
  log "DOWN; alert email FAILED, will retry next tick"
fi
