# Keys (`orch secret`)

A **key** is a password, a token, a key file or a JSON login that a helper needs to do its work. orch keeps keys in its
own folder on your computer, outside the workspace. It hands a key straight to the command that needs it, so you never
paste it into a chat.

This stops accidents: keys in chats, records, git or a synced folder. It does not stop a program that runs as you and
goes looking for them on your disk.

## Give a helper a key for one ticket

Example: a helper on ticket `MKT-3` should post to a Teams channel. The webhook address is the key.

1. Copy the webhook address.
2. In your own terminal, send it to orch. On a Mac:

   ```sh
   $ pbpaste | orch secret add teams-webhook --type token --ticket MKT-3
   ```

   On Windows (PowerShell) start the line with `Get-Clipboard |` instead of `pbpaste |`.

3. orch answers that the key is kept for this ticket. Write `[key teams-webhook]` in the ticket's note.
4. The helper on `MKT-3` now runs what it needs like this. The key is in the variable `TEAMS_WEBHOOK`:

   ```sh
   $ orch secret env teams-webhook -- <command>
   ```

**A helper asked you for the key?** Paste it as your answer. When orch knows the key by its form (for example a GitHub
token), it keeps it for that ticket and the answer says `[key github-token]`. Any other password stays in the answer as
you wrote it, so use the steps above for those.

Pipe the key in, as above. If you type it instead, it shows on your screen, and you end it with Ctrl-D.

With `--ticket`, the name uses only lower-case letters, digits and dashes (at most 32), and starts with a letter.
A `key-file` kept this way reaches the command as a file: its helper uses `orch secret file <name> -- <command>`, and
the variable holds the file's path.

## Kinds of keys

| `--type` | What it is | Limits |
|---|---|---|
| `token` | one line, such as an API token | 8 to 65536 characters |
| `password` | one line | 8 to 65536 characters |
| `json` | a JSON object, such as a service login | 8 to 65536 characters |
| `key-file` | a whole file, from `--file <path>` or piped in | at most 1 MB; a real file, not a link |

A key's name uses letters, digits, dot, dash and underscore, starts with a letter or digit, and is at most 64 long.
Adding a name you already use replaces that key.

## Profiles

A **profile** says which keys a command gets and who may use them. It holds key names, never values. `--ticket` above
makes one for you. For anything else, make your own:

```sh
$ orch secret add shop-key --type key-file --file ./shop-key.pem  # skip
$ orch secret profile set shop --files SHOP_KEY_FILE=shop-key --extra SHOP_KEY_FILE  # skip
$ orch secret profile agents-enable shop  # skip
$ orch secret file shop -- <command>  # skip
```

`agents-enable` lets helpers use the profile with any command. For a stored key that no profile uses yet, you can do this with one click on the
**Skills** page, under Logins. Without it, a helper may only run the one command saved in the profile.

Options of `orch secret profile set <name>`. It writes the whole profile again, so give every option each time.

| Option | Means |
|---|---|
| `--env VAR=key` | put the key's value in the variable `VAR` |
| `--files VAR=key` | put the key in a temporary file; `VAR` holds its path. Needs `--extra VAR` |
| `--set VAR=value` | a plain setting, not a key. Needs `--extra VAR` |
| `--extra VAR` | approve a variable name |
| `--run <program>` | the profile's own command; repeat `--run` for each further word |
| `--any-command` | allow that command in any form |
| `--real-home` | the command may see your home folder; then only you can run it |
| `--skill <name>` | note which skill uses the profile |
| `--ticket <ticket>` | only helpers on these tickets may use it (repeat for more) |

Without `--any-command`, a saved command must be `ssh`, `scp`, `rsync` or `git ls-remote` in a simple, fixed form.
Saving a profile again turns printing off. It keeps helper use only when the new profile reaches no more than before.

## Commands

"You" means only a person, in their own terminal (or by a click on the dashboard). orch refuses a helper.

| Command | What it does | Who |
|---|---|---|
| `orch secret add <name> --type token\|password\|key-file\|json [--file <path>] [--ticket <ticket>]` | store or replace a key | You |
| `orch secret remove <name>` | delete a key you added | You |
| `orch secret list` | names, kinds, where each came from, and state (`ok`, `unused`, `needs-reentry`). Never values | anyone |
| `orch secret scan [file]` | check a file, or piped text, for secrets (at most 1 MB) | anyone |
| `orch secret env <profile> -- <command>` | run a command with the keys in variables | you or a helper |
| `orch secret file <profile> -- <command>` | the same, and key files arrive as temporary files | you or a helper |
| `orch secret exec <profile> [-- <more words>]` | run the profile's own command | you or a helper |
| `orch secret get <profile> <key>` | print a value into a pipe, never onto the screen. Off until `get-enable` | You |
| `orch secret profile set <name> ...` | make or change a profile | You |
| `orch secret profile remove <name>` | delete a profile | You |
| `orch secret profile get-enable <name>` | allow `get` for this profile | You |
| `orch secret profile agents-enable <name>` | let helpers use it with any command | You |
| `orch secret profile ticket-add <name> <ticket>` | keep the key for one more ticket (for profiles made with `--ticket`) | You |
| `orch secret profile get-disable <name>` | stop printing | anyone |
| `orch secret profile agents-disable <name>` | take helper use back | anyone |
| `orch secret profile ticket-remove <name> <ticket>` | take the key away from a ticket | anyone |

## When a helper uses a key

- It works only inside a running helper session, so every use is recorded: which key, which profile, which ticket.
  The value is never recorded.
- Stored values are hidden in what the command prints.
- The command starts in an empty temporary folder with an empty home folder. It finds programs only in the system
  folders (such as `/usr/bin`), so give the full path for anything else, and full paths for your files.
- `env`, `file`, `exec` and `get` do not work on Windows yet, or as the root user.

## Keys from your relay admin

A relay admin can give keys to a workspace. They show in `orch secret list` with the source `admin`, and you cannot
change or remove them here. A key you add with the same name is used instead.
