# settings redesign notes

## Four headings (ORCH-5016, the owner's pick A)

- The same pages and addresses, sorted under four headings in the left column: Add-ons (All add-ons, the phone
  add-on's page when it is on, Inbox), Helpers (Your helper, What helpers may do, Limits), This workspace
  (Name and look, People, Sign-in, Notifications, Working copies), Help (Report a problem, About & updates).
- Below 760 px Settings opens as that list (`settings.html`): one card per heading, each row with one line saying how
  it is set now. A page hides the list and starts with "Back to Settings". The add-on list is `settings-addons.html`
  (`#settings/addons`); a wide window shows it on `#settings` too.
- The page This workspace is called Name and look, so no page is called like its heading. Its content is unchanged.

## Only what applies (ORCH-4899, the owner's pick A)

- Safety rules (the last card of `settings-rules.html`): one plain sentence, then the closed line **For software projects** with
  Protected machines and iPhone app builds; its small text names the rules and how many machines are protected.
- Working copies: a folder with no saved earlier versions shows one sentence and no controls
  (`settings-copies-none.html`); every other folder keeps the choices (`settings-copies.html`).
- Your helper (`settings-helper.html`): a helper tool that is not found has a **How to install** link to its own page.

## The Marketplace (ORCH-4319, the owner's pick B on ORCH-3575)

- The Add-ons tab (`settings.html`) is ONE list of every add-on, a card per tier from orch's marketplace index
  (`marketplace/orch-marketplace.toml`): Built in (part of orch, can be turned off, never removed) and From orch
  (shipped with orch, added with one click). An add-on added from a folder gets a third card, From a folder.
- Every row: name, one line, where it comes from in words (no colour stripes), then its switch, or Add when it is not
  here yet (the add list opens with it ticked). A row opens in place: why it is in its tier, Its settings, and Remove
  (never for a built-in one). Find box ("For example: back up my tickets, answer from my phone") and All / On / Not
  added on top.
- Add-ons from a git link (ORCH-4320, same pick B): a fourth card, From your sources ("Added from a git link. Not
  checked by orch."); every row says "From <host/path>, not checked by orch". Its open row: the version, Look for an
  update, Go back (after an update), Its settings, Remove. Look for an update shows the update card in place: "Update
  available: version a → b", a new permission marked New (also in What it may touch), "Nothing updates by itself…",
  Update / Not now. Under the lists, the Get more card: Add from a link opens the three steps (Paste the link, orch
  reads it, You decide), the Git link field and Read it; then the card: not checked by orch (banner), What it adds,
  What it may touch (the author's words), packages, Add / Not now. The mockup shows both open.
- The four shortcuts, the five use groups and the separate "Every add-on and its switch" list are gone: that list's
  address (`settings-addons.html`, `#settings/addons`) shows the same page now.
- Add from a link and Make your own (the draft's Get more card) come with ORCH-4320 and ORCH-4321.

## Layout M (ORCH-4149, owner picked M on ORCH-4146; tabs like draft C, owner on ORCH-4149 q4)

- Every page of Settings is a tab in a column on the left, as in draft C (a wrapping row of tabs below 760 px):
  Add-ons, What helpers may do, Your helper, Working copies, People, (the phone add-on's page when it is on), Sign-in,
  Report a problem, This workspace, About & updates. Settings opens on Add-ons.
- Add-ons (`settings.html`): four shortcuts for common jobs on top, the On / Off / Not added filter, a link to Every
  add-on and its switch (`settings-addons.html`, also under the Add-ons tab), then the add-on cards in five groups
  (Your helper, Work on tickets, Work with others and share, Keep safe, This computer). Each add-on says its group in
  its manifest `[about]`; the page names no add-on.
- No Can do now / Cannot do any more (owner, q4: "this big wall of text we don't want").
- What helpers may do (`settings-rules.html`) is draft C's table; the other pages keep what they held.
- Every page here is the product as it renders (click-through demo, 15 Dec) put into the mockup shell, with the
  workspace called Demo; the drafts that led here are in git history (ORCH-4146).

## Limits: one name per setting, every cap in three cards (ORCH-5017, option A)

- `settings-limits.html` has three cards under one line ("Every cap in one place. A helper may lower these; only you
  raise them." said once, no "who may change it" line under each row): **Helpers** (Helpers working at once with its
  "Now:" line, Never more than, Start tickets by themselves), **Money** (Use of the weekly budget with the week's use,
  Where each account stops with Open Usage, Prepare new tickets when I save, Tickets prepared per day) and **This
  computer** (Background tasks, Close a quiet live session after; Writes to GitHub per hour only with Pull requests
  on, not in this demo). This replaces the layout notes of ORCH-4530 and ORCH-4150 below for the Limits page.
- "Where each account stops" is a row with one line and the button Open Usage: the stops are set in one place, Change
  rules on the Usage page (owner, ORCH-4914), so Limits holds no field for them. The prepare switch left Your helper
  (`settings-helper.html`), which now ends with one line that points to Limits.
- The five names are the same on Tickets > Queue (`board/queue.js`), in the core's refusals and in `docs/wording.md`:
  Helpers working at once, Never more than, Start tickets by themselves, Prepare new tickets when I save, Use of the
  weekly budget. "Helpers at once", "Start waiting tickets by budget", "Prepare tickets when I save" and "Prepare new
  tickets right away" are gone.

## Helpers working at once (ORCH-4530, the owner's pick A)

- Limits starts with one card after the budget: **Helpers working at once** (1 to 20, default 3: everything orch
  starts by itself stops while this many work, the person's own counted; their own Start always goes) with the line
  "Now: 2 of 3 working, 1 in line: <why>", and under it **Start waiting tickets by budget** (no number of its own: up
  to the number above, fewer while the week runs ahead of pace).
- Helpers at once (a hard limit on every start) shows only while one is set, so it can be taken off; the demo has
  none. "Helpers orch starts by itself" and "Helpers while on pace" are gone (one number now).

## Safety rules and the count line (ORCH-4802)

- Its three groups on the rail gave way to the four headings above (ORCH-5016, the owner's newer pick).
- **Safety rules** is the last card of What helpers may do; `#settings/safety` opens that page at it.
- The add-on count line under the title shows on Add-ons only.

- While Monitor holds new helpers because the processor or memory is full, one small line follows, here and beside Helpers
  at once on the Queue tab: "This computer is busy: new helpers wait." (ORCH-4737; not drawn in the demo, which is calm).

- While a switch that needs Automation is on (Start waiting tickets by budget, Accept small finished work, Check finished
  work) and Automation does not run, the notice "Nothing starts by itself until Automation runs." stands under it with
  Start Automation or Turn on Automation (ORCH-5761; drawn on `board/queue.html?state=stopped`).
- When such a switch is on only because it came with the workspace's files, the same notice says "… on this computer until
  you turn it on here." with Turn on here; Home has it as one quiet row (ORCH-5821; drawn on `board/queue.html?state=here`).

## Terminal-only settings on the page (ORCH-4150)

- One new tab after What helpers may do: **Limits** (`settings-limits.html`: Helpers at once, moved here from Your
  helper; Tickets prepared per day; Helpers orch starts by itself; Background tasks; Close a quiet live session after;
  Start waiting tickets by budget with its helper count as one sentence while it is on; Writes to GitHub per hour
  only with Pull requests on, not shown in this demo) and the **Safety rules** card (Protected
  machines as a list with Edit, iPhone app builds as a choice).
- What helpers may do ends with **Finishing and review** (four switches); Report a problem gets **Problem reports
  become tickets**; Your helper keeps one line that leads to Limits.
- Every row says who may change it (Only you, Only you turn this on, Helpers may only make it stricter, Helpers may
  change it), from the core's one table (`orch.settingrules`), the same that `orch config set` checks.
- Pages are the product as it renders (click-through demo, 16 Dec), put into the mockup shell.

## Notifications (ORCH-4150)

- `settings-notify.html`: **Tell me about** (Questions that wait for me, Budget nearly used, Logins that run out;
  each a switch, on by default, Only you), **Where** (one line: your phone when the relay is on and a phone is
  paired, else how to get one) and **Quiet hours** (Off, or from / to in whole hours; nothing is sent then except
  a login that runs out today, one summary follows; questions wait and arrive after).

## New parts (ORCH-4150 part B)

- Limits starts with **Budget for this workspace**: one read-only line, "N % of this week's budget used, on pace"
  while Usage reports the accounts, else "Each account has its own stop or limit."; "Change in Usage" when Usage is on.
- Your helper: **Model for each kind of work**, one row per kind (orch picks, or Small / Big / Biggest / Design
  model with the model's name). Only you. A model picked on a ticket still comes first.
  When the chosen helper takes no model (Codex, your own command) the list is replaced by the one line "This tool uses
  its own model." (ORCH-4891).
- What helpers may do: **When helpers ask you**, the list helpers read before they ask (`.orch/ask-when.md`);
  orch's default list until you edit it; Edit (one rule per line), Save / Cancel, Back to orch's default list
  (asks once, keeps a copy). Only you; a helper may only propose a line. A file orch cannot read (not UTF-8, over
  64 KB, a link) is named in place of the list, with what to do; only Back to orch's default list is offered then,
  and no button at all for a link, a folder or a file that cannot be opened (ORCH-5451).
- What helpers may do: **What finished work must show** (ORCH-4329), one line per kind of work (`.orch/proof.md`), which
  orch checks when a helper says its work is finished. Edit opens one box, one kind per line, with the words orch knows;
  after Save the line under the list says what orch understood, and a word or kind it does not know is named in a notice.
  Back to orch's default list asks once and keeps a copy. Only you; the buttons stand below the list, also on a phone.

## settings-general.html — General (before layout M; kept for the history)

- One "Workspace profile" card comes first: name, one description (the same text goes to the relay as a proposal), tags (kept in the workspace, shown without a relay too; with a relay on they go along as a proposal), icon and colour; until a person sets them, a helper may fill in name, description, tags, icon and colour (the starter task of a first `orch init`, ORCH-7); the relay rows (name on relay, waiting for relay approval / live on relay) appear only when the relay is on; folder paths sit behind Details (SN-08, SN-15, SN-17; BP-49, BP-79).
- **Suggest** (ORCH-36) sits in the profile card header: orch works out name, description, tags and an icon from the folder (README, guide files, ticket titles); they land in the edit fields with "Suggested: <icon> · saved with the rest" and Keep current; Cancel drops it, Save keeps it as edited. Nothing is saved before Save; an icon the person picked is never replaced.
- Phone, helper, shared links and sync are compact summaries with direct destinations (SN-08, SN-13, SN-16).
- Advanced groups team sharing, finished-work policy and copies; edits save locally with visible feedback (SN-18; BP-48).
- Product data: Needs rename, appearance and policy write endpoints, current helper label, share count and cache timestamps.
- ORCH-2090 polish (product matched to this mockup): every switch has its On/Off word beside it (master `.switch-text`), section headings are 14 px semibold in the text colour, the People intro says "Only you can change this." (no "at this computer", R4.1a). The product keeps its tabs on top (owner decision); its loading skeleton now has the same top tab row.

### MOTION and performance
- First entry / Replay: content opacity, 150 ms, shared enter easing `cubic-bezier(0,.4,0,1)`; no stagger or travel. Settings tab swaps and skeleton replacement are instant. This reconciles the requested entry preview with BP-71 routine navigation guidance.
- Controls: hover 80–100 ms; switch thumb 100 ms with shared move easing. Details open: opacity and 2 px displacement, 150 ms enter; close instant. Dialog: shared 200 ms enter, 120 ms exit (`--dur-exit`), focus back on the opener once it is closed, native focus containment. Saved/refresh status: one 200 ms pulse. Reduced motion disables all animations/transitions and leaves static skeletons (BP-69–77).
- Every route renders its own content-shaped skeleton: an inert, hidden-from-accessibility clone retains the exact row/card geometry. Query `?state=loading` is applied before body paint; Loaded / Loading / Empty / Replay work locally. Loaded content is preserved during the Refresh demo; only its status changes (SN-03, SN-22–24; BP-61–64).
- Targets, not measured results: route shell+skeleton ≤100 ms; warm full paint <300 ms; cold data <1 s; FCP ≤1.8 s; LCP ≤2.5 s; INP ≤200 ms (local target <100 ms); CLS ≤0.1. Reserve content geometry and cache by route/workspace. Replace serial CLI startup in `/api/state` with one in-process snapshot; read independent data in parallel. Publish view and links must not waterfall. Background refresh must not clear cached content. Prefetch after 65 ms hover/focus when data-saving allows (SN-03, SN-04; BP-59–67).

### Shared-system and scope notes
- Shell sidebar and topbar are copied from `home/home.html`; only current route and breadcrumb change. The shell's grouped add-ons are retained rather than proposing a second sidebar. Owner's explicit real Settings phone tab overrides SYSTEM.md's conflicting device-management guidance. No system/base files were edited.
- Local CSS additions: settings column and vertical tabs, setting rows, permission grid, content-shaped loading masks, file rows, error recovery. Preview controls use the shared collapsed pill. Existing system tokens/components provide colour, type, focus, buttons, cards, dialogs and motion. No new global tokens. Request these layouts as shared components if adopted.
- At 1280: 184 px Settings navigation plus flexible content; at 1920: 200 px navigation within the shared 1280 px content cap. Activity uses the available width with a 296/320 px context column. Below 1000, actions wrap; below 600, settings sections stack. Text stays at shared sizes, never shrinks to fit (SN-14, SN-25; BP-01–05).
- No network, dependencies, fonts or browser runs. All mutations are explicitly local previews; forms cannot pair, install, send or share. Empty General/add-on detail repeat saved settings because those are not empty collections. “Updated just now” follows the shared mockup header; Refresh demonstrates retained content, not a server fetch.
- Validation: parsed all HTML, checked unique IDs and ARIA targets, checked local assets and JavaScript syntax. Browser screenshots, measured performance, contrast rendering and keyboard interaction remain for manager review; no claim of a full automated BP pass.

## settings-helper.html — Helper

- Unavailable helpers offer setup guidance instead of a misleading Test action (SN-19).
- Your own helper uses a human label; existing unavailable states for each helper program are preserved (SN-19; BP-78).
- Permission choices use a visible radio and strong teal selection; Full explains its consequence (SN-20; BP-13, BP-77).
- A choice (permission, Helpers at once, phone Switch off after) moves at once and shows "Saving…" in small meta text beside its heading until the answer comes; a second click meanwhile is kept and saved after it, the last one wins (ORCH-227, report r-1117-1256-ws: the old choice stayed 4 to 12 s).
- Product data: Needs installation capability and authoritative permission value. Auto is a proposed preview default; not verified in the provided snapshot. Tests and installation cannot run in static HTML.

### MOTION and performance
- First entry / Replay: content opacity, 150 ms, shared enter easing `cubic-bezier(0,.4,0,1)`; no stagger or travel. Settings tab swaps and skeleton replacement are instant. This reconciles the requested entry preview with BP-71 routine navigation guidance.
- Controls: hover 80–100 ms; switch thumb 100 ms with shared move easing. Details open: opacity and 2 px displacement, 150 ms enter; close instant. Dialog: shared 200 ms enter, 120 ms exit (`--dur-exit`), focus back on the opener once it is closed, native focus containment. Saved/refresh status: one 200 ms pulse. Reduced motion disables all animations/transitions and leaves static skeletons (BP-69–77).
- Every route renders its own content-shaped skeleton: an inert, hidden-from-accessibility clone retains the exact row/card geometry. Query `?state=loading` is applied before body paint; Loaded / Loading / Empty / Replay work locally. Loaded content is preserved during the Refresh demo; only its status changes (SN-03, SN-22–24; BP-61–64).
- Targets, not measured results: route shell+skeleton ≤100 ms; warm full paint <300 ms; cold data <1 s; FCP ≤1.8 s; LCP ≤2.5 s; INP ≤200 ms (local target <100 ms); CLS ≤0.1. Reserve content geometry and cache by route/workspace. Replace serial CLI startup in `/api/state` with one in-process snapshot; read independent data in parallel. Publish view and links must not waterfall. Background refresh must not clear cached content. Prefetch after 65 ms hover/focus when data-saving allows (SN-03, SN-04; BP-59–67).

### Shared-system and scope notes
- Shell sidebar and topbar are copied from `home/home.html`; only current route and breadcrumb change. The shell's grouped add-ons are retained rather than proposing a second sidebar. Owner's explicit real Settings phone tab overrides SYSTEM.md's conflicting device-management guidance. No system/base files were edited.
- Local CSS additions: settings column and vertical tabs, setting rows, permission grid, content-shaped loading masks, file rows, error recovery. Preview controls use the shared collapsed pill. Existing system tokens/components provide colour, type, focus, buttons, cards, dialogs and motion. No new global tokens. Request these layouts as shared components if adopted.
- At 1280: 184 px Settings navigation plus flexible content; at 1920: 200 px navigation within the shared 1280 px content cap. Activity uses the available width with a 296/320 px context column. Below 1000, actions wrap; below 600, settings sections stack. Text stays at shared sizes, never shrinks to fit (SN-14, SN-25; BP-01–05).
- No network, dependencies, fonts or browser runs. All mutations are explicitly local previews; forms cannot pair, install, send or share. Empty General/add-on detail repeat saved settings because those are not empty collections. “Updated just now” follows the shared mockup header; Refresh demonstrates retained content, not a server fetch.
- Validation: parsed all HTML, checked unique IDs and ARIA targets, checked local assets and JavaScript syntax. Browser screenshots, measured performance, contrast rendering and keyboard interaction remain for manager review; no claim of a full automated BP pass.

## settings-phone.html — Phone & workspaces

- Phone setup is a real keyboard-accessible Settings tab; it never opens the messages route implicitly (SN-01, SN-14; BP-47, BP-77).
- Pairing, delivery switch and 12-hour timeout share one place (SN-10, SN-13).
- Connected status and zero allowed workspaces match the supplied data; Open messages is an explicit link (SN-10, SN-24).
- Product data: Needs paired-device list, short-lived pairing token/QR, access grants, permission checks and connection freshness. No paired phone is a proposed empty fixture: snapshot did not expose device data. Pairing opens an honest unavailable preview rather than a fake scannable code.

### MOTION and performance
- First entry / Replay: content opacity, 150 ms, shared enter easing `cubic-bezier(0,.4,0,1)`; no stagger or travel. Settings tab swaps and skeleton replacement are instant. This reconciles the requested entry preview with BP-71 routine navigation guidance.
- Controls: hover 80–100 ms; switch thumb 100 ms with shared move easing. Details open: opacity and 2 px displacement, 150 ms enter; close instant. Dialog: shared 200 ms enter, 120 ms exit (`--dur-exit`), focus back on the opener once it is closed, native focus containment. Saved/refresh status: one 200 ms pulse. Reduced motion disables all animations/transitions and leaves static skeletons (BP-69–77).
- Every route renders its own content-shaped skeleton: an inert, hidden-from-accessibility clone retains the exact row/card geometry. Query `?state=loading` is applied before body paint; Loaded / Loading / Empty / Replay work locally. Loaded content is preserved during the Refresh demo; only its status changes (SN-03, SN-22–24; BP-61–64).
- Targets, not measured results: route shell+skeleton ≤100 ms; warm full paint <300 ms; cold data <1 s; FCP ≤1.8 s; LCP ≤2.5 s; INP ≤200 ms (local target <100 ms); CLS ≤0.1. Reserve content geometry and cache by route/workspace. Replace serial CLI startup in `/api/state` with one in-process snapshot; read independent data in parallel. Publish view and links must not waterfall. Background refresh must not clear cached content. Prefetch after 65 ms hover/focus when data-saving allows (SN-03, SN-04; BP-59–67).

### Shared-system and scope notes
- Shell sidebar and topbar are copied from `home/home.html`; only current route and breadcrumb change. The shell's grouped add-ons are retained rather than proposing a second sidebar. Owner's explicit real Settings phone tab overrides SYSTEM.md's conflicting device-management guidance. No system/base files were edited.
- Local CSS additions: settings column and vertical tabs, setting rows, permission grid, content-shaped loading masks, file rows, error recovery. Preview controls use the shared collapsed pill. Existing system tokens/components provide colour, type, focus, buttons, cards, dialogs and motion. No new global tokens. Request these layouts as shared components if adopted.
- At 1280: 184 px Settings navigation plus flexible content; at 1920: 200 px navigation within the shared 1280 px content cap. Activity uses the available width with a 296/320 px context column. Below 1000, actions wrap; below 600, settings sections stack. Text stays at shared sizes, never shrinks to fit (SN-14, SN-25; BP-01–05).
- No network, dependencies, fonts or browser runs. All mutations are explicitly local previews; forms cannot pair, install, send or share. Empty General/add-on detail repeat saved settings because those are not empty collections. “Updated just now” follows the shared mockup header; Refresh demonstrates retained content, not a server fetch.
- Validation: parsed all HTML, checked unique IDs and ARIA targets, checked local assets and JavaScript syntax. Browser screenshots, measured performance, contrast rendering and keyboard interaction remain for manager review; no claim of a full automated BP pass.

## settings-addons.html — Add-ons

- **Add add-ons** (ORCH-1739, owner pick A from `draft-1739/a-dialog.html`): the catalogue is a pick list with real checkboxes (shipped and not here yet, or installed and off); "Add N add-ons" leads to one confirm step with each pick's consent lines (an add-on another pick needs is ticked with "X needs Y, so it is added too." and "Added because X needs it."), then ONE run whose steps the dialog shows (getting ready with a moving bar and the time so far, turning on each, restarting orch "Your tickets and helpers keep going."); Hide leaves a slim banner with Show; done = "N add-ons are on" with Open per add-on; failed = the full step list, "Nothing was changed", See the problem report and Try again. The product builds it in `pages/addon-add.js` from GET /api/addon-job; the looks are in the master (`widgets.css`, gallery "Add several at once"). The row switch of an installed add-on is unchanged.
- Six installed optional add-ons become aligned rows, using sidebar names (SN-09, SN-26).
- The always-on dashboard is reduced to a footnote, freeing space for useful controls (SN-09).
- Product data: Needs catalogue availability, friendly labels, install progress and per-add-on configuration. All six existing optional add-ons are On; empty preview represents a fresh installation.

### MOTION and performance
- First entry / Replay: content opacity, 150 ms, shared enter easing `cubic-bezier(0,.4,0,1)`; no stagger or travel. Settings tab swaps and skeleton replacement are instant. This reconciles the requested entry preview with BP-71 routine navigation guidance.
- Controls: hover 80–100 ms; switch thumb 100 ms with shared move easing. Details open: opacity and 2 px displacement, 150 ms enter; close instant. Dialog: shared 200 ms enter, 120 ms exit (`--dur-exit`), focus back on the opener once it is closed, native focus containment. Saved/refresh status: one 200 ms pulse. Reduced motion disables all animations/transitions and leaves static skeletons (BP-69–77).
- Every route renders its own content-shaped skeleton: an inert, hidden-from-accessibility clone retains the exact row/card geometry. Query `?state=loading` is applied before body paint; Loaded / Loading / Empty / Replay work locally. Loaded content is preserved during the Refresh demo; only its status changes (SN-03, SN-22–24; BP-61–64).
- Targets, not measured results: route shell+skeleton ≤100 ms; warm full paint <300 ms; cold data <1 s; FCP ≤1.8 s; LCP ≤2.5 s; INP ≤200 ms (local target <100 ms); CLS ≤0.1. Reserve content geometry and cache by route/workspace. Replace serial CLI startup in `/api/state` with one in-process snapshot; read independent data in parallel. Publish view and links must not waterfall. Background refresh must not clear cached content. Prefetch after 65 ms hover/focus when data-saving allows (SN-03, SN-04; BP-59–67).

### Shared-system and scope notes
- Shell sidebar and topbar are copied from `home/home.html`; only current route and breadcrumb change. The shell's grouped add-ons are retained rather than proposing a second sidebar. Owner's explicit real Settings phone tab overrides SYSTEM.md's conflicting device-management guidance. No system/base files were edited.
- Local CSS additions: settings column and vertical tabs, setting rows, permission grid, content-shaped loading masks, file rows, error recovery. Preview controls use the shared collapsed pill. Existing system tokens/components provide colour, type, focus, buttons, cards, dialogs and motion. No new global tokens. Request these layouts as shared components if adopted.
- At 1280: 184 px Settings navigation plus flexible content; at 1920: 200 px navigation within the shared 1280 px content cap. Activity uses the available width with a 296/320 px context column. Below 1000, actions wrap; below 600, settings sections stack. Text stays at shared sizes, never shrinks to fit (SN-14, SN-25; BP-01–05).
- No network, dependencies, fonts or browser runs. All mutations are explicitly local previews; forms cannot pair, install, send or share. Empty General/add-on detail repeat saved settings because those are not empty collections. “Updated just now” follows the shared mockup header; Refresh demonstrates retained content, not a server fetch.
- Validation: parsed all HTML, checked unique IDs and ARIA targets, checked local assets and JavaScript syntax. Browser screenshots, measured performance, contrast rendering and keyboard interaction remain for manager review; no claim of a full automated BP pass.

## addon-detail.html — Shared links add-on settings

- An add-on has one focused settings surface and a clear return to Add-ons (SN-09, SN-26).
- Connection address is one click away; connection status stays visible (SN-26; BP-49).
- One shared-file summary links to the actual list, without repeating files (SN-11).
- Product data: Needs connection status, permission-aware writes, share count and cached update time.

### MOTION and performance
- First entry / Replay: content opacity, 150 ms, shared enter easing `cubic-bezier(0,.4,0,1)`; no stagger or travel. Settings tab swaps and skeleton replacement are instant. This reconciles the requested entry preview with BP-71 routine navigation guidance.
- Controls: hover 80–100 ms; switch thumb 100 ms with shared move easing. Details open: opacity and 2 px displacement, 150 ms enter; close instant. Dialog: shared 200 ms enter, 120 ms exit (`--dur-exit`), focus back on the opener once it is closed, native focus containment. Saved/refresh status: one 200 ms pulse. Reduced motion disables all animations/transitions and leaves static skeletons (BP-69–77).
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

### settings-phone.html
- Pairing stays in Settings and uses the relay connection; it does not open the relay server.
- Relay status, address, Set up relay and Reconnect now come before the phone controls, with “Your phone talks to this workspace through your phone link.”
- Empty shows no relay, a disabled Pair a phone button and “Connect to your relay first”; `?relay=disconnected` shows the reconnect case.
- `?relay=refused` (ORCH-5547): the relay accepts this computer no more: the reason and the paste box, never “Connected”. Home shows its row with `?relay-refused`, and `?workspace-key` for messages that wait for a workspace’s new key.
- Setup and reconnect demonstrate enabling pairing locally; no real connection is made.

### settings-phone-pair.html
- Added the pairing dialog open over the Phone & workspaces tab, with the relay address and QR code.
- The QR encodes demo text and is clearly marked as a preview; a real pairing token must come from the connected relay.
- Close and Escape return to the tab; loading and empty previews keep their appropriate tab states.

### settings.html
- Restored an icon picker and named colour swatches with immediate previews in the sidebar and editor; Save keeps the choice for this page session and Cancel restores it.
- Folder now shows Demo plainly, offers Copy path, and keeps the full path in a disclosure below the name.
- Checked all General rows for consistent label, value and action columns, including the empty preview and narrow screens.

### settings-helper.html
- Updated their embedded General and Phone panels so switching tabs shows the same revised controls.
- Retained the shared shell, Preview pill, loading and empty views, keyboard tabs and reduced-motion support; helper labels use plain names.

### settings-addons.html
- Updated its embedded General and Phone panels so switching tabs shows the same revised controls.
- Retained the shared shell, Preview pill, loading and empty views, keyboard tabs and reduced-motion support.

Validation: browser checked the four reviewed routes at 1280, 1920 and 390 px in loaded, loading and empty states with no horizontal overflow. Exercised icon/colour preview and Save, tab switching, pairing, and empty relay setup. QR is a local demo asset, not a real pairing credential. These changes replace the earlier note about an unavailable pairing dialog.

## Revised after the owner's comment (13 Nov)

### addon-detail.html

- Removed both Details toggles, including the empty preview; connection status and switches stay visible.
- Moved the existing connection address into a small, always-visible About this add-on section at the bottom. No version or maker was supplied, so neither is invented.

### settings.html

- Show the full folder path as quiet text beside the existing Copy path action; if copying is unavailable, the path is selected for manual copying.
- Show sharing and finished-work settings in an ordinary card, with no Advanced disclosure; preserve the icon and colour picker.

### settings-helper.html

- Updated the embedded General panel to show the folder path and sharing settings without disclosure triangles.
- Kept helper choices, permission controls, and the earlier phone setup revisions intact.

### settings-addons.html

- Updated the embedded General panel to show the folder path and sharing settings without disclosure triangles.
- Kept the installed add-ons list, switches, and earlier phone setup revisions intact.

### settings-phone.html

- Updated the embedded General panel to show the folder path and sharing settings without disclosure triangles.
- Kept relay setup, reconnect, pairing, and the disconnected preview intact.

### settings-phone-pair.html

- Updated the embedded General panel to show the folder path and sharing settings without disclosure triangles.
- Kept the pairing dialog, demo QR code, and its loading and empty behavior intact.



## Revised after the owner's comment (13 Nov)

### addon-detail.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### settings-addons.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### settings-helper.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### settings-phone-pair.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### settings-phone.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### settings.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### addon-detail.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Phone pairing now has a working demo confirmation and a phone question preview; cancel leaves questions off.

### settings-addons.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Phone pairing now has a working demo confirmation and a phone question preview; cancel leaves questions off.

### settings-helper.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Phone pairing now has a working demo confirmation and a phone question preview; cancel leaves questions off.

### settings-phone-pair.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Phone pairing now has a working demo confirmation and a phone question preview; cancel leaves questions off.

### settings-phone.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Phone pairing now has a working demo confirmation and a phone question preview; cancel leaves questions off.

### settings.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Phone pairing now has a working demo confirmation and a phone question preview; cancel leaves questions off.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

### settings-about.html (owner feedback 14 Nov, fb1)
- New tab "About & updates": installed release, newest release, "What changed" (max 5 plain lines), one Update button, steps (Downloading / Installing / Restarting / Done) and "Updated 16 → 17". Click the button to see the steps.
- 16 Nov (ORCH-89): the About card (Style guide row) moved here from General, below Automatic.
- 17 Nov (ORCH-5, issue 957): the Installed line says plainly where this orch came from: a quiet "Release" badge, or an amber "Test version" badge with the branch. Under a development build's name: "The newest changes, not yet tested as a release." One outline button switches ("Switch to test version" / "Switch to release") with the what-happens line beside it (manager, 17 Nov: no branch names, button words by the button); it runs the same `orch update` as the Update button. A development build also shows the amber "Test version" badge in the top bar (a link to this tab). Click the switch button to see both states.

- Owner 14 Nov (fb11/fb24): Set up relay is no longer a button/dialog; when no relay is connected the card lists the 3 plain steps (admin page, paste the orch relay connect line, Check again); Pair a phone shows only once connected.

## Update 15 Nov (owner): no phone pairing from the workspace
- Settings › Phone no longer pairs a phone or shows a QR: one line says phones are paired on the relay's admin page, with an "Open the relay admin page" link (relay address + /admin, only when connected). settings-phone-pair.html and its QR picture are removed; the pairing dialog is gone from every page copy.
- Settings › General: Name and Description are edited in place (Edit, then Save / Cancel); each Save is one signed click.

## Report a problem (diagnostics D3, 15 Nov)
`settings.html` (General): card "Report a problem": the row "Notes for problem reports" (one switch, on by default, one click, no review) and "Saved reports" (number and time, Delete all, one click). Interim wording until the owner answers on the new noun (R4.2).

## lessons/lessons.html — Lessons (settings-only add-on page)

- `place = "settings"`: Lessons has no nav entry. Its row in Settings › Add-ons (`settings-addons.html`, now 7 installed) leads to its settings page, whose "Open Lessons →" opens this page (the mockup links the row straight to it).
- The list is drawn exactly as the dashboard draws it: the add-on list rows (accordion; the page's own `style.css` is linked, no new CSS). The first row is open and shows Edit and Delete; the others open with one click. Edit dialog: `?dialog=edit` (one text line prefilled, Save disabled when empty or over 200 characters with a plain hint, Cancel). Empty state: `?state=empty`. Delete is one click, no confirm (routine step).
- Follow-up: the master kit has no list row with visible actions (issue filed).

## What helpers need (17 Nov 2026, ORCH-45; drawn and chosen on ORCH-43)

- `settings-helper.html#needs`, built in the product as drawn: card "What helpers need" in Settings › Helper, above
  "What a helper may do", "Checked <when>" in its head. One row per tool login, connection and key orch checks here:
  the name with Login / Connection / Key under it, the state chip (Works, Runs out soon · <day>, Needs renewing,
  Cannot be reached) and "Stops N tickets" when it stops any. No card before the first check or when nothing is set.
- `Renew` / `Replace` come with the renew step (ORCH-46). Until then a row that needs renewing shows `Check again`, a
  connection that cannot be reached `Try again`, and a row that works no button.
- 5 Dec 2026 (ORCH-3154): a connection the helper tool did not test says `Not checked` (plain chip, no colour) with
  one line why and `Check again`. It is never a warning: nothing on Home, no ticket, nothing on the phone. A tool on
  this computer (no login) that does not start says `Cannot be reached` / `Try again`, never `Needs renewing`.
- 7 Dec 2026 (ORCH-3402, persona walk): a login whose check never passed here (a helper tool found but never signed in)
  says `Not signed in yet` (amber chip, tone needs) with its sign-in step ("Open a terminal and run:" + the command and
  Copy), never `Needs renewing`; a Renew button reads `Sign in` for it. `Needs renewing` only after a login that once worked.
  10 Dec 2026 (ORCH-3732): a helper tool orch can start the sign-in of (Claude, Codex) shows `Sign in` only, no command;
  the command with Copy stays only for a connection orch cannot start (an `az login` check the person added).

- Helper tab, last card: "Prepare tickets when I save" (ORCH-741), one switch, on by default; saves at once. Off: Save ticket keeps the ticket as written until Start. Only a person turns it on. The daily limit (30 by default) is named in the text and shown in Usage.
- 19 Nov (ORCH-971): "Accept small finished work for me" and "Merge releases without my click" show only where the workspace has pull requests (a github.com remote on its folder, or the Pull requests add-on is on). A switch that is already on still shows so it can be turned off. The mockup shows a workspace with pull requests.
- 24 Nov (ORCH-1798, owner): General > Sharing and finished work has the Auto Reviewer's two switches ("Check finished
  work", "Away for the night"), off by default, with one line that each verdict shows in the ticket's history and can be
  undone under What the Reviewer did on Review. The Review page shows the Auto Reviewer card only while one is on. The
  product draws them as their own card (the Review card's rows, R4.3); the mockup draws them as setting rows.

## Releases switch on the Pull requests add-on page (#1228)

- `addon-detail-pull-requests.html`: "Put new versions live without my click" is a row of the Pull requests add-on's
  own settings page (same words, same `release_merge.set`, i.e. `orch config set workflow.release_merge on|off`).
  While that add-on is on, General no longer shows it; without the add-on (a GitHub remote only, or the add-on off)
  General keeps it as before (ORCH-971), so the switch is always in exactly one place.
- `settings-addons.html` lists Pull requests with its Settings link; the General panels of these pages show the
  workspace with Pull requests on, so their Releases row is gone.

## A check file that waits for the person (#1549)

- `settings-helper.html` › What helpers need: "Databricks dev" says `Not allowed yet` (warning tone) with one
  `Allow` button; the window (`dialog-approve`) shows what the check runs with Copy, one line on what happens next,
  `[Cancel] [Allow]`. Same window from the Home banner (`home.html?login=approve`).

## Plain terminal switch in People, description once (ORCH-1684, 25 Nov)

The plain terminal is a shell with the owner's logins and keys, so its switch "Let me type into the plain terminal"
moved from the Focus add-on page to the People tab (`settings-people.html`, a "Plain terminal" card under the list,
"Only the owner can change this."); the server refuses it from a token-login browser. The Focus add-on page
(`addon-detail-focus.html`) says its description once, in the Add-on row: "About this add-on" shows only when there is
a connection address to show.

## 26 Nov 2026 (ORCH-2169, RP1, RP6, RP8 B)

- Tab, section title, menu and add-on rows say "Relay" (was Contacts) and "Publish" (was Shared / Shared links) on
  every settings page; the "Add an add-on" sentence lists "Publish, Relay and Sync".
- RP1 (`settings-phone.html`, draft rp1-b): Relay is two steps. Step 1 "Connect this workspace": a multi-line paste box
  ("Paste the whole text here..."), Connect, and "Copy a note for my admin". Step 2 "Your admin chooses who you can
  write to" is marked as the admin's turn ("Nothing for you to do"). Replaces the old "1. Phone link" card.
- RP6 (draft rp6-b): a "Phones" section with three plain steps (Ask your admin for a phone code; Install the orch app
  on your iPhone and scan the code; Done) and a phone row "Anna's iPhone, Paired." with a Remove button.
- RP8 B: "Workspaces" lists who the admin connected; empty reads "No other workspaces yet". The "Allow a workspace" form
  is gone, the admin does that.

## ORCH-2060: dialog close settles after the real close (ORCH-2056 draft 5)

- "Workspace icon & colour": Cancel, Escape and Save fade out with the exit token (120 ms), then focus is back on Change; Tab right after goes to the next control on the page, never into the fading dialog. Save announces only after that. Same with reduced motion (no fade). Built on the master `overlay.js` lifecycle; no page delays, no new CSS.

## W-059, W-011, W-058d, O-27 (owner 28 Nov): one place per option

- settings.html (General): the profile and the folder, then "Everyday settings" (one row per thing edited elsewhere:
  Helper, Phone questions, Backup, Shared pages, each with its state and a link), then named sections: "Sharing and
  finished work", "Working copies", "Report a problem". No "More" fold and no "More settings" heading.
- addon-detail.html (Publish settings): the on/off list, then the add-on's own options (owner shown on shared pages,
  "Shared pages: show workspace name and icon").
- addon-detail-backup.html (new, Backup settings): the on/off list, the line "Backed up to …", then the card "Where to
  keep a copy" with the address, Check connection and Sync now. This is the only place the choice is edited.
  With no place picked its first row reads "Backup add-on · Choose below where to keep a copy.", never "Backup is on"
  (ORCH-5699).
- The add-on with the phone tab (Relay) has one Settings page, that tab: its on/off and Remove rows sit at the end of
  the tab and every link to its settings leads there.

### O-27: every option, what it does, the test that proves it, where it belongs

Checked on 28 Nov by reading the code: each control sends one action, the server has a handler for it, and at least
one test covers it. No option without effect was found this way. Not done: clicking each one in a browser on demo
data (the preview run does that). Tests are in `workspace-addons/dashboard/tests/` unless a path is given. Inside a
tab the order is: what most people change first, rare things last.

| Tab | Option (in this order) | What it does | Action | Test | Belongs |
|---|---|---|---|---|---|
| General | Name, description, tags, icon and colour | How this workspace shows in the menu and to connected workspaces | `look.set` | `look.test.js`, `test_look.py` | General (profile) |
| General | Folder · Copy path | Shows the workspace folder, copies its path | none (copy) | `dashboardpages.test.js` | General |
| General | Private files: Move to private · Allow on this computer | Shown only when something waits: moves private files out of the team repo; allows a command this workspace asks for | `private.move`, `private.allow` | `test_act.py`, `sync_card.test.js` | General (it is about the folder) |
| General | Menu: which add-on pages show, their order | The left menu | menu order (b301, O-34) | `menu_order.test.js` | General |
| General | Everyday settings: Helper, Phone questions, Backup, Shared pages | One row each with the state and a link to the place it is edited | links only | `sync_card.test.js`, `settings_shared_pages.test.js` | General (links) |
| General › Sharing and finished work | Let helpers finish tickets | A helper may mark its own ticket Done | `workflow.set` | `test_act.py`, `dashboardpages.test.js` | General |
| General › Sharing and finished work | Auto Reviewer: Check finished work · Away for the night | A helper checks finished work; at night it also answers open questions | Review page rows (`review.js`) | `review_page.test.js` | General (same rows as Review) |
| General › Sharing and finished work | Accept small finished work for me · which kinds | Merged work with green tests is marked Done | `reviewer.set`, `reviewer.kinds` | `test_act.py`, `dashboardpages.test.js` | General |
| General › Sharing and finished work | Put new versions live without my click | Only shown here when Pull requests is off but the switch is on, so it can be turned off | `release_merge.set` | `test_act.py` | Pull requests settings |
| General › Sharing and finished work | Tell teammates about orch | Adds a short note to the project's guide file | `share.set` | `test_act.py` | General |
| General › Working copies | Several helpers at once · when · most copies · clean up · get a copy ready with | Each helper works in its own copy of the folder | `copies.set`, `copies.clean`, `copies.retry`, `copies.remove_orphaned` | `test_act.py`, `test_copies_disk.py` | General |
| General › Report a problem | Problem log · Delete all saved reports | Background notes for a problem report | `diag.set`, `diag.delete_reports` | `test_page_session.py`, `workspace/tests/test_diag_api.py` | General |
| People | People on or off, Add a person, rights, Rename, Remove, phones | Who may use this workspace and what they may do | `people.*` | `test_act.py`, `test_people.py`, `people_list.test.js` | People |
| People | Let me type into the plain terminal | Typing into a shell on this computer | `terminal_typing.set` (session) | `addon_names_catalogue.test.js` | People (the owner's switch) |
| Helper | Helper tool · Test · Add your own helper | Which helper tool starts work | `config.agent`, `config.agent.test`, `config.agent.add` | `test_act.py`, `test_page_proxy.py` | Helper |
| Helper | What helpers need | Logins and keys a helper needs, with Renew / Check again | renew ops | `test_logins_state.py`, `logins_warning.test.js` | Helper |
| Helper | What a helper may do | Asks first · asks for risky things · never asks | `config.permissions` | `test_act.py` | Helper |
| Helper › New tickets | Prepare tickets when I save | A helper writes title, steps and estimate on save | `prepare.set` | `test_act.py` | Helper |
| Helper › Limits | Helpers at once | The next helper waits in line above this number | `live.set` | `test_act.py`, `dashboardpages.test.js` | Helper (rare: last) |
| Relay (the add-on's one Settings page) | Connect this workspace · phones · phone questions · workspaces | The relay connection, paired phones, who you can write to | `relay.connect`, `people.cut`, phone mode | `test_logins_state.py`, `test_mobile_mode.py`, `test_page_session.py` | Relay tab |
| Relay | Relay on or off · Remove | The add-on itself | `addon.set`, `addon.uninstall` | `addon_set_restart.test.js` | Relay tab, last (moved here: W-059) |
| Add-ons › any add-on | On or off · Remove | The add-on itself | `addon.set`, `addon.uninstall` | `addon_set_restart.test.js`, `addon_names_catalogue.test.js` | That add-on's Settings page |
| Add-ons › Backup | Where to keep a copy · address · Check connection · Sync every · Sync now | Where the backup goes | `addon.act` (sync verbs) | `sync_card.test.js`, `workspace-addons/sync/tests/test_cli.py` | Backup settings (moved from General and from the Backup page: W-058d) |
| Add-ons › Publish | Owner shown · Shared pages: show workspace name and icon · show a preview in chats | How a shared page and its link in a chat look | `look.shared`, `look.previews` | `test_look.py`, `settings_shared_pages.test.js` | Publish settings (moved from General: W-059) |
| Add-ons › Pull requests | Put new versions live without my click | A green release goes live by itself | `release_merge.set` | `test_act.py`, `test_release_switch.py` | Pull requests settings |
| Add-ons › an add-on with a live screen | Let me type into the helper's screen | Typing into the helper's live screen | `typing.set` | `test_settings_ui.py` | That add-on's Settings page (a plain row, no "More settings") |
| About & updates | Update · Update by itself · tools · companion download | The installed release and its updates | `update.auto`, update start | `auto_update.test.js`, `test_auto_update.py`, `test_selfupdate.py` | About & updates |

Add-ons whose Settings page still holds only On/Off and Remove (Automation, Lessons, Insights, Skills, Usage, Services,
Notes, Files, Factory, Pull requests when it has no release switch): they have no option in the dashboard today. Their
limits live in files or commands (a repeat's own plan, the lessons' 3 KB cap, Usage's own page). Bringing those onto
the page is new work, not a move, and was not built here.

## settings-signin.html — Sign-in (ORCH-3032, Login 1)

- Look A of ORCH-3027 ("Quiet card", picked by the owner 4 Dec), the part Login 1 builds: "Stay signed in" (30 days,
  renews on use; after 180 days each device signs in once more), "Signed-in devices" (this browser marked
  "This device", the way in, last use and until when, Sign out per device), "Sign out everywhere" (asks first) and
  "Open on another device" (moved here from General; first, as the master orders it). `?state=loading|empty|error`.
- Product: `web/pages/settings.js` `signinPanel()`, data from `GET /session/list`, sign-out through
  `POST /session/end`. Built from master rows (`.card-row`, `.set-label`, `.chip success`), no draft sheet: draft A's
  own looks (device card, sign-in steps) come into the master with the screens that need them (Login 2 password and
  code, Login 3 relay); those screens stay on branch `draft/orch-3027-unified-login` until then.
- Words settled for Login 2-4 (owner plan, ORCH-3027): a person's right is "works here" or "manages people"
  (invite: "Work here" / "Work here and manage people"); an invite link works once for 24 hours; the first-person
  setup link and a recovery link work once for 10 minutes.

## A part that did not load (ORCH-4856)

- Allowed without asking, Signed-in devices and Password sign-in: one row in the part's own card (`.card-row`,
  role alert): one plain sentence ("The list of allowed commands could not be loaded.") and **Try again**. Never
  "None yet" for a list that was not read. The page asks again by itself at most once a minute.
- When neither Sign-in read answered, only Signed-in devices says it; its Try again asks for both.

## Inbox (ORCH-4002)

- `settings-inbox.html`: Settings > Inbox, one switch and level per source, open from the start (ORCH-4547),
  with the accepted count. Mail is shown just turned on: a source from outside says its safety note once. Made from the running dashboard on sample data.
  It has the four headings of ORCH-5016 like the other pages, and their Inbox row opens it.

## Made here (ORCH-4321)

- `settings.html`: Settings > Add-ons gets the group "Made here" (an add-on a helper made in this workspace,
  `.orch/own-addons/<name>/`) between "From your sources" and "Get more", and a banner "<Name> is ready to turn on.
  A helper made it here." with Look at it. Its open row is the card of the owner's pick B (ORCH-3575): made in this
  workspace by whom, what it adds, what it may touch, Turn on / Not now. A changed one shows "Changed", what changed
  (files and the diff) and Turn on again. The "Make your own" box of draft B is Later (concept section 9).
- Turn on for such an add-on anywhere else (All add-ons, its settings page, its page while it is off) opens this card;
  the click there turns it on (ORCH-4743).

## ORCH-5508: a damaged key of the encrypted copy

- addon-detail-backup.html `?copy=damaged`: the warning names the way on and has one button, "Choose the folder"
  (no Try again, no "Write down your recovery code", no Recovery code row). `?copy=renew` is the folder choice it
  opens: "You see your new recovery code next".

## 26 Dec 2026: the rule per workspace (ORCH-6262, draft A of ORCH-6257)

- settings-phone.html, Workspaces: one row per workspace with `Ask me first` / `Start by themselves`; a workspace that
  can't ask here says so instead. The sample stands under the empty state, since this mockup is not connected.
