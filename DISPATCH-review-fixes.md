---
status: done
landed: c0b99c4
---
# DISPATCH — review-fixes

Fix the confirmed findings from the Fable code review of `a38f12d..1ac2dfb` (2026-12-08). Finding 1 (demo uploads) is already fixed in f32e609. Finding 7 (Top 5 membership changes leave no audit row) stays as is: Devin decided reorders need no history.

Source: Devin, 2026-12-08: "Yes, fix them" (everything except finding 7).

## Fixes

2. **Oversized request bodies rejected before they are read.** FastAPI writes multipart bodies to `/tmp` before auth runs (drawing upload `app/routers/drawings.py`, database import `app/routers/system.py`). Add an ASGI middleware that rejects by declared `Content-Length` before reading: about 25 MB for drawing uploads, a limit tied to `MAX_DB_IMPORT_BYTES` plus margin for import, and a small limit for both in `DEMO_MODE` (they are refused there anyway). Also handle a missing `Content-Length` with chunked bodies: count bytes as they stream and abort past the limit. 413 response.
3. **No fixed default admin PIN.** `ensure_default_admin` (`database.py`) creates `admin` with PIN 1234 and logs it. Instead generate a random 6-digit PIN on first creation, log it once at WARNING with a clear "write this down" message, and require a PIN change at the admin's first login (a `must_change_pin` flag, a change-PIN screen before anything else). Update `README.md`, `QUICKSTART.md` and `INSTALL_RASPBERRY_PI.md`, which mention the default PIN. The demo is unaffected (seed replaces the user); keep it so.
4. **Migration must not zero modifiers when no Top 5 list is stored.** In `_reset_non_top5_modifiers` (`database.py`), when `top5_list` is missing, first seed it from the current ranking (five highest non-emergency scores, modifiers included, same rule as the first-run seeding in `app/routers/priority.py`; one shared function, not a copy), store it, then reset only jobs outside it. An unreadable list still counts as empty but is logged.
5. **Migration must not crash with no admin user.** `admin_id, = ...fetchone()` fails when no user has role admin. Fall back to any user, and if there are no users skip the history rows but still reset; never block startup.
6. **SVG check on parsed values.** `app/drawings.py`: parse the SVG and check decoded attribute values (entity-decoded `javascript:`), and reject `foreignObject`, external `href`/`xlink:href` (anything but `#` fragments and `data:image/`), `<style>` with `@import` or `url(` to an external host. Keep the CSP and `nosniff` and add a test that pins the served CSP header.
8. **Numbers that can drift.**
   - Add the "all tools in Sharpen" + "blocked cam position" pairing (+2000) to `PRIORITY_ALWAYS_WITH` so the help page and Hot List box explain it like the +4 pairing.
   - Build the tour's ranking step text (`static/js/tour.js`) from `API.priorityRules()` instead of hard-coded "Low 0 to Top 4" and "+1000".
9. **Data handling.**
   - `seed_demo.py`: delete demo drawing files after the reset transaction commits, not before.
   - `backup_db.sh`: hard-link unchanged drawing files between nightly backups (`rsync --link-dest` or `cp -al`) instead of full copies; keep the prune correct.
   - `POST /api/resolve-entry` with an overlong number (`1793-99999999999999999999-1`) returns 500 (`OverflowError`); return 400 like `/api/search` does, and share the guard.

## Tests (each fails before its fix)

Middleware 413 before the body is stored (assert no temp file appears), with and without Content-Length; random first-run PIN, no 1234, forced change flow; migration seeds the list instead of zeroing; migration with zero admins starts; SVG bypasses rejected and CSP header pinned; tour text from the rules endpoint (JS text check or a small browser check); demo reset order; resolve-entry 400.

Landing place: `claude/cam-tracking-kiosk-phase1-2GWqO` in `~/Meta/projects/cam-storage`.
Done when: full `pytest` green with output pasted, browser check of the first-login PIN change on a scratch non-demo instance and the tour step on the demo, merged (not pushed), demo restarted and reset, this DISPATCH done.
