# FlatMate - find flatmates who actually live like you

Flatmate/room matching for Indian cities (seeded for Bengaluru). Seeker + Host + Admin logins, temporary guest logins,
profile, match %, offline map, chat, ID verification (last 4 only), "meet first" requests.
Python standard library only - no installs, no build step.

## Run
- Windows: double-click `run.bat`  - Mac/Linux: `./run.sh`  - then open http://localhost:8000
- Tests: `python tests/test_api.py` (16 tests)

## Demo logins
| Who | Email | Password |
|---|---|---|
| Seeker | kabir@demo.in (also ananya, rohan, meera, vikram, sana @demo.in) | Demo@1234 |
| Host | host.priya@demo.in (also host.arjun, host.lakshmi, host.sam @demo.in) | Demo@1234 |
| Admin | admin@flatmate.app | Admin@1234 |
| Temporary | "Temp login" buttons on the login screen | expires after 24 h |

**Before going public: change the admin password and delete the demo accounts** (see docs/MAINTENANCE.md).
Folders: `server.py` (API + maintenance), `static/` (UI), `tests/`, `docs/`.
