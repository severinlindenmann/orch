# A new workspace on a remote Linux machine

One flow from an empty Linux machine to a workspace you open in your browser: install orch, join the relay with a
one-time code, keep it running after a restart, open the dashboard from another computer, sign in through the relay.
No key file is copied at any step.

You need: a normal user on the Linux machine (not root) and its shell, the relay's admin token, and a computer with
orch on the private network, the relay add-on turned on ("your computer" below).

## 1. Install orch and make the workspace

On the Linux machine:

```sh
curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh | sh
mkdir -p ~/my-workspace && cd ~/my-workspace
orch init
orch doctor
```

Sign in to your agent tool there once (for example `claude`), so helpers can work.

## 2. Join the relay with a one-time code

On **your computer**, in any workspace with the relay add-on:

```sh
$ orch relay invite "My workspace" --code --admin-url https://relay-admin.example  # skip
```

It asks for the relay's admin token (not shown, not saved), adds the workspace on the relay and prints two lines and a
code. `--group <name>` puts the workspace in a group.

On the **Linux machine**, in the workspace folder, run the two lines and paste the code when it asks (typing stays
hidden):

```sh
$ orch addon add relay --yes  # skip
$ orch relay connect https://relay.example --code  # skip
```

- The code works once, for one hour, and is shown only once. A new code for the same workspace ends the older one.
- The Linux machine makes its own access key and its own signing key. Nothing secret comes from your computer.
- The connection dropped in the middle? Run the same line again with the same code.
- "Already used, was replaced or has run out": make a new code (see Move below when the relay lists the workspace as
  connected).

On the relay admin page, choose whom the new workspace may write to. Then check:

```sh
$ orch relay status  # skip
```

### Move a workspace that is connected on another computer

```sh
$ orch relay invite "My workspace" --code --move --admin-url https://relay-admin.example  # skip
```

Then use the code on the new machine as above. The old computer stays connected until the code is used; from then on
its access key no longer works. The code moves the **connection**, not the files:

- To take the tickets along, stop orch on the old computer (`orch stop`) and copy the workspace folder **without**
  `.orch/secrets/` before you use the code. Set up other saved keys again on the new machine.
- The new machine makes a new key of its own. Each workspace and phone that accepted the old one accepts the new
  fingerprint once (`orch relay key` shows it).

## 3. Keep it running after a restart

Nobody signs in on a server after a restart, so give orch to your account's own service manager: follow **Keep it
running on a Linux server** in the [README](../README.md) (one systemd user unit and `loginctl enable-linger`).

## 4. Open the dashboard from another computer

```sh
$ orch addon add dashboard --yes  # skip
```

- **On the private network, without https:**
  `orch dashboard remote on --port 8791 --name <the machine's name>`, then restart orch (`orch stop`, `orch start`).
- **With https** (needed for sign-in through the relay): put a gateway such as Caddy on the same machine in front of
  it and name its address:
  `orch dashboard remote on --port 8791 --listen 127.0.0.1 --url https://work.example.com`

`orch login --status` says how people sign in now. More in [dashboard.md](dashboard.md).

## 5. Sign in through the relay

1. On the relay admin page, open **Workspaces**, choose the workspace and fill in **Dashboard addresses**: the https
   address people open, one per line. A second address or another port is a line of its own (at most 5); the first
   one is the main address that lists and phones show.
2. On the same page, under **People**, give each person the workspace.
3. On the Linux machine, in your own terminal: `orch relay signin on`

"… does not send people back to this address" means that exactly this address, with its port, is not in the list of
step 1.

## 6. Check it

- `orch relay status` says Connected.
- Restart the machine. After a minute `orch status` shows the dashboard running without anyone signing in.
- Each dashboard address opens the sign-in and brings you back signed in.
- Send the workspace a message from your computer: `orch relay send "My workspace" "Hello"`.
