#!/usr/bin/env bash
# Every 5 minutes. Few checks, each tied to a risk; the backup reports for itself (backup.sh).
# `monitor.sh` never stops at the first problem: one broken thing must not hide another.
set -uo pipefail
. "$(dirname "$0")/common.sh"

# Site: the whole path a user takes (name, certificate, nginx, login, app, database).
health="$(curl -fsS -m 20 -u "$MONITOR_USER:$MONITOR_PASSWORD" "https://$SITE/api/health" 2>&1)"
if [ $? -eq 0 ]; then report site ok "answers"; else report site fail "$health"; fi

# Disk: a full disk stops the database.
used="$(df --output=pcent / | tail -1 | tr -dc 0-9)"
if [ "$used" -lt 85 ]; then report disk ok "$used% used"; else report disk fail "$used% used"; fi

# Certificate: renewal is automatic at 30 days, so under 14 means that renewal is broken.
# If nothing answers at all, the site check has already said so.
cert="$(openssl s_client -connect "$SITE:443" -servername "$SITE" </dev/null 2>/dev/null | openssl x509 2>/dev/null)"
if [ -n "$cert" ]; then
    end="$(openssl x509 -noout -enddate <<< "$cert")"
    if openssl x509 -noout -checkend $((14 * 86400)) <<< "$cert" > /dev/null; then
        report certificate ok "$end"
    else
        report certificate fail "$end"
    fi
fi

# Sync and AI: asked directly on this server, so a problem in nginx does not raise three alarms.
if h="$(curl -fsS -m 20 http://127.0.0.1:8000/api/health 2>&1)"; then
    age="$(jq -r '.minutes_since_good_sync // 99999' <<< "$h")"
    if [ "$age" -le 60 ]; then report sync ok "$age min ago"; else report sync fail "last good sync $age min ago"; fi
    ai="$(jq -r .ai_failures_last_sync <<< "$h")"
    if [ "$ai" = 0 ]; then report ai ok "no failures"; else report ai fail "$ai lines booked by rules"; fi
else
    report sync fail "app does not answer: $h"
fi
