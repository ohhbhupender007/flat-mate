# FlatMate - step-by-step guide (idea to launch)

## 1. Idea
Problem: people sign leases with strangers and discover clashes later (sleep time, cleanliness, smoking, budget).
Solution: a lifestyle profile -> match % -> chat -> ID verification -> meet first -> move in.
Two sides: **Seekers** (need a room/flatmate) and **Hosts** (have a room). **Admin** keeps it safe.

## 2. Scope (v1 = what is built)
Sign up/login for seeker and host - temporary 24 h logins - profile (budget, area, sleep, cleaning, smoking, pets) -
match score with breakdown - discover with filters - map of rooms and flatmates - chat - ID verification - meet-first requests - admin panel.

## 3. Design decisions
- Match score (0-100): budget 30, area 20, sleep 20 (wraps midnight), cleaning 15, smoking 10, pets 5.
- Privacy: flatmates appear on the map at area level only; ID verification stores only the last 4 characters.
- Meeting requests need messages from BOTH people first (chat before meeting).
- Stack: Python stdlib + SQLite + plain HTML/JS. Chosen so it runs anywhere with zero setup.

## 4. Build order used
1. Database schema -> 2. auth + sessions -> 3. profile + matching -> 4. discover/map -> 5. chat + meetings -> 6. verification + admin ->
7. UI -> 8. tests -> 9. review and fix -> 10. maintenance -> 11. docs.

## 5. Test and debug
- `python tests/test_api.py` covers auth, validation, rate limit, guest expiry, matching math, permissions, chat-before-meet, admin flow, SQL injection/XSS strings, backup.
- Bugs found and fixed during the build are listed in CHANGELOG.md.
- Manual checklist: log in as each role - edit profile - add a listing and tap the map - chat both ways - request and accept a meeting - submit and approve an ID - let a temp login expire.

## 6. Deploy (when ready)
1. Pick a host (Render, Railway, or a small VPS). Set `HOST=0.0.0.0` and `PORT` as the host requires.
2. Put HTTPS in front (the host's built-in HTTPS, or Caddy/nginx). Never run public traffic over plain HTTP.
3. Use a persistent disk for `flatmate.db` (set `FM_DB=/data/flatmate.db`), otherwise data is lost on redeploy.
4. Change the admin password, delete demo accounts, then back up daily (automatic) and copy backups off the machine.
5. This server is fine for a pilot (hundreds of users). For more traffic move to PostgreSQL and run behind gunicorn/uvicorn.

## 7. Roadmap (not built yet)
Real OTP phone login - Aadhaar/DigiLocker verification through a licensed provider - photo upload - push/WhatsApp notifications -
websockets - ratings and reports - payments/deposits - mobile app. Get legal advice on handling ID data before collecting more than the last 4 characters.
