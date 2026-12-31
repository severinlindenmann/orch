# Dashboard

One page on your own computer with all your tickets and what needs you. It is optional and read from the same files as the `orch` command.

![Home](images/dashboard-home.png)

```sh
$ orch addon add dashboard --yes
$ orch start
$ orch status
$ orch stop
```

`orch status` says whether the dashboard runs and names `orch login`, which opens it signed in. The address
(usually `http://127.0.0.1:8420`) and the process number are in `orch status --json`.

**Never stuck** (ORCH-6428): the page does not wait for its slowest part. Each part has a time limit; a part that takes
longer shows what it said last, and the top bar says "Still loading: <part>". Right after a restart, an update or a
change of the add-ons the page shows the copy of before at once with "Loading new changes", then the new one by itself.
A part or an answer that took more than 10 seconds is named in Health on Home for 15 minutes; `orch dashboard health`
says the same in the terminal.

**Several workspaces on one computer:** the first one gets port 8420, every other one a port of its own that stays the
same across restarts. To choose it yourself (for an SSH tunnel or a bookmark), run `orch dashboard start --port 8501`
in that workspace: it is saved as `port` in the `[dashboard]` table of `.orch/config.toml` and used on every start. A
port that is taken gives an error, never another port. `--port auto` forgets it.

**Sign in** (ORCH-3032, the one way every skill and page says it): `orch login --status` prints how this
workspace lets people sign in, one line per way in, each with the one thing the person does.

- **This computer:** run `orch login` in your own terminal, or click Open dashboard in the orch menu. It starts the
  dashboard when it is not running and opens it already signed in. A helper cannot do this for you: orch refuses a
  sign-in from a helper and prints this line instead.
- **Network address** (a team workspace, a headless server, a proxy in front): on a page that is signed in, open
  Settings > Sign-in > Create sign-in link. It makes a one-time link (10 minutes, once) with a QR code; open it on the
  other device. Every action then works there exactly as on the computer orch runs on.

Every browser that signs in gets its own session. It lasts 30 days from its last use and renews on every use, so a
weekly user is never asked again; after 180 days it asks once more. Restarts and updates keep it. Settings > Sign-in
lists the signed-in devices (device, way in, last use, until when) with Sign out per device and Sign out everywhere.

**Without a proxy:** `orch dashboard remote on --port 8791 --name <this computer's name>` lets the dashboard answer
other computers itself (off by default). It listens on this computer's private network address only, never on all
addresses by default; `--listen <address>` picks another, `--listen 0.0.0.0` (all, also the local network) only when
typed. Behind a gateway on the same computer: `orch dashboard remote on --port 8791 --listen 127.0.0.1 --url
https://<gateway address>`; every printed and sent link then names the gateway. A `listen = "0.0.0.0"` that an older
orch saved as its default (no `listen_all`) now listens on the private network address and on 127.0.0.1 at the same
port, never the local network; the start and `orch dashboard remote status` say so and name the command that sets it
yourself. Restart it
(`orch stop`, `orch start`). An address that cannot be opened (another program has the port, the private network is
off) never stops the dashboard: the start and restart, `orch dashboard remote status` and `orch doctor` name the
address and port, the program that holds it when this user can see it, and what to do. A change of how it listens is
an update note (`workspace/src/orch/update_notes.json`): `orch update` shows it with the command that keeps the old
way, before and after the update. `orch login --status` then names `http://<name>:8791` (or the gateway). Before the sign-in, another
computer gets only the empty page: no tickets, no actions, whatever address it uses. `orch dashboard remote off` turns
it off again.

**Sign in with password and code** (ORCH-3035, Login 2): on the dashboard's **https** address (a TLS proxy in
front; plain http from another computer is refused with one line), people sign in with their name, a password and
the 6-digit code of an authenticator app. Then the device stays signed in like any other (30 days from its last use).

- **The first person:** run `orch login --setup` in your own terminal. It prints a setup link (once, 10 minutes, only
  while nobody is set up). Open it on the device: name, password (at least 12 characters), scan the QR code with an
  authenticator app, type its code, save the ten recovery codes. That person is the owner and manages people.
- **More people:** Settings > Sign-in > Password sign-in > Invite someone (a person who manages people; once, 24
  hours). The invite fixes the name: the invited person signs in under it and cannot change it (never the owner's
  name). Reset makes a new setup link for someone who lost their phone and codes (they are signed out everywhere);
  only the owner resets the owner or another person who manages people. The reset link goes to whoever made it, so
  hand it on in person: whoever opens it picks the new password (each reset is in the sign-in log). Remove takes
  their sign-in away. A password sign-in is always that person.
- **Lost the phone:** "Lost your authenticator?" takes one recovery code (each works once); the page then asks for a
  new authenticator at once (new recovery codes, other devices signed out). Settings has New authenticator and New
  recovery codes too.
- A change (invite, reset, remove, new codes or authenticator) needs a sign-in from the last 10 minutes or a fresh
  code. 5 wrong tries for a name lock it for 15 minutes (also when the tries come at the same moment). There is no lock per address: behind a proxy every visitor has the same one.
- Stored in the key folder: `signin-people.json` (scrypt password hashes, the authenticator secrets encrypted with
  `signin.key`, recovery code hashes, a short activity list) and nothing in the clear. No password, code or link is
  ever logged.

Once someone is set up, a browser that is not signed in sees this door.

**Sign in through the relay** (ORCH-3033, Login 3): when this workspace is connected to a relay, the people can be
kept on the relay instead. Each person signs in on the relay's own page (name, password, authenticator code) and
comes back to the dashboard signed in as themselves.

- **Turn it on:** `orch relay signin on` in your own terminal (`off` turns it off and those people are signed out,
  `status` says how it is). Off by default. While it is on, the login screen shows only "Sign in with <relay>": no
  password door (every password sign-in and setup step is closed, and password sessions end when you turn it on),
  and when the relay cannot be reached the screen says so in one line instead of offering another door.
- **What your relay admin sets** on the relay admin page: the **People** (name, which workspaces, owner or member)
  and this workspace's **Dashboard addresses** (on the **Workspaces** tab: choose the workspace; each https address
  people open, with its port, one per line; this computer's own address always works). The relay does not send people
  back to an address that is not in the list.
- Like the password door, it works only over https, or on this computer's own address. A sign-in lasts 30 days from
  its last use (at most 180) and shows in Settings > Sign-in as "Signed in with <relay>".
- On use, the dashboard asks the relay about the person at most every 10 minutes: a person removed on the relay, or
  their right taken away, or reset by the admin (Reset), is signed out. While the relay cannot be reached, a sign-in keeps working for at most 24
  hours after its last good check.
- A relay name this workspace cannot show as it is (spaces at the ends, characters other than letters, digits and
  `_ . @ -`) is refused: the relay admin renames the person.
- A relay name that is already a password person here, or one of the owner's names at this computer, can sign in
  only with the relay right owner.
- The relay's sign-in key is pinned on the first sign-in (in the key folder, `relay-signin.json`); another key is
  refused until you connect the relay again (`orch relay connect`). Connecting turns Sign in with the relay off and
  ends those people's sessions; you turn it on again with `orch relay signin on`. Started sign-in attempts (10 minutes, at most 100) are in
  `relay-signin-flows.json`; nothing secret of them is logged.

**A browser with no other door** (no password sign-in, no relay sign-in here) shows "Sign in" with both cases, the
owner first: run `orch login` in the workspace folder; or, when someone sent you the address, ask that person for a
sign-in link (from Settings > Sign-in, works once). `orch start` and `orch status` name `orch login` beside this
workspace's dashboard address; `orch login --status` says how people sign in here.

**What a person who is not the owner can do** (ORCH-4980, owner 22 Dec 2026): a person who signs in under their own
name (password or relay) works on tickets; the owner runs the computer.
- **They can:** make, change and finish tickets, answer questions and cards, add files, start, stop and write to a
  ticket's helper, merge a finished pull request, use Chat (also with phones and connected workspaces), the Inbox and
  Spaces, and see and sign out their own devices.
- **Only the owner can:** run a command (a "!" line, a run card, the plain terminal, typing into a helper's screen or
  allowing what it asks there, using or taking over a browser), and change helpers, add-ons, the relay, publish and shared links, logins and keys,
  updates and every setting.
- The page greys what they may not do, and the server refuses it with "Only the owner can …". The owner is the person
  with the sign-in link, or the owner on their own password or relay sign-in; the people list, the Web app switch and
  an add-on from a link need the sign-in link. An add-on made in this workspace does not: the owner turns it on with
  any sign-in of theirs (ORCH-5304).
- One rule, not a table of rights: `EVERYONE_OPS` in `orch_dashboard/actions.py` lists what everyone may do; an action
  that is not on it is the owner's.

Retired in Login 4 (ORCH-3034; never suggest them): the login token (`orch dashboard token`) and the "Who is using
orch?" profile picker, the printed link of `orch start --print-launch-url` or `orch dashboard open --print`, and the
standing bookmark of `orch dashboard remote link` (`/go/` addresses). The old commands say how to sign in now. An
old bookmark opens the sign-in page with a note that it no longer works; its secret is removed when the dashboard
starts. A browser that logged in with a token before the update stays signed in as the profile it picked until its
token ends (at most 30 days; Sign out in Settings > Sign-in ends it sooner), then signs in a current way; the
tokens file is removed once no such browser is left.

- **Home:** what is blocked first ("Blocked now": a sign-in or tool that stopped, a helper that could not start, a
  merge that waits, a helper that waits for your OK; one line and one button each), then **Needs you** (at most three
  rows), the helpers at work and one row for the tickets done today. A plain question with up to three short answers
  (60 letters together) is answered in its row with one click, with Undo for 5 seconds; the suggested answer says
  "Suggested". Anything that costs money, cannot be undone, is sent out, or has more or longer answers shows "Open to
  decide" and is answered on Review.
- **Start here:** while the workspace has no ticket, Home leads with a small card: 1 orch is set up, 2 Sign in your
  helper (or "Set up a helper" when no helper tool is on this computer), 3 Write your first ticket. Only the next open
  step is a filled button. The card is gone once the first ticket exists. `orch init` in a terminal can make a starter
  ticket ("Set up this workspace"); then there is a ticket from the start and the card does not show.
- **Review:** below 721 px wide (a phone) the card comes first. One row stands above it ("Review, 2 of 13 need you",
  the arrows, Undo); a tap on the row opens the tabs (Waiting, the groups, Answered), Auto Review and the list.
  **Answered > Done by itself** lists what orch decided without a card, each line with one way back (Undo, or Release
  anyway for a release that waits for a security fix).
  An answered card leaves every open page within 2 seconds, wherever it was answered, and an older copy of the page
  never brings it back. The marked row in the list is always the card on screen. When the page misses changes for
  more than 30 seconds (a slow page build), one line under the heading says since when.
- **Tickets:** every row ends in one state mark (an icon and one word); a click on the row opens the ticket at its
  question. One button at the end of the view row says how many tickets the list leaves out ("13 hidden", or "All tickets")
  and opens the **Show** menu: untick **Sub-tickets** to hide them, tick **Space tickets** to show the tickets of open
  Spaces. A line is there only when such tickets exist; the choice is kept for the person. Beside an open panel the list becomes compact two-line rows.
- **Ticket page:** tasks with proof, questions, history, owner and due day, and a Continue or Start button for the agent.
  Your clicks count as you; an agent's changes count as the agent.
  A file of any type can be added (not programs, installers, scripts that run on a double-click, or Office files that
  can carry macros; at most 25 MB). A Jupyter notebook (`.ipynb`) shows as cells: text, code and its outputs as plain
  text and pictures, with a Source switch; HTML and script outputs are never run.
- **Settings:** a workspace that is no software project sees less. Under Safety rules, Protected machines and iPhone
  app builds sit in one closed line, "For software projects". Working copies shows one sentence and no controls when
  the folder has no saved earlier versions (no git). A helper tool that is not found has a "How to install" link.
- **Add-ons:** each add-on you turn on gets its own tab (automation, publish's Shared tab, relay messages).

![A ticket](images/dashboard-ticket.png)

The board has one row per state: Needs you, Review, Working, Waiting, To do, Backlog, Done, Won't do and Superseded. The last three start folded; one click shows them. Drag a card, or use its **⋯** menu, to move it. **Start** moves the card to Working at once.

**Settings > What helpers may do > Finish its own tickets** says who marks finished work Done: Asks first (you review it) or Alone. Asks first is the default. Browser actions are recorded as a person, including when an agent started the dashboard.

**Links** holds tickets, web addresses, project files, and artifacts. Project text and image previews use stored links and the core's safe file reader. Files outside the project say **On this computer only** and remain text. Shared snapshots keep links but do not open files or artifacts.

The live dashboard listens on `/api/events` for changes, with a 20-second fallback refresh while connected and a 3-second refresh while disconnected. Shared snapshots make no requests. A long list an add-on keeps in pages (Lessons) goes along with its first 20 pages when the snapshot has add-ons; the list says so when it has more.

## The helper's terminal in the page

A session's pane (Focus, Live, the side panel of Review) can show the helper's real screen: choose **Terminal**. A
click into the screen types there; Esc twice or a click outside stops. Watch only is a setting (Settings → Add-ons,
on the page of the add-on that shows the screen). The helper's screen takes the size of the pane that shows it (the
pane opened or resized last; while someone types, theirs), also in watch only: a size is no key, so only the sign-in
is checked, and a wide helper screen does not wrap in a narrow pane (ORCH-2461).

A browser opens at most six connections to the dashboard, for all its tabs together, and every screen that updates
holds one. So that a click and the keys always get through (ORCH-2508):

- a tab nobody looks at gives its terminal connections back after 20 seconds and takes them again when it is shown;
- one tab keeps at most four screens updating at once, terminals and browser views together;
- a typing request that gets no answer in 10 seconds says so ("The screen did not answer, so that was not sent. Close
  other dashboard tabs you do not need, then click the screen and type again."), never silence.

The e2e scenario `V2-F4` does it like a person in a real browser: sign in, open the session, show Terminal, click,
type a line, and the helper must receive that line once. `V2-F5` turns typing off and checks at 1440 and at phone
width that the pane still sizes the helper's screen and no key goes. The bridge itself is tested on macOS and Linux (tmux,
`test_termbridge.py`) and on Windows (orch's own terminal host, `test_termbridge_ownhost.py`).

## Workspace look and the switcher

Settings > **This workspace** holds the name, description, tags, icon and colour of this workspace. **Edit** changes the first
three, **Suggest** fills them in for you to check. **Change** opens the icon picker: group chips (Recent, Suggested, then the ten groups of 100 icons), 12 colours plus Automatic (the colour comes from the
name), and a preview (dashboard, phone, browser tab; dark and light). Save applies it at once: the dashboard, the browser tab
(favicon and title "<name> · orch"), the phone, the relay and publish show it. An agent may pick a look too until a person has;
a person's pick is never replaced by an agent. **Description** and tags: with a relay (or publish) connected, Save and send also proposes them there; the page says
they wait until the owner of that server accepts them on its admin page. **Shared pages: show workspace name and icon** (Settings > Add-ons > Publish) is on by default and only a person can change it.
The workspace box in the sidebar is a switcher: it lists the workspaces `orch status` knows on this computer (the ones running), with
their badges; another one opens its dashboard in this tab. The dashboard only calls `orch look show|set|shared-pages|link-previews`,
`orch status --json` and `orch <service> profile`; the signed-in user is the caller (`--by human:<user>`), never a request field.

**Hide a workspace** (ORCH-4525): the `⋯` of a row has Hide. Hidden ones stand under Hidden (N) at the end of the list and
come back with Show. The relay keeps this for the person, so every dashboard, Your workspaces on the relay and the phone
show the same list; a change made elsewhere shows within a minute. Hiding changes only the list: rights, chats and
notifications stay. A workspace only this computer knows is hidden in this browser only; a saved place has Remove instead. An older
relay keeps nothing, so the switcher offers no Hide for its rows.

Files: `web/look.js`, `look-colors.css` (the badge, picker and switcher styles live in the master kit, `widgets.css`), `look-icons.js` (generated by `tools/gen_look_icons.py` from `contracts/look`), `web/switcher.js`.

![Workspace look picker](images/dashboard-look.png)

## Phone questions

There is no Mobile mode any more (ORCH-2833, owner decision D3): every question and every result goes once to the
relay, addressed to the person, and the relay hands it to all their devices (phones and the browser app). Whoever
wants fewer mutes the workspace on the phone. Settings > Relay shows the connection and the paired phones; an old
`.orch/run/mobile-mode.json` is ignored.
