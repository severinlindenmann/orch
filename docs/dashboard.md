# Dashboard

One page on your own computer with all your tickets and what needs you. It is optional and read from the same files as the `orch` command.

![Home](images/dashboard-home.png)

```sh
$ orch addon add dashboard --yes
$ orch start
$ orch status
$ orch stop
```

`orch status` prints the address (usually `http://127.0.0.1:8420`).

**Several workspaces on one computer:** the first one gets port 8420, every other one a port of its own that stays the
same across restarts. To choose it yourself (for an SSH tunnel or a bookmark), run `orch dashboard start --port 8501`
in that workspace: it is saved as `port` in the `[dashboard]` table of `.orch/config.toml` and used on every start. A
port that is taken gives an error, never another port. `--port auto` forgets it.

**From another computer** (a team workspace, a headless server, a proxy in front): run `orch start --print-launch-url`
in your own terminal. It prints a one-time sign-in link (10 minutes). Open it through your proxy's address, keeping the
part from `/#launch=` on. After that the browser stays signed in (30 days, also across restarts and updates), and every
action works there exactly as on the computer orch runs on.

**Without a proxy:** `orch dashboard remote on --port 8791 --name <this computer's name>` lets the dashboard answer
other computers itself (off by default; `--listen <address>` limits it to one network, default all). Restart it
(`orch stop`, `orch start`). The printed sign-in link then names `http://<name>:8791`. Before the sign-in, another
computer gets only the empty page: no tickets, no actions, whatever address it uses. `orch dashboard remote off` turns
it off again.

**Log in with a token** (the login screen): a browser that is not signed in shows "Welcome, log in with your token".
Make a token in your own terminal: `orch dashboard token new [--label "Anna's laptop"]`. It
works for 30 days and is shown only once; paste it on the login screen. Someone without a token reads on that screen
whom to ask (the person who sent them the address) and what for: a private sign-in link (`orch dashboard open
--print`, once, 10 minutes; they open it in their browser) or a token (they paste it). A sign-in link that was already
used or has ended opens the same screen with a line that says so (ORCH-1851). That browser then stays logged in until the
token ends, also across restarts and on a dashboard an agent started. Behind a gateway the address stays the same
when the dashboard comes back on another port; on a direct address a new port asks for the token once more. `orch dashboard token list` shows every
token (no secrets), `orch dashboard token revoke <id>` stops one and logs out every browser that used it. For now one
token works for everyone.

After the login the browser picks a profile ("Who is using orch?": the names under "You:"). The profile is who that
browser acts as (owner of tasks, history, answers); each browser has its own, and "You:" switches it or logs out.
Anyone with the token can pick any profile: it says who did what, it is not a password per person.

**A sign-in bookmark** for when you are usually on another computer: `orch dashboard remote link` (in your own
terminal) prints `http://<name>:<port>/go/<secret>`. Opening it logs that browser in (30 days). Keep it private like a
password. `--new` makes a new one (the old one stops working), `--remove` removes it.

- **Home:** what is blocked first ("Blocked now": a sign-in or tool that stopped, a helper that could not start, a
  merge that waits, a helper that waits for your OK; one line and one button each), then one line that says how many
  questions and results wait and opens Review, the numbers in one row, the helpers at work and the five newest finished
  tickets with one short result each. Questions and results are answered on Review, never on Home.
- **Tickets:** every row ends in one state mark (an icon and one word); a click on the row opens the ticket at its
  question. "Top tickets only" (a switch at the end of the view row, with the number it hides; kept for the person) hides sub-tickets. Beside an open panel the list becomes compact two-line rows.
- **Ticket page:** tasks with proof, questions, history, owner and due day, and a Continue or Start button for the agent.
  Your clicks count as you; an agent's changes count as the agent.
- **Add-ons:** each add-on you turn on gets its own tab (automation, publish's Shared tab, relay messages).

![A ticket](images/dashboard-ticket.png)

The board has six columns: Backlog, Ready, Working, Waiting, Review, and Done. Done initially shows three tickets. Review cards offer **Mark done** and **Send back**. An agent's activity appears separately on its ticket; Start moves the card to Working immediately.

Settings ends with **Let helpers finish tickets**, off by default. Browser actions are recorded as a person, including when an agent started the dashboard.

**References** holds tickets, web addresses, project files, and artifacts. Project text and image previews use stored references and the core's safe file reader. Files outside the project say **On this computer only** and remain text. Shared snapshots keep references but do not open files or artifacts.

The live dashboard listens on `/api/events` for changes, with a 20-second fallback refresh while connected and a 3-second refresh while disconnected. Shared snapshots make no requests.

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

Settings > General > **Workspace look** holds the icon and colour of this workspace, its description, and one switch. **Change** opens
the picker: group chips (Recent, Suggested, then the ten groups of 100 icons), 12 colours plus Automatic (the colour comes from the
name), and a preview (dashboard, phone, browser tab; dark and light). Save applies it at once: the dashboard, the browser tab
(favicon and title "<name> · orch"), the phone, the relay and publish show it. An agent may pick a look too until a person has;
a person's pick is never replaced by an agent. **Description**: Edit sends a proposal; it shows "Waiting for approval" until the owner approves it
in the relay (or publish) admin page. **Show workspace name and icon on shared pages** is on by default and only a person can change it.
The workspace box in the sidebar is a switcher: it lists the workspaces `orch status` knows on this computer (the ones running), with
their badges; another one opens its dashboard in this tab. The dashboard only calls `orch look show|set|shared-pages`,
`orch status --json` and `orch <service> profile`; the signed-in user is the caller (`--by human:<user>`), never a request field.
Files: `web/look.js`, `look-colors.css` (the badge, picker and switcher styles live in the master kit, `widgets.css`), `look-icons.js` (generated by `tools/gen_look_icons.py` from `contracts/look`), `web/switcher.js`.

![Workspace look picker](images/dashboard-look.png)

## Phone questions

There is no Mobile mode any more (ORCH-2833, owner decision D3): every question and every result goes once to the
relay, addressed to the person, and the relay hands it to all their devices (phones and the browser app). Whoever
wants fewer mutes the workspace on the phone. Settings > Relay shows the connection and the paired phones; an old
`.orch/run/mobile-mode.json` is ignored.
