# Skills (Preview add-on, ORCH-834, ORCH-842)

- skills.html: the dashboard shell around the Skills add-on's own page. It runs the add-on's real script
  (`workspace-addons/skills/src/orch_skills/web/skills.js`) on `demo/api/page`, so the mockup and the product can not
  drift. Open from a static server rooted at the repo.
- Demo data: 12 skills from all four places (orch, this workspace, shared by the admin, your computer), 4 instruction
  files, 3 connected services, 2 logins; 4 need a look, 3 are off ("Codex still sees it" where it applies).
- The owner picked draft A on 19 Nov 2026 (one list with tabs, a switch per row, a side panel). Edit (ORCH-840): this
  workspace's skills (a form for the header, the steps as text) and instruction files (one text) open in the panel;
  `demo/api/item/<edit id>` feeds it. Save needs the dashboard, so in the mockup it says so.
- ORCH-841 adds Delete in the panel (this workspace's and your computer's skills), the Bin tab with Restore (3 demo
  entries, one that cannot be restored because a skill of that name is back) and New skill.
- Looks come from the master: `.switch-table`, `.list-tools`, `.facts`, `.sheet-actions` in widgets.css (gallery:
  Content, Switch list).
- ORCH-842: Logins are key profiles with a switch (per workspace; the panel says what off means); connected services
  show their sign-in state with Check sign-in; a shared skill has Remove from here, a removed one Get it back and
  "Your admin has a newer version"; the Codex limits are said in the panel. Demo: 13 skills, 3 logins.
- ORCH-1819: Connected services also lists the servers of enabled Claude plugins and of the Copilot CLI file
  (read-only rows: "Manage in Claude" / "Manage in Copilot CLI", no switch), and the services in the Claude account
  that Check sign-in found ("In your Claude account", kept from the last check). The tab says "Connected services
  (MCP servers) your helpers can use" and "Last checked …". Demo: linear (plugin), github (Copilot CLI), Gmail (account).

- Empty states (ORCH-2017): every tab, filter and search that shows nothing has one next step (New skill, Look again, Show all, Clear search, Show skills). The mockup runs the real `skills.js`, so they show here as in the product.

- Report r-1127-0540-ws (ORCH-2344): names keep their own spelling (GitHub, OpenAI, API, UX; orch stays lower case);
  the row shows the description's first sentence without brackets, shouting or the "Use when" lead (the panel keeps
  the whole text); a skill with the same name in two places says "Same skill also …" / "A different copy is also …"
  under From, and the panel says to keep one; a header orch cannot read says why instead of "Has no real description".
  Demo: weekly-report in this workspace and on your computer, docs-page with an unreadable header, invoice-export
  with a helper-written description.
- ORCH-3011: a row with no switch (it needs a look) keeps no empty room on its left: its name takes the switch's room
  (`colspan="2"`, the master hides the empty first cell). The page runs the product script, so it shows the same.
- errors/addon-off.html (ORCH-3009): the top bar of a turned-off add-on's page reads the page's own name ("Usage").

- ORCH-3741 (UX audit 10 Dec, finding 10): a Needs-a-look row says in one plain sentence what is wrong (no parser
  words, no program names) and has one action, Show how to fix, which opens the panel on how to fix it (fitted to who
  can change the file: Edit, the file itself, an orch update, the admin). orch's own words sit under Details lower in
  the panel. The Preview tag is the grey page tag every other page has. Demo rows carry `looks` like the real model.

- ORCH-4407 (MCP servers per workspace, ORCH-4403): the servers of this workspace and the ones the admin shares show
  orch's one sign-in state per server ("Signed in once with orch, for every helper tool", "Sign in again: …", "No
  sign-in kept by orch") and a second quiet line "Helpers get it in Claude, Codex, …" (panel: Helpers get it in / Not
  in); they have no Check sign-in (that is for the tool's own servers). A new row "Claude account connectors" (In your
  Claude account) carries the workspace switch, off by default: while it is off the account's own services found by
  Check sign-in show as off ("Off for helpers here, like all account connectors"). The tab's intro line says add once (orch mcp add)
  and sign in once (orch mcp signin). Demo: playwright (no sign-in needed), CRM (sign in again), the switch off, Gmail off.
  ORCH-5410: a server that blocks tools names them in a third quiet line "Blocked tools: …" (panel: Blocked tools),
  also while it waits for a person's OK. Demo: CRM.

- ORCH-5364 (off counts for every tool): the switch of a workspace or admin server sets orch's own "off here" mark, so
  no helper tool gets it; while it is off the row has no "Helpers get it in …" line and no "… still sees it". A tool's
  own server (From: Your computer) shows as off with "Off for helpers here: not a workspace service. orch mcp import" and no switch while helpers get only orch's list (the default); with
  workspace.tool_mcp on it is on with its switch, as before.

- ORCH-4622 (orch mcp import): a program that opens its own browser to sign in shows "Signs in on this computer" as its
  line and under Sign-in in the panel; nothing to press. Demo: Groceries.

- ORCH-4715 (personal skills in helper runs): while a person has them off, this computer's skills are off for helpers
  here; each keeps its normal switch. A new row "Claude account skills" (In your Claude account, last in the list) is
  the one switch for the skills of the signed-in account, off by default. It shows only while personal skills are off
  in the workspace. Demo: the row off, some of this computer's skills turned on.
  ORCH-7070: each plugin on this computer that brings skills is one row ("<name> plugin skills", From: In a Claude
  plugin) with one switch for all of them. While personal skills are on the row has no switch. Demo: writing, off.

- ORCH-4795 (owner picked draft A, 22 Dec): the Health check card is on the Skills tab, above the list (it was on the
  Insights page, which is gone). The page runs the add-on's real `health.js` on `demo/api/health/` (`index.html` is the
  card's answer, `pr_demo0001` the change Accept shows). Demo: one tested proposal, one for the admin. A click says to
  open Skills from the dashboard, as in the product outside it.
  While a check runs the card says so and names no result; one whose helper stopped early says that and offers Run it
  again (ORCH-5050, moved here from the Insights page). Without Automation the greyed switch has See add-ons beside it.

- ORCH-4619 (owner picked draft A, 22 Dec): an https server of the workspace or the admin has a Sign in button in its row
  (Sign in again when the last one ran out), and no command to type. It opens the dashboard's one Sign in window over
  the page (sign-in.html: waiting, wrong address, the account, account not shown, done). A signed-in row says "Signed in
  as <account>" when the service names it. Demo: Playwright browser (Sign in), CRM (Sign in again).
  When a sign-in runs out while a helper uses it, its call waits 5 minutes: one Sign in again button on the ticket, in
  Chat (above the message box), on Home (Blocked now) and as a phone message; after that the notice says the helper
  went on without it.
- ORCH-5830: the window names the host of the sign-in page ("You sign in at <host>."), which can be another company's than
  the service's own.
- ORCH-4621: when orch is open at its https address, or has a relay, the browser comes back by itself from any device:
  the window has no box to paste an address into. The page the browser ends on says "Go back to orch" (words picked by
  the owner on 22 Dec), or "This sign-in is not waiting any more" when it was used or is too old.

- ORCH-6599 (owner's yes, 28 Dec): a service that waits for your OK (demo: Wiki) has Allow in its window, under the whole
  address or program. When the page may not show all of it (a key, a random part in the address), there is no Allow and
  the window names the terminal command. A fix that did not pass (demo: Travel costs) says in its row what it adds and
  "The test failed: …" or "The test could not run: …".

- ORCH-5057: Edit a skill starts with What it does and Steps, Cancel and Save right under them; the header's other
  fields follow under "More about this skill" (`.sheet-section`, no toggle). Connected services and Logins offer Ask
  the helper beside the command (the mockup's `data-chat` sends it to the Chat mockup). An empty Connected services tab
  says it once, in its empty state.

- ORCH-5192 (one team sign-in on the relay): a server the relay admin signed in to once says "Signed in by your relay
  admin" and "Web service, used through the relay"; there is no Sign in button, because nobody signs in here. When this
  workspace has its own server of that name, the panel adds that the relay's one is used instead. Demo: Support tickets.

- ORCH-6884: a space's skills are in the same list, From "Space: <name>", with their switch. Demo: visa-check (World trip), pixel-art (Mini game, off).
