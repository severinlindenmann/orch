Rules: R6 (one design system), R4.2 (no new user-facing nouns without the owner), design system rules in
workspace/src/orch_ui/static/DESIGN.md (rule 3: a draft keeps its new looks in ONE draft.css in its own folder).

# ORCH-4397 drafts: stops per account and model, and which account each helper started on

## What the owner asked (his words, 27 Nov, ORCH-2382)
"the usage add-on knows every subscription the user signed in, reads each one's live usage, lets the user set a
stop percent per account and model, and helpers start on the account with room (fallback order set by the user).
Shows the split on the usage page."
Ticket note: "Settings > Helper tab: a Stop at row per window and per model the switcher reports for each
subscription. Usage page: which account each helper started on today and why."

## What exists (read these first, do not change them)
- Mockup Settings > Your helper: workspace-addons/dashboard/mockup/settings/settings-helper.html
- Mockup Usage page (overview) and its edit mode: workspace-addons/dashboard/mockup/usage/usage.html, usage-rules.html
- Real Usage page code: workspace-addons/usage/src/orch_usage/web/usage.js (edit mode: per account at most two
  limits, 5-hour or week window, a percent; order; kinds of work "For"; model; end)
- Master kit: workspace/src/orch_ui/static/ (gallery.html, DESIGN.md, components.css, widgets.css). Use its classes.
- Earlier draft folder as a pattern: workspace-addons/dashboard/mockup/settings/draft-4146/ (index.html with links
  to each draft, draft.css, data.js, draft.js).

## Data the switcher gives per Claude subscription
5-hour window % and its reset, week window % and its reset, and a week window per model it reports (today only
Fable; possibly Opus later). A stop is "stop starting helpers on this account at N %" per window, and per model
("stop starting Fable helpers here at 48 %; other models keep starting here"). A missing model window never blocks.

Realistic demo data (workspace "Demo", no real addresses or names of people):
- 1 NORTHWIND (main, in use): 5-hour 74 %, resets in 1 h 32 min; week 61 %, resets Mon 09:00; Fable week 47 %,
  stop Fable at 48 %; no 5-hour stop; week stop none.
- 2 HARBOR (second): 5-hour 12 %; week 38 %, stop week at 40 %; Fable week 22 %, stop Fable at 50 %; 5-hour stop 90 %.
- 3 Claude API key 1 (API credit, $ per month; not a subscription: no model rows, shown for the fallback only).
Helpers started today (for the page split), with ticket key, title, model, account and why:
- 08:02 DM1-41 "Fix login timeout" Sonnet on NORTHWIND (first in your order, room)
- 09:15 DM1-44 "New price page draft" Fable on NORTHWIND (Fable 31 %, under its 48 % stop)
- 11:40 DM1-47 "Logo variants" Fable on HARBOR (NORTHWIND Fable at 48 %, its stop)
- 12:05 DM1-48 "Export CSV" Opus on NORTHWIND (Fable stop does not apply to Opus)
- 13:30 DM1-50 "Weekly report" Haiku on HARBOR (NORTHWIND 5-hour at 90 %... pick one consistent story)
- running now: 3 (mark which)
Make the numbers tell one consistent story.

## Build
Three clearly different, clickable drafts, static HTML in THIS folder (draft-4397/), each a full page with the real
shell (sidebar, topbar) copied from the mockup pages, linking the master kit by relative path (one level deeper
than the mockup pages: ../../../../../workspace/src/orch_ui/static/...). Each draft has TWO screens: (1) where the
stops are set, (2) the Usage page with the per-account split. index.html lists the three drafts with one line each.
- A "Settings rows": stops live in Settings > Your helper as a new section "Subscriptions" — per account a card,
  per window and per model a "Stop at" row (percent input, used-now bar, reset). Usage page: each subscription tile
  gets "Started today" with the helpers on it and a one-line why.
- B "Stop on the bar": stops are set on the Usage page itself, a marker on each window bar (5-hour, week, Fable)
  you set by clicking a percent; Settings > Your helper shows a short read-only summary with a link. Usage page:
  a "Today" list of starts, grouped by account, each with its why.
- C "One table": Settings > Your helper gets one compact table, accounts as rows, windows and models as columns,
  each cell "used / stop". Usage page: a split bar (how many starts per account today) above a plain list of starts
  with the why.
Plain words for non-technical users, no typed confirm words, one click. Words: "Stop at", "Started today", "why";
no new nouns beyond those. Dark theme as the mockup. Works at 1280, 1920 and 390 px (phone: stacked, no sideways
scroll). Empty state: "No helper started today." A model window the switcher does not report: no row.
New looks only in draft-4397/draft.css. Do not edit any file outside draft-4397/.

## Check
Open each screen in a headless Chromium (Playwright launch() with args ['--use-mock-keychain',
'--password-store=basic'], never a profile folder) at 1280, 1920 and 390, from a static server rooted at the repo
(python3 -m http.server <port 8780-8799 that is free> --bind 127.0.0.1 --directory <repo root>; kill only the PID you
started). Save pictures to draft-4397/shots/<draft>-<screen>-<width>.png. Look at every picture yourself and fix
overlaps, cut text, sideways scroll at 390.

## Report
The list of files, the pictures, and per draft one line on what is good and what is weak.

Out of scope: product code (usage.js, dashboard pages), the master kit, other mockup pages, any orch command that
writes, git commit or push.
