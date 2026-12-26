# Rules (ORCH-4334)

`rules.html`: the Rules page, as the dashboard draws it from `/api/rules` (`orch config changes --json --did`), on
demo data: Severin, Anna, a helper on ORCH-3120 and orch itself. The owner picked draft B (one timeline) on ORCH-4109.
Looks come only from the master (`.rlog-*` in `widgets.css`, gallery "Rule changes timeline"). Open it from a static
server rooted at the repo.

- States through the shared Preview switcher (`?state=`): loaded, loading, empty (nothing changed yet: one card, what
  helpers may do here, with "No changes yet", ORCH-4802), error, and a filter with no match (`nomatch`). `?did=1` starts with "Show what the rules did" on.
- The page name is `RULES_PAGE_NAME` in `src/orch_dashboard/web/pages/rules-name.js`; the dashboard and this mockup both
  read it (menu word, title, top bar). Rename it there only.
- What a rule did shows only with the switch on and only under Everyone. The bottom list holds only areas with no
  change recorded yet.
- Phone (390): the filters stack and a row is two lines.
