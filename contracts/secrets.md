# Keys: `orch secret` (Level 1)

Keys (tokens, passwords, key files, JSON credentials) live outside the workspace in orch's own per-user folder. They go
straight to the command that needs them (as a variable, a temporary file, or a whole command run by orch), never through
the agent's chat. Every use is recorded (which key, profile, ticket, skill), never the value. Every record writer hides the
exact key values.

Schema: `secrets.schema.json` (`$defs/profiles`, `keys_file`, `key_entry`, `list_answer`). Examples: `examples/secret-profiles/`
(TOML), `examples/secret-keys/`, `examples/secret-list/`. Vectors: `vectors/secrets-v1.json` (hiding incl. chunk
boundaries, encodings and error text; `get` rules; name resolution). T0: `… contracts/validate.py secrets`.

## Honest threat model (owner decision R1: Level 1, no OS sandbox)

The boundary of human-proof.md applies (goal: no acting as the person through orch's own interfaces; non-goal: direct
tampering with orch-home files or the install).

Level 1 **stops accidents and leaks**: a key pasted into a chat, printed in a log, written into the record, synced to a cloud
drive with the workspace, committed to git, shown on a page or sent to the phone. It **does not stop an agent that
deliberately searches the disk**: an agent runs as the same user and can read the key folder, can run
`orch secret env <profile> -- sh -c 'echo $X | base64'`-style tricks around value hiding, or can send a key to a server.
No OS sandbox is planned. The wording on screens and in skills never says keys are "safe from agents"; it says "kept out of
the workspace, records and chats".

What Level 1 does:
1. Keys outside the workspace, owner-only rights (below). Never in `.orch/`, never in git, never in a synced folder.
2. Keys go to the command, not to the agent: `env`, `file`, `exec`. `get` (prints a value) is off by default per profile.
3. The child's stdout and stderr pass through the hider before the agent sees them.
4. Every writer (record, detail files, logs, run logs, errors, pages, screen stream, phone snapshots) hides exact values.
5. (Deny rules removed 16 Nov, owner decision, #945.)
6. Every use is a `key.use` event (activity.md). A refusal is one too.

## Deny rules

Removed 16 Nov (owner decision, #945).

## Where

```
<orch home>/keys/                         0700. <orch home> = the guarded orch home of the workspace (below)
  <workspace local id>/                   0700, one folder per workspace (.orch/.local-id); a copy or clone has none
    keys.json                             0600, $defs/keys_file: {"schema": "orch.keys/1", "keys": {"<name>": {type, source, value|file, added_at}}}
                                          the keys a person added (source workspace)
    admin-keys.json                       0600, same shape, source admin: written only by `orch relay refresh`
    files/<name>                          0600, key-file values (≤ 1 MB)
    profiles.toml                         0600, $defs/profiles: names only
    record-heads/<run>.json               0600, the chain head of one run's record (activity.md, Authenticated record), MACed with the record
                                          subkey derived from human.key (HKDF-SHA256, domain orch.record/1), never with human.key itself
```

- **Guarded orch home (decision N11/N14, rationale below).** The key store, the hider, `human.key`, the nonce store,
  `human-settings.json`, `proposals.json`, the relay record, the dev record and the signing key `signing.key` (relay-api.md, Signing key) live in the *guarded home* of a workspace:
  - a **real workspace** uses only the account's default home, `<account home>/.orch-tool`, where the account home comes
    from the account database (`pwd.getpwuid`; Windows: the profile folder from the OS), never from `HOME` or `ORCH_HOME`;
  - a **test workspace** uses only a test home (`ORCH_HOME`, else `HOME/.orch-tool`, that is itself a test path);
  - any other pairing → guarded operations are refused (`Refused: this workspace and this orch home don't belong
    together.`); there is no silent fallback in either direction.
  **Test paths exist only on a test or dev install.** The install record inside orch's own tool environment says `normal`,
  `dev` (the dev kit's installer) or `test` (running from the source tree, as the test suite does). On a **normal install there
  is no test path at all**: every workspace is real and only the default home is guarded. On a dev or test install the one test
  prefix is the literal `<account home>/.orch-test/`, and it counts only when it `lstat`s as a real directory (not a symlink)
  owned by the user. A workspace or home is a test path when its **realpath** lies under that literal prefix, compared
  path component by component (`~/.orch-testX/` is not under it; the prefix itself is not resolved, so a `.orch-test`
  symlink to `~` makes nothing a test path). Reference `home_ok`, vectors `home` (human-proof-v1).
  **Rationale.** Tests and e2e keep isolating with `env -i HOME=~/.orch-test/… ORCH_HOME=…` and never read or write the real
  `~/.orch-tool` (owner rule): they run from the source tree or a dev install, and their workspaces and homes are real
  directories under the prefix; the check reads nothing in the real home. Home pinning always has a test-safe mode that is on in the test environment: on a test install a real workspace never pairs with the account's orch home (guarded ops refused), and the test suite fails on any change under the real orch home. On a pilot user's normal install an agent cannot
  get a second, agent-made human key by moving a workspace under `~/.orch-test`, linking paths, or setting `HOME`/`ORCH_HOME`:
  there is no test path, so a non-default home is simply refused. **It does not stop** editing the install record or files in
  the default orch home directly (outside the boundary above); on a dev or test install, a workspace under the prefix is a
  test workspace by design.
- POSIX: folders 0700 and files 0600, checked on every read; looser rights, another owner, or a symlink anywhere on the path
  → refused (`Refused: the key folder has the wrong rights. Fix: orch doctor`). Windows: an ACL with only the user and
  SYSTEM, set at creation, checked the same way.
  (orch.winacl; the ACL is set before any secret is written). A loose key file is set aside, never trusted.
- *Implementing slice 1.1 must* bind `.orch/.local-id` to the workspace's real path in the guarded orch home and refuse a
  mismatch (the id file is workspace-writable).
- Writes: new file + rename, under `keys.lock` (O_EXCL). Read once per command; never cached on disk elsewhere.
- **Sources.** `workspace` = added by a person on this computer. `admin` = assigned by the relay admin and written by
  `orch relay refresh` straight into this folder (replacing `.orch/secrets/credentials.json`, slice 1.1; an interrupted
  refresh keeps the old keys: write all into `admin-keys.json.new`, rename once; workspace keys stay in `keys.json`). Admin keys are read-only here ("Managed by your
  admin"). Same name in both: both are stored, the workspace key is used and `list` shows the admin one as `shadowed`; removing the workspace key makes the admin one active again.

## Cards in Chat: a value a helper made (ORCH-4590)

A helper that made a password or key for the person (a remote screen, a sign-in) keeps it with `orch chat keep
"<title>" --kind screen|login|key --row "Label=value"… [--secret-label L] [--until T] [--used-by W]`, the value on stdin
only (8 to 4096 characters, one line), and answers in Chat with `--ref connection:<id>`. Stored in
`<guarded orch home>/keys/<workspace>/chat/<ck_id>.json` (folder 0700, file 0600, the key store's rights check and
writes), never in the workspace. The chat message keeps only the card (title, shown rows, label, used by, until); the
shown text may not contain the value. Every kept value is in `all_needles` (hidden by every writer; a note or evidence
that holds it is refused; a chat text or question is saved without a check and reaches the phones, and the copy sync
pushes, with it hidden, ORCH-4718, ORCH-4774).

- **Show and Copy** (`orch chat kept <id> show|copy --json`): the person's one-time dashboard grant only
  (`renew.person_only`; never a helper, a terminal or `--by`), never printed without `--json`. The dashboard calls it from
  `POST /api/chat/key`, which answers only the owner's own session (not an add-on page or another person's token
  login), `Cache-Control: no-store`, outside the click cache. The page keeps a shown value 30 seconds, then drops it;
  Copy never puts it on the page. Each one is a line in the Chat ticket's history, the card's title only.
- **Delete** (`orch chat kept <id> delete`, person only): the card says Deleted; `undo` puts it back within 60 seconds,
  after that the value is gone for good. **End**: `--until` passed, or `orch chat kept <id> end` (anyone, a lowering):
  the value is dropped and the card says Ended with "Make a new one".
- Not stopped (Level 1): the helper that made the value knows it; a value the clipboard holds stays there.

## Key types

| type | value | delivered as | hidden forms |
|---|---|---|---|
| `token` | one line, 8–65536 characters | variable or temp file | the value + its encodings (below) |
| `password` | one line, 8–65536 characters | variable or temp file | same |
| `key-file` | file bytes ≤ 1 MB (PEM, p12, ssh key) | temp file | each text line of ≥ 16 characters, and the whole file when it is text |
| `json` | a JSON object (service account), stored as JSON text in `value` | temp file, or compact JSON in a variable | every string leaf of ≥ 8 characters + its encodings, and the compact JSON |

Values shorter than 8 characters are refused when stored ("This key is too short to hide safely in records: at least 8
characters."), because hiding a short value would garble normal text.

## Profiles (`profiles.toml`, names only)

```toml
schema = "orch.secret-profiles/1"

[profile.databricks]
env = { DATABRICKS_TOKEN = "databricks-token" }
set = { DATABRICKS_HOST = "https://adb-1234.azuredatabricks.net" }
run = ["databricks"]
skills = ["databricks-jobs"]

[profile.google]
files = { GOOGLE_APPLICATION_CREDENTIALS = "google-sa.json" }

[profile.proton]
env = { PROTON_PASS_PERSONAL_ACCESS_TOKEN = "proton-pat" }
run = ["pass-cli"]
```

A profile maps variables to key names (`env`: the value in the variable; `files`: a temp file path in the variable), may set
plain non-secret variables (`set`), may name its one command (`run`), and may allow `get` (`allow_get`, default false), and may let agents use its keys in any command (`agents_may_env`, default false).
Variables that change how programs load or where they connect are refused (`$defs/env_name`: PATH, LD_*, DYLD_*, GIT_*,
ORCH_*, PATH*, PYTHON*, PERL*, RUBY*, NODE_*, LUA_*, BASH*, XDG_*, SSH_*, GPG_*, SUDO_*, `*ASKPASS*`, `*_OPTIONS`, SHELLOPTS, PS4,
ENV, IFS, HOME, EDITOR/VISUAL/PAGER/MANPAGER/BROWSER, LESS, LESSOPEN, LESSCLOSE, LESSKEY, LESSKEYIN, LESSKEYIN_SYSTEM, LESSKEY_SYSTEM, LESSKEY_CONTENT, LESSEDIT, LESSSECURE, LESSHISTFILE, PSModulePath, CLASSPATH, PHPRC, TCLLIBPATH, R_PROFILE*, GNUPG*, NPM_CONFIG*, TMPDIR, COMSPEC, proxies, CA bundles, …; see `keystore.ENV_DENY`; matched in
any letter case; `set` names are also structural: `^[A-Z][A-Z0-9_]{0,63}$` (a `set` or `files` name must also be one the profile's own `env` declares or one a person approved in `extra`: `profile set --extra NAME`, each
matching the structural rule and the hard-deny, part of the body MAC; else `NAME is not an approved variable for this profile; add it with --extra`, at set, on every read and at run time; ordinary secret names NPM_TOKEN, NODE_AUTH_TOKEN, CARGO_REGISTRY_TOKEN, CARGO_REGISTRIES_*_TOKEN and GPG_PASSPHRASE are allowed in `env` only, never in `files` or `set`; the deny list is not complete, and the `extra` allowlist is the real control), at `profile set` AND again every time the profile is read or run). Profiles are
made by a person (dashboard, `secret.profile` proof, invariant H1); an agent may not change them. `allow_get = true` counts
only with a matching settings record (human-proof.md, Settings: records and tombstones), so editing the file alone does not enable `get`.

**The profile body is MAC-bound (W2b).** `profiles.toml` is editable by anything running as the user, so it is not trusted for
what a profile runs or receives. `profile set` (a `secret.profile` proof) stores `profile1.<workspace id>.<profile name>.<canonical
{env, files, set, run, extra}>` under the guarded human key (HMAC-SHA256, base64url) as the profile's entry in the ledger
`<guarded orch home>/keys/<workspace>/profile.json` (human-proof.md, Ledgers; `profile remove` tombstones it with `null`).
`run`, `env`, `file`, `exec` and `get` recompute it and **fail closed** on a missing or different MAC (and a missing or damaged
ledger) with `Refused: this key profile was changed outside orch; set it up again.` The switches (`allow_get`, `agents_may_env`) keep their
own settings records and are not part of the body; rewriting a switch never signs a body that was edited outside orch. `exec` also re-runs
the `run` program approval (absolute path, outside the workspace, not changeable by others, exists) when it starts.
The MAC protects against an attacker who can write `profiles.toml` but can neither read `human.key` nor write `profile.json` (same folder, same
rights: the guard is the boundary). Only the profile a person is setting (with proof) is signed; every other profile keeps its ledger entry,
and `profile remove` always writes the tombstone, even when the file has no such profile. A profile that fails verification is shown as unusable. `profile remove` first turns both switches off and writes the tombstone, then touches the file (a damaged file refuses after that). `skills` is outside the MAC (not used to decide anything).
**No legacy:** profiles saved before this change have no MAC and are refused until a person sets them up again (owner rule: no
compatibility code until the pilot cut).

## Commands

All take `--json` and follow the CLI contract (cli-answer.schema.json). The child's exit code is passed through.

| Command | Does |
|---|---|
| `orch secret env <profile> -- <command> [args…]` | Runs the command with the profile's `env` + `set` variables. |
| `orch secret file <profile> -- <command> [args…]` | Writes each `files` key to a temp file (0600, in `<orch home>/keys/tmp/<random>/`, deleted when the command ends, also on Ctrl-C; stale ones are swept on the next call), sets the variables to the paths, then runs the command. `{file:VAR}` in an argument is replaced by that path. |
| `orch secret exec <profile> [-- extra args…]` | Runs the profile's own `run` command with `env`, `files` and `set`; extra args are appended. Refused when the profile has no `run`. Every connection (MCP server) orch starts goes through this (inventory.md). |
| `orch secret list [--json]` | Names, types, sources, profiles, state, last use: `$defs/list_answer`. Never a value. |
| `orch secret get <profile> <key>` | Prints the value on stdout, for scripts. Refused unless the profile has `allow_get = true`, the key is in that profile, and stdout is **not** a terminal (a live session's screen would show it). |

Person-only, proven by the human channel (invariant H1, human-proof.md: a proof on stdin with `--proof-stdin`, minted by
the local page; done from the dashboard): `orch secret add <name> --type T [--file F]` (value from stdin, never
an argument), `orch secret remove <name>`, `orch secret profile <name> …`. These are additions to the five agent commands.

- **Who may run what (Level 1, stated plainly).** `env` and `file` hand the profile's keys to **whatever command the
  caller names**, including an interpreter (`python -c`, `sh -c`, `env`, `curl`) that can write a key to a file or the
  network. Output hiding cannot stop that; it is a best-effort safety net for accidents (a CLI that echoes its token),
  not a control against a caller that deliberately exfiltrates. Only `exec` is bound to a command a person approved
  (the profile's `run`, set with a `secret.profile` proof). Skills and screens say so in plain words. To limit this
  by default, a profile has the switch `agents_may_env` (screen wording: **"Let agents use these keys in any command"**),
  **off for every new profile and for every profile without a matching record** (deny by default). While it is off, an
  **agent** caller (an agent tool in the environment, or `--by agent:...`) of `env`, `file` or `exec` is refused unless its whole
  command equals the profile's `run` exactly: same argv, the program an **absolute path**, no extra arguments (for `exec`:
  the profile's `run` plus the arguments the agent gave; vectors `agent_env`). One gate, applied before any key is read. Otherwise: `Refused: helpers may only run this profile's own command. Ask the person to turn <profile> on for helpers on the Skills page (Logins), or in a terminal: orch secret profile agents-enable <profile>. Or use orch secret exec <profile>.` (it names the switch that allows it, never `--any-command`, which only widens the profile's own command)
  (`data.refused` = `agent_command`). An agent calling `exec` may not add arguments unless `agents_may_env` is on; a person or script caller is not restricted (exec with extra arguments stays allowed). The switch counts
  only with a settings record (secret.agents_may_env.<profile>, like `allow_get`), set by a person with a `secret.profile`
  proof, target `<profile>:agents_may_env`; `profile remove` turns it off; `profile set` keeps it on while the profile reaches no more than before (MGMT-137: every key it names was named before, the same command or none, no new `real_home`, `any_command` or `extra`); a set that widens it turns it off and says so in its answer. `profile set` turns `allow_get` off. Turning a switch **off**
  (`profile get-disable`, `profile agents-disable`) needs no proof: anyone may lower it, and the record then says `reset`.
  Removing a profile has its own target `<profile>:remove` (a proof for `profile set` does not remove it). An agent that hides its
  identity looks like a script (Level 1: not a sandbox).
- **A profile kept for tickets (ORCH-3003).** A profile may carry `tickets = ["t_..."]`: then an **agent** caller of
  `env`, `file`, `exec` or `get` is refused unless its run's ticket (ORCH_TICKET of the live claim that `require_run`
  checked) is in the list: `Refused: the key profile <p> is kept for other tickets, so this ticket's helper cannot use
  it.` (`data.refused` = `other_ticket`), checked before the agent-command check. The same message then gives the
  helper the run card to ask with (`orch ask <id> ... --run "orch secret profile ticket-add <p> <id>"`).
  No `tickets` key: every helper as before; an empty list: no helper. A person or script caller is not limited.
  `orch secret add <name> --type token --ticket <id>` (person only, value on stdin) stores the key and makes or widens
  the profile `<name>` with env `<NAME>` (upper case, dashes as underscores), `tickets` holding the ticket and
  `agents_may_env` on: "keep it as a key" for one ticket. With `--type key-file` the profile names the
  key under `files` (`<NAME>` then holds the file's path) and the helper uses `orch secret file`.
  `orch secret profile ticket-remove <name> <id>` takes a
  ticket off (a lowering: anyone may). A ticket note names such a key as `[key <name>]` (the secret check lets that
  form pass; a curly `key:` form looks like a value and is refused). Level 1: this stops the accident of another
  ticket's helper using the key, not a helper that forges another live run's ids or reads the key folder.
  `orch secret profile ticket-add <name> <id>` keeps such a profile for one more ticket (a widening: a person only;
  also the dashboard's Undo after Remove). On a profile set up by hand (another variable name or its own command) it
  only adds the ticket: keys, command and switches stay. A profile with no `tickets` list is refused. Both write a line to the ticket's history, names only.
- **Keep it as a key on New ticket (ORCH-3022, the owner picked draft A).** A `ticket new` refused for a secret answers
  (`--json`) `{"error", "code": "secret_in_ticket", "plain", "keep_name"?}`: `plain` is the refusal without the
  terminal words, `keep_name` the name offered when the scrub hides exactly one value (one line, 8 characters or
  more) in the title, note and done-when, and cutting it out leaves the text clean. `orch ticket new ... --keep-key
  <name>` (a person only) then checks the name (profile-name form, no control variable, no key or profile of that name
  yet) before anything is written, writes the ticket with `[key <name>]` where the value was (the web address or label
  around it stays), and keeps the value as above, rolled back on failure (the ticket then says it was saved without
  the key). The value is never in the ticket, its history, the answer or a record. `[key <name>]` is a placeholder
  for the scanner like `[hidden]`: a profile name only, followed by a space or the line end; anything glued to it is
  scanned as a value.
- **A key pasted into an answer (ORCH-5203).** An answer is never refused for a password (ORCH-4718). When a person's
  own answer (not a helper's, not a Review decision) holds exactly one key of a known make (the scanner's `api-key`,
  `github-token`, `gitlab-or-slack-token` and `api-token` patterns, random-looking, 8 characters or more; not an id
  that needs a separate secret, such as an AWS key id or a Twilio key SID)
  that the question does not show already, orch keeps it as above for that ticket (names `api-key`, `github-token`,
  `token`, `api-token`, numbered when taken) before the answer is saved, and the answer, the history and
  the output say `[key <name>]`; the history line names `orch secret env <name> -- <command>` for the helper. A label
  and a password, a web address, a publish link, a login token and two different keys stay as written. A key that
  cannot be kept leaves the answer as written; an answer that is not saved leaves no key. The rest of the answer is
  not checked. An answer from a phone is kept the same way, and once it is on the ticket the message saved in
  `.orch/inbox` (and what `orch relay inbox` prints) says `[key <name>]` too, without the envelope's bytes. A phone's
  answer that is not applied (the question was answered already) is saved as sent.
- **Keep it as a key on ticket edit, long texts and epic parts (ORCH-4312).** `orch ticket edit` refused for a secret
  answers the same `secret_in_ticket` JSON with `keep_name`; `orch ticket edit ... --keep-key <name>` (a person only)
  cuts the value out of the texts being changed (title, note, done-when), saves them with `[key <name>]` and keeps the
  value for that ticket, as above. A new ticket's long text comes as `long_text` in the `--texts-stdin` JSON (new only,
  at most 500000 characters; stdin up to 3 MB for a new ticket, 1 MB for an edit): it is scanned with the other texts
  (the refusal says "in its pasted text on line N", as the page's chip calls it), `--keep-key` cuts it too, and the core itself keeps it as `note.md`
  (a request file) after the ticket is made (`long_text_file` in the answer, or `long_text_failed`). Before, the
  dashboard attached it after the ticket was made, with no secret check. An epic's parts: the dashboard checks every
  part with the core's scanner before the epic is made (a refused part answers 422 "Part N: ..." with the offered name
  and `keep_part`, nothing is made); each part may say `keep_key`, kept for that part's ticket; names stay distinct
  across the epic and its parts. The epic's own text may keep a key next to its parts. Not covered: `orch ticket
  attach` by a helper or the command line (no scan yet), long texts from the phone or the relay, the Spaces page's
  note box.
- **Ticket texts on stdin (ORCH-3417).** `orch ticket new --texts-stdin` reads `{"title", "note"?, "done_when"?}` as
  JSON from stdin (at most 1 MB) with the same checks as the arguments; the dashboard sends every new ticket's texts
  this way (New ticket, a paste, each part of an epic), so a refused password never shows in the list of running
  programs. With `--texts-stdin` a title, `--note` or `--done-when` in the arguments is refused. The ticket's Keys row
  says per key "Used <when>" or "Not used yet": the newest `key.use` of the ticket's runs for that key that was not
  refused (`keepkey.last_uses`, the record's own query). A web address that ends in `[key <name>]` is linked whole.
- **Style sheets (ORCH-3452).** In a `.css`, `.scss` or `.less` file the selector before each `{` is read with the
  code rule (its `.name:focus`, `[data-key=x]` are no secrets); declarations, comments and a prelude that reads like
  a declaration (a space after `:`, a `--`/`$`/`@` name, a secret name first) keep the full text rule. Accepted: a
  short plain word in an attribute selector (`[data-password=hunter2]`) passes like a bare word in code; a quoted or
  random-looking value and every token pattern are still refused.
- **The name of a page's element (ORCH-5094).** Every scan reads the attribute `data-key`, and only it, by its value:
  a name of small plain words with at most two short numbers (`data-key="ideas-shown-q1"`, `[data-key=device-link]`),
  also with a variable put in or joined on (`'data-key':'card-go-' + q.id`, `'data-key':key`), also a joined-on part
  in brackets that picks one of two variables or names (`+ (w.id || w.name)`, `+ (on ? 'start-' : 'ask-')`, ORCH-6314), is no secret. Only as
  a page or a script writes it (`data-key=` with no blank, the quoted `'data-key':`); a line of settings
  (`data-key: x`, `data-key = "x"`) keeps the full rule. Accepted: a lower-case phrase there
  (`data-key="blue-river"`) passes too. A random-looking value (also letters only: over 15 in a run, six consonants
  in a row, capitals all over), a word with digits (`hunter2`), a value outside this shape and every other name
  (`data-token`, `data-api-key`) are refused as before.
- **The profile's program is a full path.** `profile set` looks the program of `run` up once (the fixed system
  folders and the caller's safe `PATH` entries, never the workspace or cwd) and stores its absolute path; `exec` and the
  agent rule above never search `PATH` and refuse a stored name that is not a full path.
- **Hiding the child's output.** stdout and stderr of the child go through pipes and the streaming hider (below) before they
  reach the caller. Interactive programs see pipes, not a terminal; that is accepted.
- **No shell.** argv is run as given; orch never builds a shell line from a key.
- **key.use.** One event per key per call, written before the child starts (activity.md `key.use`: `used.action` = env ·
  file · exec · get, `data.profile`, `data.command` = the program's base name, `data.skill` from `ORCH_SKILL` when set).
  A refused call writes `outcome.ok: false` with `data.refused`: `not_in_profile`, `get_off`, `get_agent`
  (a helper asked to print a key), `get_to_terminal`, `missing`, `too_short`, `switched_off`, `agent_command`, `other_ticket`.
- Refusals are exit 2 with plain words: `Refused: the profile "billing" does not allow printing keys. Use orch secret env billing -- <command>.`
  The text names keys and profiles, never values.

## `orch secret scan [--json]` (text check before anything leaves the machine)

In program code (by file name, also per file of a diff) an unquoted name as the list item after a quoted secret
option (`"--token", rel.token`) is a variable, not a value (ORCH-5888). Elsewhere and in the phone view it is hidden.

Text on stdin, at most 1 MB. Looks for token and key patterns, `name=value` secrets, secret flag values and the values
of this workspace's own stored keys: the same detection as the phone view (`workspace/src/orch/secretscan.py`, one list).
- A git diff (plain UTF-8 text with a `diff --git` line) is read per file (ORCH-5842): token patterns and stored keys
  read every line; the guess by name and value reads each hunk by its file's kind (code, page, style sheet, docs: added
  and removed lines only; test files by the test-file rule; every other file all lines). Text outside the hunks that git did not write (a question to a reviewer) keeps the
  plain text rule. The second scan of file bytes (packed files, other encodings) is not run on a diff. Sends, publish
  uploads, ticket writes and the security review's first look do not change.
- Clean: exit 0; `No secrets found.` (`--json`: `{"found": []}`).
- Found: exit 2, `The text has a GitHub token on line 3 at column 5. Remove it and try again.`; `--json`:
  `{"error", "code": "refused", "found": [{"kind", "line"}]}`. Too large: exit 2, `code: "too_large"`. Every refusal
  (this command, sends, ticket writes, evidence) names the kind of match, the line and, when it can be told from the
  line as written, the column and for a `name=value` hit the secret name the value stands after (`a password or secret
  value on line 2 at column 17, after the name password`, ORCH-3556); never the value.
- Strict: if the stored keys cannot be read, exit 2, `code: "stored_keys_unreadable"`. Sends (relay, publish, resend) instead
  skip only the stored-key comparison and print `Couldn't read your saved keys, so this check skipped them. Every other
  secret check ran.` on stderr, followed by a line `Why: <reason and way out>` (also in the debug log); all other detectors
  still block. Ticket writes do the same. The note goes to stderr only (`--json` on stdout stays clean) and a workspace
  reads it at most once a day per reason (remembered in the gitignored `.orch/local/keys-note`), not on every command.
  Local evidence writes (`orch check done`, `orch check run`, evidence files) are not sends: they stay strict and refuse
  before the ticket changes or a file is copied, `orch could not compare the evidence with your saved keys, so nothing was
  saved: <reason and way out>`. A readable store with no keys is not unreadable.
- A text or list sent or saved with named fields (messages, ticket writes, evidence) is also judged by the name of its
  field (ORCH-6565): `{"client_secret": "<value>"}` is read as `password: <value>`, each line of the value alone and
  however deep it lies. Plain words and counts under a token or key name (`token: missing`, `tokens: 5200`) and paging
  names (`next_page_token`) are no secret.
- Every scan (`orch secret scan`, sends, ticket writes, evidence, the phone view) reads three values as no secret
  (ORCH-2710, ORCH-2806): a printf conversion (`n_tokens=%d`, `tokens: %d (max %d)`, `token='%s'`; a compiled
  program is full of such log strings), a list of ticket ids after a label that is no password or one-time-code
  word (`tmux sessions: ORCH-2700, ORCH-2701`), and one letter in a line of arithmetic after a label that is no
  password word (`n_seq_tokens = T / B;`), and a count of at most six digits after a plural name (`sessions=87%`,
  `"sessions": 12,`, `max_tokens: 4096`; sessions, keys, tokens, cookies or sigs, alone or after max, min, n, num,
  total, active, open, used or count; ORCH-3556: `session=12`, `sessions=1234567`, `sessions=12ab`, `secrets=1234`,
  `wifi_keys=123456`, `sessions=12,<more>` and after `:` a count with a word after it (`tokens: 4096 <value>`) stay
  refused, and the scan goes on after the count). Each must
  be the whole value: `token = %s<more>`,
  `token: %d <value>`, `sessions: ORCH-2700 <value>`, `password: ADMIN-2024` and `pw: x` stay refused. After `=`
  only what closes a format string may follow the conversion up to the next blank (`n_ctx=%d\n");`,
  `api_key=%s&page=%d`): `password=%s-<more>` and `token=%s;<more>` stay refused (ORCH-3084). A compiled
  program is still scanned byte for byte: a real token or `password=<value>` inside it refuses the send.
- Helper session names pass after the plural `sessions` (ORCH-6514): ids of the form `t_` plus exactly six
  lower-case letters or digits, and ticket ids (`tmux sessions: t_c62wui, ORCH-12`). The list may go on with one
  fixed phrase of a walk's step list (`; live (Working) one used: none`, or such names after `used:`).
  `sessions: t_c62wui <value>`, `sessions: t_c62wui; <any other words>`, `session: t_c62wui` and
  `token: t_c62wui` stay refused.
- ORCH-5183: three more shapes are no secret for every scan, each only as the whole value: an ssh setting with one
  of its fixed words (`-o StrictHostKeyChecking=accept-new`, `PasswordAuthentication=no`), a keyboard shortcut after
  the bare label `key` (`key: Ctrl+Shift+P`), and where a key file is, also as a Windows path
  (`ssh key: C:\Users\<name>\.ssh\id_ed25519`) or, after the bare label `key`, a home path to a key file by its
  ending (`key: /home/<name>/keys/a.pem`), never with a random-looking piece in it.
- ORCH-5870: a value behind Python's `lambda:` after a secret name (`api_key = lambda: <value>`) is judged as a value;
  a name, call or index there is code.
- Sends, ticket writes and evidence (relay texts and files, publish uploads, ticket notes, `orch check done --file`)
  read a `name=value` secret by the **value's shape** (ORCH-2499, ORCH-2511): a reference (`${API_TOKEN}`, `$X`,
  `%X%`, `/run/secrets/x`; a `${X:-default}` by its default), a placeholder (`changeme`, `<your-token>`, `xxxx`), a
  type, the name of a setting or header (`"FERN_API_TOKEN"`, `X-Fern-Token`), a `pass:` test result and a one-time
  sign-in token (`launch_token=<one-time token>`) are no value; nor is prose after a label. ORCH-2544: words after a label
  are prose unless the first of them is a value (letters and digits mixed, a symbol inside the word, long random
  letters; after a password word also a word that does not read like a sentence): `password: <password> for the admin
  account`, `api key: <hex> from the vault` and `pass: <password> for root` are refused; quoted code (`key: t.key,`)
  and a path of letter pieces stay no value. A bracket or quote inside the first word does not make it code: a piece
  between them with letters and digits mixed (a generated password with a brace inside) is a value; only a closed
  call or index with a plain name in front (`gid('ORCH-300')`, `Vec<u8>`) stays code, and after a password word
  nothing else with such a mark does. ORCH-2564: after any other label a word with such a mark that is no closed call
  stays code only when every run of letters and digits in it reads like a name (`fetch(url,`, `Map<String,`): a run
  that starts with a digit, digits all over the word or capitals at random make it a value
  (`api_key: <17 random characters, a brace inside> works on staging now` is refused). ORCH-2571: a first word that reads like a generated password (10 or more
  characters, three or more kinds of symbol, letters and digits that change case or kind at random, no plain word
  or number inside) is a value after every label, so `token: <16 generated characters> from the vault` is refused;
  a value written right after an empty pair of quotes is judged as the value it is. ORCH-6104: a quoted text right
  after a quoted label (`` `password:` `<value>` ``, `"token:" "<value>"`) is judged as after the bare label: the
  label's closing quote is no part of the value. A quoted next label (`"password:" "secret:"`) is none. ORCH-5604: a text in three
  quotes after a secret name (TOML's multi-line string, Python's: `password = """<value>"""`, also with `'''`) is
  judged as the value it holds, closed on its line or left open; when the three quotes open a block at the end of
  the name's line, each line of the block up to its closing quotes is judged that way and reported on its own
  line (three quotes after a backslash close nothing). An empty one, a reference in it and a docstring that follows no secret name stay no
  value; three or more plain words (letters only) in three quotes after a `:` label are judged as they
  would be without the quotes. ORCH-5865: Python's sort argument (`key=lambda r: r.score`) is no value: only the name
  `key` with `=`, a lambda with a parameter it uses, at most 200 characters after it, no quoted text but field lookups
  without digits and empty strings, and nothing random-looking. ORCH-3140: a reference (`$NAME`, `<token>`)
  with a quote and a word right after it (`password: $ABC'<random>`) is no reference, the shell joins the two; a
  text made only of references with a mark between them (`f"{prefix}-{id}"`, `${HOST}:${PORT}`) names values,
  each reference judged as it would be alone. Comments are read by the
  same rule, so one that names keys passes. ORCH-2518: `$(command)`, `$name`, `{token}`, an angle placeholder with
  more in it (`<base64(user:password)>`; not a random-looking word in brackets) and a cut example (`eyJ...`) are
  references or placeholders too; a `${X:-default}` whose default is letters only with a test word in it (`gps-test`,
  `dev-token`) is a local test setting; an Authorization scheme (`Bearer`, `Basic`, `Token`, `Reader`, ...) is read
  past, so `Authorization: Bearer $API_TOKEN` and `"Bearer " + token` name no value, and the word after the scheme
  decides also when more words follow (ORCH-2531: `curl -H "Authorization: Reader <token>" x` is refused).
  ORCH-2559: words after `pass:` are a test result only after `PASS` in capitals or after other words on the line
  (`One pass: clean up by path`); a `pass:` or `Pass:` that starts its line is read as `password:` is, so
  `pass: <word> for root` is refused; after `PASS` in capitals a closed call, index or generic stays a test
  result (`PASS: foo() works`) unless a piece inside it mixes letters and digits (`PASS: f(<password>)`). A doc comment line of a code
  file (`///`, `//!`, a closed `/** ... */`) is documentation: only the token patterns and the stored-key check
  read it; a `/**` that is never closed is no comment.
  ORCH-6067: a line of a program file named in a note (`secretrun.py:412`, `mcpoauth.py:120-188`: a code extension,
  up to 5 digits right after the colon, only closing punctuation behind) is no value.
  In program code only a literal counts. A text that quotes program code
  is read as the code file would be, in four narrow places: the parameters of a named function on its line
  (`fn mac(secret: &[u8])`), a value that is a type (`&[u8]`, `Option<String>`, `[u8; 32]`, `auth::Token`), a call
  of a dotted, `::` or snake_case name with only code after it (`make_token(&s)`, `std::env::var("X")`), and the
  lines of a closed fenced block that names a programming language. There a bare word with a digit in it is still a
  value (`password = hunter2`), stricter than in a code file. `orch secret scan` and the phone
  view keep the full rule. A refusal of a file names the file and the line, of a text the field and the line.
- ORCH-5875: a traceback or test failure line passes: `KeyError`, `ForeignKeyError` or `MissingKeyError` (after no
  module that names a secret), a colon, one quoted name (at most 40 characters of letters joined by `_ . -`), then at most closing marks
  and six lower-case words. A value with a digit, anything else after it, `TokenError` and `EncryptionKeyError` stay
  refused; a later `name: value` on the same line is still read. A short letters-only word there passes.
- ORCH-6745: a place in orch's own code, as its logs name it (`cli_secret:_scan`, also with `orch.`, `.py` or a line
  number), is no value when text is saved or sent (the phone view, and `orch secret scan` of anything but a git diff, keep the full rule): the module must be a file of orch and the word after the colon a function or class it
  defines, written without a space or quotes and with only closing punctuation behind. It stays refused when a value may
  follow: the function's name is a label itself (`runtoken:ticket_key: <value>`) or one of the next three words looks
  like a value. Token patterns and stored
  keys are still checked.
- ORCH-6745: a finding of `orch secret scan` is the answer to the question, not a blocked command: it is not counted
  in `refusals.jsonl`. A scan that could not run is, and so is a write or send the check blocks.
- Never prints the matched text or a key's value. Kinds: `private-key`, `orch-token`, `api-key`, `github-token`,
  `gitlab-or-slack-token`, `aws-key`, `jwt`, `bearer-token`, `api-token`, `password-in-url`, `webhook-token`,
  `secret-value`, `stored-key`.

## Hiding (exact values)

The hider knows every value of this workspace's key store (both sources) and runs on every string any writer writes.
**A safety net, not a guarantee.** Value hiding is best effort. The guarantee of Level 1 comes from keys going straight
to the command, never through the agent; hiding only catches what slips through (a CLI that echoes its token, an error that
prints a header).

- **Forms** (every one is required; applied once, the only nested form is url-quoted base64), for the value as UTF-8:
  1. the value itself;
  2. JSON-string escaped (`json.dumps(v)[1:-1]`);
  3. URL-quoted (`quote(v, safe="")`);
  4. hex, lower case and upper case;
  5. base64 and base64url at all three byte alignments: encode the value with 0, 1 and 2 bytes before it, drop the
     padding, and keep only the characters whose 6 bits lie wholly inside the value (characters at both ends that depend
     on neighbouring bytes are trimmed). So the value is found at any offset inside a longer encoded string, e.g. HTTP
     Basic `base64("user:token")`; the 1-2 trimmed characters at each end stay visible (at most 12 bits);
  6. URL-quoted forms of the base64 forms of 5.
  For `json` keys: the compact JSON plus every string leaf with all forms. For multi-line values: also each line of at
  least 16 characters. Reference: `sec_forms` / `sec_b64_forms` in validate.py, vectors `hide`.
- **Minimum length.** A value or form shorter than 8 characters is never hidden by exact value: hiding a short string
  would garble normal text (every "12345" in a log) and protects nothing, because a short secret is guessable anyway. The
  store refuses such values (Key types, above; vectors `min_len`, `too_short`).
- **Replacement**: `[hidden: <key name>]`. Longest match first, scanning left to right; matches never overlap.
- **Streams**: the hider keeps back the last `L-1` characters (L = longest needle) until more text comes or the stream
  ends, so a value split across chunks (pipe reads, `%output` lines, log lines) is still hidden. The streamed result equals
  hiding the whole text at once (vectors `hide`, each case is checked both ways).
- *Implementing slice 1.3/1.5 must* always hide **before** cutting (detail 1 MB cap, `text` 200/500, the 8 KB line, `log`
  cuts), then drop a trailing prefix (4+ characters) of any hidden form; add the forms `\uXXXX` (ensure_ascii), `\/`,
  lowercase `%xx` and `quote_plus`; add `human.key`, the relay workspace token and the page session cookie as needles; and
  hash or refuse an identifier field (`command`, ids) that matches a needle instead of breaking its pattern.
- **Error paths**: exception messages, tracebacks (exit 1), stderr of failed children, refusals and HTTP error bodies go
  through the same hider before they are printed, logged or recorded. A writer that cannot get a hider refuses
  (activity.md, Fail closed).
- **What approving a `run` command means.** `profile set` stores the real path of the program and refuses one inside
  the workspace or changeable by other users. It only warns when the program is an interpreter or a tool that runs
  arbitrary code (sh, bash, python, node, env, git, npm, curl, ssh, ...): approving one as `run` is the same as
  approving any command. `exec` takes extra arguments from a person or script (they are appended to the approved command); an agent
  may add none unless `agents_may_env` is on (the same exact-argv gate as `env`/`file`). Command and path are shown in the answer.
- **The command's processes end with the call.** On POSIX the child runs in its own session (when stdin is not a terminal) and,
  when the call ends or is interrupted (TERM, HUP, QUIT), everything it started is ended too (TERM, then KILL).
  Further signals during that cleanup are ignored. Pipes held by a leftover process cannot hang the call.
- **Where a use is recorded.** A use is recorded in the record of the orch run that makes it (`ORCH_RUN` +
  `ORCH_TICKET`), or in the unattributed run (below). An **agent** caller (agent tool in the environment, or
  `--by agent:...`) must be inside a live run whose run and ticket belong together (the same claim orch's own runs
  use); otherwise `env`, `file`, `exec` and `get` are refused before any key or file is touched (`Refused: an agent
  can use keys only inside an active orch run, where the use is recorded.` / `Refused: this run is not active, so the
  use cannot be recorded.`). A script that names a run that is not live is refused.
- **The unattributed run.** A person or script **without** a run is recorded in the workspace's unattributed run of
  the day: run `r_outside_<yyyymmdd>` (UTC), ticket `t_outside`, agent `main`, harness `generic`, same fail-closed
  rule. The ticket id `t_outside` is **reserved** (a follow-up makes ticket creation refuse it). A record view shows
  `r_outside_*` / `t_outside` as **"Outside a run"**. Retention ends such a run at the next 00:00Z taken from its
  **id**, never from lines in the file, so it is deleted after the keep time like any run; a day's run takes at most
  5000 lines, then further uses outside a run are refused until the next day.
- **Level 1 limits of the record.** An agent that hides its identity (no agent tool in the environment, no
  `--by agent:`, no run variables) looks like a script: its uses are recorded in the unattributed run, not limited. An
  agent can read another ticket's claim and frame its uses into that run (the record has no MAC chain). Planting a
  file at tomorrow's `r_outside_*` path stops terminal key use for that day. A switch turned off by a caller with a
  stale `ORCH_RUN` may go unrecorded (best effort). No pid-ancestor check is made.
- **Streams are not delayed.** Only the tail of the output that could still become a key is held back; the rest is
  passed on at once (an MCP server on stdio keeps working). A child without a terminal on stdin gets its own session.
  Binary key files (no text form) are hidden by the lower-case hex and the padded base64 / base64url of the
  whole file; raw bytes, upper-case hex, unpadded or line-wrapped base64 of such a file are **not** hidden (Level 1).
- Known limits (Level 1): a child can still open `/dev/tty` itself; a value transformed in another way (encrypted, compressed, reversed, other encodings, split by colour codes or line wrapping on a
  terminal) is not found; the screen stream hides values before the terminal draws them, not inside escape sequences. The approved command also reads the caller's input, folder and the user's config files (Level 1).

## Wrapper examples (a skill ships them; `orch-wrapper-maker` teaches agents to write them)

```sh
#!/bin/sh
# .agents/skills/databricks-jobs/run.sh: the agent calls this, never the CLI with a token
exec orch secret exec databricks -- "$@"          # e.g. ./run.sh jobs list --output json
```

```sh
#!/bin/sh
# .agents/skills/proton-pass/item.sh
exec orch secret exec proton -- item view --vault-name "$1" --item-title "$2" --output json
```

Values that a wrapped CLI fetches from another vault (the item above) are not in orch's key store, so orch cannot hide
them: a skill should pipe such a value into the next command instead of printing it.

```sh
# a script that needs a raw value (profile with allow_get = true), output piped, never to a terminal:
orch secret get ci-deploy deploy-token | some-tool --token-stdin
```
