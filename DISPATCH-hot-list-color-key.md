---
status: ready
blocked-by: [hot-list-fixes]
---
# DISPATCH — hot-list-color-key

Show the keyword color key on the Hot List itself, next to the table, so the colors are explained where they are used.

Source: demo evaluation 2026-12-08 ("Color is used for priority, but the key is not always visible in context"); Devin said queue it.

Defaults: a compact one-line key (Priority Level, Top 5 Modifier, "automatic boost rule", emergency boost, Score) above or beside the Hot List table, reusing the `.kw-*` chips and the help page's key markup (one home: extract a shared helper in `static/js/ui.js` rather than copy HTML), with a link to "How the priority score works". Also show it on the admin Top 5 tab above the breakdowns. Both themes.

Done when: key visible on the Hot List and Top 5 tab in both themes, full `pytest` green, merged (not pushed), demo restarted; DISPATCH done.
