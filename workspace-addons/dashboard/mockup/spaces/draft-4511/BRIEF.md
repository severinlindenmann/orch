Rules: R6 (one design system), R4.2 (no new user-facing nouns beyond "Links"), AGENTS.md section 4 (drafts: own folder, one draft.css, tokens only).

# ORCH-4511: Space Links tab, and searchable, sortable Files and Links

## What the owner wrote (his words, typos kept)
"spaces: add a tab links (where we have all links) then improve files + links tab with search, order by newet first,
let me click order by column then it orders etc.. challegne and improve make me draft"
His screenshot: a Space "Job Bewerbungen Edit Nemeth", Files tab with 26 files grouped per ticket (name, size, age,
Download). Today: no search, no sort, grouped by ticket in a fixed order, Space notes box under the files.

## Build: three clearly different, clickable drafts
Folder: `workspace-addons/dashboard/mockup/spaces/draft-4511/` (worktree `~/orch-wt/orch-4511-space-links`).
Start each draft by copying `../files.html` (same shell, sidebar, Space head, tabs) and change only the tab bar and the
tab panel. Tabs become Work · Review · Files · Links (counts as `<sup>`). Each draft has its Files page and its Links
page (e.g. `a-files.html`, `a-links.html`), tabs link between them, plus one `index.html` that lists the three drafts
with a one-line idea each. Keep the master stylesheets linked as files.html does; new looks ONLY in one `draft.css`
in this folder, tokens only (`var(--…)`), every rule under the draft's body class (`body.d4511-a` …). Reuse kit
pieces first: `.data-table` / `.table-wrap th[aria-sort]` with `.chev`, `.list-tools` (segmented filter + search),
`.files.files-calm` column head (ORCH-4414), `.space-file`, `.plan-group`, `.badge`, `.input`, `.segmented`,
`.empty`. Read `workspace/src/orch_ui/static/DESIGN.md` rows for widgets.css and the gallery before inventing.

Real, working interaction with a small inline script per draft (data in a `data.js` shared by all drafts):
- Search box filters as you type (name, ticket title and key, site, link title); "No match for 'x'" empty state with
  a Clear button.
- Default order newest first. Clicking a column head sorts by it; a second click flips the direction; `aria-sort` set;
  the arrow shows. Order survives switching between Files and Links within the draft (localStorage ok).
- Phone (390 px): no wide table; rows stack; sort is a small "Sort: Newest first" menu/select next to search.
- Every link opens in a new tab; a file name opens the file; Download stays.

## Realistic data (the owner's own Space, German job search for his mother)
Space "Job Bewerbungen Edit Nemeth", tickets VIK-14 "Jobs für Mama Edit: Plan und erste Job-Liste (Deutsch/Ungarisch)",
VIK-16 "Lebenslauf und Motivationsschreiben pro Job fertig machen", VIK-19 "Grössere Job-Liste für Mama: nur normaler
Lohn, kompakt", plus 2 more you invent in that spirit. About 26 files (build-liste.py 12 KB, gmail-anhaenge-laden.js
1 KB, jobliste/index.html 15 KB, jobs-recherche-2026-12-18.json 11 KB, profil-edit-2026-12-18.md 1 KB, CVs as .pdf/
.docx, screenshots .png, a few to-do files), times spread over today, yesterday, last week.
About 20 links, of these kinds (that is what orch really stores per ticket):
- a ticket's links: pages (jobs.ch, indeed.ch, jobup.ch job ads, a Google Doc, a published orch link
  `https://publish.severin.io/p/…`), a GitHub pull request with its title and state (open, merged, checks failed) only
  if it fits — this Space is not code, so at most one;
- proof links on a step (a link a helper put as evidence on a finished step: e.g. the published job list);
- web addresses written in a ticket's note.
Each link knows: address, site (jobs.ch), title when known, which ticket (key + title), where it came from (link on
the ticket / proof of a step "<step words>" / in the note), when added, who added it (Helper / Severin).
The same address on two tickets shows once, with both tickets.

## The three directions (make them clearly different)
A. "Table": Files and Links as one flat sortable table each (Files: Name · Ticket · Size · Added; Links: Title or
   address · Site · Ticket · Added). Search + a small "Group by ticket" switch that turns the old grouping back on.
B. "By kind": Links grouped into what they are (Job ads / Documents / Published / Pull requests…, derived from site),
   with filter chips (segmented) over search; Files gets chips by type (Pictures · Documents · Code · Data). Inside
   each group: column heads sort. Pictures show small thumbnails.
C. "Timeline": one list newest first under day headings (Today, Yesterday, This week, Earlier) for both tabs; a click
   on a column head switches from timeline to a plain sorted table (and a "Back to newest first" chip). Links show a
   favicon-like site letter badge and the link's title big, the address small.
Space notes: decide per draft where they go (still under Files, or a quiet "Notes" side card) — say it in index.html.

## Done when
Six pages + index open from a static server rooted at the repo with no console errors, at 1280 and 390 wide.
Take screenshots yourself (Playwright `launch()` with `args: ['--use-mock-keychain','--password-store=basic']`,
never a profile folder) into `draft-4511/shots/` named `<draft>-<files|links>-<1280|390>.png`, look at every one and
fix what is broken (overflow, clipped text, misaligned columns). Report: the file list, the idea of each draft in two
lines, and anything you could not do.

Out of scope: product code (spaces.js, data.py), widgets.css, mockup.css, any commit or push, any orch command that
writes (ticket, ask, check), any pull request.
