# relay redesign notes

## relay.html — Messages

- Messages are separate from pairing and access; Phone & workspaces remains the shell destination (SN-01, SN-10).
- The real zero-message state explains how to begin, with Open Contacts settings (SN-10; BP-55).
- The workspace column shows zero allowed workspaces and an explicit setup path (SN-10, SN-25).
- Product data: Needs cached message history, send permissions and allowed-workspace list. Loaded and empty are deliberately the same: there are no messages in the supplied data. No fictional messages are added.

### MOTION and performance
- First entry / Replay: content opacity, 150 ms, shared enter easing `cubic-bezier(0,.4,0,1)`; no stagger or travel. Settings tab swaps and skeleton replacement are instant. This reconciles the requested entry preview with BP-71 routine navigation guidance.
- Controls: hover 80–100 ms; switch thumb 100 ms with shared move easing. Details open: opacity and 2 px displacement, 150 ms enter; close instant. Dialog: shared 200 ms enter, instant dismissal and native focus containment. Saved/refresh status: one 200 ms pulse. Reduced motion disables all animations/transitions and leaves static skeletons (BP-69–77).
- Every route renders its own content-shaped skeleton: an inert, hidden-from-accessibility clone retains the exact row/card geometry. Query `?state=loading` is applied before body paint; Loaded / Loading / Empty / Replay work locally. Loaded content is preserved during the Refresh demo; only its status changes (SN-03, SN-22–24; BP-61–64).
- Targets, not measured results: route shell+skeleton ≤100 ms; warm full paint <300 ms; cold data <1 s; FCP ≤1.8 s; LCP ≤2.5 s; INP ≤200 ms (local target <100 ms); CLS ≤0.1. Reserve content geometry and cache by route/workspace. Replace serial CLI startup in `/api/state` with one in-process snapshot; read independent data in parallel. Publish view and links must not waterfall. Background refresh must not clear cached content. Prefetch after 65 ms hover/focus when data-saving allows (SN-03, SN-04; BP-59–67).

### Shared-system and scope notes
- Shell sidebar and topbar are copied from `home/home.html`; only current route and breadcrumb change. The shell's grouped add-ons are retained rather than proposing a second sidebar. Owner's explicit real Settings phone tab overrides SYSTEM.md's conflicting device-management guidance. No system/base files were edited.
- Local CSS additions: settings column and vertical tabs, setting rows, permission grid, content-shaped loading masks, file rows, error recovery. Preview controls use the shared collapsed pill. Existing system tokens/components provide colour, type, focus, buttons, cards, dialogs and motion. No new global tokens. Request these layouts as shared components if adopted.
- At 1280: 184 px Settings navigation plus flexible content; at 1920: 200 px navigation within the shared 1280 px content cap. Activity uses the available width with a 296/320 px context column. Below 1000, actions wrap; below 600, settings sections stack. Text stays at shared sizes, never shrinks to fit (SN-14, SN-25; BP-01–05).
- No network, dependencies, fonts or browser runs. All mutations are explicitly local previews; forms cannot pair, install, send or share. Empty General/add-on detail repeat saved settings because those are not empty collections. “Updated just now” follows the shared mockup header; Refresh demonstrates retained content, not a server fetch.
- Validation: parsed all HTML, checked unique IDs and ARIA targets, checked local assets and JavaScript syntax. Browser screenshots, measured performance, contrast rendering and keyboard interaction remain for manager review; no claim of a full automated BP pass.

Shared-system fix requested: `input.switch` needs explicit 36 × 24 px dimensions because the shared generic checkbox selector has greater specificity than `.switch`. Applied locally.

### Consistency pass

- Copied the Home sidebar, including Home badge 3 and its phone toggle; marked the relevant destination current (none for an unknown page).
- Aligned title/subtitle headers and “Updated just now”, New ticket links, and generic “Your helper” wording.
- Removed local preview-bar markup, CSS and event handlers; loaded `../system/preview-controls.js` after page scripts. Query-driven loading/empty views and skeletons remain; entry and Replay now use shared motion with reduced-motion support.

## Revised after the owner's comment (13 Nov)

### relay.html

- Reviewed the whole page: connection status and next steps are already visible without Details or Technical details disclosures.
- Preserved the existing messages and workspace empty states, Settings links, shared Preview pill, and motion.



## Revised after the owner's comment (13 Nov)

### relay.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### relay.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.


## Fix wave 15 Nov (b3)

- Recent messages lists what people wrote; automatic status notes sit behind one quiet "Show updates (n)" row.
- A bare "Tasks:" is never shown: an empty task list reads "No tasks yet".
- Chat: contact and helper avatars are an initial in a circle (no stray glyph); a sent message reads "Delivered".

## 26 Nov 2026 (ORCH-2169, RP3, RP4, RP5, RP8 B)

- The add-on is called "Relay" on screen (menu, page title, topbar, Settings section); file sharing is "Publish".
  No "Contacts", no "Shared links" as add-on names.
- RP3: the fingerprint "Needs your Accept" trust section is gone. Workspaces the admin paired are trusted: no
  fingerprint, no Accept. Empty state reads "No other workspaces yet. Your admin chooses who you can write to."
- RP5: the page shows one conversation per workspace (master `.split-view` list and thread, `.thread-line` messages).
  Own messages say "Sent" or "Not sent yet"; a handed-over task is a small card "Waiting for Marketing".
- RP4 A: an incoming task is one card "Task from Marketing": their words in quotes, what allowing does, then
  "Allow this task", "Always allow tasks from Marketing", "Decline". No "Allow once". Mirrors blocks.js and relay_view.py.
  Replaced 27 Dec 2026 (ORCH-6254): the card of a request, two tiles "Do it" and "Decline"; "always" is in Settings > Relay.
  A talk that went on by itself more than twice: tiles "Go on" and "Stop here" under their last words.

## 27 Nov 2026 (ORCH-2348, receipts)

- An own message says what the other workspace's orch reported, in the same quiet line as "Sent": "On their ticket
  MKT-12", "In their Chat" or "Delivered" (30 Nov, report r-1130-1253-ws-6: "Passed on to Chat" did not say whose). Nothing reported yet stays "Sent". A message about an
  open ticket without an answer for 3 days reads "No answer for 3 days" (warn tone, no tick); the person is asked on
  the ticket. No new component: the existing `.handoff` line. Mirrors relay_view.py.

## 28 Nov 2026 (ORCH-2189, Decline tells the sender; ORCH-2312)

- A task you handed over that their person declined says "Declined" in the task card's own badge (the place
  "Waiting for Marketing" stood until then), and the ticket it came from gets the line "Message to Marketing:
  Declined". No reason and no name comes back. No new component. Mirrors relay_view.py.
- The notice for one waiting message reads "1 message waits ...". A waiting message goes out when the page looks
  again (the page's own view sends it), so "goes out by itself" is true without a terminal.

## 28 Nov 2026 (owner walk: O-26 A and W-055 A)

- O-26: the conversations with workspaces are in Chat (`../chat/chat-workspace.html`). The page keeps the
  connection ("Connected", "Open Chat"), "Workspaces" (who is connected and what each may do; "Send a message" opens
  the conversation in Chat) and "Recent messages": a short log, one row per message with its state ("On their
  ticket MKT-12", "Not sent yet", "Picked up · ORCH-21", "Waiting for Marketing"). The list and the thread side by side
  (`.split-view`) are gone from this page; the incoming task card on top is unchanged.
- W-055: a row of a text opens that message in full on a click (the chevron row, the block's "Open a message to read
  all of it"): the dialog of `../chat/chat-message.html`, Close is back at the list. A file or a task row has
  nothing more to read and no link. Mirrors relay_view.py (`_log_rows`, link `app:chat/<workspace>/<message>`).

## 28 Nov 2026 — c304 relay-polish (ORCH-2459)

Rules: R2.1–R2.3, R3.4, R4.3, R6.1–R6.3, R7.1–R7.6, R8.4, R9.2–R9.6.

`portal.html` renders **the actual `relay/web/portal.html` source**, with `portal-demo.js` replacing fetch with an
in-memory fixture. No portal screen, component or stylesheet is copied. Serve the repository root, then open
`/workspace-addons/dashboard/mockup/relay/portal.html#messages`. The preview identifies itself as demo data.
The fixture cannot send anything to a real relay; unsupported operations return an explanatory error. It covers
phone/waiting/picked-up messages, empty shared tools, two groups, one report, valid/missing codes and a reachable phone.
`portal-preview.js` only resolves asset URLs and installs this fixture. Persistent CRUD and scale checks still use
b307's real local relay harness, **one scenario at a time** (`--only s6`, not `s6,s3`). The manager owns that preview.

Stacked on `ui/relay-28nov` at 81ec5ad3f, with its foundation/addon-settings ancestry; no predecessor item is claimed
as c304 work. Only c304's portal markup/behavior, mockup and targeted DOM test are new.

| Item | Selected option and click path | Implementation / remaining evidence |
| --- | --- | --- |
| P-002 A | Messages → open phone/workspace message → Back | Phone says Sent to phone in muted text; workspace says Waiting since its send time or Picked up. The API has no pickup timestamp, so none is invented. No receipt implementation. Viewport check pending. |
| P-009 A | Report a problem → New/Taken/Done → report row | Whole row is a keyboard-accessible link; state lives below the text. Menu unchanged. Viewport check pending. |
| P-018 A | Shared tools → empty lists / JSON field | None yet under each empty heading; parseable key-free example; Voice typing stays. Viewport check pending. |
| PFX-01 A | Messages → switch away/back / leave visible one minute | Visible idle page refreshes; forms, dialogs, menus, focused content, loading and intervening input prevent replacement. Old content stays on failure. Publish parity belongs to c305; real browser timing/scroll checks pending. |
| P-014 B | Overview → workspace / Skip the map | No implementation: map source byte-for-byte unchanged from b307. |
| P-019 accept | Groups → move a member → Undo | Explanation/footnote/empty sentence once; membership selects and all default boxes stay. Viewport and real persistence/Undo check pending. |
| P-020 D | Signatures → Search workspaces → row → full code | Compact name/status rows, nonvalid first; full code and history in existing panel; policy actions unchanged, normal-width action container. No policy/owner-approval claim or decision entry. Viewport check pending. |
| P-021 accept | Overview → workspace → Connections | No messages waiting; 1/many plural; phones reaching the workspace listed. No new list page. Viewport check pending. |
| P-022 B | Phones and browsers | No implementation: phone states and form/list source byte-for-byte unchanged from b307. |
| PFX-06 accept | Sidebar → Messages / Report a problem | Ten destinations in requested order, two native separators, Add workspace omitted from nav but its route/top action remain. Master separator styling and viewport check pending. |

### Targeted evidence

- `NODE_PATH=/tmp/c304-portal-tests/node_modules node relay/tests/portal-polish.cjs`: **23 DOM checks passed**.
  Uses jsdom 31.0.1 installed into that temporary directory (`npm install --prefix <temp> --ignore-scripts --no-audit
  --no-fund jsdom@31.0.1`). Run with isolated HOME/ORCH_HOME and ORCH_HOME_STRICT=1. No browser/app/server starts.
  Checks source-rendered behavior, not CSS/layout. Covers overlapping refreshes, failed requests, input during loading,
  navigation during loading, hidden tabs, open forms/dialogs, interval/focus hooks, search and source fixture labels.
- Isolated `uv run --no-project --with pytest python -m pytest brand/tests/test_wording.py brand/tests/test_style_lint.py
  -q --basetemp=/tmp/c304-portal-tests/pytest`: **18 passed, 1 failed**. Wording passes. Only failure is the inherited
  `mockup/settings/addon-detail-backup.html` hex literal (b306), already recorded in b307 PR 3493. No c304 style violation.
- `git diff --check`: clean. Inline product JS and the three added JS files parse with `node --check`.
- Source comparison against 81ec5ad3f: map section (svgEl through matrixView) and Phones section (phoneState through
  phones) identical, covering P-014/P-022's no-change decision.
- No local full suite, browser, server, simulator or VM. No F1 delivery/schema/auth changes. Deterministic real
  fake-agent e2e, full CI, screenshots and owner review remain manager work on the integrated SHA; **not claimed passed**.

### Master integration and browser check (finish, 28 Nov)

The master now has the missing parts (components.css, gallery `#g-nav-divider`, DESIGN.md "Menu groups and one-link
rows"): `.sidebar nav hr` (thin menu divider), `a.card-row.row-link` (the whole row opens the item, chip in the grey
`.meta` line) and `.compact-list` (one short line per row, chip and "…" never wrap or leave the card). The relay portal
sheet `relay/web/style.css` takes the same sizes, plus field placeholders at the master `--text-faint`.

Checked in a real browser on a local relay (b307 map harness, scenario s6: 40 workspaces, 10,000 messages, problem
reports, three phones; the harness now also seeds four texts to the phones and real Ed25519 signatures with one
blocked) at 1440x900, 1920x1080, 1024x800, 768x900 (Problems) and 390x844 (menu open, Signatures search). Found and
fixed in that check:

- PFX-06: the `hr` drew a stray dot instead of a line (no style) → thin divider at every width, also in the 390 menu.
- P-002: "Waiting since Nov 28, 2026, 6:07 PM" in every row → "Waiting since 3 min / 2 h / 1 d", the full time in the
  title, as the chosen option says. Phone texts read "Sent to phone" in grey with no dot.
- P-009: the report rows were underlined brand-coloured links and the chip sat on its own line → plain row, hover
  surface, chip in the grey line. At 768 the text keeps the full width; the row opens the report panel.
- P-020: rows were 45 px with a doubled border, and the "…" (Block this signature) sat outside the card, unreachable →
  37 px rows in `.compact-list`, "…" inside the row; at 390 the chips no longer break ("Vali d") and the names are not
  indented. The opened panel shows the full code (grouped in fours) and keeps the chip at its own width.
- P-018: the JSON example looked like typed text → grey placeholder.
- P-019: three loose paragraphs → the two-line explanation plus the footnote once (`.page-intro`).

Also checked, no change needed: P-021 ("6 messages waiting", the phone listed under Connections; the zero case
"No messages waiting" is covered by the DOM test because every s6 workspace has a waiting message), PFX-01 (a focus
event reloads the visible page with five API calls; with a message panel open it makes none), P-019 move → Undo
(toast stays about 6 s, Undo puts the workspace back), P-022 (form still above the list at 1920), P-014 (map code
untouched). The relay portal has no bottom Live bar or Focus panel, so those layouts are n.a. here.

### UX checklist — all 61 recorded; not a visual pass

“Yes” below means the named source/DOM evidence establishes that item for this delta. “No” includes a known inherited
issue or missing measurement; these are not invented screenshot results. All viewport checks (1280x800, 1440x900,
1920x1080, 390x844, 320 reflow; menu open/closed, bottom Live/40% Focus where applicable), loading/empty/error/stale/long
states, keyboard focus and click pairs remain for the manager's one-browser preview. The finish pass above checked these screens in a browser; the per-item list below is the earlier source-only record.

| IDs | Result | Evidence or outstanding check |
| --- | --- | --- |
| A1 | yes | No added CSS/style/colours; own-file style scan clean; inherited settings failure above. |
| A2 | no | Existing portal rules still need b301 master integration. |
| A3 | no | Required shared components/gallery listed above. |
| A4 | no | Exact viewport type/edge screenshots pending. |
| A5 | yes | Mockup renders the same product source; no parallel markup. |
| A6 | no | Visual polish/status icon check pending. |
| B1 | no | Five-second visual check pending. |
| B2 | no | Existing Shared tools has multiple primary forms; no new primary added. |
| B3 | yes | New code list shows name/status only; full code opens as selected in P-020. |
| B4 | no | Long-content visual check pending. |
| B5 | yes | DOM test verifies Groups explanation and empty line only once. |
| C1 | yes | Existing title/crumb routing retained; nav order tested. |
| C2 | no | Existing Messages/Problems routes retained, search persisted; signature panels lack URL state. |
| C3 | yes | Existing close/retry actions; new empty search has Clear search. |
| D1 | yes | Open/Clear search/Close and existing named policy verbs. |
| D2 | n.a. | No helper start/spend action introduced. |
| D3 | yes | Existing destructive confirmation/menus unchanged. |
| D4 | no | Existing confirmation footer order retained; visual check pending. |
| D5 | n.a. | No new disabled control. |
| E1 | no | Existing initial-load timer is 300 ms; no new page spinner. |
| E2 | no | Empty content tested; master geometry not verified. |
| E3 | yes | Refresh failure retains data and gives next step; existing error actions retained. |
| E4 | yes | DOM test verifies retained content through slow/failed/aborted refresh. |
| E5 | no | Small fixture tested; 50+ and long visual fixtures pending. |
| E6 | n.a. | No permission/add-on visibility change. |
| F1 | no | Actual response timing not measured. |
| F2 | n.a. | No new long mutation operation. |
| F3 | no | Existing 6-second toast/Undo retained; real-browser check pending. |
| F4 | no | Existing aria-live retained and scroll restored; actual browser scroll test pending. |
| G1 | yes | New search has visible linked label; JSON keeps existing label. |
| G2 | n.a. | No decision form added. |
| G3 | n.a. | No new validation behavior; existing forms unchanged. |
| H1 | no | Rendered contrast not measured. |
| H2 | no | Rendered focus/border contrast not measured. |
| H3 | no | Native links/buttons used; keyboard/Escape browser walk pending. |
| H4 | no | Focus screenshots pending. |
| H5 | no | Rendered target sizes not measured. |
| H6 | no | DOM roles/labels checked, axe not run. |
| H7 | yes | Existing landmark/title/skip link and one page heading retained. |
| H8 | yes | Status always has words; colour is supplemental. |
| H9 | no | 320/200% rendered reflow pending. |
| H10 | n.a. | No new motion. |
| I1 | no | Full viewport screenshots/overflow checks pending. |
| I2 | no | Fold/reading-width checks pending. |
| I3 | no | Phone-width visual check pending. |
| J1 | n.a. | No new motion. |
| J2 | n.a. | No new motion. |
| J3 | no | Layout shift measurement pending. |
| J4 | n.a. | No flashing/animated content added. |
| K1 | no | Performance percentiles not measured. |
| K2 | yes | Refresh preserves old content until replacement is ready (DOM test). |
| L1 | no | Wording tests pass; banned-word diff needs existing P-020 scope reviewed, not a policy claim. |
| L2 | yes | No new user-facing noun; owner-selected names retained. |
| L3 | yes | New labels short/plain; full code only on open as selected. |
| L4 | yes | New refresh/preview errors say what happened and next step. |
| L5 | no | Existing portal time helpers retained; no master date migration in this lease. |
| L6 | yes | Existing page names and selected waiting words retained. |
| M1 | n.a. | No helper start. |
| M2 | n.a. | No result acceptance. |
| M3 | n.a. | No helper timeline change. |
| M4 | n.a. | No helper decision change. |

Out of scope: shared master edits, unselected alternatives, production, persistent preview processes, queue/merge.

## c305 portal polish

Product-source preview also covers the chosen c305 wording, field errors, dirty saves and Sign out. Use `portal.html?pending&peer#overview` for pending profile and configured peer-link fixtures. Full item status, tests and all 61 checklist answers: [PORTAL-POLISH.md](../publish/PORTAL-POLISH.md). Visual/owner review remains with the manager.

## 30 Nov 2026 (report r-1130-1253-ws-6)

- The list of who is connected is titled "Workspaces and phones" once a phone is paired ("Workspaces" without one).
- A paired card's heading keeps its quiet text on the heading's line (right-aligned, wrapping inside the card padding)
  instead of wrapping under the title against the card's left edge at 390 px.

## relay.html: workspace contact cards (16 Dec 2026, ORCH-4229)

- The owner picked draft B on ORCH-4219: the message list is gone (the conversations are in Chat). The page shows this
  workspace as the others see it, a tag filter, one card per workspace (its icon and colour, description, tags,
  messages and files both ways, You may / They may for giving tasks and starting work, last message, Open in Chat) and
  the phones in a row below. Looks: master `widgets.css` `.wsc-*`, gallery "Workspace contact cards". The draft
  folders of ORCH-4219 were never committed and are gone.

## 24 Dec 2026 — the relay gives no answer (ORCH-5125)

`relay.html?state=away`: the status reads "Not reachable", one notice says messages wait and go out by
themselves, and no workspace or phone card says online or offline. No new component. Mirrors relay_view.py and
blocks.js (`unreachable`).

## 28 Dec 2026 — a connection with one team account (ORCH-5193)

Look B, picked by the owner: a page of its own, `portal.html?team=ok#config?server=acme-wiki`. It is the product page on
demo data. `team=`: `ok`, `empty` (before the first sign-in), `problem` (the sign-in ran out, tools changed), `stopped`,
`key` (a fixed key). `signin=` picks how a sign-in goes: `account`, `unnamed`, `failed`, `needed` (a client of your own),
`none`; `&waiting` stays at "Open the sign-in page". Not in the draft and new here: the sign-in windows, Look, All calls,
the stopped state, a tool's full text behind its name, and switches beside the names on a phone. Left out: "Needs a newer
orch first", because the relay cannot know it yet (open point 2 of `contracts/mcp-shared.md`); one sentence says it.

## 30 Dec 2026 — not accepted, and a stopped helper (ORCH-6737)

- `web-app/not-accepted.html`: a text the workspace did not accept says "Not accepted", with the reason under it.
- `web-app/tickets-paused.html` and `web-app/ticket-paused.html`: a started ticket with no helper on it is Paused, never Working.

## 2 Jan 2027 — the answer while it is written (ORCH-7021)

- `web-app/chat-writing.html`: the helper's answer comes line by line in its usual bubble; "Writing…" stands where the time
  will be. The finished answer takes its place. Only on the device that asked.
