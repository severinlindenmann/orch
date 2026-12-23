# orch in 5 minutes with Claude Code

From nothing to a finished ticket with evidence, on your own computer. No server, no account with orch, no admin rights.

**You need:** a Mac, Linux or Windows computer, [Claude Code](https://code.claude.com/docs) installed and signed in, and a
folder you work in. Another agent (Codex, Copilot, any command) works the same way: [agents.md](agents.md).

The pictures come from real test workspaces: a small bakery with one file, `notes.md`, and Claude Code doing the work. That is
why they say "Test version" at the top; yours will not. "…" in a terminal picture marks lines left out. For the phone
picture in step 7 the same question was asked again, by a script, through a test relay.

## 1. Install orch

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/severinlindenmann/orch/main/install.ps1 | iex
```

If it asks to add orch to your PATH, say yes. Then open a new terminal.

<img src="images/setup/1-install.png" width="820" alt="The install line in a terminal: orch is installed, added to the PATH, and the next command is orch init">

## 2. Set up your folder

```sh
cd my-project
orch init --recommended
```

It finds Claude Code, shows what it will turn on, and asks first. Your team's files stay as they are: orch keeps its
tickets in `.orch/` and leaves them out of git.

<img src="images/setup/2-init.png" width="820" alt="orch init --recommended: it finds Claude, asks which agent does the work, asks to turn on the dashboard and automation, and asks your name">

## 3. Open the dashboard

```sh
orch start
```

Your browser opens on Home. Nothing needs you yet. That is the page to come back to: it shows only what waits for you.

<p>
<img src="images/setup/3-home-1280.png" width="620" alt="The dashboard Home right after setup: Nothing needs you now">
<img src="images/setup/3-home-390.png" width="190" alt="The same Home page at phone width">
</p>

## 4. Tell Claude what you want

Open Claude Code in the same folder and write a normal sentence. The first time, Claude Code asks if you trust the folder.

```sh
claude
```

> Write the January newsletter from notes.md. Ask me which subject line to use.

You don't mention orch. Claude makes the ticket itself, splits it into tasks, writes the draft and attaches the file as
evidence. The part only you can decide becomes a question.

<img src="images/setup/4-claude.png" width="820" alt="Claude Code makes ticket MP-2 with two tasks, writes january-newsletter.md, attaches it as evidence and asks which subject line to use">

## 5. Answer the question

The question is on the ticket, with the suggested answer first. Click one.

<p>
<img src="images/setup/5-question-1280.png" width="620" alt="The ticket on the dashboard: Which subject line should the January newsletter use? Three options, the first one suggested">
<img src="images/setup/5-question-390.png" width="190" alt="The same question at phone width">
</p>

What happens next depends on Claude Code:

- **Still open in your terminal:** tell it "I answered in orch, go on". orch starts no second helper beside it.
- **Closed:** orch starts Claude again by itself and it finishes the ticket. You can close the terminal and walk away.

Prefer the terminal? `orch needs` lists what waits for you, with the command that answers it.

## 6. Look at the result

When the work is finished, the ticket moves to Review: a short summary, the file, and every task with its evidence. This one
is a second ticket, a notice for the shop window. Claude Code was closed when the answer came, and orch finished it alone.

<p>
<img src="images/setup/6-result-1280.png" width="620" alt="A ticket in Review: the finished shop window notice, one of one task done, with evidence">
<img src="images/setup/6-result-390.png" width="190" alt="The same result at phone width">
</p>

Good? Click **Close it**, on Home or on Review. Not yet? Choose **Keep working** on Review, and a helper goes on with the ticket.

**That is all of orch you need.** The rest is optional.

## 7. Optional: your first question on the phone

Your computer takes no connections from outside. A small server of your own, the relay, sits in between, so this step takes
longer than five minutes and needs a Linux server with a web address.

1. **Set up the relay:** [install it on your server](../relay/deploy/INSTALL.md).
2. **Connect your folder:** on the relay's admin page click **Add workspace** and give the text it shows to Claude.
3. **Let yourself in:** still on the admin page, turn on **Web app** for the workspace, then click **Add person**. Open the
   setup link it gives you and choose a password.
4. **On the phone,** open `https://<your relay>/app` in the browser and sign in.

From then on every question goes to the phone as well. Same question, same options, same suggested answer; answer it in
either place.

<p>
<img src="images/setup/7-phone.png" width="300" alt="The relay page on a phone: the ticket Write the January newsletter asks which subject line to use, with three options">
</p>

There is also an iPhone app. It is not in the App Store yet; you build it with Xcode: [mobile.md](mobile.md).

## Next

- **Every Monday, by itself:** ask Claude for a repeating ticket, or see [automation](addons.md#automation).
- **More add-ons:** `orch addon list`. Your own: [write your own add-on](write-an-addon.md).
- **Something is wrong:** `orch doctor` says what and how to fix it.
- **Stop or leave:** `orch stop` stops the background parts. `orch uninstall` takes orch out of the folder and keeps your
  tickets.
