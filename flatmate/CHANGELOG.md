# Changelog
## v2.0.0 (improvement pass after testing)
- Fixed: database connections were never closed -> now one transaction per request with commit/rollback/close.
- Fixed: flatmate pins in the same area stacked exactly on top of each other and could not be tapped -> spread on a ring (still area-level).
- Fixed: HEAD requests returned an error -> supported (uptime monitors).
- Added: regression tests for pins and HEAD (16 total), headless-browser run of the main UI flows with no JS errors.
## v1.0.0
- First complete version: auth, guest logins, profile, matching, map, chat, meetings, verification, admin, maintenance.
