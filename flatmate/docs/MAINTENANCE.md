# Maintenance

## Automatic (while the server runs)
- Hourly: delete expired sessions and expired guest accounts (and their chats/meetings), trim audit log older than 90 days.
- Daily: database backup into `backups/` (newest 7 kept).
- `GET /api/health` returns `{"ok": true}` - point an uptime monitor at it.
- Log file: `app.log`.

## Manual commands
- Backup now: `python server.py backup`
- Cleanup now: `python server.py cleanup` (or Admin tab -> Run cleanup now)
- Restore: stop the server, copy a file from `backups/` over `flatmate.db`, start again.

## Before going public (do once)
1. Log in as admin and change the password (or run: delete the admin row and create a new one with a strong password via a small script).
2. Remove demo accounts: `sqlite3 flatmate.db "DELETE FROM users WHERE email LIKE '%@demo.in';"`
3. Set `HOST=0.0.0.0`, use HTTPS, and keep `flatmate.db`, `backups/` and `app.log` out of any public folder.

## Weekly / monthly
- Weekly: check Admin tab for pending verifications; skim `app.log` for errors; copy a backup off the machine.
- Monthly: update Python, test restoring a backup, review audit log for odd admin actions.
- Known limits: chat uses 5 s polling; rate limits are in memory (reset on restart); one process only.
