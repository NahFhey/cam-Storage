---
status: done
landed: 70cc84e
---
# DISPATCH — priority-explainer

An in-depth "How the priority score works" page in the kiosk, separate from the guided tour, so admins and operators can look up exactly why a job ranks where it does.

Source: Devin, 2026-12-08 ("make an in depth on the priority score and how it works, separate from the guided tour"). Built after `DISPATCH-top5-admin-list.md`, whose rules it describes.

## Shape (defaults; Devin asked for the page, not a layout)

- New page `static/priority-help.html` using the app's normal layout and styles, reachable without the tour: a link from the Hot List's "How ranking works" box, from the admin Top 5 tab, and from the help (`?`) menu if there is one. Not a tour step; the tour may link to it but must not depend on it.
- Plain language for shop-floor readers, then the exact numbers. Sections:
  1. **What the score is for**: it orders the Hot List.
  2. **The formula**: score = level + modifier + automatic boosts.
  3. **Level** (Low 0, Medium 1, High 2, Urgent 3, Top 4) and who sets it.
  4. **Modifier** (0–100, admins only, reason required, recorded in history) and why it outweighs level.
  5. **Automatic boosts**: every rule in `calculate_priority` with its points and the plain condition that triggers it (no sets ready, one set ready, no cams in cabinet with an active set, 3+ refills, all tools in Sharpen +1000, blocked cam position +1000).
  6. **Emergencies**: why +1000, and that they always top the Hot List.
  7. **Top 5 vs Hot List**: the Top 5 is the admin's own list for the day, in the admin's order; scores, modifiers and emergencies do not change it.
  8. **Worked examples**: three or four jobs with their breakdowns, in the same "0 level + 60 modifier + 1 one set ready = 61" format the admin tab uses.
  9. **Where to see it**: Hot List Score column, admin score breakdown, priority change history.
- **Numbers stay true**: the page must not drift from the code. Either fetch the rules from a small read-only endpoint built from the same source as `calculate_priority` (preferred: one home for the numbers), or pin them with a test that compares the page's numbers to `calculate_priority`.

## Tests

- The page is served and linked from the Hot List and the admin Top 5 tab.
- The numbers shown match `calculate_priority` (endpoint test or page-vs-code test).
- The guided tour still runs without the page.

Landing place: `claude/cam-tracking-kiosk-phase1-2GWqO` in `~/Meta/projects/cam-storage`.
Done when: full `pytest` green with output pasted, page read in the browser on the demo, merged (not pushed), demo restarted and reset, this DISPATCH marked done.
