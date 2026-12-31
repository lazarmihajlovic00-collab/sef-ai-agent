#!/usr/bin/env bash
# Restore a backup from S3 and prove that it is complete. Usage: restore.sh <stamp|latest> [--force]
# Refuses to replace a database that has invoices, unless --force is given.
set -euo pipefail
. "$(dirname "$0")/common.sh"
start=$SECONDS
want="${1:?usage: restore.sh <stamp|latest> [--force]}"

if [ "$want" = latest ]; then
    want="$(aws s3 ls --recursive "s3://$BACKUP_BUCKET/" | awk '$4 ~ /\/SHA256SUMS$/ {print $4}' | sort | tail -1 | cut -d/ -f1)"
    [ -n "$want" ] || { echo "no complete backup in s3://$BACKUP_BUCKET" >&2; exit 1; }
fi
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
aws s3 cp --only-show-errors --recursive "s3://$BACKUP_BUCKET/$want/" "$dir/"
(cd "$dir" && sha256sum --quiet -c SHA256SUMS)
echo "backup $want downloaded, checksums match ($((SECONDS - start)) s)"

compose up -d --wait db
if [ "$(sql "select to_regclass('public.invoices') is not null")" = t ] && [ "$(sql 'select count(*) from invoices')" != 0 ] \
    && [ "${2:-}" != --force ]; then
    echo "this database already has invoices; add --force to replace it" >&2
    exit 1
fi

compose stop app
# Into a new database first, so that a restore that fails leaves the old one untouched.
DB=postgres sql "drop database if exists sef_new with (force)"
DB=postgres sql "create database sef_new owner sef_app"
compose exec -T db pg_restore -U postgres -d sef_new --exit-on-error < "$dir/sef.dump"
read -r id hash < "$dir/audit_head"
[ "$(DB=sef_new sql "select hash from audit_log where id = $id")" = "$hash" ] \
    || { echo "audit row $id is not the one recorded at backup time" >&2; exit 1; }
DB=postgres sql "drop database if exists sef with (force)"
DB=postgres sql "alter database sef_new rename to sef"

compose run --rm -T --no-deps --entrypoint tar app -C /app/data -xzf - < "$dir/inbox.tgz"
compose up -d app
for _ in $(seq 60); do curl -fsS -o /dev/null http://127.0.0.1:8000/api/health 2>/dev/null && break; sleep 1; done
curl -fsS http://127.0.0.1:8000/api/health; echo
audit="$(compose exec -T app sef-agent verify-audit)"
echo "$audit"
[ "$audit" = "audit chain OK" ] || exit 1
echo "restored $want: $(sql 'select count(*) from invoices') invoices, last audit event $(sql 'select max(ts) from audit_log')"
echo "time to recover: $((SECONDS - start)) s"
