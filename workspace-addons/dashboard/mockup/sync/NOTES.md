# sync redesign notes

## sync.html — Sync

- The saved Off setting remains visible even when status cannot be read (SN-02, SN-16).
- Three destination choices appear only after Change; the error is local with a short retry button (SN-02, SN-16; BP-57).
- General links here as the single editor, avoiding a second competing settings form (SN-02).
- Product data: Needs cached configuration independently from live sync health, location validation and write feedback. Standalone file retained because requested; production should route the legacy Sync URL into Settings. Static retry preserves the known failure rather than inventing success.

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

### sync.html

- Replaced the copy-location disclosure with an always-visible, plainly titled group of choices.
- Preserved the saved Off setting, status warning, retry action, empty state, loading skeleton and shared Preview pill.



## Revised after the owner's comment (13 Nov)

### sync.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### sync.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

## Polish pass (25 Nov, ORCH sync page polish)

- The choice card has its own card heading "Where to keep a copy" (same size and rule as Where / What / When), no
  "Current setting" row: the selected choice already says it.
- The status line shows on this page only when it adds something (not synced yet, syncing, paused, files not synced):
  "Last synced …" is already in the When card. No "Last error: none" line.
- `?state=empty` shows the unreadable state: the choices stay visible but disabled, one plain line and Try again
  ("Can’t read the sync setting right now. Nothing was changed."), instead of a "Reading…" line that never ends.

## W-058d (owner 28 Nov): where the backup goes

- sync.html: the page opens with one line, "Backed up to <place>, last time <when>.", and one link, "Backup
  settings →". The three cards (destination, what, when) and the last syncs stay; files left out are listed.
- The choice (Off / On this computer only / Another computer or your own storage, the address, Sync now) is edited in
  one place: the add-on's own Settings page (`../settings/addon-detail-backup.html`). Settings › General has one row
  that says where the copy goes and links there.
- ORCH-5101: "Another computer or your own storage" is offered only when Backup can save it on this computer
  (`remote_allowed` of its status, a preview today); an address already in use keeps its row.

- ORCH-3746 (UX audit 10 Dec): the Empty state is now Backup off: the master page-empty card with one Turn on backup button (no quiet line beside the page Settings button). The unread-setting notice stays in the page code (pageNotice).

## ORCH-5508: the encrypted copy on the Backup page

- sync.html `?copy=on` (with "On this computer only"): the opening line and the destination card name the encrypted
  copy, its place and its last time. "No backup on another device." shows only while the copy is off.
- `?copy=failed`: the copy's problem is on this page, as the master error banner with Try again; the line says
  "the last good copy is from …" instead of a calm "last time".
- `?copy=damaged`: the key is damaged, so Try again never helps: the banner names the way on (choose the folder again:
  a new copy with a new recovery code) and its one button opens Backup settings.
