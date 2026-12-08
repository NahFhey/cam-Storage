# SPEC — Analytics "Needs action" cards

You are in a git worktree of the CAM Tracking Kiosk: FastAPI + SQLite (aiosqlite) backend, plain HTML/JS frontend (`static/*.html`, `static/js/*.js`, `static/css/styles.css`). Work only in this worktree. Do not commit. Do not edit any `DISPATCH-*.md` file or `CODEX_PROVENANCE.jsonl`. Do not touch `.venv` (a symlink to the shared virtualenv). No new dependencies.

## Background
A demo evaluation found the Analytics page (`static/analytics.html`, routes in `app/routers/analytics.py`) shows only tables and charts; a supervisor has to hunt for exceptions. The owner wants a row of "Needs action" cards at the very top of Analytics, before the KPIs, charts and tables, each with a count and a tap-through to the filtered list. The kiosk will be a station touchscreen, so the cards and every new button are touch-sized (at least 48 px tall; `.btn` is 48 px and `--tap` is 56 px in `styles.css`). Phones are out of scope.

Existing pieces to reuse, not copy:
- Ranking: `generate_all_jobs_ranked` / `generate_hot_list` in `business_logic.py` return each job with the emergency flags `all_in_sharpen` and `has_blocked_position` (plus `blocked_waiting_on_refill`); `PRIORITY_EMERGENCY_KEYS` and `PRIORITY_BOOST_RULES` name the two emergency rules, whose labels are "all tools in Sharpen" and "blocked cam position". A "stopped line" is a job with either emergency flag. The Hot List (`static/hot-list.html`) already lists every stopped line (commit e957635).
- Refill forecast: `GET /api/analytics/refill-forecast` (SQL in `app/routers/analytics.py`) lists open lifespans by `percent_used`; the page's forecast table marks rows `>= 90` red (`row-danger`) and `>= 70` amber, and `UI.lifeSeverity` in `static/js/ui.js` uses the same 90/70 bands.
- Sharpen dwell: `cam_items.status_updated_at` is the time a cam entered its current station (written on every station change, restored by undo).

## Decisions (made by the owner; do not redesign)
1. **Three cards, in this order, at the top of Analytics:**
   - **Stopped lines**: jobs with an emergency boost ("all tools in Sharpen" or "blocked cam position"). Compute from the ranking code's flags (call the ranking function; do not write a second copy of the rule in SQL or JS). Card sub-text names the two rules in double quotes, coloured with `U.keyword('emergency', '"all tools in Sharpen"')` style chips, matching house wording.
   - **Tools near end of life**: open lifespans from the existing refill forecast at or above its existing red threshold, 90 % of material life used. Extract the forecast query into one shared function used by both the existing forecast endpoint and the card (the forecast endpoint's output must not change). Put the 90 in one Python constant in `config.py` (`NEAR_END_OF_LIFE_PERCENT = 90`) and return it in the response, so the card text renders the number from data.
   - **Long waits in Sharpen**: cams currently in Sharpen whose `status_updated_at` is older than a threshold; default 24 hours, a config value `SHARPEN_LONG_WAIT_HOURS` in `config.py` read from the environment variable of the same name (integer, default 24). Return the threshold in the response and render it from data.
2. **Zero is shown, not hidden.** A card with count 0 shows a calm "None" state (muted, e.g. a check icon and "None right now"), same size and position, not a warning colour.
3. **Tap-through to the filtered list:**
   - Stopped lines → the Hot List filtered to stopped lines: `/static/hot-list.html?filter=stopped`. The Hot List reads the parameter, shows only jobs with an emergency flag, and shows a visible, touch-sized "Showing stopped lines only · Show all" control that clears the filter (updates the URL). Without the parameter the Hot List is unchanged.
   - Near end of life and Long waits → a filtered list on the Analytics page itself: tapping the card shows a panel directly under the card row listing those tools (tool id via `U.toolId`, job title, station, and `% life used` with `U.meter` for end of life / time in Sharpen via `U.timeAgo` or hours for long waits), each row tapping through to that job's detail page (`/static/job-detail.html?id=`). Tapping the same card again, or a Close button, hides the panel. Reflect the open panel in the URL hash (`#needs-eol`, `#needs-sharpen`) so a link opens it.
   - Each card is a `<button>` or `<a>` (keyboard and screen-reader reachable), with its count as large text.
4. **One endpoint**: `GET /api/analytics/needs-action` returns
   `{"stopped_lines": {"count", "jobs": [{job_id, s_number, title, all_in_sharpen, has_blocked_position, blocked_waiting_on_refill}]}, "near_end_of_life": {"count", "threshold_percent", "tools": [...forecast rows]}, "long_sharpen_waits": {"count", "threshold_hours", "tools": [{cam_item_id, job_id, s_number, title, set_no, cam_no, status_updated_at, hours_in_sharpen}]}}`. Lists are sorted most urgent first (ranking order; highest `percent_used`; longest wait). No pagination; counts are the full counts.
5. **Styling**: reuse existing card/stat/chart and colour styles (`.card`, `.stat`, `.grid`, `.badge`, `.flag`, `.muted`, `.kw-*`, theme variables). A non-zero card may use the existing danger/warning variables (`--danger`/`--danger-soft`, `--warning`/`--warning-soft`) as accents. No new border-radius, letter-spacing or border-width values; any new colour comes from existing CSS variables so the light and dark themes both work. Escape everything inserted as HTML (`U.esc`).
6. The cards refresh with the page's existing Refresh button and period picker (the cards ignore the period: they are current state).

## Tests (pytest; every writable path a temp path — read `tests/conftest.py`, use its fixtures)
Add `tests/test_analytics_callouts.py`. Cover:
- Each card's count against seeded data: seed a temp database with `seed_demo` (or build the cases by hand) and assert `stopped_lines.count` equals the number of ranked jobs with `all_in_sharpen or has_blocked_position` computed independently in the test from `cam_items` (not by calling the same helper), `near_end_of_life.count` equals the forecast rows with `percent_used >= 90`, and `long_sharpen_waits.count` equals cams in Sharpen with `status_updated_at` older than 24 h, computed in the test.
- Boundary cases built by hand: a lifespan at 89.9 % is out and 90.0 % is in; a Sharpen cam at 23 h is out and 25 h is in; changing `config.SHARPEN_LONG_WAIT_HOURS` (monkeypatch) changes the count; a database with nothing to act on returns three zero counts and empty lists.
- The forecast endpoint's output is unchanged for the same data (compare against the old query's output, kept as a literal in the test).
- Tap-through filters: `static/analytics.html` links the stopped-lines card to `hot-list.html?filter=stopped` and opens `#needs-eol` / `#needs-sharpen` panels; `static/hot-list.html` reads `filter=stopped` and filters on the emergency flags it already receives; each list row links to `job-detail.html?id=`.

## Gates — do not merge, reorder or compress these gates
Run every command in the foreground and wait for it; never background a command and check later. No questions will be asked: if something is genuinely undecidable, stop and put `BLOCKED: <what>` in the summary; do not guess. If a capability is missing, write `DEGRADED: <capability> — <what was done instead>`.

1. `.venv/bin/python -m pytest -q tests/test_analytics_callouts.py` passes; paste the summary line and name the test covering each bullet of the Tests list.
2. `.venv/bin/python -m pytest -q` (the full suite) passes; paste the summary line. Run it once, at the end.
3. Real-world run: seed a temp database with `seed_demo`, and with a TestClient paste `GET /api/analytics/needs-action` (trim each list to its first 3 items but keep the counts), and the `s_number` list of `GET /api/hot-list` rows with an emergency flag, to show the counts agree.
4. Malformed input: `SHARPEN_LONG_WAIT_HOURS=abc` and `=-5` at import: say what happens (it must fail loudly at startup with a message naming the variable, or fall back with a logged warning; pick one, state which, and test it).
5. `node --check` on every changed `static/js/*.js` file and on the inline scripts of every changed HTML page, extracted to temp files. Paste the output.
6. `git diff --stat` pasted.

## Final summary
End with one line per gate: `GATE n PASS: <the evidence>` (or FAIL). A summary missing a gate line is a failed dispatch. Then one paragraph on design decisions, especially how stopped lines reuse the ranking flags and how the forecast query is shared. List every file you changed or created.
