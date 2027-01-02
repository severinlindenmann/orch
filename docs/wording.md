# Wording: one set of words

Owner pick for X-13: **option b**. The UI says **Ticket** and **Task**; the CLI and the files say `ticket` and `check`.
The same thing has the same name on the dashboard, in Focus, on the phone and on the publish and relay pages.
`brand/tests/test_wording.py` fails when a "never use" word is added to a UI string file.

| Thing | UI word (dashboard, Focus, phone, portals) | CLI / files | Never use in the UI |
|---|---|---|---|
| one unit of work | Ticket | `ticket`, `t_...` | Request, Job, Issue |
| checklist item of a ticket | Task | `check`, `c1` | Todo, Subtask |
| child of a ticket | Sub-ticket | `ticket` (parent) | Subtask |
| a ticket made with tickets inside it (owner, ORCH-14) | Epic | `ticket new --epic`, `epic` | Subtask |
| status of a ticket not started | Backlog (status chip; the button that shows a ticket stays "Open"; a just-saved ticket's own page says "Not started" above its title, ORCH-2149) | `open` | Open (as a status) |
| status of a ticket a person or the dispatcher can start (ORCH-152, ORCH-3407) | To do (status chip, lane, `orch ticket list` and `show`, history lines) | `ready` (`orch ticket status <id> ready`, `--status ready`; "Ready" is also accepted) | Ready (as a status) |
| list of things for the person | Needs you | `orch needs` | Over to you (Inbox is the drop place below, never this list) |
| where dropped files and words wait until they are on a ticket (owner, ORCH-3997 draft M; ORCH-4001) | Inbox; "Put on <ticket>", "Other ticket", "Make ticket and start", "New ticket", "Delete" (to the bin) | `orch inbox`, reason `drop` | Drop box, Inbox for Needs you |
| one helper uses a shared browser, mailbox or app deploy while the others wait (owner, ORCH-4723) | Take turns | `orch lock`, `.orch/run/locks/locks.json` | Mutex, Lease, Semaphore |
| a ticket that asks nothing for now: in Backlog, or put off until a day, a ticket or by hand (owner, ORCH-2431) | Parked (the list on Home, `orch needs --parked`); "Not now" (the button that parks it); "Bring back" (the button that returns it) | `orch ticket wait`, `waiting_on` time, ticket or external | Snoozed, Muted, Hidden, On hold |
| a person looking at a helper's finished result (owner, ORCH-2140) | Review (status, lane, page); "Result to review" (row), "Test results" (button, ORCH-2172), "I review the result" (switch) | `review` status, `orch needs` | Check (for this step), Check result, Result to check, Human review needed |
| open tickets that need nobody (Home, `orch counts`; owner, ORCH-2140) | In progress (started: a task done, a helper on it, or worked on before) / Not started (saved, nobody on it yet) | `in_progress`, `not_started` | Quiet, Idle, Pending |
| work that stopped and needs a look: an old question, no news for a day, past due, a helper that stopped (owner, ORCH-2626) | Blocked (Tickets view and pill, Review card, helper state, Home and Usage numbers) | `stuck` (`orch counts`, `?view=stuck`, helper state `stuck`) | Stuck |
| a helper that waits for something that is not you: its own command, a time, another ticket, the checks of a pull request (owner, ORCH-4858) | Waiting (helper state on Live, Home and the ticket; the line beside it says for what). On the phone also the ticket's state: Needs your OK stands only where a question or request is open (ORCH-6276) | helper state `waiting` | On hold |
| an answer given on a phone or in the web app that the workspace has not confirmed yet (ORCH-6291) | "Answered on the phone · sent"; after the answer, while the helper has it: "<name> is working…" | `by`, relay event | - |
| a ticket whose new lines and finished result ring on the phone, because the person wrote in it or started it there (owner, ORCH-5921) | News on / News off (one button in the ticket) | `ticket_news`, `news` | Follow, Subscribe |
| a person takes a workspace out of the lists of one phone or one browser, and only there (owner, ORCH-6215) | Hide on this phone / Hide in this browser; "2 hidden on this phone" (the line that opens them); Show | (this phone or browser keeps it) | Archive (for a workspace), Snooze (for a workspace) |
| every chat of a workspace is marked read at once (owner, ORCH-6215) | Read all | read marks, `ticket_news` seen | Mark as read (for a workspace) |
| a ticket is taken off Needs you on this phone or in this browser without an answer (owner, ORCH-6352) | Mark as read (button); "2 read, still open" (the line that shows them again) | (this phone or browser keeps it) | Dismiss, Snooze (for a question) |
| what the Tickets list of the phone and the web app shows (owner, ORCH-6353) | All / Active / Needs you, and the workspaces; "Show all tickets" | (this phone or browser keeps it) | - |
| a ticket the person follows, on Home and in Tickets › Pinned, also after it is closed (owner, ORCH-6227) | Pin (button) / Pinned (button, card, tab); "Pin this ticket"; "Got it" (off Home only) | `pinned`, `orch ticket list --pinned` | Star (for a pin), Favourite (for a pin), Watch (for a pin), Bookmark (for a pin) |
| a working ticket in the lists of the phone and the web app (owner, ORCH-6362) | Working · step 2 of 4: Read the export file | - | - |
| the workspace's computer has not called for 5 minutes (phone and web app; owner, ORCH-6362) | Computer not reachable; "Not reachable since 05:57. It reads your text when it is back." | - | Computer is off (in the phone and the web app) |
| the button in a ticket of the phone that opens everything shared in it (owner, ORCH-6362) | Files and links · 7 (it opens the screen Media, links and files) | - | - |
| what the ticket chat of the phone and the web app keeps after Accept (owner, ORCH-6358) | "You accepted this" with the time | (this phone or browser keeps it) | - |
| the top of a ticket on the phone and in the web app after Accept, until the workspace answers (owner, ORCH-6383) | Accepted | (this phone or browser keeps it) | - |
| the walk through Needs you on the phone and in the web app (owner, ORCH-6361) | "2 more need you", Next (the bar after an answer); Working now / Finished today (an empty list); "Suggested: <answer>. <reason>" | `because` (the reason) | - |
| question with options | Question / Your answer | `question`, `q1` | Approval, Sign-off |
| a click that decides for the person (a sync address, which version to keep) | Confirm / Needs your OK / Confirmed | `sign` (the click), `seen` | Sign, Signed, Signature, signed, signature ("Sign in" for the page login stays) |
| a question the helper withdrew | Taken back: <reason> | `--take-back`, `taken_back` | Cancelled, Deleted, Withdrawn |
| the person closes a question that no longer matters, without an answer (owner, ORCH-3069) | Discard (button on the question card); it then reads "Taken back: Discarded by the person" | `orch answer <id> q1 --discard` | Dismiss, Skip, Ignore |
| the one chat with a workspace's helper that is about no ticket (owner, ORCH-6216) | General chat (phone, web app); its messages older than the archive setting are under Older messages. The dashboard's page that holds several chats stays Chat | `orch chat`, `general: true` | Your helper (as the chat's name), Earlier (as the list's name) |
| the task a question belongs to, on its card | About: <task text> | `--check c1` | Regarding, Subject |
| the suggested option | Suggested | `recommended` | Recommended |
| how much attention a Review card needs (owner, 26 Nov, ORCH-2184) | Quick look / Short decision / Take your time (tiles over the lanes); a round of up to 5 ends on What you decided | `attention.group` quick, short, time; `orch review list --group` | Decide (as a group name), about N min |
| the panel beside a Review card (owner, 26 Nov, ORCH-2185) | Ticket / Chat / What the helper does (tabs; "Terminal" only when the plain terminal's typing setting is on); in the card's More: Ask about this, Watch the helper | `#review?ticket=<id>&tab=chat\|helper` | Session, Open the session, Remind me |
| ask a stopped or idle helper to go on (Home, Review, Helpers; ORCH-2521) | Remind (the button; then "Message sent") | `picked: 'nudge'`, `nudgeHelper` | Nudge, Ping, Poke |
| put a Review card off (owner, 26 Nov; ORCH-3005) | Later (one button; the choices under it are times only: Later today, and for a ticket's question Tomorrow, Next Monday, In a week, which park the ticket); a Review card has no "Not now" | `swipeDeck` `laterDays` | Remind me |
| what happens with a message you wrote in a ticket's chat (draft H on ORCH-7008, ORCH-7040) | one line under it: That was your answer: <answer>. / The work starts again… / Your helper works on it. / Nothing starts. Your message is saved in the chat. / Taken back. The ticket is Done again and nothing runs.; buttons Stop, Undo, back to Done (or Review, Won't do), Start the work again | `orch chat say --work`, `--talk`, `orch chat start`, `orch chat unstart`, `ticket.again` | Reopen, Restart, Revert, Cancel |
| close several finished tickets at once on Review (owner, 22 Dec, ORCH-4902) | Results (the card's name); "N results are ready to close"; Close all N / One by one; Look on a row | `closes_in_list` (`orch review list`), card kind `results` | Batch, Bundle, Bulk close, Accept all |
| sort a list of ideas on Review (owner, 26 Nov, ORCH-2186) | Keep / Later / No per idea; Save (Save, N left for later) | `orch ask --idea`, `ideas`, `left_from` | Approve, Reject, Maybe, Remind me |
| related item on a ticket (owner W-012 A, 28 Nov) | Link / Links; Add link | `ref`, `refs` | Reference, References, Add reference |
| evidence on a task | Evidence | `evidence` | Proof, Artifact |
| repeating work | Repeats (also the tab of a role that sets when it runs; owner, ORCH-4858) | `ext.automation` | Scheduler, Cron, Schedule |
| an AI tool working | its adapter label (Claude, Codex, ...) | `agent:<tool>` | Bot, Agent, Agents (the screen word is helper; add-on texts are word-checked too) |
| the person | You / first name | `human:<name>`; a password or relay sign-in `human:pw.p_…` / `human:relay.rp_…`, always shown as the current name | Human |
| where it was done | dashboard, phone, terminal | `via` | CLI |
| the phone's first place, what waits for the person in every workspace (owner pick A, ORCH-5922) | Needs you (bottom bar: Needs you, Tickets, Workspaces, Inbox); Holds up work; Results to check | `needsYou` | Start (as a bottom bar word), Chats (as a bottom bar word) |
| the phone's tab with tickets of all workspaces, and a ticket kept on top there (owner pick A, ORCH-5923) | Tickets; Pinned, then Today, Yesterday and the days before (owner, ORCH-6217); Pin this ticket, Unpin; New ticket | `ticketPins` (kept on the phone) | Favourites (on the phone), Starred (on the phone), Bookmarks (on the phone) |
| a workspace's pinned pages and dashboard on the phone (on its screen, ORCH-5922) | the page's title; Dashboard | `pins`, `dashboard_url` (relay) | Launcher |
| another workspace | its name (landing-site) | `ws_...` | Peer, Node |
| stop all automation | Pause automation / Paused | `orch pause`, `orch resume` | Stop all, Kill switch, Disable |
| outside item | its tool's name + its own word ("GitHub issue", "Jira issue") | web reference | "Issue" alone |
| the add-on that turns an idea into finished work, step by step (owner D3 B, 26 Nov, ORCH-2284) | Factory (menu, page, Home, Settings) | `orch factory` | Projects |
| a lesson's line for a rule or readme, waiting on the Lessons page | Suggested change (button: Use it) | `orch lessons act use` | Proposal, Draft, Target |
| something a helper learned here | Lesson (list: Lessons) | `orch lessons`, `l_...` | Memory, Tip |
| a tool's way in that a helper needs (owner, ORCH-43) | Login / Connection / Key (caption under each name) | - | Token, Credential |
| the add-on for messages between workspaces and phones (owner, ORCH-2166, RP8 B) | Relay | `orch relay` | Contacts, Phone link |
| a permission between two workspaces on the relay admin page (Who can do what; owner, ORCH-3779) | Link ("Add link", "384 links", "Busiest links"); a shared tool kind stays Connection | `rules` (`/admin/api/rules`) | Connection (for a workspace-to-workspace link) |
| the add-on that shares files by private link (owner, ORCH-2166, RP8 B) | Publish | `orch publish` | Shared, Shared pages, Shared links (as its name; "Share a file" as an action is fine) |
| list of every login, connection and key (Settings, Helper tab; owner, ORCH-43) | What helpers need | - | Logins and keys, Helper access |
| a site's sign-in kept for helpers (ORCH-1845, design) | Keep me signed in / Signed in / Sign-in ended / Forget sign-in | - | Profile, Session, Vault, Cookies, Remember me |
| one script in Personal that reaches one source on the person's own computer (Teams, Mail, a folder; owner, ORCH-605/ORCH-649) | Way in ("Teams: the way in stopped working") | - | Connector, Integration, Plugin |
| a login, connection or key that is fine | Works | - | Working well |
| a login that ends in a few days | Runs out soon · <date> | - | Expires, Ends in |
| a login that stopped working | Needs renewing | - | Expired, Login ended |
| a login whose check never passed here (a helper tool found but never signed in; ORCH-3402, ORCH-3732) | Not signed in yet ("Codex is not signed in yet. Helpers start no new work until you sign in." on every page; button Sign in) | `orch logins` | Stopped working, Needs renewing, Expired, Logged out, Open a terminal |
| a login check that is new or changed and runs only after the person's click (owner, ORCH-4858) | Allow (button); "Not allowed yet"; "waits for you to allow it" | `orch checks approve` | Approve, Approved |
| a connected service that waits for the person's OK on the Skills page (owner, ORCH-6599) | Allow (button, under the whole address or program); "Waits for a person's OK" | `orch mcp ok` | Approve, Approved |
| the person's order of subscriptions stays instead of the one by pace (owner, ORCH-6599) | Keep my order (button); then "Your order stays." with Undo | `orch usage pace off` | - |
| a pull request the merge queue took out of its line, not changed since (owner, ORCH-6599) | Sent back (State), with the reason in "What is going on" | `orch pull-requests queue` | - |
| a connection that does not answer | Cannot be reached | - | Offline, Not answering |
| a connection the helper tool did not test this time (ORCH-3154; never a warning) | Not checked | - | Unknown, Skipped |
| start a new login for a tool | Renew (button) | - | Re-authenticate, Log in again |
| swap a key for a new one | Replace (button) | - | Renew key, Rotate |
| look at a connection or login again | Try again (connection) / Check again (after a renew done by hand) | - | Retry |
| an add-on that was turned on and never ran here (owner, ORCH-4912) | "Usage is not started yet." (its page and Home, with Start Usage) | `last_seen` is null in `orch status` | has stopped (only for one that ran before) |
| no account has room left on the Usage page (owner, ORCH-4912) | "All 3 accounts are full until today 21:53" (two: "Both accounts are full until ..."), "Helpers wait and go on by themselves when anna starts again. Nothing to do.", Add an API key | box `all-full` | Every account is at or near its limit (on the page) |
| a full account whose work another one took over (owner, ORCH-4912) | in the top line only: "anna is full until today 22:19 and comes back by itself" | `status.full` | a warning box |
| Home warning when several stopped | <n> things stopped working · See what to fix | - | <n> problems |
| the place a key is typed in | Key entry | - | Safe key entry, Vault |
| the percent of a subscription's 5 hours, week or model week at which it takes no new helper (owner, ORCH-4914); set in one place, Change rules on the Usage page | Stop ("Stops at 90%", "90% (default)", "No stop", "Stop reached until <time>", "Full until <time>" when all of it is used) | `orch usage limit <account> 90%`, `orch usage stops` | Limit, Switches at, At its stop, Its own limit (for a subscription) |
| the most dollars an API credit or helper tool may spend | Limit ("Limit $100 a month", "No limit") | `orch usage limit <account> '$100'` | Stop |
| private network | private network (VPN) | - | NetBird (any product name) |
| the card for a ticket's result to look at (owner, 26 Nov, ORCH-2178) | Test results | `test_results` | Check result |
| how many helpers work before orch starts no more by itself; a person's own Start still goes (owner pick A, ORCH-4530; one name on Settings and Queue, ORCH-5017) | Helpers working at once (Settings > Limits, Tickets > Queue) | `workspace.auto_max` | Helpers at once (it named this number on Queue and the hard limit on Settings) |
| the hard limit for every start, a person's own too (ORCH-16, ORCH-5017) | Never more than (Settings > Limits, Queue > More settings); in a sentence "the helper limit" | `workspace.live_max` | Helpers at once |
| orch starts To do tickets on its own (ORCH-5017) | Start tickets by themselves (Settings > Limits, Tickets > Queue) | `workflow.dispatcher` | Start waiting tickets by budget |
| a helper writes title, description and first steps when a ticket is saved without starting it (ORCH-741, ORCH-5017) | Prepare new tickets when I save (Settings > Limits, Queue > More settings); its cap: Tickets prepared per day | `workflow.prepare_on_save`, `workflow.prepare_daily_limit` | Prepare tickets when I save, Prepare new tickets right away |
| how much of the week's budget orch uses before it starts no new ticket by itself (ORCH-4520, ORCH-5017) | Use of the weekly budget ("up to 80 %"; Settings > Limits, Queue > More settings) | `workflow.budget_cap_percent` | Budget cap, Budget for this workspace |
| the card for a finished ticket no check ran on (owner, 22 Dec, ORCH-4896) | Result; asks "You decide: Is <ticket> done?"; "All N steps are done, each with evidence." ("tested" only when a check ran) | `result` | Document (for a finished ticket) |
| the card with ideas to sort (owner, 22 Dec, ORCH-4896) | Ideas | `ideas` (`orch ask --idea`) | Document (for ideas) |
| the click that puts something live on Review (owner, 22 Dec, ORCH-4896) | Put it live (button, the strip after the click, Answered) | `put_live`, stored answer `Merge` | Merge (on a Review card that puts something live) |
| an answered Review card that showed a file or a picture (owner, 22 Dec, ORCH-4896) | Kept exactly as you saw it. (nothing on a plain question) | `shown` | - |
| Backup's daily copy that only the person can open, in a folder they choose (owner, ORCH-4876) | Encrypted copy | `orch sync copy` | - |
| what opens the encrypted copy; the person writes it down (owner, ORCH-4876) | Recovery code | `orch sync copy code` | - |

Rules
- Words are the same in sentences: "Needs you (2)", "Answered Yes · Marco · phone", "Evidence on this task".
- The agent's own text (what it writes in a ticket) is not rewritten. Only words that orch itself puts on screen follow the table.
- Add a word here first, then in the UI; the test list is in `brand/tests/test_wording.py`.
- A plain word in the last column is banned on every dashboard page (`e2e/dash_page_health.cjs`), also when the row
  is about the phone. To ban it in one place only, add a note in brackets: `Merge (on a Review card)`. A new plain
  word also goes into `PAGE_WIDE` in `brand/tests/test_wording.py`.
