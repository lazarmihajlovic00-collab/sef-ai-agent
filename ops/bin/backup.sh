#!/usr/bin/env bash
# Nightly backup: database + mock SEF inbox + control value of the audit log, to S3.
set -euo pipefail
. "$(dirname "$0")/common.sh"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dir="$(mktemp -d)"
finish() {
    local code=$?
    rm -rf "$dir"
    [ "$code" = 0 ] || report backup fail "exit code $code, see: journalctl -u sef-backup"
}
trap finish EXIT

# Last audit row, read BEFORE the dump: it must exist, unchanged, in every later copy.
sql "select id || ' ' || hash from audit_log order by id desc limit 1" > "$dir/audit_head"
[ -s "$dir/audit_head" ] || { echo "the audit log is empty, refusing to back up" >&2; exit 1; }

compose exec -T db pg_dump -U postgres -Fc sef > "$dir/sef.dump"
compose exec -T db pg_restore --list < "$dir/sef.dump" > /dev/null      # a cut-off file fails here
compose exec -T app tar -C /app/data -czf - . > "$dir/inbox.tgz"
(cd "$dir" && sha256sum sef.dump inbox.tgz audit_head > SHA256SUMS)

# SHA256SUMS goes last: restore.sh ignores a backup without it, so a half-finished upload is never used.
for f in sef.dump inbox.tgz audit_head SHA256SUMS; do
    aws s3 cp --only-show-errors "$dir/$f" "s3://$BACKUP_BUCKET/$stamp/$f"
done
report backup ok "$stamp, $(du -sh "$dir" | cut -f1)"
