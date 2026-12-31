# shellcheck shell=bash
# Shared by the scripts in this folder. Not run on its own.
OPS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a; . "$OPS/.env"; set +a
export AWS_DEFAULT_REGION="${AWS_REGION:-eu-central-1}"

compose() { docker compose --project-directory "$OPS" -f "$OPS/compose.yml" "$@"; }
sql() { compose exec -T db psql -U postgres -d "${DB:-sef}" -AtXq -v ON_ERROR_STOP=1 -c "$1"; }

# report <check> <ok|fail> <message>: print it, and tell healthchecks.io if a key is set.
# If this server dies, the reports stop, and that silence is what raises the alarm.
report() {
    local suffix=""
    [ "$2" = ok ] || suffix="/fail"
    echo "$1: $2: $3"
    [ -z "${HC_PING_KEY:-}" ] && return 0
    curl -fsS -m 10 --retry 3 -o /dev/null --data-raw "$3" \
        "${HC_URL:-https://hc-ping.com}/$HC_PING_KEY/$1$suffix?create=1" || echo "$1: could not send the report" >&2
}
