# orch design system: the one master

This folder (`workspace/src/orch_ui/static/`) is the single component library and style guide for the dashboard, every add-on page and every mockup page. Open `gallery.html` (served at `/styleguide` by the dashboard, also at `/kit/gallery.html`, and opened from Settings, About) to see every component in every state with motion Replay.

## The rules (owner, 14 Nov 2026)

1. Build on the master. Use existing components and tokens; never write a page-local look, a copied kit file or a new "system" sheet.
2. Need something missing? Add it here first: (a) the component in `widgets.css` / `widgets.js` (or the file it belongs to), (b) an entry in `gallery.html` / `gallery.js` with its states (default, loading, empty, error where they apply), (c) a test in `workspace/tests/test_orch_ui_kit.py` if it adds a file, then use it from the page.
3. Mockup pages link these files by relative path (`../../../../workspace/src/orch_ui/static/...`); the mockup folder keeps no stylesheet of its own One exception (owner 17 Nov, ORCH-267): a draft that needs new looks keeps them in one `draft.css` in its own draft folder (`mockup/<area>/draft-<ticket>/`), tokens only, every rule under the draft's own body class; product pages never link it. When the owner picks, the chosen looks move into the master (`widgets.css` plus a gallery entry) and every draft folder of that round is deleted in the same pull request. Never write draft rules into `mockup.css` or `widgets.css`.
4. Owner wording rules: one click, no typed words; minimal plain words; no "Details" / "Technical details" toggles (show the detail plainly lower down); no "NetBird" (say "private network"). Old reference examples below that show a Details disclosure are legacy and must not be copied.
5. Never change tokens in a page. Colour and size tokens come from `brand/tokens.json` via `brand/gen_tokens.py` (`tokens.css` is generated).

## Files

| File | What |
|---|---|
| `tokens.css` | Generated tokens: colour, type, spacing, shape, motion durations and easings. |
| `components.css` | Shell, sidebar, topbar, page, card, button, input, badge, chip, table, tabs, segmented, progress, empty/error, skeleton, tooltip, toast, dialog, sheet, menu, the one `.chev` chevron. |
| `widgets.css`, `widgets.js` | Added 14 Nov: status icon set, pill, empty/error/loading state, stat tile, labelled progress, sortable table, `data-tip` tooltip, sheet, dialog S/M/L, strip, board, file card, type utilities. `UI.statusIcon`, `UI.state`, `UI.stat`, `UI.progress`, `UI.table`, `UI.sheet`, `UI.chevron`. |
| `widgets.css`, `widgets.js` (17 Nov, ORCH-73) | Phone: `.tabbar` / `UI.tabbar(items)` bottom bar (Home, Tickets, Review with the one needs-you number, More = the side menu; only up to 720 px, the top bar and side menu step aside), `.short-group` / `UI.shortGroup` short rows (number and title, one fact, one thing on the right: steps pill, chip or Answer), `.phone-only` / `.wide-only` to show one of two layouts by width. |
| `widgets.css` (20 Nov, ORCH-1081) | Tickets calendar `.cal-*` (owner picked draft C): bar (previous / next / Today, title, Month / Week), month as week rows with one Weekend cell (`.cal-grid`, `.cal-row[data-when=past|now|next|later]`, `.cal-cell`, `.cal-chip`, `.cal-more`), the Late list (`.cal-lane`), the week as day rows (`.cal-drows`, `.cal-drow`, `.cal-card`), the phone lists (`.cal-phone`, `.cal-pwk`, `.cal-prow`, `.cal-plate`). Built by the dashboard's `tickets.js` `calendarView`; plan in `DashHelpers.calendar`. Gallery: Tickets calendar. Icons `calendar`, `chevron-left`. |
| `review.js`, `review.html`, `review-boot.js` | Review stack (15 Nov): `UI.reviewPage` (Waiting deck on `UI.swipeDeck` + Answered list), `UI.answerRecord` and `UI.appliesNow` (answers under a ticket's questions; every record names its ticket key and title, tiles are about 344x216 and a click or Enter opens one large in `UI.reviewViewer`: fits the width, tall pictures scroll, words in full in lines of at most 75 characters, ← → to the card's other tiles; ORCH-172), `UI.reviewFetchApi` (same-origin api of the page `orch review` serves). `review.html` is that page, `review-boot.js` signs in from the `#t=` fragment and starts it. Voice in the deck only with `voice:true`. Since 18 Nov (ORCH-477, owner pick B): a deck card is as tall as what it holds at every width (no fixed frame, no `--swipe-card-h`); the answers are one bar pinned to the bottom of the screen (`.swipe-actions`, sticky) with the "If you approve" line in it (`.swipe-bar-then`); a result's file tiles open large in the page in `UI.reviewViewer` (← →, Close, Esc, "Open in new tab" inside; a PDF in the browser's own view without its toolbar) and a PDF tile shows its first page (`FileViewer.thumb({src, name})`, the icon stays without a PDF view). Compare: `deck.tick(ref)` / `deck.compare([a, b])` put two cards, or two options of one choice (`deck.optionRefs(item)`), side by side (`.swipe-pair`), each with its own answers; only the suggested answer is filled (two suggested sides: none); Close and Esc go back to one card. Every "All cards" list uses `deck.tickBox(ref, label)` (`.review-tick`, `.review-queue-item`); the list stands left of the deck (`.review-layout`) at every desk width and a phone shows "All cards · 1 of N" with ← → (`.swipe-jump`) and one side at a time with a switch naming both (`.swipe-pair-switch`). Gallery: "Review compare". Round 2 (18 Nov, owner sent back): the list is the kit's own, `deck.drawList(el)` (`.review-list-head` with "All cards" and one "Compare" button, `.review-group` with the ticket name and a count only when more than one waits, `.review-row` with icon, a two-line title and the deadline under it, the current card tinted with a 3 px mint left edge); ticks show only in Compare mode (`deck.setPicking(on)`, at most two; `deck.showPair()` opens them; Cancel, Close or Esc ends it); the phone's full list (`deck.openOverview()`) draws the same rows and gives focus back to its opener. A card reads in one column (`--review-card-w` 760 px, centred with its tabs on a wide screen): title, then one meta line (type · deadline · ticket key; `item.dueAt` within a day makes the deadline amber), the words box on `--surface-2`, files in equal boxes (2 columns, 3 from 1600 px, 1 on a phone) that never crop. One answer bar everywhere: the consequence line, then Later left and the answers right (44 px, 12 px apart, only the suggested answer filled). A programmatic focus of the deck shows no ring (`.quiet-focus`); a keyboard focus does. Gallery: "All cards list". Draft 24 Nov (ORCH-1804): `reviewPage({ticketPanel:id => href})` gives every card an "Open ticket" link (`swipeDeck` option `ticketLink(item)`, `.swipe-ticket`, in place of a stuck card's plain "Open"); the page shows that ticket beside the deck (`.review-layout.with-ticket` + `.review-ticket`, `.review-ticket-h`, `.review-ticket-b`) in place of All cards: the ticket page itself in one column, sticky under the top bar, scrolling by itself, with "Open full page" and Close; its filled buttons read as outline. A phone shows it in the card's place. At widths through 480 px, card links sit above the title so wrapped titles keep clear of the pinned answers. Gallery: "Review ticket panel". ORCH-2024, ORCH-2113: with the All cards list empty (nothing to review, or one card alone) and nothing else in the rail the layout is one column, so the Waiting / Answered switch lines up with the page heading and the empty state or the card sits in the 760 px card column under it (mockup `review.html?empty=1`, `review.html?one=1`). ORCH-2184 (Focused review C) / W-038 improved 28 Nov (owner: "still add Waiting / Answered and add Quick look, Short decision and Take your time as well"): `UI.reviewPage` puts the three groups as buttons in its own `.segmented` row between Waiting and Answered (`[data-group]`, each with its count, no button for a group with 0, with the decision-first switch on or off); a group shows only its cards in the deck and in `onChange`'s deck (the page's list follows), Waiting, a second click or Esc shows all again, Answered leaves the group; the group's last answer shows the deck's `endView` "What you decided" (`.attn-end`, `.attn-decided`, "Next: <group>", "All waiting"); `page.group` names the group on screen. `UI.attentionTiles` (`.stat-tile.attn-tile`, gallery "Attention tiles") is no longer used by the page; deck keys 1 2 3 J K M U with the decision-first card, Esc (`o.onEscape`) in every mode. ORCH-2185 (Focused review D, with `decisionFirst`): the ticket panel's heading becomes the tabs Ticket / Chat / What the helper does (`.segmented.review-ticket-tabs`, links with `aria-current`; "Terminal" only with the plain terminal's typing setting on; never "session"), "Open full page" a small icon; Chat is the ticket's chat lines over the Chat message box (`.review-panel-chat`, `.review-panel-log`, `.review-panel-box`), the helper tab its live screen (`.review-panel-term` holding `UI.term`, watching until Let me type) or the kit empty state; `reviewPage({moreItems})` / `swipeDeck({moreItems})` add the page's rows (Ask about this, Watch the helper) to the card's More. Gallery: "Review panel tabs". ORCH-2186 (Focused review E, with `decisionFirst`): `item.ideas` draws one `.swipe-idea` row per idea in `.swipe-ideas` with a `.segmented.swipe-idea-sort` Keep / Later / No (full width on a phone) in place of the plain list; the ok answer is "Save" / "Save, N left for later" and answers ok with `note.ideas` `{keep, no, later}` (numbers from 1); `UI.ideasWord(sorted, total)` words the answer ("2 kept, 1 no, 5 for later"). Gallery: "Ideas card". ORCH-2316 (gaps against the approved Review drafts): Review's list is "Needs you" (`swipeDeck` option `listTitle`) with the groups Holds up work now, Put it live, Try it yourself, Look at the result, and each row's second line says why it waits and its ticket; Comment is on every card and turns on pointing (`.swipe-card.commenting`, `.swipe-commenting` banner with Whole card and Done; a paragraph `.swipe-point` takes a comment, a picture a numbered spot in the viewer); words never zoom (`.swipe-preview.no-zoom`, no expand on old/new wording); a release says "Put it live" / "See the changes"; a result card folds its steps under "What the helper did" (`details.doc-steps`) and names an open part as "You asked for / You got". Owner's walk of 28 Nov: the count, the bar and Undo in `.swipe-top` appear with the first answer (`.is-fresh` before it; W-038); `UI.attentionTiles` draws no tile for a group with 0 (W-038); `compare:false` (deck and `UI.reviewPage`) is a deck with no Compare button, ticks or pair in its lists (O-06, the dashboard's Review); a page puts `.review-main` before `.review-rail` so Tab reaches the decision first, and the master stands the list on the left on a wide page (`order:-1`; `[data-narrow]` on `.review-layout` is one column, card first; W-036); everything in `.review-main` shares the card's reading column, one right edge (FX-06); `.review-side` ends above the Live bar or panel (O-04); a phone card keeps the desk's reading order (question, evidence, explanation with its links, answers) and the answer bar stands above the tab bar and the Live bar (W-042). Gallery: "Compact waiting list". ORCH-5197 (ORCH-5059 pick A): cards that share a `joint.key` (`orch/jointcards.py`) become one item (`UI.review.joinItems`, `item.joint`, `item.jointRows`): a row each (`.swipe-joint-row`) with Answer alone, one answer for all, sent as one answer per question; every number counts questions (`UI.review.weigh`). ORCH-5059: when a card carries `waits` (`{group: work, result or can_wait, holds}`, from `orch/attention.py`), `UI.review.mapCard` names its list group by it (`UI.review.WAITS`: Work waits, Look at the result, Can wait) in place of the lane, and the row's second line says what it holds ("Holds a release") or "Nothing waits on this"; the dashboard's Review shows the three counts as plain `.stat-row` tiles over the cards on a wide page. The line under each number names what waits (`UI.review.waitsLine`); the tiles stand down while the Live panel takes the bottom of the window. |
| `review.js`, `widgets.css` (22 Dec, ORCH-4905, owner picked A) | Review on a phone, the card first: `UI.reviewBar(slot, {nav, deck, view, group, extra, text, menu, toDeck})`, one row above the card (`.review-bar`: the list button with "2 of 13 need you", Undo while it works, ← →). A tap opens a `dialog.sheet-phone` with the tabs, the page's own button and the list. `UI.reviewPage` draws it with `phoneBar:true` (`barText`, `barMenu` fill the sheet). It stands in every state (one card, none, Answered); from 721 px the tabs stand on the page as before. |
| `interaction.css`, `overlay.js`, `select.js`, `date.js`, `components.js` | Dialog lifecycle, custom select (one SVG chevron), calendar, toast with Undo (`UI.toast`), menus, tabs and segments keyboard. |
| `widgets.css` (31 Dec, ORCH-6915, owner's yes) | A stage of a flow (`.flow-stage`) that has stopped has one button (`.btn.outline.sm`) right below its sentence, as wide as its words. |
| `components.js`, `interaction.css`, `widgets.css`, `frame.js`, `restarting.html` (28 Dec, ORCH-6586, owner's yes) | A toast over a message box: mark the box `data-toast-clear="box"` and the toast stands above it in the corner (a line over the box marked `data-toast-clear` stays readable). A person who is not the owner: the page has `html[data-not-owner]`; `.banner.slim.owner-note` says in one sentence who can change it, and what only the owner may press is marked `data-owner-act` and is not shown; a switch stays, disabled. A native `select` is as high as an input in every browser and draws its own arrow. `restarting.html`: the page for the seconds a dashboard restarts. |
| `motion.css`, `motion.js` | Motion tokens in use (see Motion contract). |
| `icons.js` | One icon set, `icon('check', 16)`. |
| `preview.css`, `fileviewer.*`, `evidence.js`, `blocks.*` | File and result previews, viewer, proof, blocks. |
| `results.css`, `results.js` (17 Nov, ORCH-263) | Result widgets, look from Focus draft D: `UI.result(item, {size: 'sm' \| 'lg', state})` for the 16 kinds (Markdown, text and logs, code, JSON and YAML, table, web page, PDF, picture, video, audio, chart, change, pull request link, archive, plain link, unknown file), each loaded, empty, loading, error and too big; `UI.resultOverlay(list, i)` the big overlay (← → between results, × Close, Esc; a click beside it does nothing). A link item with `plain: true` (an address that works only on the workspace's own computer, seen from elsewhere) is words, not a link. `UI.result.kindOf(name)` picks the kind. No fetching: the page hands in the content. Gallery: Result widgets. The dashboard feeds them from a ticket's real files, evidence, check runs and links in one place (`pages/results-feed.js`, ORCH-697: `resultsHost(ticket)` on wall tiles, in a session's chat, on the Results shelf of a Focus pane and on the ticket page; the shelf `.live-shelf` in `widgets.css` (ORCH-1356) is a column beside the chat in full screen and in the bottom layer from 900 px, a one-row strip above it on the right and on a phone); `.results-host`, `.result-links` and `.result-more` lay them out. |
| `results.css`, `results.js` (1 Jan, ORCH-7008, the step the three chat drafts share) | The review card inside a ticket's chat: `UI.chatResult({id, label, title, text, got, shots, left, then, blocked, done, open, state, onDone, onLater, onShow, onAgain})` (`id` names its buttons; `.chat-result`): a small picture that opens all of them large, at most three lines of what you got, what is left (`.swipe-left`), then Open in Review, Later and Done. Later folds it to one line with Show; no filled button. Gallery: The Chat's own widgets. |
| `results.css`, `results.js` (2 Jan, ORCH-7038, draft H of ORCH-7008) | Everything else you decide on or look at inside a ticket's chat: `UI.chatCard({id, kind, family, label, holds, when, title, text, facts, state, …})` (`.asked-card` on the frame of `.chat-result`). **Decide** (Question, Choice, Ideas, Before and after, Changed words): an amber dot, one sentence, the thing small, its answers as buttons; the suggested one is filled on the newest card only (`quiet` on older ones, and on every card in the Focus panel: the page beside it has the filled button). **Look** (Pictures, Document, Numbers): no dot, the thing, Later and the card's own word at the end. `state`: `line` (an older card: its question and Show), `later`, `saving` (Undo open), `done` (what you answered, with Change or Open again). Never for what only a person may press (a command, a merge, putting something live). Gallery: The Chat's own widgets. |
| `results.css`, `results.js` (2 Jan, ORCH-7039, draft H of ORCH-7008) | What only the person can do, and where a helper is stuck, inside a ticket's chat: `UI.chatAct({id, kind, family, act, armed, step, now, facts, ways, steps, …})`. **only** (Put it live, Run it): its own surface and a lock, the act named in the button, what it changes and whether it can be undone, then one plain step above that button (Not yet, Put it live now). The page sends it once, after the step; words never do. **needs** (Blocked, Try it yourself): no card around it, the helper talks with two or three ways on, or a short list to tick with It works and It does not work. A folded line offers Undo only when the page knows orch can take it back, with a step of its own. Gallery: The Chat's own widgets. |
| `results.css`, `results.js` (2 Jan, ORCH-7040, draft H of ORCH-7008) | One line under the message you wrote in a ticket's chat, which says what happens with it: `UI.chatSaid({id, text, busy, acts: [{key, label, say, off, onClick}]})` (`.chat-said`): right aligned, quiet words in a status, a spinner while a helper is at it, at most two small text buttons. Undo names what it goes back to ("Undo, back to Done"); `say` is the whole of it as the button's tip. Only under the newest message, gone when the helper answered. Gallery: The Chat's own widgets. |
| `widgets.css` (16 Dec, ORCH-4229, owner picked draft B on ORCH-4219) | Workspace contact cards on the Relay page: `.wsc-me` (this workspace, what the others see), `.wsc-head` (heading with the tag filter `.segmented`), `.wsc-legend` of `.wsc-st[data-st=yes\|always\|ask\|no]` (four rights that never look alike: soft green, filled brand, soft amber, dashed), `.wsc-grid` of `.wsc-card` (`--c` the workspace colour: tinted `.wsc-card-h`, big badge `.wsb.wsc-tile`, `.wsc-desc`, `.wsc-tags` / `.wsc-tag`, `.wsc-both`, You may / They may `.wsc-rights2` of `.wsc-rights`, `.wsc-last`, `.wsc-card-f` Open in Chat) and `.wsc-phones` of `.wsc-phone`. Built by the dashboard's `blocks.js` (`drawWorkspaces`, add-on view block `workspaces`). Gallery: Workspace contact cards. |
| `widgets.css` (17 Dec, ORCH-4414, owner picked draft AB) | Files page, calm list and photo grid (`.files.files-calm`): one-line rows of about 36 px (a small icon or the picture, the name, Kind only where the middle pane is 560 px or wider, Size, Changed) under a column head that sits inside `.files-list` and stays on top; the count as a quiet pill beside the path (`.files-count`); the foot line `.files-foot` (`.files-pos` "4 of 20,000", `.files-keys`; not on a phone). Rows from many folders (`.files-mid.searching`) show the whole name with the ticket key beside it and the folder cut from the left (`.files-lcut`). A folder that is mostly pictures opens as `.files-photos`: newest first under day headings that stay on top (`.files-day`: Today, This week, Earlier · December), `.files-photo` tiles with the name and date always under the picture (`.files-photo-pic`, `.files-photo-cap`), jump chips `.files-jump` and the size slider `.files-size` (`--files-tile`; not on a phone). A tile click fills the normal preview pane. Built by the Files add-on's `files.js`. Gallery: Files page. |
| `widgets.css` (19 Nov, ORCH-834) | Switch list from the Skills page (draft A): `.switch-table` (on a `.data-table`: a switch or an "Always on" chip in the first cell, name with one quiet line, `td.nowrap` for short words, a row click opens the side panel; on a phone each row stacks; a row with no switch or chip has an empty first cell, which the kit hides, and `colspan="2"` on its name cell, so no empty room stays on its left, ORCH-3011), `.list-tools` (the segmented filter and the search above a list) and `.facts` (label and value pairs in a side panel). Gallery: Content, Switch list. |
| `widgets.css` (20 Nov, ORCH-840) | `.sheet-actions`: Save and Cancel stay in view at the foot of a side panel (`dialog.sheet`) while its form scrolls (Skills page, Edit). Gallery: Content, Switch list. |
| `widgets.css` (25 Nov, ORCH-2065) | Setting row (`.setting-row`): a switch only where flipping it saves the setting. When the change happens somewhere else (Chat), the row states today's behaviour from the record and its action is a secondary `btn outline sm` that names the destination ("Change in Chat"), never a switch that flips back. Gallery: Setting row. |
| `widgets.css`, `widgets.js` (26 Nov, dashboard decisions D4-D6, owner picked A) | One look per page state, the same on every dashboard and add-on page: `UI.pageEmpty({title, text, step})` (`.page-empty`): a page with nothing in it yet says what is missing and in one sentence what shows up here, with the first step right there (the page's own input with its green button, or one green button); no step where the helper fills the page. `UI.pageNotice({what, still, action, tone})` (`.page-notice` on `.banner.attn`/`.error`): when something is wrong ONE notice right under the page name: what happened (bold), what still works, one green button (Start Factory, Try again); the page keeps its name and what it can still show; Home says the same sentence once; never a command to type, never "this computer". `UI.failText(status, body)`: the plain sentence for a page whose own data did not load (the server's plain sentence, else "orch did not answer. Try again in a moment."); never JSON, a path or the browser's error text. `UI.settingsButton({href})` (`.settings-btn`): an add-on's one Settings button (gear + Settings, outline), first among the page top's buttons; it opens that add-on's part of Settings (`#settings/addons/<name>`), whose "Back to <page>" returns to where the person came from. Gallery: One look per page state. |
| `widgets.css`, `widgets.js`, `icons.js` (11 Dec, ORCH-3699, owner picked A) | Search palette `UI.palette({label, placeholder, foot, items(q), none(q)})` (`dialog.palette`): the menu's Search row and Ctrl/Cmd K on any page open ONE window; `items(q)` gives the groups for what is typed (`{head, rows:[{id, label, icon, key, hint, href, run}]}`: Needs you, Helpers working, Go to, Do, Tickets); arrows choose, Enter opens `href` or runs `run`, Esc or the esc key button close it; role combobox + listbox with `aria-activedescendant`. New icon `search`. Gallery: Content, Search palette. |
| `question-card.js`, `components.css`, `widgets.css`, `widgets.js` (11 Dec, ORCH-3902, owner picked A on ORCH-3699) | Home's Needs you rows: `QuestionCard.mount(host, q, {compact:true, fill})` (`.qcard.qcompact`) is the card's choices as small buttons at a row's end (the suggested one says Suggested, ORCH-4890, and is filled only with `fill`: one filled button per page), the same 5 s Undo (`Undo n`) and the same send; no Write your own, no Discard (those stay on the full card). `UI.shortRow({icon, tone, wrap})` leads a short row with a round icon (`.short-ic`, `data-tone` attn / info / ok) and, with `wrap`, puts its side under the words on a phone (`.short-wrap`). Gallery: Answer tiles, Home's Needs you rows. |
| `widgets.css` (22 Dec, ORCH-4898, owner picked A) | Start here, the first steps of an empty Home: `.short-row.short-wrap` rows in a card with "1 of 3 done"; `.short-ic` holds the step's number, then a check (`data-tone="ok"`) and the word Done. Only the next open step has the filled button. No new style. Gallery: Start here. |
| `widgets.css` (11 Dec, ORCH-3903, owner picked A) | All add-ons page: `.addon-find` (the find box), `.addon-group` (one titled list), `.addon-tiles` (grid, 3 / 2 / 1 columns) of `.addon-tile`: an add-on that is on is an `a.addon-tile` to its page (`.addon-tile-ic` soft brand square, `.addon-tile-text` with the name and one live line, `.addon-tile-tag` for "· in menu"); one that is off is a `div.addon-tile` with what it does and its outline Turn on at the end. Gallery: All add-ons. |
| `widgets.css` (11 Dec, ORCH-3904, owner picked A on ORCH-3699) | Phone top bar: up to 720 px the top bar stays above the page, slim: the Home icon, the Search icon `.topbar-search` (a `btn ghost icon`, 44 px; opens the one Search palette; hidden on wider screens and while the phone menu is open, which has its own Search row) and New ticket. `.menu-open-only` marks what shows only beside the open phone menu (the page name, Chat, the Test version mark). A full-height add-on frame ends under the top bar. Gallery: Phone top bar. |
| `widgets.css` (19 Dec, ORCH-4564) | State menu `.state-menu` (a `details.menu` whose summary is a `btn outline` with a `.dot`, green `.ok` and `data-on` while the feature runs, and "Name: On" / "Name: Off"; its `.menu-pop` opens under it on the right and holds ordinary `.card-row` switch lines). For a feature that runs in the background and is set once (Review: Auto Review), so it does not take a card of its own. Gallery: State menu. |
| `widgets.css`, `icons.js` (16 Dec, ORCH-4223, owner approved Spaces draft D2) | Show menu `.show-menu` (a `details.menu` whose summary is a `btn outline` with the `filter` icon and the number it hides, "13 hidden" or "All tickets", marked `data-hiding`; `.show-pop` holds `.show-opt` ticks, a ticked line is shown, each with its number, and one `.show-note`; on a phone, up to 720 px, the same ticks are in one Filter menu at the right end of the search row, ORCH-4802, and it stays on the screen, ORCH-5733). Space chip `.space-chip` (the Space's icon and short name after a ticket title). Tickets List, Board and Calendar. Gallery: Show menu. |
| `widgets.css` (17 Dec, ORCH-4412, owner picked draft D on ORCH-4410) | Space Review: the `.space-tabs` carry the Review `.count` (the one-line head it had first is gone, ORCH-4506: every tab has the same head); the head's `a.space-wait` ("3 questions wait for you", amber dot) and a waiting row's `a.plan-ask` ("Asks you"), quiet amber text; the main Review's "In Spaces" block `section.card.in-spaces` of `a.card-row.in-spaces-row` (icon and name, `.in-spaces-go` "3 waiting ›"), under the Needs you list (wide) or right under the answers (phone). |
| `widgets.css` (18 Dec, ORCH-4511, owner picked draft C) | Space Files and Links lists: `.space-list-tools` (count; search and the phone Sort menu `.space-list-sort` in `.space-list-find`), `.space-list-sorted` ("Sorted by … · Back to newest first" only when the order is not newest first), the framed `.space-list` (`data-tab` files or links sets `--sl-cols`) with `.space-list-head` (column buttons with `aria-sort` and one `.chev`), `.rlog-day` headings Today, Yesterday, This week, Earlier (newest first only) and `.space-list-row` on `.space-list-grid`: icon or `.space-list-pic`, `.space-list-fname` (cut in the middle, the ending stays) or `.space-list-main` (bold `.space-list-title`, state `.badge`, `.space-list-addr`), `.space-list-facts` (`.space-list-places`: `.space-list-ticket`, `.space-list-from` "where · who", `.space-list-also`), size, time, `.space-list-act` (Download, or Copy link `.space-list-copy` shown on hover or focus at a desk). A phone stacks each row. `.space-notes-fold`: Space notes folded to one line with their first words. Built by the dashboard's `spaces.js` (`spListTab`). Gallery: Space Files and Links lists. |
| `widgets.css` (26 Dec, ORCH-6223, owner picked look B) | Inbox list: `.ib-list` of `.ib-card` groups, a `.ib-row` per drop (`.ib-what` \| `.ib-where` \| `.ib-acts`; `.ib-under` spans the row), `.keeper-card` (the Gatekeeper: switch, blocked items), `.came-row` (where a space put an item, Undo), `.sp-name` (a space named in a line), `.sp-offer` (one question after a click, with its Undo). The menu "Somewhere else" is `details.menu.menu-layer` with a search in it. Drop cards stay for Put on tickets and Bin. |
| `widgets.css`, `icons.js` (16 Dec, ORCH-4224, owner approved Spaces draft D2) | Spaces: the Spaces list `.space-grid` of `a.card.space-card` (`.space-icon`, `.space-card-top` name and a needs-you chip, goal, `.progress-labeled`, `.space-card-facts`) and the dashed `.space-card-new`; finished spaces as `.space-fin-row`. A Space page: `.space-head` (icon, goal as the title, `.space-head-prog`, `.space-head-acts`), `.helper-cards` of `.helper-card` (`data-state` working, waiting; who, `.helper-card-doing` in two lines, `.steps-bar`, then the buttons in `.helper-card-f`, always in that order), `.space-tabs` (sticky `.tabs`). Work: `.plan-group` (a framed group with `.plan-group-h`; `.plan-needs` for Needs you), `.plan-add` (the add line: input, stage select, Add; pasted files wait in `.plan-add-files`), `.plan-cols`, one `.plan-stage` per stage with `.plan-list` of `.plan-row`: the SAME columns on every row, [`.plan-row-grip`][`.plan-row-tick` or `.plan-row-glyph`] `.plan-row-main` (title button `.plan-row-t`, `.plan-row-sub` with `.task-kind`, `.steps-bar`, `.clip-count`) \| `.plan-row-who` (`.who-chip`, `.none` for nobody) \| `.stage-chip` (a `details.menu` whose chip opens Move to) \| ⋯; `.is-done`, `.is-open`, `.is-drag`, `.is-over`; `.plan-done` folds what is done. A row opens in place as `.task-panel` (note, `.drop-zone` with `.task-file` tiles and `.task-file-x`). Files: `.space-file` rows, `.space-notes-box`. Menu: `.nav-sub` lists the open spaces under Spaces. Icon `space`. |
| `widgets.css` (17 Dec, ORCH-4334, owner picked draft B on ORCH-4109) | Rule changes timeline: `.rlog-filters` (By segments, Area select, a switch), the card `.rlog` of day headings `.rlog-day` and rows `details.rlog-item` on a thin rail (`.rlog-dot`, time, `.rlog-what`, an area chip, `.rlog-who` with an avatar, a chevron; `data-who` person, helper or orch; `.rlog-did` is the quieter row for what a rule did), a row opens to `.rlog-more` (`.rlog-fact` label and value, `.rlog-acts`), `.rlog-none` for a filter with no match, `.rlog-nohist-row` for areas with no change recorded yet, `.rlog-strip` for the summary line. Phone: a row is two lines, the filters stack. Gallery: Rule changes timeline. |
| `widgets.css` (20 Dec, ORCH-4520, owner approved draft B3 on ORCH-4507) | Queue tab of the Tickets page: `.queue-page`, `.queue-say` (the sentence on top), `.queue-legend`, the settings bar `section.card.queue-set` (`.queue-set-row`, `.queue-set-item`, `.queue-set-l`; More settings `details.queue-more` with `.queue-pop`, `.queue-pop-row`, `.queue-pop-foot`, `.queue-budget`), `.num-step` / `.num-step-v` (a number with a minus and a plus, one click a step; not `.stepper`, which is the steps line), `.queue-body` of `section.card.queue-card` with `.queue-row` (`.queue-n` place, `.queue-main`, `a.queue-t`, `.queue-st`, `.is-warn`, `.queue-menu`), chains `.chain` (`.has-kids`, `.is-num`, `.is-on`; hover or focus inside lights one and dims the rest) with `ul.chain-tree` of `.chain-row` (`.chain-main`, `.chain-sub`; the tree lines and the small arrowhead are borders), `.queue-group` (At a set time), `details.queue-wont` (a folded list: Won’t start by itself, Built, waits for the merge; a `.queue-st` in its summary says what happens; `.queue-wont-foot`), `.queue-rest` (Show N more under the first rows of a long list, ORCH-4982), `.queue-sub` (the tickets under one reason of the Waiting card, whose row has `.queue-t` as plain text and a Show button with `aria-expanded`), `.queue-sheet`, `.queue-wait`, `.queue-sep`. Built by the dashboard's `pages/queue.js`; mockup `board/queue.html`. Gallery: Queue tab. |
| `widgets.css`, `widgets.js` (24 Dec, ORCH-4985, owner picked A on ORCH-4961) | Lines inside a ticket group: `.group-note` (a few quiet words after a group's number; `.is-warn` for a wait that cannot end) and folded lines that split a long group, each with its own number: `tr.part-row` > `button.part-toggle` in a `.ticket-table`, `button.short-part` in a short group (`UI.shortGroup({note, parts})`, with `.short-note` under the name). Built by the dashboard's `pages/tickets.js`; mockup `board/list.html`. Gallery: Ticket group lines. |
| `widgets.css` (20 Dec, ORCH-4577, owner picked draft E on ORCH-4575) | Webhooks list: `.wh-held` (a call that waits for a person: `.banner.attn` with eyebrow, h3, why line, Drop and Release as two equal outline buttons), `.wh-quote` (`.wh-quote-box`, `.wh-quote-more`: text from outside, quoted, capped to 6 lines, never a link), `.wh-tools-r` and `.wh-order` (right half of the tools row), `.wh-list` of `section.card.wh-item`, the row `.wh-head` (`.wh-tog` with chevron, `.wh-dir` direction tile, `.wh-tog-t`, `.wh-goes`, `.wh-acts`), `.wh-drawer` with its call rows (`details.rlog-item`) and `.wh-more-row`, `.wh-none`, `.wh-nowrap`. Phone: the row is one column, a call row is two lines (`.wh-list .rlog-item`). Gallery: Webhooks list. |
| `widgets.css` (23 Nov, ORCH-1739) | Add several at once (owner pick A): `.pick-list` / `.pick-row` (real checkboxes, `.pick-why` for one added because another needs it), `.consent-list`, the run's steps `.run-steps` / `.run-step.is-now\|is-done\|is-bad\|is-skip` with `.run-ic`, `.run-sub`, `.run-reason`, `.progress.indeterminate` (no honest percentage), `.elapsed`, `.done-list`, `.banner.slim`, `.dialog-head`, `.link-quiet`, and `dialog.dialog.sheet-phone` (a bottom sheet with sticky actions under 600 px). Built by the dashboard's `pages/addon-add.js`. Gallery: Add several at once. |
| `widgets.css`, `widgets.js` (25 Nov, ORCH-2034) | Pick several and change them at once: a checkbox per row (`.pick-cell`, `.row-pick`, 32 px target; the header box picks every shown row, indeterminate when some are), the picked row `tr.is-picked`, and `UI.bulkBar({count, busy, actions, clear, label, key})`: the bar that stays at the foot of the screen while rows are picked ("3 selected", the actions as menus that open upwards, Clear; `busy` "Saving 2 of 5…" with a spinner, the actions wait; `data-toast-clear`). By keyboard (ORCH-5117): right after the checkbox of a ticked row stands `.row-go` ("Change 2 tickets"), seen only while it has the focus, which moves the focus to the bar; Escape unticks all, and the focus goes back to the row. Built by the dashboard's `tickets.js` (Status, Priority, Epic). Gallery: Pick several. |
| `widgets.css` (6 Dec, ORCH-83, owner picked draft C, 6 Dec) | Usage, overview first and one Save: the overview shows every account as a short tile (`.usage-tiles` / `.usage-tile` with `.usage-tile-h`, `.usage-tile-m`, `.usage-tl`, `.usage-money`; a subscription has `.usage-ring` at the window nearest its limit, `.is-near` in the warning colour from 2 points under it), groups with a heading line (`.usage-lh`, `.usage-grp`), the accounts beside the API credits (`.usage-ov` / `.usage-col`) and Kinds of work, History and How work is spread side by side (`.usage-ov2`). Change rules (`.usage-edit`) makes every account one compact row (`.usage-erow`: `.usage-e-id` order, switch and name; `.usage-e-lims` / `.usage-limrow` the limits with `.usage-num` and `.usage-sel`; `.usage-e-k` kinds of work in `.usage-chips`, model, end); a change only marks its field (`.is-changed`: a quiet mint tint, a dashed outline round a group of choices, never red) and the old value stays in sight ("was 90%"). The kit's `.bulk-bar` is the one Save bar (`.usage-bar`, `.usage-bar-t`, `.usage-blist`, `.usage-then`, `.usage-bar-note`): the changes in words, the what-if line, Discard and Save; on a phone at most two lines of words with the buttons right under. Built by the usage add-on's `usage.js`. Gallery: Usage overview and Change rules. |
| `widgets.css` (9 Dec, ORCH-3562, owner picked page C and Lean numbers) | Monitor: one plain sentence first (`.mon-say` in a card, at most two buttons), the four numbers of a computer (`.mon-quiet` of `.mon-num`: processor, memory, disk, helpers; `.mon-meter` = label and value over a `.progress`, `.is-near` warning and `.is-full` danger colour; `UI.spark` trend; `.mon-num-note` one quiet line) with the rest behind Details (`details.mon-details` with `.mon-facts`: load, swap, every disk inside and external), helpers by ticket (`.mon-ticket`, `.mon-bars`), what happened (`.mon-feed`, `.mon-when`), the rules with state pill and last action (`.mon-rule`, `.mon-then`), the every-computer overview (`.mon-hosts` of `.mon-host`, `.is-off` for a computer that does not answer) and the phone notice (`.mon-lock`, `.mon-phone`, `.mon-phone-h`); `.mon-grid` / `.mon-col` the two columns, `.mon-sheet` two columns of samples. Built by the monitor add-on's `monitor.js`. Gallery: Monitor. |
| `widgets.css` (25 Dec, ORCH-4697, owner picked draft A on ORCH-4685) | Manager: three numbers `.mgr-stats`, a question with its choices `.mgr-need` / `.mgr-acts`, its tasks as `.may-row` with a name that opens it (`.mgr-name`, `.mgr-more`), a list of lines with a time and one button `.mgr-line` (`.no-t` without a time), a tick row `.mgr-check`, the switch with its word in a page head `.mgr-onoff` |
| `widgets.css`, `widgets.js`, `icons.js` (16 Dec, ORCH-4232, owner picked C2 "Pulse" on ORCH-3984) | Pulse, every ticket's trace live: `.pulse` of `.pulse-row` (label `.pulse-l` with `.pulse-k` / `.pulse-t`, the trace, the numbers `.pulse-r` with `.pulse-n`, `.pulse-last`; `.is-head` axis row with `.pulse-ax`, `.pulse-tick`, `.pulse-now`; `.is-all`, `.is-working`, `.is-needs`, `.is-open`), `UI.pulseTrace({from, to, steps, files, states, marks, many, beat})` (a spike per step, `.pulse-file` dot per file, `.pulse-base` state line working / you / review / done / quiet, `.pulse-mark` buttons person / helper / orch / quiet / needs with 24 px targets, `.pulse-burst` "N steps in M min", `.pulse-beat` at now; `UI.pulseBins`, `UI.pulseBursts` are the plain parts), `UI.pulseLegend({note})`, `.pulse-fold` (quiet tickets in one row), `.pulse-lines`; the activity line `UI.actRow({id, when, exact, icon, key, title, say, tier, end, sel, fold})` (`.act-list`, `.act-row` tiers person / helper / orch / quiet / needs, `.no-tk`); `.chip-row` (a row of filter chips), `.pulse-tools` (chips, time choice and Pause; on a phone the chips scroll and the time choice and Pause share one line), `.since-line` (one sentence of what happened since the last look). Icon `pulse`. Built by the dashboard's `pages/pulse.js`. Gallery: Pulse. |
| `widgets.css` (16 Dec, ORCH-3592, owner picked A on ORCH-3572) | Connection speed chip: `.speed-chip` on a `.topbar-chip` next to the Test version mark (dot `.dot.ok` / `.dot.warn` / `.dot.bad`, the delay, the data per second `.speed-rate` hidden under 600 px; `data-tone` ok / slow / bad), its panel `.speed-pop` (title, one plain sentence `.speed-lead`, four rows `.speed-kv`, Details `.speed-more` with files and answers, slowest answer and the delay graph `.speed-spark`, Copy for a problem report). Built and measured by the dashboard's `speed.js`; turned on per browser in Settings › About & updates › Debug. Gallery: Connection speed chip. |
| `qr.js` | QR code picture for a link (`OrchQR.svg(text)`, byte mode, ECC M, null when too long), used by Share my places (ORCH-1273). |
| `docs.css`, `docs.js` (19 Nov, ORCH-735) | The Documentation page: `UI.docs(host, data, {at, link, settings, sel})` draws the overview (three layers, Start here, lines for what works together, live facts) or one page (page list at the left, a flow in lanes You / orch / Helper / Outside / Server, a state diagram or side-by-side flows, Under the hood with live facts, commands and places). Data: `contracts/docs-pages.md`; sample `samples/docs-sample.js` (generated). Gallery: Documentation page. Positions are set through CSSOM (no style attributes). |
| `term.css`, `term.js`, `xterm*.js`, `LICENSE-xterm.txt` (19 Nov, ORCH-744) | The helper's real screen, `UI.term({label, onInput, onSize})` on the terminal bridge: xterm.js 5.5.0 with its WebGL renderer and fit addon, vendored unchanged (licence and checksums in `LICENSE-xterm.txt`; the xterm.css rules it needs are in `term.css` on tokens). Watching only by default, **Let me type** switch, Copy, a paste with a line end asks once, the screen follows its box while typing. Gallery: Terminal. |
| `browser.css`, `browser.js` (22 Nov, ORCH-1493, ORCH-1494) | The helper's browser, live: `UI.browserView({label, onStop, onHide})` on the browser add-on's stream (`/api/browse/stream`). Screen pictures on a canvas scaled to its box, tabs (two or more), up to three cards of what the browser stopped, Stop, Hide, pinch to zoom. `UI.browserPeek({onOpen, wide})`: the small live preview, the one way in. `.bview-beside`: the view next to the steps. Take over and give back (ORCH-1495): `control` option, `handle.control({state, mine, asking})`. Gallery: The helper's browser, live. |
| `screenview.js` (25 Dec, ORCH-4536; 2 Jan, ORCH-7005) | The workspace's one shared browser: `UI.screenView({label, connect, onHide})`, Watch or Control. The browser sends the pictures, drawn on a canvas (`.bview-pic`); in control the person's pages as `.bview-tabs` and a page's drop-down list as `.bview-pick`. Looks from `browser.css`. Gallery: The shared browser, watch or control. |
| `widgets.css` (19 Nov, ORCH-834) | Switch list from the Skills page (draft A): `.switch-table` (on a `.data-table`: a switch or an "Always on" chip in the first cell, name with one quiet line, `td.nowrap` for short words, a row click opens the side panel; on a phone each row stacks; a row with no switch or chip has an empty first cell, which the kit hides, and `colspan="2"` on its name cell, so no empty room stays on its left, ORCH-3011), `.list-tools` (the segmented filter and the search above a list) and `.facts` (label and value pairs in a side panel). Gallery: Content, Switch list. |
| `widgets.js`, `widgets.css` (16 Dec, ORCH-4227) | Pane split from the Spaces draft D2: `UI.paneSplit({panes:[{el, head, label}], sizes, onResize, onMove})` puts panes (`.pane`, head `.pane-h` with its grip `.pane-grip`) side by side with a line between each two (`.pane-divider`, role=separator: drag, arrows 5 %, Home / End, double click equal; each side keeps a fifth); a side moves by its grip onto another pane. `UI.paneSplit.most(width)`: 1 pane under 1000 px (phone, tablet, half a window), 2 on a laptop, 3 from 1600 px. The session picker in a head is `.pane-pick` (a `.menu`; a ticket without a helper says "Start a helper here", `.pane-pick-start`); a helper's report in a lead's chat is `.report-card` (`data-asks` while its question waits). Used by a Space's Chat tab (`pages/spacechat.js`). Gallery: Pane split. |
| `question-card.js` (31 Dec, ORCH-6916) | A Factory stop on the full card: `facts: {warn, asks, rows}` shows one amber line and label and value rows; `option.ask = {label, prefix}` opens one field under the choices first (empty is fine), sent as the choice or `prefix` + words. Shown in `demo.html`. |
| `question-card*.js`, `composer.*` | Question card, chat composer (`UI.composer`: words, pasted screenshots, picked or dropped files; `voice:true` adds Record, `UI.voiceRecorder`, words only from on-device speech to text; `send:false` inside the Review comment sheet, ORCH-422; `layout:'row'` is draft D's message box in a Focus pane: previews above one line of clip, words and Send, ORCH-695; `onStop` with the returned `writing(true)` shows Stop in place of Send while a helper writes, beside it once there is something to send, in every chat with a helper, ORCH-6911); `.drop-strip` around a `layout:'box'` composer is the ticket page's drop place under its buttons: one row at rest, open in place when filled, `[data-drag]` while a drag is over the page, `.drop-strip-done` the line after Add with Undo, ORCH-4281). |
| `gallery.html`, `gallery.js`, `gallery.css`, `state-controls.js`, `samples/` | The living style guide, its fixtures, and the Loaded / Loading / Empty / Error switcher the mockup pages use. |
| `mockup.css` | Mockup-only layout, linked only by the dashboard mockup pages (merged from the former per-draft sheets, #795 D1). Every rule is scoped with `body.mk-<draft>`; not for product pages, no new rules (R6.2). |
| `widgets.css` (#863, #1025, #1901) | List row with visible actions (`.row-acts` at the end of a `.list-row` or a block list `li.acc-li`; gallery `#list-row-actions`); file card `.file-grid` / `.file-tile` with list view and loading cards, moved here from the ticket page (gallery `#file-card`); a `.switch` keeps its 36 × 24 track in a tall row (gallery `#switch-row`). |
| `tokens.css` (#908) | Link-tile brand colours `--link-*` come from `brand/tokens.json`; `widgets.css` uses only these variables. |
| `COMPONENT-QA.md` | The 13 Nov component audit (QA-01..30). |
| `demo.html` | Older question-card and proof demo. |

## How to add a component

1. Read this file and open `gallery.html`; check it does not already exist (search the gallery and `components.css`).
2. Write the CSS on tokens only (no hex colours, no px outside the spacing scale, durations from `--dur-*`).
3. If it needs script, add a builder to `widgets.js` that uses `textContent` for text.
4. Add the gallery entry with every state; run the gallery check (`uv run pytest tests/test_orch_ui_kit.py`) and the UX checks (`node workspace/src/orch_ui/tests/ux_checks.cjs`).
5. Use it from the page; update the matching mockup page in the same PR.

## UX/UI checklist (owner, 16 Nov 2026)

Every UI change (page, component, state, words on screen, motion, mockup, visual fix) and every review of one passes
this list before it is called done. It extends the rules above and never overrides them: owner rules > this file and
`AGENTS.md` R6/R7 > the checklist > general practice. The procedure is skill `orch-ux-checklist`
(`.agents/skills/orch-ux-checklist/`); thresholds, how to check each item and the sources (WCAG 2.2, NN/g, web.dev,
GOV.UK, Material) are in its `references/CHECKLIST.md` and `references/RESEARCH.md`.

**How:** screenshots at exactly 1280x800, 1920x1080 and 390x844 (plus 320 for reflow), one set per state the change
touches (loaded, loading, empty, error, stale, long content), one with keyboard focus on the main action and a
before/after pair around the main click. Answer every item yes / no / n.a.; fix every "no" or say why. The PR body
says `UX checklist: 61 items, N n.a., all others yes` (or the "no" lines with reasons), `Screenshots:`,
`Mockup: updated <where>`, `Master: <change or none>`. A change of look, flow or words goes to the owner as a review
card with the before and after pictures.

**Never ship with a "no":** A1, A3, B2, D2, E3, H1, H3, H5, I1, L1.

| Group | Items |
|---|---|
| A Design system | A1 no new CSS, `<style>` or hex outside the master · A2 tokens only, 4-pt spacing, radius 8/10/12 · A3 master components only, new ones in the gallery · A4 SX-2 type scale, SX-1/SX-4 edges judged at exactly 1280 · A5 mockup changed in the same PR and matching · A6 polish: one edge per side, status icon in pills, no lone-initial avatars, ellipsis, nothing clipped |
| B Hierarchy | B1 5-second test: what, why, what can I do · B2 exactly one filled button per view, counting the top bar; New ticket outlined · B3 at most 7 facts per card, 5 KPIs, no Details toggles · B4 long text at most 3 lines on level 1, prose at most 76ch · B5 no repeated sentence, counts match everywhere |
| C Navigation | C1 active nav, crumb, title = nav label · C2 every view, tab and filter has a URL; Back keeps scroll · C3 no dead ends, every state has a next step |
| D Actions | D1 verb labels that name the outcome, no OK or Submit · D2 costly action: cost and time above it, not filled, not autofocused, a cheaper choice beside it · D3 destructive: Danger style, set apart, Undo over confirm · D4 dialog footer `[tertiary] … [Cancel] [Primary]` · D5 a disabled control says why, next to it |
| E States | E1 skeleton shaped like the result: its place is held at once, it shows after 300 ms (`.skeleton-page`, `.skeleton-late`), no page spinner, no bare "Loading…" text · E2 master empty state, one sentence, one button, only after loading · E3 error: what happened, what to do, one button, next to its source · E4 stale, partial or offline keeps the data, "Updated … ago" · E5 0 / 1 / many, plurals, a 200-character title, a long word · E6 missing permission or add-on: hidden, or disabled with the reason |
| F Feedback | F1 response within 0.1 s · F2 1-10 s inline spinner with a label; over 10 s the step, elapsed time and Cancel · F3 toast 6 s (10 s with Undo), names the object; warnings and errors stay · F4 live updates `role=status`, never steal the scroll |
| G Forms | G1 visible labels, `autocomplete` / `inputmode` · G2 a default chosen, choices before typing · G3 validate on continue, error next to the field plus a summary |
| H Accessibility (WCAG 2.2 AA) | H1 text 4.5:1, large text 3:1 · H2 control borders and focus 3:1 · H3 everything by keyboard, visual order, no trap, Escape returns focus · H4 focus visible and never under a sticky bar · H5 targets at least 24x24 CSS px (touch 44x44) · H6 name, role and state; axe 0 serious · H7 one h1, ordered headings, landmarks, skip link, unique title · H8 colour never the only signal · H9 320 px and 200% text, no page sideways scroll · H10 reduced motion = no motion |
| I Responsive | I1 no page sideways scroll or clipping at 1920 / 1280 / 390 / 320 · I2 main action above the fold at 1280x800; 1920 not stretched · I3 phone: navigation reachable, thumb reach, nothing hover-only, text at least 12 px |
| J Motion | J1 token durations (100 / 150 / 200 / 240, exit 120), at most 240 ms · J2 every animation has a job, ease-out in, shorter ease-in out, nothing moves at idle · J3 only transform and opacity, CLS at most 0.1 · J4 at most 3 flashes a second, a pause for motion over 5 s |
| K Performance | K1 p75 LCP at most 2.5 s, INP 200 ms, CLS 0.1; first paint under 1 s · K2 old content stays while loading, no spinner over 1 s |
| L Words | L1 wording and banned-word tests green · L2 Helper, Evidence; the SX-18 bans the test misses; new nouns owner-approved · L3 sentence case, at most 25 words, no IDs, jargon or raw values · L4 errors say what happened and what to do, no blame, no "invalid" · L5 dates only through `UI.stamp` / `UI.clock` · L6 one word per thing everywhere |
| M Helper trust | M1 before a start: what, helper time, your time and cost in at most 3 lines · M2 evidence on the same screen as "Looks good" · M3 a plain timeline of what the helper did · M4 stop or undo visible at the decision and on the ticket |

### Checked automatically in CI

| Check | Items | Where |
|---|---|---|
| Master gallery at 1280, 390 and 320 px wide: no page sideways scroll | I1, H9 (width part) | `workspace/src/orch_ui/tests/ux_checks.cjs` (job `page-smoke`) |
| Gallery samples at 320, 390, 1280 and 1920 px: words and buttons stay inside their card, a list scrolls to its last row, chart dates do not touch, focus goes back to the opener also where a click gives a button no focus (Safari) | I1, H3 | `workspace/src/orch_ui/tests/gallery_fits.cjs` (job `page-smoke`; also in WebKit where Playwright has it) |
| Every control at least 24x24 CSS px, or 24 px clear of the next one (WCAG 2.5.8; links inside a sentence exempt) | H5 (pointer part) | same |
| Every control reached with Tab shows a focus mark (outline or ring), first 60 Tab stops | H4 (mark part) | same |
| Every control has a name (text, `aria-label`, a label, `title`); an icon-only button needs `aria-label` | H6 (name part) | same |
| Keyboard path by real key presses: a modal dialog takes focus, keeps Tab and Shift+Tab inside with a focus mark, closes on Escape and gives focus back to its opener (or the menu button when the opener was a menu item); a menu opens with Enter, ArrowDown moves into it, Escape closes it with focus back on its button, Tab out closes it; arrow keys move between tabs and choose one | H3, H4 | same |
| With reduced motion asked for, no animation or transition still runs | H10 | same |
| Rendered text at least 4.5:1 (large 3:1) against the colour behind it | H1 | same |
| No console error, uncaught exception or failed request on the gallery and on every Usage and dashboard screen | (load health) | same, and `e2e/focus_insights_smoke.cjs` |
| A planted page with one fault of each kind must trip every check above (the checks cannot go blind) | — | `ux_checks.cjs --selftest` |
| Every text token on every surface 4.5:1; status text on its soft colour; text on filled buttons; control borders and the focus colour 3:1 on every surface | H1, H2 | `brand/tests/test_contrast.py` (job `brand`) |
| No new stylesheet, `<style>` block or hex colour outside the master | A1 | `scripts/check_style.py` |
| Wording and banned words | L1 | `brand/tests/test_wording.py`, `scripts/check_banned_words.py` |

Run them locally before the PR: `node workspace/src/orch_ui/tests/ux_checks.cjs` (needs `playwright` with a
Chromium) and `python -m pytest -q brand/tests`. A new master component shows up in the gallery and so is checked by
the first rows without any extra work.

### Checked by hand

- **By eye on the screenshots, every time:** A3-A6, B1, B3-B5, C1, C3, D1-D5, E1-E6, F1-F3, G2, G3, H4 (focus hidden
  under a sticky bar, toast or sheet), H8, I2, I3, J2, K2, L2-L4, L6, M1-M4. They need judgement or a real flow; no
  cheap test answers them.
- **Could be automated, not in CI yet (run by hand when the change touches them):** A2 (tokens only), B2 (one filled
  button), C2 (URL per view), F4 (`role=status`), G1 (labels and `autocomplete`), H3 (keyboard run, Escape), H5 touch
  44x44 on add-on pages (the dashboard pages, the menu, Search and New repeat: `e2e/dash_page_health.cjs`), H6 (axe-core, as in `e2e/full/web/stepper.mjs`), H7 (headings, landmarks), H9 200% text, J1, J3, J4, K1
  (Lighthouse or a DevTools trace), L5 (`UI.stamp` only). The automatic checks above run on the master gallery only;
  product pages and mockups are checked by these hand steps and the screenshots.

## Sweep rules SX-1..20 (14 Nov)

- SX-1 Content width: one column x=256 to 1240 at 1280, max 1200 centred at 1920 for reading pages, full-bleed only
  for board and tables; banners, notices, frames (Factory/Focus) and dialogs' backdrops obey the same edges (BP-01).
- SX-2 Type scale: 28/36 page title, 20/28 section and dialog title, 16/24 row and card title, 14/20 body, 13/18
  meta, 12/16 eyebrow and labels; monospace 13/20 only inside file previews and the terminal. Nothing else (BP-07).
  Today: question cards and completion notes at 20 px bold, tab counts at 11 px mono, "Updated" value at 16 px.
- SX-3 Spacing: 4-pt scale; 20 px card padding, 16 px row padding, 24 px between cards, 32 px between sections; the
  shell never shifts (F15) and the sidebar never scrolls at 800 px (F12).
- SX-4 Page header (UX round 15 Nov): h1 + one muted line (no eyebrow; a date goes into that line), actions right,
  flush to ONE right edge (`.page-heading` + `.page-heading-actions`); no in-page breadcrumb, no frame header.
  One top for every page (owner D1 A, 26 Nov, ORCH-2282): `UI.pageTop({title, text, back, settings, actions})` draws it
  for every page and add-on page; on the right Settings (outline) comes first, the page's one filled button last. A
  page inside another page (a ticket, New ticket, an add-on's settings, a Factory order) has `← <parent>` above its
  name (`.page-back`, `UI.pageBack`), the same on the computer and the phone. A switch or setting never sits in the top.
- Side menu (owner D2 A, 26 Nov, ORCH-2283): Home, Tickets, Review, Chat, Contacts, then Add-ons in one list without
  pins, in the person's order; `More (n)` / `Fewer` unfolds the rest in place (Lessons too) and the page that is open
  always shows. No menu row edits the list (O-34, owner 28 Nov): the list is changed in place only, each row is
  dragged and has its own `…` (`.nav-row-menu`, on hover or keyboard: Move up, Move down, Hide from menu; Show in menu
  under More). The Settings icon is the master gear (`icon('settings')`, O-35):
  never redraw it. Topbar crumb = "Tickets › DT-4" only. Content starts at the same y on
  every page (`.page`, 32 px top). Two widths only: full (default, no max-width) and `.form-width` (`--form-width`,
  1024 px) for a form page such as Settings; both left-aligned. The top bar holds one outlined `New ticket`; the page's
  own main action is the only filled button. Phone mode while on = an outlined chip after the breadcrumb (menu),
  never a banner.
- SX-5 Buttons: Primary (one per page, counts the topbar), Secondary, Ghost, Danger; icon buttons have aria-labels;
  "Got it", pill buttons, underlined text actions, full-width outline buttons are deleted.
- SX-6 Selects and chevrons: one Select (36 px, border like inputs, SVG chevron), the same chevron on nav groups, ticket
  groups and the workspace switcher (fb26).
- Workspace switcher (ORCH-1273, owner picked draft A on 21 Nov): one menu with "On this computer" and "Saved places"
  (the person's own dashboards, relay and publish pages, kept in this browser by `places.js` of the dashboard). It
  lists other networks only because the person added them; the 8 Nov rule "a workspace in another network is never
  listed" is lifted. Add place, the keep question for places from a link and Share my places are steps inside the
  menu (`.sw-head` with a back arrow), never a dialog over it; the "…" menu of a row never covers another row.
- SX-7 Segmented and radio: one segmented control (raised surface = selected, ring = focus only) for List/Board,
  7/30/90 days, Every day…Custom, 4/8/12/24 h, All/People/Helper; one radio style (Sync rows, helper tools, "What a
  helper may do"); green fill is reserved for primary and toggles-on; a "Suggested" tag never fills.
- SX-8 Toggles: a toggle sits at the right end of a settings row with title + one-line description; a toggle that
  cannot work yet is disabled with the reason in the description (phone toggle).
- SX-9 Status icon set: SVG icons for To do / Working / Needs you / Check / Done used in pills, group headers, board
  columns, sidebar badges and the stepper (if it survives); no "!" "◇" "○" "✓" text glyphs; each status one colour
  (amber only for "needs you", live colour for Working, green for Done, neutral for To do and Check).
- SX-10 Empty state: one component ≤ 240 px tall: icon from the page's own icon (`UI.state({icon})`, an icons.js name; never a ring that reads as loading), one sentence "what will appear and
  when", one secondary button; never inside a card with a title, never with search/filters above it, never twice on a
  page (Messages, Factory). `UI.state({action:{label, href, target}})` draws that button as a link when the next step
  is another page (gallery `#w-empty-link`); a filter or search that shows nothing offers Show all / Clear search.
- SX-11 Error state: same shape as SX-10 with the red dot: cause in plain words, the next step, one button that does
  it; technical text behind "Details" (Publish, Can't reach the workspace, sync "secret" error fb9).
- SX-12 Toasts and notices: toast = bottom right, 6 s (10 s with Undo), at most three, names the object, Undo where
  possible; warnings and errors persist; page notices only for blocking states and only one, under the topbar, inside SX-1 width; system events
  (update started/finished) are toasts.
- SX-13 Dialogs: sizes S/M/L, one icon-only close, title 20/28, footer rule [tertiary] … [Cancel] [Primary]; info-only
  dialogs become inline text; the question card never opens a dialog.
  A question's choices on Home and on the ticket page are the answer tiles (`.answer-options`, `.answer-option`,
  gallery `#answer-tiles`, ORCH-2388): one tile per choice, Suggested on its tile, "Write your own…" under them;
  never a filled button for the suggested choice.
  A request from another workspace (ORCH-6261) has only its tiles, each with what it does; Change on an answer stands
  under them in `.row.answer-more`. Their whole message opens above the tiles (`details.disclosure` with
  `.plain-message`): always plain text, never markdown, a picture or a live link; `data-plain` keeps
  `FileViewer.linkify` off their words (ORCH-6262).
- SX-14 List row: 40-48 px, one line, [status icon] title · owner avatar · one time fact · attention marker; the row is
  the click target, the single action appears on hover/focus and always in the group header; no "…" per row.
- SX-15 Card: 20 px padding, title 16/24, optional meta right (time only), one action in the footer row; cards hold
  previews or grouped content, never a single sentence (Autopilot off, Finished today, no work yet).
- SX-16 Skeletons: every route and every add-on frame holds a skeleton shaped like its final layout within 100 ms
  (BP-61/62); it fades in only after 300 ms (`.skeleton-page`, `.skeleton-late` in motion.css), so a fast load never
  flashes grey and a slow one never shows a blank or jumps; never text + bars together (a small region uses skeleton
  lines with the words for screen readers only); "No items" only after loading finished (BP-56).
- SX-17 Motion tokens: hover/press 100 ms, open/close 150 ms (QA-09), page change 200 ms, panels 240 ms, enter
  ease-out / exit ease-in (BP-70), reduced-motion = instant; used by: route change, tab switch, dialog, list
  insert/remove (Home answered card), status pill change (one pulse), skeleton → content cross-fade.
- SX-18 Words: helper / step / result / ticket / schedule / phone / Review (status, ORCH-2140) / Test results (action, ORCH-2172) / Looks good
  · Send back; the person = chosen name (fb13); "agent", "artifact", "autopilot", "relay", "copy" (worktree), "Exact
  text", "Reference" are banned on level 1 (BP-78, F2, F3).
- SX-19 Dates: "today 10:32", "Mon 08:00", "14 Nov 2026, 10:32", 24 h, elapsed as "running 53 min" (F4, round-2 note).
  Built: `UI.stamp(value, {time:false, now})` and `UI.clock(value)` in `date.js` are the only way to write a date or time on a page (the dashboard's `date()`, `time()` and `DashHelpers.stamp` call the same rules). Never `toLocaleString`.
- Ticket header strip (14 Nov): `.strip` = one status pill (`UI.statusIcon`), the title, one sentence, one main action, then the tabs. No stepper. The helper is just "Helper"; the review state is always "Check" with "Looks good" / "Send back".
- Working ticket (ORCH-70, owner 16 Nov): `.strip.strip-plain` without a box; `.strip-kicker` above the `t-title`
  (key · helper pill · helper · minutes); one Watch live; Stop and the copy commands in the ⋯ menu; no helper bar.
- File cards (14 Nov, master since #1025): one `.file-tile` per file in a `.file-grid` (thumbnail, name, kind · size · date; gallery `#file-card`). A CSV thumbnail is a `.mini-table`, Markdown is rendered (`FileViewer.renderMd`). A toolbar (search, sort, cards/list) only above 6 files.
- SX-20 One source per count and status: sidebar badge = Home headline = Tickets group count; a newer system event

## Behaviour notes (owner feedback 14 Nov)

- Person block, look A (`.side-foot.person-row`, ORCH-1880): one row at the foot of the menu: the person (avatar, name, kit menu), then Phone, Settings and Documentation as icons with their words on hover. The menu: pick a person or Add person (name only). The chosen person is the actor of tickets and history lines made from the dashboard.
- Sign-in state (ORCH-850): a dot on the person's avatar (`.avatar>.dot`): green (`.dot.ok`) = "Signed in", grey = "View only" (with "A helper opened this page, so you can only look. To make changes, open orch yourself." when a helper started the dashboard). The words are the tooltip, the label and a screen-reader status. Read from `/api/session-state`, per browser.
- "Send questions to my phone" is shown only when a relay is set up and a phone is paired. The Shared links tab only exists once sharing is set up (the add-on stays in Settings > Add-ons).

## Reference: the 13 Nov shared visual system

The text below is the original system guide. Where it conflicts with the rules above, the rules above win.

# orch shared visual system

A calm workspace with enough information to make the next decision. Bring back old core's aligned rows, darker navigation, restrained cards and useful side panels. Keep the owner's plain language and remove technical decoration.

## Files and use

- (legacy name) the mockup `system.css`: standalone tokens, primitives, shell, states, result frames, motion and responsive rules. No imports or dependencies.
- `shell.html`: reusable app chrome with an intentionally empty `<main id="content" class="page">`. Copy the shell; set the active route's `aria-current="page"`. Its empty canvas is an integration slot, not a product empty state.
- `components.html`: complete visual reference with local examples, native controls, density switch, typed previews and Loaded / Loading / Empty / Error controls.
- `motion.html`: explicit Replay demos; all motion is idle until requested.
- `sample-*`: offline fixtures for the preview gallery. They are illustrative content, not product data.

Area pages use `<link rel="stylesheet" href="../system/system.css">`. Copy the same sidebar and topbar from shell.html. Do not change global tokens in an area stylesheet. Retain existing `btn`, `primary`, `outline`, `ghost`, `card`, `card-h`, `card-row`, `badge`, `chip`, `skeleton`, `nav-item`, `eyebrow`, `meta`, `page`, `topbar`, `sidebar`, `workspace`, `ws-switch`, `wsb`, `avatar`, `columns`, `stepper`, `ticket-stepper`, `progress`, `input`, `tabs`, `switch`, `menu`, `menu-pop`, `dialog`, `sheet` names. New classes describe their purpose rather than a page-specific appearance.

For the eventual restyle, load system.css after today's kit and page CSS, then remove conflicting page overrides rather than escalating specificity. This is a shared foundation, not a guarantee that every old page-specific selector has been replaced. New mockups only need system.css and their own layout rules. Never import the existing nested kit on top of this file.

## Token contract

| Role | Token / value | Rule |
|---|---|---|
| Canvas / navigation | `--bg #101216`, `--sidebar #0c0e11` | Navigation recedes; work remains central. |
| Card / raised / hover | `--surface #181b20`, `--surface-2 #20242b`, `--surface-3 #2a3038` | Cards are flat, overlays are raised. |
| Divider / interactive border | `--border #30363f`, `--border-strong #79838f` | Quiet dividers do not identify controls. Inputs use the strong border. |
| Text | `--text #edf0f3`, `--text-muted #b2bac5`, `--text-faint #a0aab6` | Primary, supporting, metadata. Never lower opacity for metadata. |
| Action | `--brand #61d5b8`, `--on-brand #092b23` | One accent per place (teal in a workspace; the relay and publish portals each keep their own, P-006); dark label on the filled accent. |
| Working | `--working / --info #8fbef5` | Blue, `◉ Working`. No looping live dot. |
| Needs you / review | `--needs-you / --review / --warning #e5be72` | Amber, `! Needs you` or `◇ Ready for review`. Distinct words and symbols. |
| Done | `--done / --success #98cda3` | Green, `✓ Done`. |
| Paused | `--paused / --text-muted` | Neutral, `Ⅱ Paused`. |
| Failed | `--failed / --danger #f3a3a5` | Rose, `× Failed`; include a plain next action. |
| Type | 12/16, 13/18, 14/20, 16/24, 20/28, 28/36 px | Labels, metadata, body (buttons too), row title, section, page title: the SX-2 scale, nothing under 12 px. |
| Weight | 400 / 500 / 600 | Normal, emphasis, heading. No bold wall of text. |
| Spacing | 2, 4, 8, 12, 16, 24, 32, 40, 48, 64 px | Use scale for padding and gaps; 1 px borders are not spacing. |
| Shape | 8 px controls, 10 px cards, 12 px dialogs, round status pills | No nested rounded boxes for ordinary rows. |
| Elevation | `--lift-shadow`, `--shadow` | Menus, toast, dialog and sheet only. |
| Density | `--row-height:40px`, compact 32 px; `--card-padding:16px`, compact 12 px | Comfortable default, apply view-wide. |

Semantic hues are bounded to neutral, teal, blue, green, amber and rose. Status colours have similar perceptual lightness (Lab L* about 74–80), with matching dark fills. Do not introduce purple review, orange add-on labels or rainbow workspace navigation. Data charts reuse these colours with direct labels, never colour alone (BP-09, BP-12–17).

Computed sRGB contrast, before browser rendering: primary text on the lightest surface **11.63:1**, supporting **6.79:1**, quiet **5.65:1**; input border **3.46:1**; focus teal **7.42:1**; teal button label **8.48:1**; working / needs / done / failed badge pairs **6.65 / 7.25 / 6.81 / 6.73:1**. All normal text pairs exceed 4.5:1 and interactive boundaries exceed 3:1. Decorative card dividers are deliberately softer, since content grouping is also supplied by spacing and surfaces. Recheck contrast whenever introducing another background.

## Shell and navigation

One inverted L: sidebar plus topbar, at most one contextual detail panel (BP-02). Sidebar is 232 px at 1280 and 1920. Below 1280 it becomes a 64 px icon rail. Icons have accessible names and focus labels; nothing is mouse-only. The workspace switcher and ticket views use native disclosures, including a popout on the rail. The phone switch has an accessible full label. The person block is one row (look A, ORCH-1880); on the rail it stacks: the person keeps only its letter with its sign-in dot and opens its menu beside the rail, then Phone, Settings and Documentation as icons, so the rail never scrolls sideways (ORCH-1636, checked by `ux_checks.cjs`). At short heights the nav can scroll; the page never needs a forced desktop minimum width.

Core links: Home, Tickets, Review, Chat, Contacts (Notes live on Home). Below them the eyebrow "Add-ons": the add-ons the person pinned, then "Show more (n)" that unfolds the rest in place (ORCH-1184, owner picked draft A). Every add-on row has a pin button (`.nav-row` + `.nav-pin`, faint until the row is pointed at or focused, always shown on a phone, filled while pinned); nothing pinned yet = the first six. The open page stays in the menu even when it is not pinned. From 1280 px a button beside the orch name (`.side-toggle`) closes the menu to the 64 px icon rail (`.shell[data-side=rail]`) and opens it again; Show more on the closed rail opens the menu unfolded. Settings is anchored at the bottom. The default menu never scrolls at 1280x800; an unfolded Show more may. This preserves the full route map without eleven undifferentiated top-level destinations (BP-50). Ticket views are chips on the Tickets page (All, Needs me, Working, Done this week, + Save view), not a sidebar group (owner 14 Nov). In the application, the pins, Show more and the closed menu are kept in the browser (`orch.nav.pins`, `orch.nav.more`, `orch.nav.side`); these static pages deliberately do not store anything.

**Menu groups and one-link rows (c304, 28 Nov; gallery `#g-nav-divider`).** A flat menu with daily and set-once entries is split into groups by a thin `hr` inside the `nav` (no heading, no new word; the relay portal: Overview, Messages, Report a problem · Groups, Who can do what, Phones and browsers, Shared tools · Webhooks, Subscribers and the last set-once page). A card row that only opens its item is one link (`a.card-row.row-link`): no separate Open button, and its state chip sits in the grey `.meta` line under the text so the text keeps the full width at every size. A list that grows with the number of workspaces uses `.compact-list` (one short line per row, chip and "…" never wrap or leave the card).

Only Home carries an attention count. Do not give every destination a badge. A ticket view query (`?view=needs-you`, `?view=working`, `?view=done-week`) is the proposed area contract. The board designer must implement those queries; the links are integration targets, not local filter implementations.

**Contacts is a core link** (no longer under Add-ons). It manages devices and workspace access. The bottom sidebar switch “Send questions to my phone” is a quick control, not a navigation shortcut. Settings contains notification preferences and the timeout, saved in place. Never give Settings a tab that silently redirects. If a Settings section needs device management, show an explicit link “Manage devices in Contacts →” while leaving the Settings section open (BP-47–49).

Topbar: current location and Chat / New ticket. These are navigation actions. The topbar Chat opens the same page as the sidebar Chat and carries the same name; never a second name for it such as "Ask the helper" (ORCH-299). Inside a decision view, make the decision its sole prominent action and style global New ticket as outline. Breadcrumbs only for nested pages: Tickets › Customer survey; current location is not a link (BP-24, BP-51). Demo new-ticket links use `../board/board.html?new=1`; area authors should wire that query to their composer. The shell intentionally has no active route until it is adopted by an area.

**Phone (up to 720 px, ORCH-73, owner 16 Nov).** One bottom bar replaces the side menu: Home, Tickets, Review (the one needs-you number), More (opens the side menu). The top bar stays slim (ORCH-3904): the Home icon, Search and New ticket; the page name and Chat show beside the open menu. Lists are short rows, never a squeezed table: render the table with `.wide-only` and the `UI.shortGroup` list with `.phone-only`. Every page fits 390 px and 320 px without sideways scroll.

## Layout at both desktop sizes

| Viewport | Sidebar | Page gutter | Reading layout | Work views |
|---|---:|---:|---|---|
| 1280×800 | 232 px | 24 px | 1000 px available; main + 296 px panel + 24 px gap | Board/table use all available width. |
| 1920×1080 | 232 px | 32 px | Content max 1280 px, centered; 320 px panel | Board/table/analytics `.page.wide` use available width. |
| 900–1279 | 64 px rail | 24 px | Panel 256 px; 16 px gap | Controls wrap; never squash text to 11 px. |
| Under 900 | 64 px rail | 16 px | Context panel stacks below content | Local table overflow allowed; no body overflow. |
| Under 600 | 64 px rail | 16 px | Single-column cards and previews | Topbar wraps and stops being sticky. |

Use `.columns` for story + properties; `.grid-2` for equal samples; `.grid-3` for three short units; `.grid-2.grid-wide-3` moves to three columns at 1600+. Do not add a third story column just because the screen is wide. Prose is capped at `76ch` using `.reading`, below the ~90-character ceiling. A board may retain five status columns when each fits at least 180 px; otherwise use a local horizontal board track or switch to the list, never body overflow. Every column has a count; empty columns say “None” (BP-01, BP-20).

For ticket lists use `.page.list-page`, a one-line header, one 32 px toolbar, 8 px gaps, a 32 px table head, then 40 px rows. Budget at 1280×800: 56 chrome + 16 top pad + 36 heading + 8 + 32 toolbar + 8 + 32 table head + 15×40 rows = **788 px**. Extra subtitles or banners reduce that capacity; put the summary beside the title and don't stack filter bars. Compact gives 32 px rows. The shared gallery demonstrates the row sizes with four representative rows; the consuming list must validate the fifteen-row target (BP-04, BP-82).

### The room a page really has (W-001, owner 28 Nov)

A page lays out for its **page area**, not for the window. Beside the Focus panel at 40 % a 1440 px window leaves the
page 617 px (menu open) or 785 px (menu closed); a layout that only asks the window keeps its wide form there and
squeezes ("Save ticket" wrapped letter by letter in a 210 px box).

- **The marks.** The shell sets `body[data-live-narrow]` while the page area is under 900 px and
  `body[data-live-stack]` while it is under 1100 px (dashboard `pages/live-layer.js`). They are the contract: nothing
  else measures the room.
- **Write a narrow layout twice.** Once in its width query (a small window), once under the mark (a small page area):
  `@media(max-width:899px){.x{…}}` and `body[data-live-narrow] .x{…}`. A layout that is wide-first in a `min-width`
  query stands down under the mark with `:where(body:not([data-live-narrow])) .x{…}`; `:where()` adds no weight, so
  nothing else in the cascade moves. Shared pieces carry both already (`.columns`, `.grid-3`, `.table-wrap`,
  `.page-heading-actions`, the top bar, Review, the ticket page, Chat, New ticket, Home, Tickets, Documentation).
- **Never stack every page by force.** Each page says what its narrow form is; a page with no narrow form keeps its
  layout and scrolls a table inside its own box, never the window.
- **A short table with number columns is a table block** (ORCH-3010): `table.blk-table.data-table` with
  `data-label` on every cell after the name. `.table-wrap` keeps a plain table 560 px wide in a narrow room, so its
  last columns are cut or off screen; the table block is a name with "Finished: 5" lines under it up to 720 px
  (a phone, a framed page beside the panel), and `.numeric` cells read from the left there.
- **Code asks, CSS decides.** A page whose code draws two different things asks `UI.pageRoom()` (the page area in px)
  or `UI.pageRoom.under(900)` and listens on `window` for `orch:page-room`.
- **Finger sizes follow the window and the pointer, never the room.** The 44 px touch rules belong to a phone-width
  *window*. A framed add-on page beside the panel is narrower than a phone while the window is a wide one with a mouse:
  the dashboard tells the frame (`kit/frame.js` sets `html[data-window=wide]`) and the touch rules stand down there
  (`:where(html:not([data-window=wide]))`); the frame also keeps the wide window's 24 px gutter (W-006).
- **A field a person types in is 16 px on a phone** (ORCH-5730): every `input`, `textarea` and `select`, whatever its
  class (`.input`, a search field, the message box, the search window, `.text-input`). Under 16 px iPhone Safari zooms
  the whole page in on a tap and stays zoomed. One kit rule sets it for every page
  (`components.css`, in the phone block) and outweighs page rules, so a page needs no phone size of its own.
  `e2e/dash_page_health.cjs` fails on a visible field under 16 px at 390 and 320.
- **A button's word never breaks inside itself** (`.btn`, `.chip`, `.badge`, `.pill`): a row of buttons wraps as
  whole buttons.
- **The top bar is one row beside the panel** (W-004): "Updated just now" goes first; its breadcrumb keeps at least
  24 px, with 8 px between top-bar items, and the buttons keep their size, so the page title sits at the same height
  on every page. **The page name stays a whole word** (ORCH-3004, 4 Dec): when it would be cut, the shell marks the bar
  `data-fit=icons` and every top-bar button drops its word to its icon (`.btn-word-wide`, `.btn-word`; the word stays
  its `aria-label`); only then may a long name end with "…". On a phone (menu open) still too narrow, `data-fit=wrap`
  puts the buttons on a second row. A bar with room keeps the words.
- **The shell keeps the scrollbar room, embedded or not** (W-005): a framed page scrolls inside its frame, so the
  window has no gutter there; `--frame-gutter` (the measured scrollbar width, 0 where bars lie over the page) is kept
  by everything fixed to the window's right edge: the top bar, the Live bar, the right panel and its divider.
- **The check.** `clickthrough/features/a-split-layout.cjs` opens every dashboard-drawn page at the 60/40 split with
  the menu open and closed at 1440, 1920 and 1280 and fails on anything past the page area, a button word broken
  inside itself, a second top bar row or a page title that jumps. A new page is added to its list.

### One accent per place (P-006, owner 28 Nov)

The sizes are one: the relay and publish portals take the master's text (14 px), page title (28/36), top bar (56 px)
and filled button (36 px); `<html data-size="master">` turns them on in both portal sheets, from the same tokens
(`brand/tests/test_portal_sizes.py` keeps the two blocks equal). The **accent is one colour per place** and says which
server you are on: teal in a workspace (dashboard, add-ons), violet on the relay, blue on publish. Inside one place
there is still exactly one accent, and it is never used to tell two things on the same page apart.

## Components and usage

- **Buttons:** `.btn.primary` for the next decision; `.outline` for alternatives, `.secondary` for a low-emphasis filled action, `.ghost` for details, `.danger` only for a named destructive action. Default 36 px; sm 32, xs 24, lg 40. Icon buttons require a full accessible name. At most three toolbar actions before selection (BP-11, BP-23, BP-76).
- **Inputs:** persistent label, hint underneath; `aria-invalid` and `aria-describedby` for errors. Placeholders never replace labels. Native select / checkbox / radio are deliberate. A checkbox styled `.switch` represents a boolean preference. The kit draws every checkbox itself (`appearance:none`, a tick on `--brand`; ORCH-4568): Brave on macOS crashed the tab when a browser-painted checkbox in a menu was ticked, so no style may give a checkbox back to the browser's painter (`appearance:auto`); a page may still size it.
- **Segments / tabs:** segments switch a view or local setting; tabs switch a section within the same context. Native radio segments work without script. Real tabs need `tablist`, `tab`, `tabpanel`, selected state, roving focus and arrow keys, as implemented in motion.html. A section-link nav remains ordinary links (components.html). A tab row that does not fit (phone width, one row that scrolls) shows where it is cut: a fade and a chevron pinned to the cut end (a tap on it scrolls on), a fade at the cut start, and the selected tab scrolled into view; `components.js` marks the row (`[data-more]`, `[data-more-end]`, `[data-more-start]`), pages add nothing (ORCH-3742). Gallery: "Tabs, many".
- **Status:** one status phrase per unit, never the same status in header, banner and footer. A board column can supply the status label to its cards; do not repeat it just to add colour. A standalone card uses the labelled badge. Owner, one time fact and an optional preview complete the card. No IDs or technical chips.
- **Rows versus cards:** use rows for a collection, cards for a result preview, a decision or a genuinely separate group. Rows share one outer frame, not a card per line. Cards have no shadow. Compact applies to cards as well as rows. Use `data-density="compact"` on the view or native radios inside `.density-scope`. `<html data-density="desktop">` gives a mouse screen (721 px and wider, hover) 32 px buttons and 36 px inputs; touch screens keep 44 px. The workspace badge (`.wsb.s16/s26/s32/s46` with `data-c`), the look picker (`.lk-*`) and the sidebar switcher (`.ws-switch`, `.sw-menu`) live in `widgets.css` (gallery: "Workspace look").
- **Avatars / helper chips:** initial or helper symbol plus visible name. A lone initial does not identify responsibility. No decorative stacks of avatars.
- **Changed lines on a card (diff):** `UI.docBox` shows `diff` lines as added (green) and removed (red tint), a file's name above its lines, and a risky added line marked red with a short reason pill (`risk`, ORCH-429: the CI workflow Merge card). Red means "look at this", never decoration; at most 30 lines, the rest behind the card's link.
- **Progress:** known steps use a labelled count and 4 px bar, or the four-stage stepper. Do not invent percentages for open-ended work. Announce meaningful stage changes, not every tick. Long jobs show elapsed time, current action and Leave running / Cancel (BP-63).
- **Side panel:** editable owner, due and definition of done. Keep extra properties under one Details disclosure. Production edits save immediately, with rollback on failure and Undo where appropriate (BP-28).
- **Ticket files as an explorer** (O-10 improved, 28 Nov): List / Big preview (one `.segmented`). The list groups (`.files-group-h`: Result, Evidence for tasks, Added by you), names who added a file and from which helper run, and puts pictures made from an original under it (`.files-row.files-child`). Big preview is `.files.files-pair` with `.files-preview`; its area is drawn by `FileViewer.inline(host, {files, index, onGo})`, the viewer's own renderers (never a second preview code). A parent ticket's list also holds its sub-tickets' files (ORCH-3461, every level below, dropped ones left out) in the same groups, each with a `.sub` line "From <key> <title> ›" that links to the sub-ticket; the files are linked, never copied.
- **Conversation** (O-07 improved, 28 Nov): a ticket's history read as a chat is `.history-list.history-scroll.fill` (role=log): oldest at the top, newest at the bottom, its own scrolling area that opens at the newest line and ends at the window foot above the Live bar (the page sets `--conv-top`); a person's message is `.history-msg.mine` (right), the helper's and the event lines stay left; `.history-foot` under it says where to write. Never let a chat grow the page instead.
- **Menu inside a box that scrolls** (O-08, 28 Nov): add `menu-layer` to the `details.menu` (the ticket's Properties › + Add). Its `.menu-pop` opens in the top layer (`UI.placeMenu`): never cut by the box, no extra scroll bar, never behind another layer; under its button or above it when the room above the Live bar is too small. Never raise a z-index or give a box `overflow:visible` for this. Also for a menu whose button can stand on the left of a phone (the ticket's Actions, the Review card's More, Files › What is included; ORCH-5705): a plain `.menu-pop` hangs from the button's right edge and opened half off the screen. A menu inside a menu (the Start choice in a Tickets row's "…", ORCH-5356) leaves the outer one open and closes with it; inside a `menu-layer` menu `UI.startButton` makes its choice a `menu-layer` too.
- **Building kit of an add-on's page** (ORCH-4744, owner picked draft D, 23 Dec; gallery "Building kit"): an add-on says
  what is there, orch draws it: `.vb-line` (one sentence), `.stats` with a coloured top edge, `.vb-board` (things as `.vb-row`,
  `.vb-tile`, or `.vb-thing` with `.vb-bars` / `.vb-dials`), `.vb-cols.is-two|.is-side`. The page's colour
  (`data-accent` mint, blue, violet) is decoration only; warning and error keep theirs, and a level always stands in words
  beside its bar or dial. A block fits the column it stands in (container size). An add-on's own page (`.vb-own`) is the
  one place that may look different: a closed frame, with orch's own line above it (`.vb-ownline`).
- **Pinned list** (ORCH-3484, owner picked draft C, 8 Dec; gallery “Pinned list”): many things a person shares (50 apps, 100 files) as one page. A search on top (`.find-bar`: `.find-box` with no icon, a `.segmented` filter with counts) finds across every group; groups (`.blk-menu`) in a fixed order: Pinned, Ending soon, Shared this week, Everything else (folded to its heading; Show all opens it with a sort: Newest, Name, Ends soonest). A row (`.mrow`) is one line: pushpin (`.mrow-pin`, `aria-pressed`, the kit's `pinned` icon, filled while pinned), icon, name, one quiet line, the end, ONE visible action and “…” (`.mrow-more`). Everything else, Stop sharing last after a line, is in the row menu (`dialog.row-menu`, beside the button; a bottom sheet `.is-sheet` under 720 px, where the row is two lines with 44 px targets). A pin waits for the answer, then the list is drawn again (search, filter and open groups stay, focus stays on the pin). Add-on view: list `menu`, `fold`, `sort`; item `tag`, `icon`, `when`; view `find`.
- **Menus / tooltips:** native details for simple menu disclosures; normal links/buttons retain natural keyboard navigation. These are not ARIA application menus. Close on Escape as shown; application click-away handling may be added. Tooltips only reinforce shortcuts, never explain a primary label.
- **Dialog / sheet:** native `showModal()` supplies focus containment, Escape dismissal and focus restoration; safe action gets autofocus. Do not nest dialogs. Use one sheet over the current ticket for preview; retain underlying scroll. Closing starts at once (120 ms exit, nothing to wait for) and focus goes back to the opener when it is really closed.
- **Notification (toast; ORCH-6881, owner picked A “corner stack”, 31 Dec):** `UI.notify({kind, title, detail, name, actions, key, progress})`; `UI.toast(text, undo, kind, {name, detail})` and `orch.toast(text, kind, undo, {name, detail})` go through it. Kinds: done, info, warning, error, working. **Length:** first line at most 2 lines, second at most 3; whatever is cut gets Show more and Copy. Pass words a person typed as `name`: a long one is shortened in its middle. A log goes after an empty line in `detail` and waits behind Show more. **Place:** bottom right, above everything marked `[data-toast-clear]` (`="box"` for a message box, followed while it grows); in a dialog above its buttons, and it moves to the page when the dialog closes. The pile is at most 40% of the screen and scrolls inside. **Several:** three show (the newest, then errors, warnings, jobs), the rest behind Show N more; the same message counts (“3 times”), one with Undo never merges; the same `key` replaces itself, so a job is one box from working to done. **Time:** done and info 6 s, 10 s with Undo; warnings, errors, jobs and other buttons stay; the clock stands still while one is hovered, focused or open. An error that stays never hides a control for good (ORCH-2485): `body[data-toast-room]` and `--toast-room` give the page room; one that goes away takes none. It never takes the focus; Escape closes the one that has it. A button the page makes itself: `box.addAction(button)`; `box.endAction()` takes the Undo away. Gallery: Notifications.
- **Fingerprint and contact trust (ORCH-1203):** `.fingerprint` is always 8 groups of 4 in two rows of four, the same pattern on both sides (`.lg` to compare, `.sm` in a table). A contact that needs an Accept is a `.card.trust-ask` (`data-tone` warn or bad): state badge with icon and word, one line why, the check line right above the fingerprint, the name field and Accept right below. A new key without the old one gets the careful Accept (outline, empty name, one warning line). `.trust-layout` puts this workspace's own fingerprint beside them and the rest in a table; under 1280 px it stacks asks, own, others. Gallery: Fingerprint and contact trust.

## Information density rules

Two levels only. Level 1 answers “What is happening, why does it matter, what can I do?” Level 2 is one click away. Maximum seven facts per card/header, five KPIs. No nested Details inside Details (BP-18, BP-79–82).

| Page type | Visible at a glance | Behind one click |
|---|---|---|
| Home | Needs-you count, each item's title, reason, one action; working count. Needs-you first. | Finished work, full result, older history. All-clear includes last three finished items. |
| Board / list | Title, status, named person/helper, one update/ETA fact, attention reason when needed, at most one 64 px result thumbnail. | Description, steps, full file set, properties. A peek retains selected row and scroll. |
| Ticket detail | Title, status, who, next action, reason if blocked, elapsed/ETA. Story: request → steps → results → next step. | Raw timestamps, IDs, costs and logs in Details. History defaults to three events; completed steps one line each. |
| Focus | Current step, who is working, elapsed time, steps completed, latest result and the one action needed. | Full transcript, logs, older steps. Updates do not steal scroll; show “N new” when reading earlier work. |
| Usage, Work | Three cards: by person with Everyone last, the last 7 days with what is blocked, and what was used. No number tiles, no chart. | What cost most, skills, connections and keys. No fake zero: “–” when it is not known. |
| Automation | What will happen, next time, on/off state, last outcome, action for a failure. | Schedule rule, older runs and advanced conditions. |
| Notes / chat | Note title or conversation, useful excerpt, author/helper, last change; the current message and reply action. | Earlier conversation, file collection, source details. Preview attached files in context. |
| Sync / Shared links / Contacts | Connection or sharing state, destination/person, last success, next needed action. | Storage path, technical connection facts, detailed history and advanced sharing options. Never put secrets in a preview. |
| Settings | Workspace name, helpers, notifications, dark appearance, access. Save feedback in place. | Technical and advanced settings under one “More settings” heading at the end of the tab, shown plainly (no fold, ORCH-1693). No redirecting tabs. |
| Results | Typed visual preview, name, type, size, age; Open / Download / Copy link. | Full viewer, source view, remaining files. |

**Long titles in rows (FX-02, owner 28 Nov).** A long title never widens a table, list, board or card row and never makes it scroll
sideways. Every row that names a ticket cuts its title on one line with … (two lines only where a decision says so: Home's
Finished outcome) and puts the full title in the `title` attribute; the ticket shows it whole. Use the master pieces, never a
page rule: `.truncate` (it shrinks in a flex or grid row), `td.title-cell` for the table cell that holds the title (it takes the
room the other columns leave; chips beside the title stay whole, a `.meta` text beside it such as Part of … gives way first), `.card-row` (shrinks to its card), and
`UI.shortRow` (sets the tooltip itself). Gallery: `#g-long-title`. Click-through: `a-long-title.cjs` (a 199-character title on
every page, 1440 / 1920 / 390 and beside the Focus panel at 40 % with the menu open and closed).

## File and result previews (BP-30–37)

Every type gets a real, useful representation, not merely a filename. `.preview-body` reserves 192 px in the reference collection; area pages can use `aspect-ratio` for their known media dimensions. Board thumbnails are at least 64×64. One file gets a larger inline frame; more than six files gets six thumbnails plus a “+N more files” tile and a type filter. The reference gallery deliberately shows all types at once for inspection.

| Type | Preview | Full view / fallback |
|---|---|---|
| Image | Contained thumbnail, informative alt text | Sheet/lightbox; fit/zoom; Escape closes. SVG sample is local and contains no script. |
| PDF | Actual local PDF object, first page | Browser PDF viewer / download. Browsers without inline PDF show the summary and explicit fallback. Production uses a first-page thumbnail to avoid embedded browser toolbars. |
| HTML | Local page in `<iframe sandbox>` with no permissions | Full separate page; never allow scripts and same-origin together. Production content must remain isolated. |
| CSV / XLSX | Header, row numbers, column selector and rendered cells | Same frame for parsed XLSX. CSV parsing beyond 512 KB: partial rows + Download full file. XLSX parsing is an application responsibility. |
| Markdown | Rendered heading, paragraphs and list | One Show source disclosure; long documents can open separately. |
| Code / JSON | Highlighted tokens, line numbers and folded extra content | Full source one click away, wrap or local horizontal scroll. |
| Text | Wrapped monospace excerpt | Full text open/download. |
| Audio / video | Native controls with a local playable sample; duration | Browser-supported playback, no autoplay; unsupported codecs show download fallback. |
| Unknown / binary | Type glyph, name, size, age and explanation | Download; never an endless loader. |

Every preview uses **Open, Download, Copy link**, in that order, always visible and keyboard reachable; Share can follow when relevant. `file://` clipboard access varies, so Copy link announces a fallback if unavailable. In the app use stable share URLs rather than file URLs. A static single-file sheet demonstrates the frame; multi-file sheets must add previous/next buttons, Left/Right keys and a file position label, and preserve their state in the URL (BP-32, BP-54).

Above a 10 MB browser-render budget, show a bounded first-page/first-rows preview with an explicit partial-preview sentence. Limits are defaults to validate per renderer, not claims that every type uses the same parser. Failure keeps the same frame and says “Can’t preview this file” with Download. Do not expose raw renderer errors. Never insert untrusted HTML into the main document.

### Result widgets (ORCH-263)
Use `UI.result` for anything a helper hands back, on Focus and on ticket pages alike; do not build a page-local card.
Small (168 px high) is a glance and the whole card opens the overlay; big sits on a ticket page with Download and Open
big in its head; the overlay shows one result large. A plain link is a row that opens in a new tab and never gets an
overlay. States: empty says what is missing in one sentence, loading keeps the shape (skeleton, `aria-busy`), error
says "Can't preview this file." with Try again and Download, too big says so and shows the first part
(`item.shown`) or, for media, only the sentence. Text goes in with `textContent` only; a web page only in an
`<iframe sandbox="">`.

### Live bar (ORCH-337, ORCH-2198)
`.lbar` is the one row under every dashboard page while the new Focus is in Preview (dashboard `pages/livebar.js`).
It holds the page's name, one **Helpers** menu button (`.lbar-helpers`) and New: no chips, no counts in the row
(owner pick J b, 26 Nov: calmer). The button shows an orange ◆ when something needs you, never a number (the number is
on the Review badge). The menu (`.lbar-pop`) has two labelled groups (`.lbar-gh`, heading and count; W-049, owner 28
Nov): **Working helpers**, every session that does not wait on you with its state (Working, In line, Idle), and
**Needs you**, the sessions that wait plus one link to Review for the rest. Working helpers always shows: with none it
says "No helper is working. New starts one." Each `.lbar-row` has its symbol, key, name and "Open", opens its pane, and
has More (Stop, End). A pinned session comes first in its state; an open one is marked (`aria-current`). Search from 9
sessions. The menu opens inside the window on the side of the bar with room (`data-at` above or below: below when the
bar sits at the top in full screen) and scrolls there. On a phone New is an icon (`data-fold` 3), above the tab bar.
Starting from New (W-047): the row says "Starting…" with a spinner and every row is off, so a second click starts
nothing; the menu stays open until the pane opens with the session. A start that did not work stays under its row
(`.lbar-newfail`: the reason and **Try again**), never a toast that goes away.
With the layer there (improved after the owner's check, 28 Nov: "a loading animation, then open") the click opens the
pane at once in its final place and size, filled with the **starting pane** (`UI.startingPane`, `.pane-starting`):
spinner and "Starting <name>…", "Still starting <name>…" after about 3 s, or the reason and **Try again** (role
alert) when it did not start. New spins in place of its plus while the start runs; the menu closes. The session then
takes the starting pane's place in the split (same size) and its body fades in (`.pane-settle`, `--dur-settle`), so
nothing jumps. Reduced motion: no slide, spin or fade, only the words change. Gallery: Starting pane.
The pinned mark is the `pinned` icon (a thumbtack); `pin` is a place.
At its right end **New** opens a `.live-pop` of four `.live-opt` choices for a session without a ticket (Empty helper,
Chat helper, Plain terminal, Manager), each a `.live-opt-t`: the name, then what it does as `.meta`; one already open
says "Already open: go to it". The same four are buttons at the top of Focus. A new one is pinned (ORCH-364).

### Live wall (ORCH-360)
`.wall` is the new Focus page in Preview (dashboard `pages/livewall.js`): one summary line ("3 need you · 4 working ·
9 in line · 8 idle", then "24 sessions"), a filter, then bands that fold (`.wall-band`, `.wall-bt` with
`aria-expanded`): Pinned, Needs you and working, In line, Idle and no session. Needs you and working are tiles
(`.wall-tile`); a needs-you tile is orange (`data-s=needs-you`) and comes first, its sentence is the question and it
has no peek. A working tile shows a peek of its last three lines (`.wall-peek`). In line and idle are one line each
(`.wall-line`). From 12 sessions the bands carry `data-many` and a long list scrolls inside itself; at 1100 px and wider
the bands sit side by side. On a phone the heading that folds a band is 44 px high (ORCH-4755). A tile opens its session in the layer; nothing is answered on the wall itself.
The filter finds a session by its key, name, title and the words on its tile ("Check", "Idle"); one that sits in Needs
you is also found by "Needs you" (ORCH-2045). The summary keeps counting the whole workspace, and with a filter a band
without a match is left out. Typing only filters: nothing is sent or started.
A search opens a folded band that holds a match for as long as the search runs (`aria-expanded` says what is on
screen); a fold click during a search counts for that search only, and clearing it brings back the saved folds
(ORCH-2063). The filter sits between the summary and the bands in the page order too, so Tab goes from it to the first
match. A one-line title that is too long ends in an ellipsis.

### Pin and rename (ORCH-361)
Every wall tile and line has a pin button (`btn icon sm ghost`, the `pinned` icon, `aria-pressed`); a pinned session
moves to the Pinned band, gets a chip in the bar and comes first in the layer. A session without a ticket starts
pinned. The selected pane's title is a button ("Click to rename"): it turns into `.live-ren`, one `.input` (60
characters at most) and Save name; Enter keeps it, Esc leaves it. The own name shows on the tile, the pane and the chip
(a chip shows the own name, else the ticket key); an empty name goes back to the title. Pins and names are kept by orch
for the workspace, so every browser shows the same.

### Pinned tickets (ORCH-6227)

The tickets a person follows, draft D4: `.pin-table` with `.pin-group` headings and one thin `.pin-line` per ticket
(title, what is new or now, tasks, state); the open line's `.pin-story` says Now or What came out, the tasks and what
happened, with `.pin-looked` where the person last looked. On Home only news is a row; the quiet ones are one
`.pin-quiet` line, and no ticket is said twice. The pin itself is always the filled `pinned` icon in the brand colour
(`.pin-mark`, `.pin-off`, `.pin-button`). It is not the pin of a live session (Pin and rename).

### Live groups (ORCH-345)
An epic or a factory order whose helpers work on its sub-tickets is ONE tree, `.gtree`, in three modes
(`data-mode`): `preview` on its wall tile (`.wall-tile[data-group]`: "5 helpers · 2 small helpers · 1 needs you", the
first five rows), `tree` beside a pane (`.live-gwrap`: the switcher left, the session right) and `strip` (one line that
scrolls inside itself) when the pane is narrow (`.live-pane[data-narrow]`: split, right side, phone). Rows are
`.gtree-row` in `li[data-depth]` with a solid guide line; a small helper's row (`li[data-small]`) has a dashed guide and
a dashed `.chip.gtree-tag` "Small helper", says "watch only" and opens its helper. Only "Main helper" and "Small helper"
carry a tag. The selected row is `aria-current` (brand edge), a helper that needs you is orange (`data-s=needs-you`).
A helper that needs you turns the whole tile orange. The pane's message box (`.live-msg`) starts with `.live-to`:
"Message to: Write the texts (ORCH-301). Only this helper gets it." In the bar's Helpers menu the group is one row with
the helper count (`.lbar-n`), the same number as its tile.

### Chat view of a session (ORCH-687)
A ticket's pane has Chat | Terminal in its header (`.segmented.live-view`, `aria-pressed`; in a narrow pane "Show
terminal" / "Show chat" in More). Chat is the default and the choice is kept per browser. `.live-chat` (`role=log`) is
the ticket read as a conversation, oldest first: a done step and other events are one muted line (`.live-ev`, "✓ Step 2
done: … · 14:21"); the helper's words are `.live-chat-msg` on the left (`surface-2`), your words on the right
(`data-w=y`, `brand-soft`), each with "Helper · 14:38" or "You · 14:55" above, and its links (`.live-links`) inside.
The waiting question is never a message: it is the orange card (`.live-ask`, `needs-you` edge, `warning-soft`) above
the chat, answered there with its options or own words.
A helper without a ticket (Manager, Chat helper, Empty helper) shows the same card (ORCH-4704); it has no ticket page, so
a plan it asks about is read in the card (`.live-ask-doc`, scrolls after a few rows).

A subagent the helper started (Claude's `<task-notification>`, other engines through `orch_dashboard/notices.py`) is
never a "You" message: it is one small card on the left (`UI.subagent`, ORCH-3564): status icon, name, engine chip,
"Running · 2:58" with a live timer and a thin moving line, then "Finished · 10:44 · 6 min" or "Stopped with an error";
a two-line teaser; Show more opens the report rendered as markdown with Copy report and Ask a follow-up, and the ids in
one plain mono line at its foot. One card per task: the running card turns into the finished one with one short pulse.

### Role page: a ticket that runs by itself (ORCH-827)
A ticket with a repeat (draft A2, picked by the owner on ORCH-812) has the chip "↻ Runs by itself" in the kicker, Run
now and Pause (Turn on while paused) in the header, and the tabs Overview · Runs · Repeats · Chat · Files. Overview:
"Its job" (two sentences, Full instructions in a `.disclosure`), the last run as a run card (`.role-run`), the next
run as a strip (`.role-strip` with `.role-fact` blocks). Runs: one `.role-run-row` per run (a `details` whose summary is
a `.card-row`: dot, "Run 7 · not finished", "today 12:01 · 7 min · $1.11", Details), opening `.role-run-detail` in
place. Repeats: `.setting-row`s, each changed by one click. Chat (`.role-chat`): the `.live-chat` thread with each run
as a run card, the person's notes as their messages, a question as the orange card, and the box `.role-say` ("Tell it
something for the next run") with `.role-say-hint` under it. Skipped runs say "no cost"; numbers nobody measured say
"unknown", never 0.

### Terminal (ORCH-744)
`.term` is the helper's real screen wherever a page shows it (the new Focus pane in Terminal view, dashboard
`pages/liveterm.js`, fed by the terminal bridge's stream). One line on top says what you can do now ("Watching ·
select text to copy it", "Typing: your keys go to the helper · Shift+Tab stops", "Watching only · typing is off in
Settings"; when the page gives the switch's address it says only "Watching only" beside a **Turn typing on** link to it), then **Let me type** (a `.switch`, shown only when the workspace allows typing) and Copy (the selection,
else all of the terminal's text). Typing on gives the box a brand edge and a blinking cursor (still with reduced
motion). Nothing goes out while watching; a paste with a line end shows `.term-ask` ("Paste 3 lines into the helper's
screen?" Paste / Cancel) first; Ctrl+C or Cmd+C with a selection copies. The screen is xterm.js on a canvas (WebGL,
loaded before the terminal opens so no inline style is added); its colours are read from the tokens. A program's
clipboard writes and title changes are ignored; links open only for http and https, with noopener. While watching the
screen follows its box too when no other page types, also with typing off in Settings (ORCH-2461: a size is no key;
the box size goes out again after a reconnect and when the page is looked at again); while typing it always does. The terminal always fits its pane and
never scrolls sideways (W-002, owner 28 Nov: "it should fit to the screen it has"): a helper's wider screen is drawn
smaller, never under 11 px (8 px was unreadable in a 40 % panel), and one that does not fit even then is drawn at the
page font and wraps at the pane's width; your own plain terminal is never drawn smaller than the page's 13 px. States: loading (skeleton), live,
reconnecting (the last screen stays, typing off until the person turns it on again), typing off, closed, no screen
(one sentence why), no WebGL (one sentence, the chat view instead).

### The helper's browser, live (ORCH-1493)
`.bview` shows screen pictures of the helper's browser wherever a page shows it.
One line on top says what you see ("Helper is driving", "Connection lost. Trying again…") and, when the
picture is older than 10 seconds, "Last change 30 s ago" (a quiet page is still live, never "lost"); Stop sits at
the end of that line. The tabs show as a row when there are two or more, the current one filled. What the browser
stopped or closed (a page message, a file request, a download, a new tab) shows as a `.bview-card` above the
picture, the site's own words in quotes as plain text, at most three; answer buttons never sit inside the picture.
States: connecting and connection lost (the last picture stays, greyed), live, ended (one sentence why), no browser.
The picture is drawn from JPEG frames, newest first; nothing is kept after the view closes.
Places (ORCH-1494, the owner's pick "Use A" on ORCH-1341): the small live preview `.bpeek` (`UI.browserPeek`) is the
one way in. It sits on top of the ticket's Activity, in the Focus pane (under what the helper does now), between the
ticket chat and its message box, and on the Browser page (the add-on's tab, `wide`); in the Focus pane and the chat it is `compact` (one row). It is a button: a small picture
(at most one new one every 1.5 s), "The helper is browsing <site>", the newest time, one "Helper is driving" pill,
"Open". A click opens the live view in the ticket next to the steps (`#ticket/<id>?browser=open`; on the ticket it
opens in place and the preview gets the brand edge); there is no header button. An ended browser is one quiet line,
"The helper's browser ended at 14:20.", for a day; no browser shows nothing. In the ticket the view sits in
`.bview-beside` (side by side from 960 px of column, else on top of the steps) with Stop and Hide in its bar. On a
touch screen the picture is the real 1280-wide page scaled to the width: pinch to zoom (1 to 4 times, it never leaves
its box), one finger moves it, a double tap goes back; Ctrl + wheel does the same on a computer. The Browser page
lists "Live now" (a card per ticket: its title, then its wide preview) and "Ended today" (links to the tickets with
the time), else one empty state. Home shows nothing of it in watch-only.
A person's own browser (ORCH-2458): `UI.browserView({own: true, control})` uses `UI.browserView.OWN_WORDS`: "Your browser is open" with
"Use this browser", then "You are using your browser. What you type goes to the site, not to orch." with Small view
/ Full view and Close browser. No helper is named and there is no Give back (it would start the browser on a fresh page).

Take over and give back (ORCH-1495, desktop first; a phone may tap and pinch): `UI.browserView({control})` adds
"Take over" (outline) to the line on top and one owner bar `.bview-ctl` above it (CSS order; `role=status` line, at
most one filled button). Finishing (the helper ends its step first): spinner, "The helper is finishing its step…
Then you are in control." with "Stop its step now". In control: the view fills the window (`.bview[data-full=true]`,
above the dock and the live bar; on a phone the bar sits at the bottom), `brand-soft` bar: "You are in control. The
helper is paused. What you type goes to the site, not to orch.", under it "When you give back, the helper starts on a fresh page and can see what the site itself shows (for example your sign-in or recent searches); orch kept nothing you typed." and "Keys go to the site. F6 moves to these buttons.";
buttons Give back to the helper (filled), Back to the ticket (the person keeps control, the view goes back in place
with "Full view"), Stop browser. Keyboard focus goes to the picture; Esc goes to the site and never gives back.
Paused (the page that had control went away, for example the ticket is opened again later): "The helper is paused.
Nobody is in control…", under it the same "When you give back, the helper starts on a fresh page…" line as in
control (ORCH-1858), with Give back and Take over again; opening the paused view takes or gives nothing. Another page in control: one line, no buttons. The helper asking (`orch browse ask-person`): the bar on
`warning-soft`, "The helper needs you in its browser." with its words and one Take over; the small preview says
"Waiting for you" with the words, and Home shows one `banner attn` line with "Open the browser".

### The shared browser, watch or control (ORCH-4536)
`UI.screenView` shows one page of the workspace's one browser, without the browser's frame; in control the person's pages are
named under it, each by its site. It sits on the ticket
whose helper has a page there, full width above the steps, and on the Browser page. It opens to watch: "You are
watching. Nothing you press reaches the browser.", a `.segmented` Watch | Control and Hide (then one quiet "Watch the
browser"). Control fills the window (`.bview[data-full=true]`), with one filled button, Give back, and Stop browser in the
`.bview-ctl` bar, at the bottom on a phone. The line under it says what giving back does: the pages you used close, your
sign-in stays and helpers can use it. Every key goes to the site; F6 moves to the buttons, pasted text is typed, nothing is
copied back; on a touch screen Keyboard opens the phone's keyboard. A letter typed on the watched picture runs no
shortcut of the page. Control on another page: "Control here" moves it. The page that had control was closed: "The
helpers still wait." with Give back and Control again. A lost view tries again by itself to watch, never to control.

### Voice into the message box (ORCH-696)
Only while the relay is on: a microphone (`btn icon sm ghost`, "Speak") sits in `.live-msg-row` between the words and
Send. While listening `.live-voice` (`role=status`, `surface-2`, `r1`) above the row shows a moving level
(`.live-voice-wave`, still with reduced motion), "Listening 0:04", Stop and Cancel; Esc cancels and the microphone is
hidden. Then "Writing down your words…", then the words land in the box and `.live-vhint` under it says "From your
voice. Check the words, change what is wrong, then send." (gone on the first key). Nothing is sent by itself. A
refusal (microphone blocked, nothing heard, the relay said no) is one plain sentence in the same place (`role=alert`).
The recording itself is `UI.voiceRecorder` (composer.js) with `words:false`, its own controls drawn by the page.

### A text box you can speak into (ORCH-4503)
The New ticket box, and any other box later: `window.voiceField(textarea)` (dashboard livevoice.js) wraps it in
`.voice-field`. Only while the relay is on, Speak (`btn outline sm`, the brand microphone) sits in the box's bottom
right corner; the box keeps room for it at the bottom. While listening the frame turns `brand` and `.live-voice` sits
inside the box over its last line, so nothing below the box moves; on a phone the level hides so the time fits. The
words go after what is typed; `.voice-field-hint` under the box says "From your voice. Check the words, change what is
wrong, then save or start." (gone on the first key). Same refusals, Esc and recorder as the message box above; one
recording at a time across the page.

## Loading, errors and performance

The brief asks for shell + skeleton within 100 ms while the numeric checklist says not to show indicators for sub-second work. Reconcile by expected latency (BP-05, BP-55–67):

1. Cached/warm/local: retain content; commit the update immediately, no skeleton or spinner.
2. Known cold/slow route (expected >1 second): show persistent chrome and the correctly shaped skeleton within 100 ms. If latency is unknown and the request is still pending at 1 second, show the reserved loading frame then. Never flash an empty state first.
3. Initial large areas: skeletons match final row heights, card blocks, header lines and media ratio. Mark the region `aria-busy="true"`; hide decorative skeletons from assistive technology; give a polite loading/completion message. Use one coherent indicator per region, not a spinner in every card.
4. Module/action lasting 2–10 seconds: inline spinner within the same button width, with a visible “Saving…” label. Whole-page spinners are not an option.
5. Over 10 seconds: current step + elapsed or real determinate progress, and cancel/background action. Do not loop a skeleton for a helper's entire job.
6. Refresh: keep old data, refresh in place, quietly update “Updated … ago”. Do not blank the page, jump the scroll, or shimmer over existing results.
7. Empty is a settled response: explain what appears, how to start, and provide an action. Errors stay near the source with Retry; codes only in Details.

Production targets: local feedback <100 ms; warm route <300 ms; cold data route <1 s where practical; FCP ≤1.8 s, LCP ≤2.5 s, INP ≤200 ms, CLS ≤0.1. API reads p50 <150 ms/p95 <500 ms; small writes optimistic immediately with confirmation <1 s. Prefetch on focus/65 ms hover, skipping Save-Data and slow connections. Persist view, selection, filter and time range in the URL; restore scroll on Back. None of these runtime or network metrics is claimed as measured by this static deliverable.

## Motion contract (BP-69–74)

| Motion | Duration | Curve / rule |
|---|---:|---|
| Hover / press / toggle | 100 ms | `--ease-move: cubic-bezier(.4,0,0,1)`; press translates 1 px. |
| Menu / popover | 150 ms | `--ease-enter: cubic-bezier(0,.4,0,1)`; only enter. |
| Explicit first-page entry | 150 ms | Enter, 4 px travel + fade. Opt-in `.page-enter`, never on refresh. |
| Add / remove a row | 120 / 100 ms | Enter / exit; no stagger. Apply actual removal after exit; reduced motion removes instantly. |
| Tab switch | 0 ms | Immediate, preserve panel geometry. The tabs of a Space glide, see the next row. |
| Tabs that glide (`.tabs.glide`, ORCH-4506, owner picked draft A) | 240 ms line, 100 ms out, 150 ms in | `orch.tabsFrom(tabs, panel)` before the repaint, `orch.tabsGlide(was, tabs, panel, host)` after it: the line slides to the picked tab, the old page (an inert picture under the tabs) and the new one move 24 px along the tab order. Head and tabs keep their nodes and their place. |
| Rows of a Space's plan (ORCH-4506) | 240 ms move, 150 ms in, 120 ms out | `orch.flip` / `reveal` from the left / `leave` to the right, every row on screen that changed place. Only after a person's action, never on a data refresh. |
| Dialog / side panel | 200 / 240 ms enter, 120 ms exit | Enter; 8 / 24 px travel. Exit with `--dur-exit`; focus goes back after the close. |
| Toast | 200 ms enter / 120 ms exit | Enter / `--ease-exit: cubic-bezier(.6,0,.8,.6)`. |
| Progress | 150 ms | Move; label changes immediately. |
| Status | 200 ms once | Subtle border pulse; no persistent movement. |
| Skeleton | 1600 ms | Low-contrast shimmer only under `[aria-busy=true]`. Instant content swap. |
| Grow / move into place (Focus zoom, pin, split) | 240 ms | `orch.flip(el, fromRect)`: from where it was to where it is, transform + opacity, `--ease-move`; `{scale:false}` only slides. Only after a person's action, never on a data refresh. |
| Focus layer closes | 120 ms | `orch.leave(el, rect, host)`: the old panel fades and drops 8 px where it was, `--ease-exit`, inert, then goes. |
| Open something (W-039, owner 28 Nov: "add some animation when open something") | 240 ms panel / 150 ms the rest, 120 ms out | `orch.reveal(el, {x, y, panel})`: slides from `x`/`y` px into its final place and fades in, `--ease-enter`, transform + opacity, nothing else moves; `orch.leave(el, rect, host, {x, y})` with the same numbers takes it back the way it came. Review: the ticket panel 16 px from the list's side (from below on one column) while the list fades back on close; a card the person opens, a panel tab, Waiting / Answered and a group come in with `orch.enter` (4 px). Only after a click or key, never on load, refresh or poll; still with reduced motion. Gallery: Motion, "Open something". |

**Conflict resolved:** the system brief explicitly requests a 150 ms page transition; BP-71 prohibits fading every route. The class and Replay example exist but are opt-in for first entry only. Routine navigation has no page fade. Skeleton-to-content and numbers never animate. A reorder in the real app should use FLIP on the moved item only (120 ms), not animate the entire list.

One focal animation at a time, no input blocked by animation. `prefers-reduced-motion: reduce` disables every transition, pulse, shimmer and transform animation; all controls still change state. No ambient movement at idle. The motion page's separate Replay controls are independent experiments, not an instruction to run every animation together.

Durations come from the `--dur-*` tokens (never above 240 ms for a one-shot; only endless loops such as spinners and shimmer use longer). `interaction.css` carries the one global `prefers-reduced-motion` rule that zeroes every animation and transition duration. Checks: `brand/tests/test_motion_lint.py` (static) and the reduced-motion step of `workspace/src/orch_ui/tests/ux_checks.cjs` (H10, in the browser).

## Accessibility and interaction contract

Skip link; semantic landmarks; ordered headings; named icon buttons; visible 2 px focus with 3 px offset; no clipped focus rings on ordinary cards. Native radio, checkbox, disclosure, select and dialog behaviours are intentional. Status has readable words and a symbol (BP-15, BP-75–77). Toolbar controls are normally 32–40 px, never below 24×24. No essential hover-only controls. In forced-colours mode, buttons/status boundaries and focus remain visible.

Layers and overlays (ORCH-1360): anything fixed over the page (the Focus layer and bar) keeps the page's room for itself
(`--live-pad`, and `scroll-padding-bottom` on the root so Tab scrolls the next link clear of it; the room is kept once: while
the layer is on, `.page` keeps only its own bottom gap, ORCH-2480); a column that sticks and scrolls in itself
(`.rail-sheet`, `.review-side`) takes its height from where it stands now (`--col-top` on the body, kept by
`UI.fitColumns`), never less than 200 px, so its end is above the bar where the page opens too (ORCH-2709); a full-screen layer makes
the page and the side menu inert. Something only shown behind (the cards under a review card) is `aria-hidden` and inert.
A focusable resize grip (`role=separator`) says `aria-valuemin`, `aria-valuemax` and `aria-valuenow`. A box that
scrolls has something focusable in it or is focusable itself. `UI.progress(value, max, unit, label)` names its bar
(default "Progress"). Faded, not-picked options keep 4.5:1 text; a chip you can click is 24 px tall; a link inside text
is underlined.

The consuming application must supply the full command palette and keyboard routes: Cmd/Ctrl+K toggles search, Escape closes, G-then-letter routes, ? shortcut help, arrows/J/K for lists, Enter opens (BP-52–54). The static shell does not advertise a search control that cannot work. Add shortcuts progressively and never intercept typing inside fields. URL persistence, optimistic updates, toast queues and multi-file viewer navigation are integration behaviours, not implemented backend features here.

## Copy rules

Sentence case. Familiar nouns: helper, step, result, file, needs you, ready for review. Actions name the outcome: “Accept result”, “Ask for changes”, “Download file”. No “OK”, “Submit”, raw IDs, branch names, vendor names or unexplained abbreviations in default content. If connection details genuinely require it, say “private network”, and keep technical explanation in Details. A primary label should never need a tooltip. Use one useful sentence before a long list (BP-08, BP-11, BP-78, BP-80–81).

## What changed vs today and why

- Larger page titles and consistent body text make the main point easier to find.
- Compact, aligned rows put useful work on screen without making text smaller.
- Cards group decisions and previews instead of putting every line in its own box.
- Status always has a word and a symbol, so colour is never the only clue.
- Teal marks actions; quieter status colours keep the whole page from competing for attention.
- Each work item shows who is responsible and one useful time fact.
- Files show real content, with the same three actions in every preview.
- Loading, empty and failed states look different and keep the same space.
- Contacts has one clear home; Settings no longer disguises a page jump as a tab.
- Short, optional motion explains changes, while reduced-motion settings are respected throughout.
- Wide screens get useful columns; reading lines stay a comfortable length.
- Technical details move one click away, leaving plain-language summaries in view.

## Validation and handoff

Reviewed the supplied screenshots, brief, checklist, old-core token source, current tokens/components/motion, current style/look/page styles and rendered HTML structure. No challenge findings or owner feedback files were present during this pass. Do not infer approval from their absence.

Static validation covers HTML structure/local references, JS syntax, CSS token references and calculated contrast. The manager must capture shell/components at 1280×800 and 1920×1080, check the rail at 1024 and stacking below 900, Tab through dialogs/previews, test reduced motion and measure the actual application's performance. No browser was run, and no runtime accessibility, CLS or Web Vitals pass is claimed. Area authors should cite BP rules above when diverging from the reference and keep the same tokens and chrome.


## Working shared components — 13 Nov revision

Load `interaction.css` after page styles and load `overlay.js`, `select.js`, `date.js`, and `components.js` before page scripts. Keep `preview-controls.js` at the end of each shell page.

- Native `dialog.showModal()` and `dialog.close()` use one shared lifecycle: close button, Escape, focus containment and restoration, scroll lock, 150 ms entry / `--dur-exit` (120 ms) exit. Reduced motion is instant. `await orch.close(dialog)` (= `UI.overlay.close`, = `dialog.close()`) settles only after the native close, the stack pop, the scroll unlock and the focus return, so the next line can open another dialog or read `document.activeElement`. Repeated closes share one promise; reopening during the exit cancels it. Tab pressed during the exit is replayed on the page, never inside the fading dialog. Focus goes to the opener; if it left the page, to the control with the same `data-key`/`id`, else the control that was next to it, else the nearest container. Never add page delays around a close. A click beside a dialog does nothing (O-02, owner 28 Nov): only Esc, × Close and the dialog's own buttons close it, in every dialog, sheet and viewer; never add a backdrop click handler on a page. `UI.fullscreen(element, opener)` moves existing content into that same lifecycle and restores it on close.
- A dialog for reading one long text (a whole message, ORCH-2458): `dialog-read` next to `dialog-fit`. It is as wide as the reading measure (`--reading-width` plus the padding) instead of 480 px, so a long message is not a narrow column; a narrow window keeps the 16 px margin.
- A dialog that can outgrow the window (W-060): class `dialog-fit` on the dialog and `dialog-body` on its middle. The title and the buttons stay in view and only the middle scrolls, so the main button is never cut off below the window edge. Tick boxes that belong together sit in one `.check-block` (a fieldset with its legend for screen readers and one small line of help), not as loose rows between paragraphs. Ask for words in one box where one sentence says it ("What happened, and what did you expect?"), not in three fields.
- A selected choice never looks like the filled button (W-007): a button of a radio group (`.btn[role=radio]`) is outlined, and selected it has a soft surface and a strong edge (`aria-checked=true`); a selected card of a pick list has the same edge and surface, never a green fill. The page keeps one filled button, its main action.
- A page title that takes the keyboard position after a page change shows no box (W-009): `h1[tabindex="-1"]` (and `main`) have no focus ring; a screen reader still lands on it. A ring is for controls.
- Work that stopped wears one mark everywhere (FX-05): `UI.helperPill('stuck', 'Blocked')` (one word, Blocked: owner, ORCH-2626), the red "!" pill, on Home, Tickets, the Review card and the Review list. Never a pause mark or a grey word for it.
- A switch's knob keeps the same gap to the track's edge when Off and when On (O-28). A page that draws its own touch target around the track (Settings: 44 px around a 36 px track) sets the knob's start and its travel together: `travel = track - knob - 2 x gap`.
- Native selects are enhanced automatically, including dynamic controls. They retain their form values and change events. Use `data-prefix="Sort"` for labels inside the trigger and `UI.select.sync()` after programmatic value changes outside click/change/reset handlers. Type to jump works like a native select (ORCH-2051): keys typed within 1 s form one prefix (a whole key such as SALES-097), one letter again cycles, Escape closes without choosing; typing only moves focus, Enter, Space or a click chooses. Focus given to the hidden native select goes to the trigger. Open choices wrap to show their whole text; the trigger edge is `--input`.
- `UI.handBack(...nodes)`: after an action that draws its row again or removes it, give the keyboard to the first of these that is there and on (the same button, the row that took its place, the row that came back). Never leave it on nothing; it takes nothing from a person who went on (ORCH-6733).
- `UI.toast(message, undo)` and `UI.copy(url)` provide one notification pattern. Details menus with `.menu` and ARIA tablists get shared keyboard behaviour. Page handlers may update domain content, but should not add separate keyboard or overlay lifecycles.
- `UI.date(valueInput, trigger, oldCalendar)` provides the shared calendar. `UI.question.render(host, config)` provides recommended choices, custom input, answered state and Undo. `UI.phone()` opens demo pairing and the same question component in a phone frame.
- `gallery.html` is the clickable source of truth. Each example has a state selector and a usage note. `COMPONENT-QA.md` records the audit and browser results.

ORCH-2512: `FileViewer.linkText(text)` returns safe DOM web links; `linkify(root)` links prose while leaving controls and source code alone. `renderMd(text)` also renders links, headings, lists, code and emphasis in Chat and Focus. Unknown schemes and HTML remain text; remote Markdown images are not fetched. Gallery: Links and helper replies. `.device-qr` sizes the existing QR picture for the Settings sign-in dialog.
