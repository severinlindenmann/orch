---
name: orch-publish
description: "{{description}}"
metadata:
  owner: "orch"
  status: "active"
---
# orch publish

Share {{#files}}files and page folders{{/files}}{{#files}}{{#apps}} and {{/apps}}{{/files}}{{#apps}}small apps{{/apps}} by a link.
{{#files}}Files are encrypted on this computer before upload; the key is the part of the link after `#` and never reaches
the server. Whoever has the whole link can open it, so share it only with the people the user means.{{/files}}

## Check locally

Run `orch publish check <path>` before sharing to run the upload checks without uploading or
connecting. Names are checked for secrets; what is inside the files is not, so look at what you share. A folder with `app.toml` is checked as an app; other folders as page bundles. Fix the reported
files and check again. A pass checks local files only; it does not test a deployed page.

{{^connected}}
## Connect

The user gets a short text from the publish admin. Ask them to run this in their terminal (macOS, Linux or
PowerShell); orch asks for the token with hidden typing:

    orch publish connect <url> --workspace <ws_id>
    orch publish profile --description "<one sentence: what this workspace is for>" --tags a,b

For an unattended connection, pass the admin text directly as standard input to `orch publish connect --paste`
using a tool's separate input stream. Never put the text or token in a shell command, heredoc, here-string,
command log or project file. If no separate input stream is available, leave connection to the person.

The profile change waits for the owner's approval. Then this skill is rewritten with what you may share.
{{/connected}}
{{#connected}}
## When to use
{{#files}}
- The user wants to send someone a file, a report, a picture or a static page.
{{/files}}
{{#apps}}
- The user wants a small working web app online: a form, a tracker, a preview, a mini tool.
{{/apps}}
- Not for messages to another workspace or the phone (that is the relay).

## Recipes
{{#files}}

**Share a file or a page folder**

    orch publish file report.pdf                 # kept 7 days (1-90 with --days N)
    orch publish file site/                      # a folder with index.html opens as a website
{{#permanent}}
    orch publish file report.pdf --permanent     # only when the user asks for "forever"
{{/permanent}}
    orch publish file report.pdf --note "Q3 numbers"   # one line shown with the file, up to 280 characters
    orch publish extend <f_id> --days 30               # keep the same link longer
    orch publish file report-v2.pdf --replace <f_id>   # new content behind the same link (only on the computer that shared it)

It prints the full link on its own line (it ends in `#k=` and a long key). Give the user that whole line;
`orch publish list` shows it again on the computer that shared it. A file you made for a ticket can be shared
straight from the ticket's artifacts folder.

Scripts in a shared folder can import each other: write `./`, `../` or `/` in front (`import { a } from "./lib/a.js"`).
Share the whole folder, not only the page. `import.meta.url` in a script file and web workers do not work there.

**The preview chats show is on by default and NOT encrypted**: a small copy of a photo or picture, else only the kind of
file, never its name. Decide before you share:

    orch publish file passport.jpg --no-preview        # IDs, contracts, medical, money, personal photos; when unsure
    orch publish file flyer.pdf --preview page         # show the first page: only for something meant to be seen
    orch publish file team.jpg --preview pixelate      # a rough mosaic of a picture
    orch publish file flyer.pdf --preview-text "Summer party, 3 July"   # one line, readable by anyone with the link
    orch publish preview <f_id> --off                  # take it away (a chat that showed it may keep it)

Look at the picture whose path it prints, and put it on the ticket next to the link.
{{/files}}
{{#raw}}

**A plain download link** (a print shop or another program fetches the file by its address)

    orch publish file book.pdf --raw --hours 24 --yes  # one file up to 200 MB, 1-168 hours, link ends in the file name
    orch publish delete <f_id>                         # stop it before its end

This file is NOT encrypted: anyone with the link can download it, and the publish server can read it. Use it only
when the other side cannot open a normal link. Before `--yes`, ask the person with `orch ask` and name the file, or
every file of the batch, who gets the link and for how long; their yes covers only those files. It cannot be kept
longer or replaced: share it again.
{{/raw}}
{{#apps}}

**Put a small app online**

    orch publish new python --store sqlite tracker   # or static|node|docker; store none|json|markdown|sqlite
    # edit tracker/, then:
    orch publish app tracker                         # needs the private link (auth): it carries ?token=
    orch publish app tracker --private               # only reachable on the private network
{{#public}}
    orch publish app tracker --no-auth               # an open link, only when the user asks
{{/public}}
    orch publish app tracker --new-token             # a new view link; the old one stops working
                                                     # may take several minutes: give the command 15, or run it
                                                     # in the background
                                                     # helpers deploy one app at a time; editing it over several
                                                     # steps: orch lock take deploy:tracker first (orch skill)
    orch publish settings tracker --private --days 30  # change a deployed app without a new upload (also
                                                     # --public, --auth, --no-auth, --permanent, --new-token)
    orch publish domain tracker travel.example.com   # the app's own domain next to its default link (public apps);
                                                     # prints the DNS entries the person makes, then: --check, --remove

**Give an app its keys and settings** (an API key, a token): never in the folder or the code

    orch publish env set tracker OPENAI_API_KEY      # the person types the value (not shown), or pipe it in
    orch publish env set tracker --from .env         # every NAME=value line of a local .env (it stays here)
    orch publish env list tracker                    # names only
    orch publish env unset tracker OPENAI_API_KEY

The app reads them like `$PORT` (`os.environ["OPENAI_API_KEY"]`) and restarts by itself. Never put a value on the
command line, in a ticket or in your reply; never let the app print or show a key.

Static apps take store none or markdown. The folder name is the app name.

A `docker` app brings its own `Dockerfile` (any language) and runs only on a server with the container engine. Every
server app listens on `$HOST:$PORT`, writes only to `$DATA_DIR` and uses relative links (`$BASE_PATH` only where an absolute path is unavoidable, e.g. server-side redirects).
An app's own `Authorization: Bearer <key>` header (a key its phone app sends) reaches it; Basic logins, orch's keys and cookies never do.

Apps run sandboxed in the browser: no `localStorage`, `sessionStorage`, IndexedDB or cookies (they throw or stay empty).
Keep state on the app's backend and identify people by a link token or a typed name.
`orch publish check` and `orch publish app` warn when a page file (HTML or script) mentions one of these. `fetch()` to the app's own paths works
for apps without auth. In apps with auth use relative links (`style.css`, not `/a/<name>/style.css`). The app cannot turn this off.
{{/apps}}

**Look after what you shared**

    orch publish list                 # files and apps, links, end dates
    orch publish stop <app>           # pause an app
    orch publish restart <app>
    orch publish delete <f_id or app> # gone for everyone
    orch publish pin <f_id or app>    # keep it on top of the Publish page (only when the person asks)
    orch publish unpin <f_id or app>
    orch publish pins                 # what is pinned, in pin order

Record every link on its ticket: `orch ref add <id> "<link>" --title "<what it is>"`. Always write the whole
link as printed, also in a question, a note and your reply to the person: never shorten it and never write
`#k=…` yourself (a cut link does not open; orch refuses it, and `orch publish list` prints the whole one). orch
keeps the key out of the ticket file by itself and puts it back where the person reads it: dashboard and own phones. Never send the key to another workspace.
{{#apps}}

An app link with `?token=` is the exception: `orch ref add`, step evidence, notes and summaries refuse
it. Send the whole link with `orch chat reply --ticket <id> "<link>"`, and record the address without `?token=`
on the ticket.
{{/apps}}

**Describe this workspace (once, after connecting)**

    orch publish profile --description "<one sentence>" --tags a,b

The owner approves it before it takes effect; `orch publish profile` shows what waits.
{{/connected}}

## Rules
- Publish only what the user asked for. Never anything from `.orch/secrets/` or a file with keys or passwords.
- Maximum file size: what your publish server takes (`orch publish whoami` shows it; 100 MB unless it was raised){{#raw}}. Plain links: 200 MB{{/raw}}.
- `orch publish whoami` shows what this workspace may share. If something is refused, tell the user the plain reason.
