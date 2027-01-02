# Browser add-on contract (`orch browse`)

First step of the browser add-on (ORCH-1492; plan ORCH-1112, owner pick A on ORCH-1158, wall note ORCH-1156).
A helper reads public web pages in a private browser for its ticket. orch's broker owns the browser and a network
filter sits in front of it; the helper only gets a fixed set of commands. Off and invisible until
`orch addon add browse`; orch then downloads the browser itself (manifest `setup`, again after every update).
In a helper's shell that step only says how a person does it: `orch browse setup`.

What it guards against: a page tricking the helper into reaching this computer, the local network, cloud metadata
or a site the person did not allow (with "All sites" on, every public site is allowed), and any send (form, beacon, POST) in this first step. What it does not guard
against: a helper that breaks out with its own shell (same as today; said plainly in the wall note).

## Manifest (`workspace-addons/browse/src/orch_browse/orch-addon.toml`)
`name = "browse"`, `recommended = false`, no `needs`, no `background`, no dashboard entry yet (the Browser page and
the live view come with ORCH-1493/1494), `gitignore = [".orch/addons/browse/"]`. Two pinned dependencies: `websockets==15.0.1` (the door) and
`playwright==1.64.1` (its own Chromium build; an update is its own pull request with the wall tests).

## Commands (exit 0 ok, 2 refused with a plain line)
The ticket comes from `ORCH_TICKET` inside a helper run, else `--ticket <id>`.

| Command | Does |
|---|---|
| `open <address>` | starts the ticket's broker and browser when none runs (refused when the site list is empty), opens the page, prints the page walk |
| `go <address>` | opens another page (http/https only, name only, port 80/443, on the site list) |
| `look` | page title and address, then the page text with numbered elements between `--- page content <nonce> ---` lines |
| `read` | the page's plain text between the same markers |
| `click <n>`, `type <n> <text>`, `press <key>`, `back` | act on the page; `type` refuses password and file fields |
| `shot` | saves a PNG under `.orch/addons/browse/shots/<ticket>/` and prints its path |
| `status` | open or not, the page; after an end the reason; the names behind the last "Not loaded" line (page content, up to 50, each shortened) |
| `close` | closes the browser; the temporary profile folder is deleted |
| `sites [list\|add\|remove] [<ticket>] <site>...` | the ticket's site list, with `--workspace` in place of the ticket the list for every ticket; `add`/`remove` refused inside a helper (a person runs it); local names and addresses refused. `"*"` alone is the switch "All sites" (below), `*.example.com` is example.com |
| `ask-site <site>\|"*" "<why>"` | the helper's one card for a site that does not open (below) |
| `setup` | a person downloads the pinned browser (`playwright install chromium-headless-shell`); in a helper's shell it asks for a yes typed at a terminal, without one it names the own terminal. `--check` only says whether it is downloaded (the add-on's self-check after an update) |

Every answer after a page step adds, once each: what the broker stopped (a send, a WebSocket, a download, a file
request, a page message it closed, a new tab) and one summary line "Not loaded: the network filter stopped N
site(s) the page asked for (their names: orch browse status; ...)". The names are the details: `status` shows them,
never orch's own line (the page chose them, ORCH-3854/ORCH-3873).

## Files (`.orch/addons/browse/`, gitignored)
- `sites/<ticket>.json`: `{"sites": ["example.com", ...]}`. A site entry covers the name and its subdomains. Missing =
  empty (nothing opens); unreadable = nothing opens. `sites/_workspace.json` is the list for every ticket. Both may hold
  `"all": true` ("All sites" is on) and `"all_at"` (when that last changed, UTC); any other value of `all` = unreadable.
- `sites/asked/<ticket>.json`: the ids of the ticket's `browse:sites` cards that were acted on.
- `run/<ticket>/` (0700): `channel.json` (0600: socket or pipe address and the run's random key), `state.json`
  (`{"pid", "state": "ready"|"ended", "why"}`), `net.jsonl` (one line per connection: `t`, `host`, `port`,
  `verdict`, `why`; never paths or bodies), `broker.log`, `profile.path`.
- `shots/<ticket>/page-<time>-<n>.png`.

## All sites (ORCH-6376; owner, ORCH-4531: "right now full access")
- One switch, for every ticket (the Browser page, `sites --workspace add "*"`) or for one ticket (`sites add <ticket> "*"`). On:
  any site opens and the list is kept and rests. Off: the list counts again, from the next request, and an open
  connection ends with the next data on it, in either direction.
- What it does not change: the browser only reads (no sign-in, nothing sent; ORCH-4535 is that part). A web address
  can itself carry words to a site, on a listed site as well: with every site open, that is any site. While a person drives,
  "Forms may go to" still takes a site of the list only. Ports 80 and 443 only.
- What stays shut whatever the switch says: this computer and orch's own services on it, the local network, cloud metadata
  addresses, and every name one of whose answers points there (the check after the one lookup). The owner allowed the
  local network for the real browser (ORCH-4531 q3); this browser keeps it closed, because it opens names a page chose and the
  check of the address is what keeps such a page away from this computer. Not covered: the public address of the router the
  computer sits behind, which orch does not know.
- Only a person turns it on, by the rules of adding a site: never a helper's session, a page, an add-on page or another
  workspace's helper; with a people list only the owner. Beyond adding a site, the command must name a person or run at a
  terminal (a script orch does not know is refused). One line in the rules log (area `web`) per change.
- `ask-site`: one question on the ticket (kind `browse:sites`, `contracts/addons/question-kinds.md`): `Allow <site>` (this ticket's
  list), `Allow all sites` (every ticket), `No`. The ticket's next `orch browse` command acts on the answer, once per
  question, and only on a person's own answer given on this computer to exactly the card orch words; never when the switch
  changed after the answer, nor when the answer is more than 7 days old. One open card per ticket; a No is not asked again.
- Versions: one from before the switch reads `sites` only, so there the list counts, and a list it saves has no switch. A
  browser still running from before an update keeps to the list; `open` and `go` say to close it (`state.json` `all_sites`).

## The broker
- One per ticket, a separate process (`python -m orch_browse.broker <root> <ticket>`). Channel: Unix socket in the
  0700 run folder (a short path in the temp folder when the path is too long), Windows a named pipe; the caller proves
  the run's key (HMAC challenge); JSON messages only. No eval, no pass-through to the browser.
- Browser: Playwright `launch()` + `new_context()`, headless, over a pipe (no debugging port), Playwright's temporary
  profile inside the broker's own temp folder, deleted on close and at the next start after a kill. Never
  `--user-data-dir` of a real profile, never a debugging port, never an extension (refused in `launch_args`).
  Keychain-safe options always on.
- Read only: requests other than GET/HEAD/OPTIONS are stopped before they leave; WebSockets never connect; downloads
  are off; file pickers and dialogs are refused or closed; service workers are blocked.
- Ends after 15 minutes without a command, when the filter stops answering, when the browser goes away, or on
  `close`.

## The network filter (`proxy.py`, `netcheck.py`, `localnets.py`)
- A proxy on 127.0.0.1 at a random port with a random user and password per run; Chromium uses it for everything,
  `<-loopback>` keeps localhost on the proxy, `--host-resolver-rules=MAP * ~NOTFOUND` stops the browser's own name
  lookups, QUIC is off, WebRTC may only use the proxy, background traffic is off.
- Per connection: port 80/443 only; local and metadata names refused by name; addresses refused (sites open by name);
  the name must be on the site list, unless "All sites" is on; then one lookup whose every answer must be outside loopback, private, link-local,
  carrier NAT, unique local, multicast, reserved, benchmark, the same inside IPv4-mapped/compatible, 6to4, Teredo
  and NAT64 (well-known and the network's own prefix from `ipv4only.arpa`), and outside every network this computer
  is on. It connects to exactly the checked address.
- Test-only exemption `ORCH_BROWSE_TEST_MAP` (name=127.0.0.1:port) is read only with `ORCH_HOME_STRICT=1`.

## Tests
- Unit: `tests/test_netcheck.py`, `tests/test_proxy.py`, `tests/test_cli.py`, `tests/test_all_sites.py` (the switch, who may turn
  it on, the card). The leak runs below run with the list and with "All sites" on.
- Leak run with the real browser against a hostile test world (`tests/world.py`, `tests/test_wall_local.py`):
  canaries on 127.0.0.1 and ::1, an attacker site off the list, a page that tries fetch, images, frames, WebSockets,
  forms, beacons, redirects, prefetch, workers, WebRTC and tricky address spellings: zero hits. Runs on Linux, macOS
  and Windows wherever the pinned browser is downloaded (`PLAYWRIGHT_BROWSERS_PATH`).
- Linux test world with network namespaces, no test-only name map (`wall/linux-world.sh`, `wall/servers.py`,
  `tests/test_wall_linux.py`, CI workflow `browse-wall`; run `sudo -E bash wall/linux-world.sh` in
  `workspace-addons/browse` after `uv sync` and the browser download). "This computer" is a namespace with canaries
  on 127.0.0.1, ::1, 10.0.0.5, 192.168.1.5, 169.254.169.254 and fd00::5 (TCP 80/443, UDP 3478); site.test
  (203.0.113.10) and the attacker evil.test (203.0.113.66) sit behind a router in a second one. Names come from a
  hosts file mounted for the test only (local.test, meta.test, lan.test, both.test with a public and a loopback
  answer, mapped6.test are on the site list, so only the address rules stop them); the real /etc/hosts is never
  written. A packet capture is the independent record. Leak run: the browser has a route everywhere and only its
  proxy setting holds it back (nftables only watches). Hard run: nftables lets the browser's cgroup send only TCP
  to 127.0.0.1 in the filter's port range (the test checks the filter is the only listener there) and drops the
  rest, UDP included; a probe from that cgroup proves the rule drops. Fail-closed: a damaged site list opens
  nothing; a killed broker takes the browser with it and the next `open` deletes its temp folder. The browser is
  started through the test-only `ORCH_BROWSE_TEST_BROWSER` wrapper, read only with `ORCH_HOME_STRICT=1`.

## Live view (ORCH-1493, watch only)
- Channel commands besides the helper's: `watch` (keeps the connection; the broker sends JSON messages `hello
  {generation, ticket}`, `tabs {tabs: [{title, url, current}]}`, `frame {jpeg (base64), w, h, at}`, `clear`,
  `event {text, site_text?}`, `beat`, `end {why}`), `stop <generation>` (ends that browser only; another generation
  answers "That browser has already ended."), `close`. `stop`/`close` never wait for a seat or a running command;
  at most 8 watchers, 16 other connections.
- Pictures: CDP screencast of the helper's current page (the newest tab) over Playwright's own pipe session, JPEG
  q60, at most 1280x800; a still first; acked at once; each watcher gets only the newest picture; a picture of a page
  nobody streams any more is dropped. Pictures stay in memory only. Watching never counts as helper activity and
  changes nothing in the browser (page messages, file requests and downloads are handled as in the first step).
- `state.json` carries `generation` while the broker is ready.
- Dashboard (`workspace-addons/dashboard`, `browseview.py`): `GET /api/browse/stream?ticket=<id>` (server-sent events,
  the messages above, `end` with `final`), `GET /api/browse/state?ticket=<id>` (`{open, generation?, why?}`), both behind
  the same-origin check and the sign-in (checked again on every message); `POST /api/browse/stop {ticket, generation}`
  behind the action fence and the person's session. A page that stops reading is dropped after 20 s. No add-on frame
  reaches these routes. A signed-in person sees every ticket's browser, as with terminals.
- Kit: `UI.browserView` (`workspace/src/orch_ui/static/browser.js`), gallery "The helper's browser, live"; dashboard page
  `#browser/<ticket>` (`pages/livebrowse.js`).

## Places (ORCH-1494, watch only)
- `GET /api/browse/list` (dashboard, same checks as `/api/browse/state`: same origin, sign-in, no add-on frame):
  `{on, browsers: [{ticket, title, open, generation?, started?, ended?, why?}]}`, open ones first, then the ones that ended in
  the last 24 hours (time = when `state.json` was written), at most 60. `on` is false unless the add-on is installed
  and turned on in this workspace. A `ready` state whose broker process is gone counts as not open. Folders that are
  links or not ticket ids are skipped; no key, address or picture is in it.
- The manifest's `[dashboard]` has `panel = "browser"`: the dashboard draws the Browser page itself (every helper's
  browser: "Live now" with a small live preview each, "Ended today" as links); `orch browse view --json` answers an
  empty view.
- The small live preview (`UI.browserPeek`) is the one way into the live view: on the ticket (above the steps), in the
  Focus pane (under the conversation), in the ticket chat (above the message box) and on the Browser page. A click
  opens the live view in the ticket next to the steps (`#ticket/<id>?browser=open`), with Stop and Hide. An ended
  browser is one quiet line with its time; none shows nothing. Phone: the real picture scaled to the width, pinch to
  zoom.

## Take over and give back (ORCH-1495, desktop first)
- The lock (`takeover.py`, `Control`): `helper` (default) / `finishing` / `person` / `paused`, with an owner `epoch`
  bumped on every change. Take over waits for the helper's running step to end and the page to settle
  (`finishing`); the holder's Cancel ("Stop its step now") stops the step and reloads the page. `person`: only the
  page that took over sends input. A lost page (its watch closed: the page closed or reloaded, its sign-in ended),
  a lease that ran out (5 min, renewed every 20 s by the holder's page) pause; a take-over that never got control
  is dropped. `paused` never resumes the helper by itself: only Give back (any watching page) or Stop.
- `Control` also keeps the rest of the take-over state (ORCH-3873): held keys and buttons, the input rate, the
  hold's form sends and stopped sends, the GET form sends to let through or stop, the last web address, the helper
  commands waiting and the Cancel in progress. The broker keeps none of it; it only acts on it.
- The helper meanwhile: every command that arrived before a change waits (not counted as a hung step or as idle,
  at most 30 min) and comes back "The browser changed while a person used it; look again." (never replayed); a
  cancelled step comes back saying so. The helper reads nothing while a person drives, and what the browser
  stopped then is not queued for it. Its next answer after a give back starts with "A person used the browser from
  HH:MM to HH:MM; nothing typed was kept by orch."
- `orch browse ask-person "<why>"`: the helper asks for a person (`state.json` `control.asking`, the dashboard shows
  "Waiting for you"). Asking is not control. It returns after the give back, or "Nobody took over." after 30 min.
- Channel commands from the dashboard: `watch person` (the broker mints a page id for that watch and says it only in
  its `hello {page}`; a page id a caller names is never accepted), `take <generation> <page> <epoch> take|renew|cancel`,
  `give <generation> <page> <epoch>`, `input <generation> <page> <epoch> {w, h, events}`, `who`. Answers are JSON
  `{state, epoch, mine, since?, asking?, sent?, dropped?, text?}` or a plain refusal. They never wait behind the
  helper (own seats, 8). `orch browse` (the helper's CLI) has none of them. Every watcher gets `control {state,
  epoch, mine, since?, asking?}` on every change. `state.json` carries `control {state, asking?}`, never page ids.
- Input events (picture pixels of the current picture `w` x `h`; the broker refuses a batch for another size or
  before the first picture): `move/down/up/wheel {x, y, button?, count?, dx?, dy?, mod?}`, `key {type: down|up,
  key, mod?}` (Enter, Tab, Backspace, Delete, Escape, arrows, Home, End, PageUp, PageDown; Ctrl/Cmd + A, Z, Y as
  editing commands), `text`/`paste {text}` (Input.insertText; at most 2000 characters a batch, control characters
  dropped). At most 40 events a batch; outside the picture, odd fields, non-finite numbers: refused, never clamped.
  60 events a second (bursts of 60); too fast = dropped, letting go always passes. The epoch, the holder and the page
  are checked again right before each event goes in; a change drops the rest of the batch. CDP `Input.*` on the
  current page's own session. Held keys and buttons are let go on give back, pause and lease end.
- Give back: held keys and buttons are let go, then pages are closed until only one fresh page is left: EVERY page
  that existed or opened during the person's session (also one that opens during the give back) goes, so no history,
  no opener chain and nothing they typed on a page survives. The fresh page opens at the ORIGIN the person last had
  (`scheme://host/`, never a path: an app route can carry typed text); the give-back answer names only the host.
  Cookies and site storage (localStorage and the like) are NOT cleared: sites keep their sign-in there, and what a site
  shows of the person's own activity (a recent-searches list) is the same kind of thing as the sign-in staying. Said
  plainly on the card and in the answer: "The helper can see what the site itself shows after you give back (for
  example your sign-in or recent searches); orch kept nothing you typed." What the browser stopped on the person's
  pages is not passed to the helper.
- While a person is in control a GET form send (and a page script going to an address with a query) is stopped
  before it leaves (CDP `Page.frameRequestedNavigation`, reasons `formSubmissionGet` and `scriptInitiated`); the
  person sees "Stopped a form on <site>…" and is taken back to the form. The helper reads nothing meanwhile.
- Sends: one rule in the broker, `Broker._may_send` (requests and WebSockets). Owner pick A (ORCH-1495 q1): while
  a person drives, the page in control may tick ONE site of the ticket's list ("Forms may go to", none first); then
  sends (form posts, and GET forms with words in the address) to that site or a part of it (www.<site>) go through,
  checked when the request leaves (never earlier): the person must still drive, the site still be ticked and listed, and the send must start on the page they drive from a document of that site (a background tab or another site's page cannot use it). A 307/308 answer to a send is never passed on (the broker fetches the answer itself without following redirects, through the same filter); 301/302/303 become a plain read. Everything else stays stopped; WebSockets always. The ticked site
  is cleared by every change of owner (give back, paused, Stop, another page taking over), never inherited. Each
  hold writes on the ticket, by host only (`orch log <ticket> "<text>" --by agent:browse`): "A person allowed forms
  to <site>…", the first send ("A person sent a form to <site>…", the ticked name, never the host the page used), and the counts of more than one
  when the hold ends. Only the page in control hears the site list (`sites` in its `control` message).
- Typed text is never logged: the dashboard keeps no request line for `/api/browse/input`, input errors are never
  echoed, `net.jsonl` keeps hosts only. A test types a secret marker and searches every file of the workspace.
- Limit, said plainly: the dashboard and the helper run as the same user, so a helper that leaves `orch browse` for
  its own shell can read the channel key and could send these commands too (wall note section 2: out of scope,
  same as today's browser control). The minted page ids and the epoch stop stale or guessed input, not such a helper.
- Dashboard: `POST /api/browse/take {ticket, generation, page, epoch, action}`, `/api/browse/give {ticket,
  generation, page, epoch}`, `/api/browse/input {ticket, generation, page, epoch, w, h, events}`, `/api/browse/send {ticket, generation, page,
  epoch, site}` (site: one entry of the list, "" = none): the action fence
  (host, origin, no other site), the person's own session (page secret), never an add-on frame, JSON only, exact
  fields, 1 KB (take, give, send) / 32 KB (input). 200 + the broker's JSON, 409 + its refusal, 404 no browser. The list
  rows carry `control` (finishing, person, paused) and `asking`.

## Locked mode (ORCH-4538)
A person's switch for the workspace: every ticket gets the walled browser of the sections above (site list, read only, a
fresh profile, one browser per ticket) and the real browser below does not run. Off by default. It changes nothing where
the real browser does not exist: the walled one answers there anyway.

- **The switch**: `<orch home>/browse/<workspace id>/locked.json` `{"locked": true}`, next to the logins and never in the
  workspace, so a changed or copied workspace file does not unlock. No file = off; a file that cannot be read = on.
- **Who**: only a person (`tickets.require_human`): `orch browse locked on|off`, or the switch on the Browser page (`POST
  /api/browse/locked {on}`: the action fence, the owner's own session, no add-on page; it runs that command). Each change is one
  line in the rules log. `orch browse locked [--json]` says `{"locked", "changes"}` (changes: this computer has the real browser).
- **On** writes the switch, asks the real browser to close, ends every key and answers when its process has ended; when that
  takes longer than 40 s it says so (exit 2) and stays on. `use.on` sends `orch browse` to the walled broker. `real start` and
  `real attach` refuse; `real serve` ends at once with exit 0 (no restart by Services); a serving process that finds the switch on
  ends within a second. The helpers' `orch-browser` server answers without a tool and says to use `orch browse`.
- **Off**: the real browser starts at the next use, with every login. A ticket's walled browser still open ends by itself.
- `GET /api/browse/sites` has `locked`: true, false, or null where there is no switch.
- **With "All sites" on** (ORCH-6376) a locked browser opens any site, still only to read. The page shows that switch where the
  list counts for helpers, and wherever it is on, so it can always be turned off.
- **Kept logins** (ORCH-4537) stay listed. Forgetting one site needs the real browser, so that is refused; forgetting all deletes
  the closed browser's folder and starts nothing. `GET /api/browse/signins` has `locked` too.
- **Limits, said plainly**: it covers orch's own browser, not other web tools a helper may have. A helper that leaves orch's commands
  for its own shell can change the file or read the profile, as it can the site list (R5.3). Moving the browser into a container
  (concept ORCH-4531, option C) would close that.
- **Tests**: `test_locked.py`; the walled browser's tests run with the switch on (`tests/conftest.py`).

## The real browser (ORCH-4534, concept ORCH-4531 option A; Windows since ORCH-7006)
One headed Chromium per workspace that keeps its logins; helpers attach to it at the same time. Everything above
(one walled browser per ticket) is what `orch browse` uses in locked mode.

- **Commands** (plumbing for the parts that attach, not in the usage text): `orch browse real start | stop | status
  [--json]`; `attach [--ticket T] [--run NAME] [--json]` prints `{"endpoint", "ws", "ticket"}` with a new key (starts what
  is needed; inside a helper only for its own ticket); `detach [--ticket T] [--run NAME]` ends the keys; `serve` is the
  process itself.
- **Each kept sign-in** (`signins.py`, ORCH-4537): `orch browse signins [list | forget <site> | forget --all] [--json]`
  (`{"sites": [...]}`; forget is refused inside a helper run). A site (a whole site: subdomains included) is listed when
  a page of it was opened here (`visited.json`: origins, never paths) and the browser keeps an HttpOnly cookie of it.
  Running: cookies over the door; closed: read from a copy of the cookie file, values never read. Forget closes the
  site's pages, deletes its cookies (also partitioned ones) and clears its origins' storage through the browser,
  starting it if needed. Forget all closes the browser and deletes `profile/` and `visited.json`. The socket below
  takes `{"do": "signins"}`, `{"do": "forget", "site"}`, `{"do": "forget-all"}` and answers `{"ok", "sites" | "why"}`.
  Dashboard, owner only: `GET /api/browse/signins` (`{on, shared, sites?}`), `POST /api/browse/signins {site, all}`;
  `screen.first` in `/api/browse/list` says nothing is signed in yet.
- **Files**: `<orch home>/browse/<workspace id>/` (0700, never in the workspace): `profile/` (every sign-in, as
  sensitive as a password), `visited.json`, `keys.json` (sha256 of each key, ticket, run, last use), `state.json` (`pid, port, state,
  browser: open|closed, screen, view, tickets, control, headless?, why?`), `opened.jsonl` (`{t, ticket, host}` for what a ticket opened, `{t,
  host, port, verdict, why}` for what was blocked; never a path), `browser.log`, `serve.log`, `broker.lock`,
  `b.sock` (the live view, below).
- **The process**: one per folder (file lock). With Services on it is the service `browser` (`closes_itself`: a stop
  reaches this process only; signalling the browser's own processes at the same moment lost its newest logins, 5 of
  5 tries); else a process of its own that ends when nobody has a key. The browser starts on the first attach, starts again
  on the next use after a crash, closes after 30 minutes without a command (never while a person
  controls it, also while their page is away, or while a helper waits for one; never by itself on a Mac, below). The door's port and the keys outlive
  a restart, so a helper's address stays good. Ends when the add-on is turned off.
- **The browser**: the system's Chromium package (never a snap), else Playwright's full Chromium (`orch browse setup`
  downloads it; a Mac and Windows use only that one, never the person's Chrome). Started plainly with a free port orch picks: automation switches, port 0 and a pipe make sites
  refuse it (ORCH-4533). Its own screen: `Xvfb -displayfd`, no network, own access cookie; no Xvfb = headless, and
  `status` says some sites refuse it. Never `--no-sandbox`, never as root, no key or token in its environment.
  Where Linux blocks its sandbox (Ubuntu 23.10+: only programs with an AppArmor profile), it does not start; the reason
  names that and the one-time admin command (`orch.procs`, shared with `orch shot`; `orch doctor workspace` says
  it too). When the browser cannot start, the door still answers `/json/version` and gives the reason (503) on the
  WebSocket: Playwright shows only that one's text (ORCH-6820).
  `--restore-last-session` keeps session cookies; tabs of an earlier run are closed at the start. It is asked to close
  first (`Browser.close`, SIGTERM, only then SIGKILL). A killed process's browser is ended the same way at the next
  start, and only then are the profile's own locks removed.
- **On a Mac** (ORCH-6395; tried on a virtual Mac only): no screen of its own, the window is on the person's screen. Any
  window at start takes the front from the person's program, so it starts with `--no-startup-window` and the door opens
  the first window minimised and in the background, also again when the person closed it. A helper's new tab is a
  background tab; `Page.bringToFront` and `Target.activateTarget` are answered, not done. A tab a page opens by itself
  (`target=_blank`, `window.open`) does bring the browser to the front: tried minimised, open in the background, with
  Cmd-click and a script's click. No idle close: a person uses the window itself, which orch does not see. No live view
  in control: `ask-person` does not wait, it gives the words for an `orch ask`. The dashboard shows the browser
  watch only (ORCH-7003, below). The list of kept logins and forget work as on Linux. Processes are found with `/bin/ps`.
  The keychain-safe start flags mean a Mac does not encrypt the stored logins with a key of its own: the folder's
  0700 is their only protection, as on Linux, also in a backup.
- **On Windows** (ORCH-7006; tried on Windows 11 in a virtual machine): the window is handled as on a Mac (no window at
  start, minimised, no idle close, only the downloaded browser). A minimised window draws and takes input with the two
  settings the live view sends; without them it does neither. A stop there ends a program at once, so orch asks first:
  the browser over its debugging port (`Browser.close`, also one left by a killed process, found with
  `Get-CimInstance Win32_Process`), and its own process with `{"do": "quit"}` on the view's way in before the service
  or process is stopped. A stop from the Services page or a sign-out of Windows can still lose the last half minute of
  cookies. The live view's way in is a named pipe, not a socket: `view.json` in the browser's folder holds its random
  name and a random key per run; both ends prove the key (HMAC challenge) before one byte of the view passes, and each
  end pumps the pipe into a local socket pair, so the protocol above is the same. The folder is the person's by the
  rights of their profile (there is no 0700).
- **The door** (`door.py`, CDP on 127.0.0.1): `http://127.0.0.1:<port>/<key>` (`/json/version`) or
  `ws://127.0.0.1:<port>/devtools/browser/<key>`; no tab list over HTTP; a request with an `Origin` or another `Host` is
  refused. A key sees its ticket's tabs: the ones it opened and the ones a page of theirs opened. Whole-browser commands
  are a fixed list, page commands a list of areas; `Target.*` and `Browser.*` on a page meet the same rules. Refused:
  other tickets' tabs, wiping cookies or site data, more contexts, addresses other than web pages. Answered but not
  done: download folder, window size, closing the browser. At most 12 tabs of tickets; a ticket without a key loses its
  tabs; a key nobody used for 24 hours ends.
- **The network** (`OpenFilter`): every site, this computer and the local network. Refused by address after the one
  lookup: cloud metadata (`netcheck.METADATA`), and on this computer the browser's, the door's and the filter's own port.
- **Its own pages** (ORCH-4536): files (`file:`), settings and the other `chrome:` pages, page source, developer tools and
  the windows that list this computer's folders are off, for a person at the live view too. Set in the browser's own profile
  before every start (`policy.url_blocklist`, `select_file_dialogs.allowed`), never by a policy file: that needs admin
  rights and would change the person's own Chromium. After every start orch tries `file:///` and `chrome://version`; when one
  opens, the live view stays off and helpers go on. A helper sets a file on a page without a window.
- **Helpers** (ORCH-4535): every `orch browse` command goes here (`use.py`): attach for the ticket, one step
  in the run's own tab (its id in `run/<ticket>/tab`), leave; the tab stays. `open go look read click fill type select
  upload download press back shot status close ask-person`, no site list. Uploads never take `.orch/secrets` or the
  browser's own folder. The browser tools: manifest `[mcp_server]`, orch's MCP door starts `orch_browse real mcp` for
  each helper run, which runs the pinned `@playwright/mcp` with the run's door address in its environment. It reads files to
  upload itself (the door sees bytes, no path), so it starts in the ticket's files folder: it uploads only from
  there and from its own pictures. Its tool that runs any code is blocked. A tab in the background
  stops drawing after a few pictures, so the door films it (tiny, its own session) while one is taken.
- **Tabs**: a helper's new tab is always a background tab, never a window. Keys made for an orch run end when that run
  is over and no program of the ticket is connected, so its tabs close; at the 12-tab limit those close first.
- **Downloads**: the door has the browser save them to `incoming/`; a helper's go to its ticket's files (one line on
  the ticket, `downloads.jsonl`), the person's to `downloads/`. A download started inside a frame of another site is not matched to a
  tab yet and lands in `downloads/`. The site picks the name, so one an agent
  reads as its guide (`CLAUDE.md`, `AGENTS.md`) gets `received-` in front.
- **ask-person**: `asks/<ticket>.json` while the command runs; the dashboard shows the usual "needs you" line
  (`screen.asking`), and control opens at that helper's page. It returns after Give back.
- **The live view** (`screen.py`, ORCH-4536): `b.sock` (0600 in the 0700 folder, the caller's user is checked).
  The caller sends one line, `{"mode": "watch", "ticket"}` or `{"mode": "control", "page", "ticket", "who", "move"}`, hears
  `{"ok": true}` or `{"ok": false, "why"}` and then gets the pictures. At most 4 watchers; watching is not use.
- **The pictures and the input** (`screencast.py`; watching ORCH-7003, control ORCH-7004, Linux too since ORCH-7005, the
  same on both): no screen program. The browser films one tab itself (`Page.startScreencast` on the door's private
  connection, with focus emulation and an active lifecycle state, or a minimised window sends nothing) and sends each
  picture as four bytes length and a JPEG (length 0: no page). One that does not read for 20 s is ended.
  - **Watching**: the ticket's tab used last, or, on the Browser page (`"ticket": ""`), any ticket's. Never a tab no
    ticket owns. A watcher that sends anything is ended.
  - **In control**: the view shows only the pages orch opened for the person and the ones those opened; a new one is
    shown at once. A part with the top bit of the length set is JSON: `{tabs: [{id, site, title}], front}` (the site from
    the page's address) and `{pick: {id, options, selected}}`, `{shown: id}` before the first picture of a page (the view
    types into a page only once that is drawn, and a page that came up by itself takes nothing for 700 ms) and
    `{closed: "dialog"}` (a site's alert or confirm is closed, a question with Cancel: it is not in the picture). A page
    without a web address is named as such, without its title. The viewer sends lines of JSON: `{at, w, h, events}`
    (`takeover.check_batch`, picture pixels; dropped when `at` is not the page shown), or one `{t: "tab", id}` or
    `{t: "pick", id, index}`. Every call is checked against the hold right before it goes, and what is held down is let
    go when the view ends. A click on a drop-down list (`select`, not a list box) never reaches it: the browser's own list
    is not in the picture, so the view draws the options and the value is set on the page with `input` and `change` events.
  - Not in the view yet: a file chooser, a passkey prompt and a drop-down list inside a frame of another site (on a Mac the
    browser's window on that computer has them). On a Mac a site that opens a window of its own can bring it to the front
    there.
- **Control** (`hold.py`): one person, on one page, with the lock of the ticket browser's take over (`takeover.Control`): `helper ->
  finishing -> person`, `paused` when the page goes away or says nothing for its lease. `{"do": "state"|"renew"|"give"|"stop",
  "page", "epoch"}` on the same socket; an old epoch changes nothing. Taking it gives a helper's command under way 10 s, then
  closes every helper's connection (1013); a helper that connects waits 25 s, then gets 503 with the reason. The person gets
  the address in front in a window of their own; helpers' tabs stay as they were underneath, without a way in, and what a
  helper's page opens meanwhile is closed. Give back closes the person's pages; every sign-in stays. Nobody is let back in by
  a page that went away: helpers wait until Give back or Stop.
- **Who controlled when**: one line on the ticket the view was opened from and on every ticket whose helper waited, "<who>
  controlled the browser from 10:02 to 10:09."; control moved to another page of the person writes one line each. Never what
  was typed, nor where.
- **Through the dashboard** (`screenview.py`; the owner only, no add-on page): `POST /api/browse/screen/pass {mode, ticket,
  move}` gives a pass for one view: 30 s, once, for this sign-in, and the mode is kept by the server. `GET
  /api/browse/screen/stream` spends it (header `X-Orch-Pass`, never in an address) and sends parts: one byte kind (2 one JPEG, 3 the JSON about the pages, 1 JSON: `hello
  {stream, mode}`, `control`, `beat`, `end {why}`), four bytes length, the part. `POST .../input {stream, n, data}` carries what the view in control sends,
  in order (a gap ends the view), `POST .../act {stream, action: give|stop, epoch}` the buttons. A sign-out ends that
  sign-in's views within seconds, also while control is still on its way; other devices keep theirs. Every 5 s the owner's right is read again. `GET /api/browse/list` has `screen: {tickets, control}` for the owner.
- **Limits, said plainly**: the view shows the web page without the browser's frame (no address bar); a program of the same user can read the profile, and any program on this computer,
  another account's too, can search for the private port and drive the browser: use it on a computer you do not share. Tickets share
  logins, so one logging out logs out all; a page's own script, or a cookie set as already expired, can still remove a login. A popup's first moments are not seen by its helper. A computer that reaches the web only through a company proxy is not supported yet.
- **Tests**: `test_door.py` (the rules, against a stand-in browser), `test_open_filter.py`, `test_screen.py` (the socket and the closed
  pages, also against the real browser), `test_hold.py` (control), the dashboard's `test_screenview.py` and click-through
  `n-browser-screen`, `test_real_browser.py` (two
  Playwright clients at once, logins over a close, a crash and a killed process, idle close, nothing left running;
  skipped without Linux, Xvfb, a full Chromium and its sandbox; `test_screencast.py` the pictures and the input, the workspace's
  `test_sandbox_macos.py` that a limited helper cannot reach the socket; `test_mac_browser.py` covers the Mac
  rules without a browser).
