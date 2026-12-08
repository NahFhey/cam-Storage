---
status: done
landed: e957635
---
# DISPATCH — hot-list-fixes

Fix the Hot List gaps found in review: stopped lines missing from the Hot List, the Top 5 Modifier living outside the Top 5, overlapping boosts unexplained, and arbitrary tie order.

Source: Devin, 2026-12-08, review of the Hot List system in session; his answers below. Builds on `DISPATCH-top5-admin-list.md` (af2b12d) and `DISPATCH-priority-explainer.md` (70cc84e) and the wording change a8ad96f.

## Decisions

1. **Every stopped line is on the Hot List.** `_HOT_LIST_FILTER` (`business_logic.py`) also admits any job with an emergency (`all_in_sharpen` or `has_blocked_position`), even with nothing in Sharpen. When a blocked position's copies are all in Refill (none in Sharpen), the row says "Blocked: waiting on Refill" so nobody looks for cams to sharpen. The help page and Hot List box say the Hot List shows everything that needs attention, stopped lines first.
2. **Only Top 5 jobs carry a Top 5 Modifier.** It is set only in the Set Top 5 popup. The All Jobs Top 5 Modifier column becomes read-only (show the value; no editor, no save), and `PUT /api/jobs/{id}/priority-modifier` is removed or refuses with a clear message pointing to the popup. Leaving the Top 5 resets the modifier to 0 (as now). Migration: any job not in the stored Top 5 list with a non-zero modifier is reset to 0, with a history row (`kind='modifier'`, reason "Not in the Top 5", source `migration`).
3. **Modifier strength unchanged:** 0–100, adds to the Hot List score. Jobs outside the Top 5 rank by Priority Level and tooling boosts only.
4. **Smaller points:**
   - Overlapping boosts: points unchanged. The help page and Hot List box say "no cabinet stock with active set" always comes with "no sets ready", so together they add +4.
   - No modifier expiry.
   - Tie-break: same score and same Priority Level → the job whose oldest cam has waited longest in Sharpen first (use the time each cam entered Sharpen; `oldest_update` is the starting point but check it really means time in Sharpen, not any station). Jobs with nothing in Sharpen (stopped by Refill) sort after those with Sharpen waits at the same score, then by S-number for a stable order.

## Tests

- A job blocked only by Refill, nothing in Sharpen, appears on the Hot List at the top with the Refill label; a normal job with nothing in Sharpen still does not.
- The All Jobs modifier can't be edited; the single-job endpoint refuses; the popup still sets and resets modifiers.
- Migration resets non-Top-5 modifiers once, writes history, is idempotent.
- Tie-break order, including the stable S-number fallback.
- Help page / priority-rules text covers the +4 pairing and the stopped-line rule; existing tests updated.

Landing place: `claude/cam-tracking-kiosk-phase1-2GWqO` in `~/Meta/projects/cam-storage`.
Done when: full `pytest` green with output pasted, Hot List and All Jobs checked in the browser on the demo (seed or create a Refill-blocked job to show the label), merged (not pushed), demo restarted and reset, this DISPATCH marked done.
