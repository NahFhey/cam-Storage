---
status: done
landed: d14c68a
---
# DISPATCH — set-top5-popup

Make the Top 5 workable with 50+ jobs: a "Set Top 5" popup where an admin swaps jobs in and out of five slots by typing a job number, and emergency jobs are kept out of the Top 5 entirely.

Source: Devin, 2026-12-08, grilled in session after reviewing the priority-modifier build (`DISPATCH-priority-modifier.md`, landed 77a08e1). His answers below.

## Decisions

1. **Top 5 tab shows only the five**, plus a "Set Top 5" button. The full ranked list of every job is removed from the tab; the full list and its Modifier column stay in the All Jobs table.
2. **Emergency jobs never appear in the Top 5.** A job with an `all_in_sharpen` or `has_blocked_position` boost (the +1000 boosts) is excluded from `/api/top5`; it appears only on the Hot List (where it still ranks at the top). The Top 5 is the five highest-scoring non-emergency jobs.
3. **"Set Top 5" popup** lists the current five as five rows: job (S-number + title) and modifier.
   - Click a row's job to clear it, then type; a dropdown lists jobs whose S-number (or title) matches what is typed, and the admin picks one.
   - **The modifier belongs to the row:** a job swapped into a row takes that row's modifier value. The admin may still edit the number in the row.
4. **A swapped-out job's modifier goes to 0.**
5. **One Save, one reason.** Save asks for a single reason (required) covering every change in the popup; each modifier change (including the 0s for swapped-out jobs) is written as its own `kind='modifier'` history row with that reason, source `top5`. All changes apply in one transaction.

## Defaults stated to Devin, not objected to

- The dropdown excludes jobs already in the five (other rows) and emergency jobs.
- The ranking still decides the order: after saving, if the resulting Top 5 differs from the five the popup set (a job outside them has a higher score), show a message naming the job(s) that got in instead.
- The single-job modifier endpoint (`PUT /api/jobs/{id}/priority-modifier`) stays for the All Jobs table. Add a batch endpoint for the popup (admin only, same 0–100 integer validation, reason required, atomic).
- The job search for the dropdown filters server-side or from the `all_jobs` list already returned; it must stay usable with 50+ jobs (typing narrows instantly, keyboard selection works: arrows + Enter, Esc closes).
- Seed/demo and tour text (`seed_demo.py`, `static/js/tour.js`) updated to match: the tour's Top 5 step points at the Set Top 5 button.

## Tests

- `/api/top5` excludes emergency jobs; returns five non-emergency jobs by score.
- Batch endpoint: swap gives the new job the row's modifier and sets the old job to 0; one reason, one history row per change; rejects missing reason, out-of-range or non-integer values, unknown jobs, duplicate jobs, emergency jobs; rolls back entirely on any error.
- Hot list still includes emergency jobs at the top.
- Existing priority-modifier tests still pass (update the ones that assumed the full list on the Top 5 tab).

Landing place: `claude/cam-tracking-kiosk-phase1-2GWqO` in `~/Meta/projects/cam-storage`.
Done when: full `pytest` green with output pasted, popup checked in the browser on the demo (swap a job, see history rows, see warning case), merged (not pushed), demo restarted and reset, this DISPATCH marked done.
