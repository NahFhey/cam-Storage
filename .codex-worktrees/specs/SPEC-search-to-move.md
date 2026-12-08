# SPEC — Search to move: act on a search result, and "Did you mean" when nothing matches

You are in a git worktree of the CAM Tracking Kiosk: FastAPI + SQLite (aiosqlite) backend, plain HTML/JS frontend (`static/*.html`, `static/js/*.js`, `static/css/styles.css`). Work only in this worktree. Do not commit. Do not edit any `DISPATCH-*.md` file or `CODEX_PROVENANCE.jsonl`. Do not touch `.venv` (a symlink to the shared virtualenv). No new dependencies (Python or JS).

## Background
The kiosk will be a station touchscreen. A demo evaluation found that the Search page (`static/search.html`, backed by `GET /api/search` in `app/routers/analytics.py`) is weaker than the Entry lookup on the home page (`static/index.html` + `static/js/entry.js`): there is no "did you mean" help when nothing matches, and no quick path from a result into the move workflow. Entry resolves typed input with `resolve_entry` / `parse_manual_entry` in `entry_parser.py` and opens either the move screen (`showMove`, one tool) or the picker (`showPicker`, a whole job or set; tapping a cam or set there opens the move screen). Entry already accepts a deep link `index.html?q=<entry>` that runs the lookup on load (bottom of `entry.js`).

Observed today:
- Search `S1843` (or any S-number one digit off a real one) shows "No matches" with no suggestion.
- Search `S1793 SET1 CAM2` finds the tool (via `resolve_entry`) but the Jobs list is empty, because the jobs query only does `LIKE` on the raw text.
- Job result rows only open the job detail page; there is no way to start moving that job's tools from Search.
- Tool rows have a small `btn-sm` "Move" link; `btn-sm` is 38 px tall, too small for a touchscreen.

## Decisions (made by the owner; do not redesign)
1. **Every tool row gets a one-tap action that opens that tool in Entry's move screen**, the same screen the Entry lookup uses. Reuse Entry's flow (e.g. the existing `index.html?q=` deep link with the tool's exact entry `S-set-cam`); do not build a second move UI. Confirm by test or by reading `entry.js` that the deep link for an exact tool lands on the move screen, not the picker.
2. **Job rows** keep opening the job, and also get a one-tap "Move tools" action that opens that job in Entry (the whole-job picker, via the same deep link with the S-number), from which any tool or set is one more tap. Opening the job stays available (row tap and/or an "Open job" button).
3. **Search accepts the same input formats as Entry** (`1793-1-2`, `S1793 SET1 CAM2`, `S1793-C2-SET1`, `1793 1 2`, a whole job `1793` / `S1793`) by reusing `entry_parser.py` (`parse_manual_entry` / `resolve_entry`). When the input resolves to a job, that job is in the Jobs results too (once, not duplicated), alongside the existing S-number/title `LIKE` matches. Keep the current response shape (`query`, `jobs`, `cam_items`) and add fields; do not rename or remove any.
4. **No matches → "Did you mean"**: when both `jobs` and `cam_items` are empty, `GET /api/search` returns `suggestions`: up to 5 closest jobs, each `{id, s_number, title}`, ranked by simple edit distance on the S-number digits (ignore a leading `S`/`s`) and by prefix/word match on titles; no new dependency (write a small Levenshtein or use `difflib`). Only offer reasonable matches: an S-number suggestion needs an edit distance of at most 2 (or a shared prefix of at least 3 digits); a title suggestion needs a title word starting with the query word or within edit distance 1–2 of a query word of 4+ letters. Return `suggestions: []` when there are results or nothing is close. The page shows "Did you mean" with each suggestion as a tappable button (S-number in the house `U.toolId` style plus title) that searches that S-number. Keep the existing "No matches for …" empty state text above it.
5. **Touch sizes**: every new or changed button on the Search page is at least the `.btn` height (48 px; `.btn-lg` uses `--tap` = 56 px). Do not use `btn-sm` for the new actions. Buttons inside a clickable row must stop the row's click from also firing.

## House style (keep it)
User-facing wording elsewhere uses "Priority Level", "Top 5 Modifier", rule names in double quotes, and `U.keyword(kind, text)` chips (`.kw-*`). Search already shows "Priority Level" for jobs; keep it. Reuse existing classes (`.btn`, `.btn-primary`, `.btn-lg`, `.badge`, `.muted`, `.table`, `.card`, `U.emptyState`, `U.toolId`, `U.icon`). No new border-radius, letter-spacing or border-width values; any new colour uses existing CSS variables so light and dark themes both work. Escape everything inserted as HTML (`U.esc`); build URLs with `encodeURIComponent`.

## Tests (pytest; every writable path a temp path — read `tests/conftest.py` and use its `client` fixture)
Add `tests/test_search_to_move.py`. Cover:
- Parser reuse: for a seeded job with cams, each of `1793-1-2`, `S1793 SET1 CAM2`, `S1793-C2-SET1`, `1793 1 2` returns that exact tool in `cam_items` **and** the job in `jobs` exactly once; `1793` / `S1793` returns the job and its tools.
- Did you mean: a near-miss S-number (one digit changed, one digit dropped, one transposition) returns the real job first in `suggestions`; a title typo (e.g. `brakket` for "bracket") suggests the job; an unrelated query (`zzzz`, `99999999`) returns `suggestions == []`; a query with results returns `suggestions == []`; at most 5 suggestions.
- The result action links to the right tool: `static/search.html` builds the tool action from the tool's own `s_number`, `set_no` and `cam_no` into `/static/index.html?q=`; job rows link both to `job-detail.html?id=` and to `index.html?q=` with the S-number; the new actions are not `btn-sm`. Also assert, by reading `static/js/entry.js`, that the `?q=` deep link runs the same `lookup` as typing (so an exact entry opens `showMove`).
- Existing search tests in `tests/` still pass unchanged (name them).

## Gates — do not merge, reorder or compress these gates
Run every command in the foreground and wait for it; never background a command and check later. No questions will be asked: if something is genuinely undecidable, stop and put `BLOCKED: <what>` in the summary; do not guess. If a capability is missing, write `DEGRADED: <capability> — <what was done instead>`.

1. `.venv/bin/python -m pytest -q tests/test_search_to_move.py` passes; paste the summary line and name the test covering each bullet of the Tests list.
2. `.venv/bin/python -m pytest -q` (the full suite) passes; paste the summary line. Run it once, at the end.
3. Real-world run: seed a temp database with `seed_demo` (see `seed_demo.py`) and, with a TestClient, paste the JSON of `GET /api/search` for: a real seeded S-number in `S<n> SET1 CAM1` form, a near miss of a seeded S-number (one digit changed), a title typo of a seeded title, and `zzzz`.
4. Malformed input: paste the status and body of `GET /api/search?q=` (empty), `?q=%20%20`, `?q=S`, `?q=--1--`, and a 500-character query. None may return 500.
5. `node --check` on every changed `static/js/*.js` file and on the inline script of every changed HTML page, extracted to a temp file. Paste the output.
6. `git diff --stat` pasted.

## Final summary
End with one line per gate: `GATE n PASS: <the evidence>` (or FAIL). A summary missing a gate line is a failed dispatch. Then one paragraph on design decisions, especially the suggestion ranking and thresholds, and how a tool row reaches the move screen. List every file you changed or created.
