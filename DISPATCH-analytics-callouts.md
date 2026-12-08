---
status: done
landed: 5c03ce9
---
# DISPATCH — analytics-callouts

Put "needs action" cards at the top of Analytics, before the tables, so a supervisor sees exceptions first.

Source: demo evaluation 2026-12-08 ("clear 'action needed' callouts would make the page more actionable for a supervisor"); Devin said queue it.

Defaults: a row of cards, each with a count and a tap-through to the filtered list:
- Stopped lines (jobs with an emergency boost: "all tools in Sharpen" or "blocked cam position"), using the ranking code's flags, not a second copy of the rule.
- Tools near end of life (from the existing refill forecast; use its existing threshold).
- Long waits in Sharpen (cams in Sharpen longer than a threshold; default 24 h, a config value).
Cards with zero show a calm "none" state, not hidden. Use existing chart/color styles; both themes.

Tests: each card's count against seeded data; the tap-through filters.
Done when: checked in the browser on the demo, full `pytest` green, merged (not pushed), demo restarted; DISPATCH done.
