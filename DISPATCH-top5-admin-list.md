---
status: done
landed: af2b12d
---
# DISPATCH — top5-admin-list

The Top 5 becomes exactly the five jobs the admin sets (daily), in the order the admin sets them. Scores, modifiers and emergencies no longer decide who is in the Top 5 or its order; they only rank the Hot List.

Source: Devin, 2026-12-08, after trying the Set Top 5 popup (`DISPATCH-set-top5-popup.md`, landed d14c68a). Supersedes that item's "Top 5 = five highest non-emergency scores" rule and its displacement warning.

## Decisions

1. **The Top 5 is a stored list**: up to five job ids in admin order. `GET /api/top5` returns those jobs in that order. No other job can enter; there is no `displaced_by` and no warning toast.
2. **Order = the popup's row order.** Row 1 is #1. Modifiers still add to each job's Hot List score but never reorder the Top 5.
3. **Emergencies only affect the Hot List.** A job in the admin's five that becomes an emergency (all in Sharpen, blocked position) stays in its Top 5 slot, shown normally. Emergency jobs may be picked in the popup (remove the exclusion from the dropdown and the batch endpoint).
4. **The popup is unchanged otherwise**: type to swap, the new job takes the row's modifier, the swapped-out job's modifier goes to 0, one reason per save, one history row per change.

## Defaults stated to Devin, not objected to

- On first run (no stored list yet), seed the stored list from the current top five by score, in that order, so nothing visibly changes at deploy.
- Fewer than five is allowed; empty rows show "Not set" on the tab and can be filled in the popup. The popup may also clear a row (removing a job sets its modifier to 0, like a swap).
- The list persists until an admin changes it; the tab shows "Set by <name> at <time>" from the last save. No automatic daily reset.
- Storage: a config value (e.g. `top5_list`, JSON array of job ids) or a small table; a deleted job drops out of the list.
- Tab text: drop the "Scores determine the final order" / "stopped line is handled on the Hot List" wording; say the Top 5 is the admin's list for the day and the modifier feeds the Hot List score. Update the tour's Top 5 steps to match.

## Tests

- `/api/top5` returns exactly the stored jobs in stored order, even when a job outside scores higher, and even when one is an emergency.
- Saving the popup stores the new order; swap modifier rules and history rows as before; a duplicate job is rejected; an emergency job is accepted.
- First-run seeding from the score ranking; idempotent.
- Empty slots and clearing a row.
- Hot List ranking unchanged (modifier still counts, emergencies still on top).

Landing place: `claude/cam-tracking-kiosk-phase1-2GWqO` in `~/Meta/projects/cam-storage`.
Done when: full `pytest` green with output pasted, popup checked in the browser (swap, reorder by putting a job in row 1, emergency job kept in its slot), merged (not pushed), demo restarted and reset, this DISPATCH marked done.
