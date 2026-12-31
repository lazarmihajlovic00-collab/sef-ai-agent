# Runbook

Draft: to be corrected after the first exercises on the real server.

**First, always:** note the time, then look before changing anything.

```bash
cd /opt/sef/ops
docker compose ps                                  # are both containers up?
systemctl --failed; systemctl list-timers 'sef-*'  # did a job fail, or not run?
curl -s http://127.0.0.1:8000/api/health | jq      # the app without nginx
df -h /; free -m
```

| Alarm | Look at | Usual cause and fix |
|---|---|---|
| **site**, health above works | `systemctl status nginx`, `sudo nginx -t`, `sudo tail /var/log/nginx/error.log` | nginx stopped or bad configuration. Fix it, `nginx -t`, then reload |
| **site**, health above fails | `docker compose logs --tail 50 app db` | App or database down. Fix the cause shown in the log, then `docker compose up -d` |
| **site** silent, and everything else too | AWS console: instance state and status checks | Server down. Restart it; if it does not come back, restore on a new one |
| **disk** | `sudo du -xh / --max-depth=2 \| sort -h \| tail`, `docker system df` | Delete what is known to be safe: `docker image prune`, `journalctl --vacuum-size=200M`. Never delete a volume |
| **backup** | `journalctl -u sef-backup -n 30` | Rights, bucket name, disk. Fix, then `sudo systemctl start sef-backup` the same day |
| **certificate** | `sudo certbot certificates`, `sudo certbot renew --dry-run` | Port 80 closed or the name points to another address |
| **sync** | `systemctl status sef-sync.timer`, `journalctl -u sef-sync -n 30` | Timer off, SEF unreachable, database down |
| **ai** | `journalctl -u sef-sync -n 30`, `docker compose logs app` | Provider down or daily limit used. Invoices still arrive, rules book them. Nothing urgent |

An invoice **set aside** is not an outage. The dashboard names it, and it is retried on every sync. If it stays there, the supplier has to send a correct one.

## Restore on an empty server

1. Prepare the server up to and including `ops/.env`, with the role for the bucket. **Do not start the app**: it would fill the empty database with demo data.
2. `docker compose build app`
3. `sudo -u sef bin/restore.sh latest`. It prints the time of the last event, so you know what was lost, and how long it took.
4. nginx, certificate, DNS, timers. Then `sudo systemctl start sef-monitor`.

The time to recover is counted from the first step, not from the start of the script.
