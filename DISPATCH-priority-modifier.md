---
status: done
landed: 77a08e1
---
# DISPATCH — priority-modifier

Replace the hand-ordered Top 5 with an admin-set priority modifier (0–100) per job that adds to the job's score; the Top 5 becomes the five highest-scoring jobs.

Source: Devin, 2026-12-08, grilled in session (Q1–Q5 below are his answers).

## Decisions

1. **Top 5 = the five highest scores.** No pinned list. Drag-to-reorder, the arrows, the `top5_order` config value and the position→level rule (#1 Top … #5 Low, `POSITION_PRIORITIES` in `app/routers/priority.py`) are removed. `POST /top5/reorder` goes away; `/top5/set-priority` is replaced by the modifier endpoint.
2. **Emergencies always win.** In `calculate_priority` (`business_logic.py`), the `all_in_sharpen` and `has_blocked_position` boosts rise from +100 to +1000, so a job at modifier 100 never outranks a stopped line.
3. **Score = level (0–4, unchanged) + modifier (0–100) + automatic boosts.** Levels keep their current values in `config.PRIORITY_VALUES`; the modifier does most of the ranking and levels act as tiebreakers alongside the +1/+2 stock boosts.
4. **Every modifier change needs a reason** and writes a row to the priority change history (old → new value, who, when, reason, source `top5` or `all_jobs`), the same as level changes. The history display must tell level changes and modifier changes apart.
5. **Editable in two places:** the Top 5 tab in `static/admin.html` becomes a ranked view (the five, then the rest of the hot list) with a per-row score breakdown (level + modifier + boosts) and a modifier input; the All Jobs table gets a modifier column beside the level dropdown. Operators see only the resulting order (hot list), not the modifier.

## Defaults stated to Devin, not objected to

- New column `jobs.priority_modifier INTEGER NOT NULL DEFAULT 0`, added in `migrate_database` (`database.py`) the same way existing columns are; every existing job starts at 0.
- Whole numbers only, 0–100 inclusive; the API rejects anything else (422).
- `seed_demo.py` sets a few non-zero modifiers so the demo shows the feature; the guided tour text (`static/js/tour.js`, ranking step and any Top 5 step) and the hot list "How ranking works" text describe the new score.

## Tests

- `calculate_priority`: modifier adds; +1000 emergency beats level 4 + modifier 100 + all stock boosts.
- Top 5 endpoint returns the five highest scores; ties broken as the hot list does today.
- Modifier endpoint: admin only, reason required, range 0–100, history row written; no-op when unchanged.
- Migration: adds the column once, idempotent on a second run, existing rows read 0.
- Update or delete the existing Top 5 reorder tests.

Landing place: `claude/cam-tracking-kiosk-phase1-2GWqO` in `~/Meta/projects/cam-storage`.
Done when: implemented on a branch, full `pytest` suite green with the output pasted, the demo restarted (`systemctl --user restart cam-demo`) showing the new Top 5 tab; may merge if tests are green and the Top 5 tab is checked in the browser.
