---
status: done
landed: 67782c0
---
# DISPATCH — search-to-move

From a search result, go straight to acting on it; and help when nothing matches.

Source: demo evaluation 2026-12-08 ("no fuzzy matching feedback, no 'did you mean', and no quick path from a search result into the move workflow beyond 'Move Job'. The Entry lookup is stronger."); Devin said queue it.

Defaults:
- Every tool row in Search results gets a one-tap action that opens that tool in the same move screen the Entry lookup uses (reuse Entry's flow; no second move UI). Job rows keep "Move Job" and also open the job.
- Search accepts the same input formats as Entry (`1793-1-2`, `S1793 SET1 CAM2`, whole job) by reusing `entry_parser.py`.
- No matches → "Did you mean" with the closest S-numbers/titles (simple edit distance or prefix match over jobs; no new dependency), each tappable.
- Touch-friendly sizes for the new buttons (the kiosk will be a station touchscreen).

Tests: parser reuse, did-you-mean suggestions for a near-miss S-number, the result action links to the right tool.
Done when: checked in the browser on the demo, full `pytest` green, merged (not pushed), demo restarted; DISPATCH done.
