# Running the SEF agent as a service

The [risk self-assessment](../docs/risk/README.md) set six conditions before a pilot. This folder works on the ones
that are about operations: a persistent database, a backup with a proven restore, and a failure that does not
stop everything. It is a **test service with synthetic invoices** on one small server.

**State:** the scripts were tested on a local Ubuntu 24.04 with a stand-in for S3. They have not yet run on a cloud server.
Measured results will be added here once they have.

```
browser ──443──> nginx (HTTPS, login) ──127.0.0.1:8000──> app ──> PostgreSQL (no open port)
                                                            ^
systemd timers:  sync every 15 min ─────────────────────────┘
                 backup every night ──> S3 (this server can add backups, not delete them)
                 monitor every 5 min ──> healthchecks.io ──> e-mail
```

| File | Purpose |
|---|---|
| `compose.yml`, `db/init.sh` | App and database: data in volumes, app account is not a superuser, memory and log limits |
| `nginx/sef.conf` | HTTPS, login, and the login name passed to the audit log |
| `systemd/` | Three jobs and their timers |
| `bin/backup.sh`, `bin/restore.sh` | Backup to S3; restore that refuses to overwrite data and checks what it restored |
| `bin/monitor.sh` | Site, disk, certificate, sync, AI service |
| `aws/backup-policy.json` | The only AWS rights the server has |
| [RUNBOOK.md](RUNBOOK.md) | What to do when an alarm comes |
| [incidents/](incidents/TEMPLATE.md) | One page per incident |

## Decisions

- **Monitoring by silence.** Every check reports to an outside service. If the whole server dies, the reports stop and that raises the alarm. A check that only runs on the server could not say so.
- **Few alarms, each tied to a risk.** Site, sync and AI (R11), disk and backup (R10), certificate (R13). CPU has none, because nobody would do anything about it.
- **The backup carries a control value.** The last row of the audit log is noted before each dump, outside the database. A restore fails if that row is missing or different (R09).
- **No AWS keys on the server.** It has a role that may add and read backups in one bucket. Versioning keeps the old copy if a file is overwritten.
- **Port 8000 is bound to 127.0.0.1.** Docker opens its ports past the `ufw` firewall, so a firewall rule alone would not hide the app.

## Not solved here

- The login is one list in nginx, without roles. The requester and the approver can still be the same person (condition 1).
- The AI assistant's database queries do not have their own read-only account, and there is no contract with an AI provider (condition 6).
- One server: while it is down, the service is down. Up to a day of approvals can be lost between backups. Invoices can be pulled from SEF again, approvals cannot.
- The `sef` account can use Docker, which in effect means root on this server.
