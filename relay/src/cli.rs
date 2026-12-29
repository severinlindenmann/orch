//! Command line of `orch-relay`: help, version, the start checks (root, ports, data folder) and the admin commands
//! (`orch-relay admin ...`), which talk to the running server's admin port with the admin token.

use serde_json::Value;
use std::collections::HashMap;
use std::path::{Path, PathBuf};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// The commit the release build was made from (`ORCH_RELEASE`), `dev` for a local build.
pub fn commit() -> &'static str {
    option_env!("ORCH_RELEASE").unwrap_or("dev")
}

pub fn version_text() -> String {
    format!("orch-relay {} ({})", VERSION, commit())
}

pub const HELP: &str = "\
orch-relay: the orch relay server (messages between workspaces and phones).

Usage:
  orch-relay [--allow-root]          start the server (settings come from ORCH_RELAY_* environment variables)
  orch-relay admin <command>         manage a running server through its admin port
  orch-relay --help | -h             show this help
  orch-relay --version | -V          show the version

Admin commands:
  workspaces list                    list the workspaces
  workspaces remove <id> [--dry-run] delete a workspace with its messages, files and problem reports
  groups list                        list the groups, and the pairs that may not talk through their group
  groups limit <ws id> <ws id>       these two may not message each other through their group
  groups unlimit <ws id> <ws id>     lift that limit
  groups remove <id> [--dry-run]     delete a group (its workspaces stay, outside any group)
  cleanup [--dry-run]                remove history (messages, files, problem reports, log lines) of workspaces
                                     that no longer exist; take a backup of relay.db first
  keys show                          show this relay's code (partners compare it on a call) and its address
  name set <name>                    the name partners see for this relay (your company, for example)
  name clear                         partners see its address again
  keys new --confirm-lost            make new relay keys after the old ones were lost (only then); every
                                     partner must connect again and compare the new code
  partners list                      list partner relays, open invites and blocked codes
  partners invite [<name>]           make a one-time invite (24 h) for another relay's admin
  partners accept <invite text>      answer another relay's invite; then compare the codes on a call
  partners confirm <id>              the codes match (both admins confirm before partners connect)
  partners pause|resume <id>         pause or resume a partner (your pause only)
  partners remove <id>               end the partnership (connect again only with a new invite)
  partners block <id>                remove it and refuse its code for good
  partners retry <id>                send the texts waiting for a partner now
  partners links <id>                the links between your workspaces and theirs, and their offers
  partners link <id> <workspace id> both|send|receive
                                     share one of your workspaces with a partner (texts only)
  partners link <id> <link id> <your workspace id> both|send|receive
                                     answer an offer of theirs, or change what may pass on a link
  partners unlink <id> <link id>     switch a link off (or say no to an offer)
  partners log                       the partner log as CSV (no content)

Admin options:
  --env-file <path>                  read ORCH_RELAY_* settings from this file
                                     (default: /etc/orch-relay/env when it exists and can be read)
  --admin-url <url>                  admin address (default: http://<ORCH_RELAY_ADMIN_LISTEN>, 127.0.0.1:8412)
  --dry-run                          only say what would be removed
  --confirm-lost                     confirm that this relay's keys are lost (keys new)

Start checks: the server refuses to start as root (pass --allow-root or set ORCH_RELAY_ALLOW_ROOT=1 to allow it),
when its ports are taken, or when another orch-relay uses the same data folder.
";

/// What the command line asks for.
#[derive(Debug, PartialEq, Eq)]
pub enum Cmd {
    Help,
    Version,
    Serve { allow_root: bool },
    Admin(Admin),
}

#[derive(Debug, PartialEq, Eq, Default)]
pub struct Admin {
    pub what: AdminWhat,
    pub dry_run: bool,
    pub confirm_lost: bool,
    pub env_file: Option<PathBuf>,
    pub admin_url: Option<String>,
}

#[derive(Debug, PartialEq, Eq, Default)]
pub enum AdminWhat {
    #[default]
    None,
    WorkspacesList,
    WorkspacesRemove(String),
    GroupsList,
    GroupsRemove(String),
    /// (one workspace, the other, may they talk through their group)
    GroupsTalk(String, String, bool),
    Cleanup,
    KeysShow,
    /// the relay's name; None = its address again
    Name(Option<String>),
    KeysNew,
    /// `partners …` (ORCH-3384): the words after `partners`.
    Partners(Partners),
}

#[derive(Debug, PartialEq, Eq)]
pub enum Partners {
    List,
    Invite(Option<String>),
    Accept(String),
    /// (partner id, action): confirm, pause, resume, remove, block
    Act(String, String),
    Log,
    /// the links with a partner
    Links(String),
    /// share a workspace, answer an offer, change a link, or switch it off (both false)
    Link {
        id: String,
        link: Option<String>,
        workspace: String,
        send: bool,
        receive: bool,
    },
}

fn unknown(a: &str) -> String {
    format!("unknown argument '{a}'. Try 'orch-relay --help'.")
}

/// Parse the arguments after the program name. Unknown arguments are refused.
pub fn parse(args: &[String]) -> Result<Cmd, String> {
    if args
        .iter()
        .any(|a| a == "--help" || a == "-h" || a == "help")
    {
        return Ok(Cmd::Help);
    }
    if args.iter().any(|a| a == "--version" || a == "-V") {
        return Ok(Cmd::Version);
    }
    match args.first().map(String::as_str) {
        None => Ok(Cmd::Serve { allow_root: false }),
        Some("--allow-root") if args.len() == 1 => Ok(Cmd::Serve { allow_root: true }),
        Some("admin") => parse_admin(&args[1..]).map(Cmd::Admin),
        Some(_) => Err(unknown(
            args.iter()
                .find(|a| *a != "--allow-root")
                .unwrap_or(&args[0]),
        )),
    }
}

fn parse_admin(args: &[String]) -> Result<Admin, String> {
    let mut a = Admin::default();
    let mut words = vec![];
    let mut it = args.iter();
    while let Some(x) = it.next() {
        match x.as_str() {
            "--dry-run" => a.dry_run = true,
            "--confirm-lost" => a.confirm_lost = true,
            "--env-file" => {
                a.env_file = Some(it.next().ok_or("--env-file needs a path.")?.into());
            }
            "--admin-url" => {
                a.admin_url = Some(it.next().ok_or("--admin-url needs an address.")?.clone());
            }
            s if s.starts_with('-') => return Err(unknown(s)),
            s => words.push(s.to_string()),
        }
    }
    let w: Vec<&str> = words.iter().map(String::as_str).collect();
    a.what = match w.as_slice() {
        ["workspaces", "list"] => AdminWhat::WorkspacesList,
        ["workspaces", "remove", id] => AdminWhat::WorkspacesRemove(id.to_string()),
        ["groups", "list"] => AdminWhat::GroupsList,
        ["groups", "remove", id] => AdminWhat::GroupsRemove(id.to_string()),
        ["groups", verb @ ("limit" | "unlimit"), x, y] => {
            AdminWhat::GroupsTalk(x.to_string(), y.to_string(), *verb == "unlimit")
        }
        ["groups", "limit" | "unlimit", ..] => {
            return Err("limit and unlimit need two workspace ids (see workspaces list).".into())
        }
        ["workspaces" | "groups", "remove"] => {
            return Err("remove needs an id (see the list command).".into())
        }
        ["cleanup"] => AdminWhat::Cleanup,
        ["keys", "show"] => AdminWhat::KeysShow,
        ["name", "set", name @ ..] if !name.is_empty() => AdminWhat::Name(Some(name.join(" "))),
        ["name", "clear"] => AdminWhat::Name(None),
        ["name", ..] => return Err("name needs set <name>, or clear.".into()),
        ["keys", "new"] if a.confirm_lost => AdminWhat::KeysNew,
        ["keys", "new"] => {
            return Err("keys new makes new relay keys and every partner must connect again. It is only for keys that are lost: add --confirm-lost.".into())
        }
        ["partners", "list"] => AdminWhat::Partners(Partners::List),
        ["partners", "log"] => AdminWhat::Partners(Partners::Log),
        ["partners", "invite"] => AdminWhat::Partners(Partners::Invite(None)),
        ["partners", "invite", name @ ..] => AdminWhat::Partners(Partners::Invite(Some(name.join(" ")))),
        ["partners", "accept", text @ ..] if !text.is_empty() => {
            AdminWhat::Partners(Partners::Accept(text.join("")))
        }
        ["partners", "links", id] => AdminWhat::Partners(Partners::Links(id.to_string())),
        ["partners", "link", id, rest @ .., dir @ ("both" | "send" | "receive")]
            if matches!(rest.len(), 1 | 2) =>
        {
            AdminWhat::Partners(Partners::Link {
                id: id.to_string(),
                link: (rest.len() == 2).then(|| rest[0].to_string()),
                workspace: rest[rest.len() - 1].to_string(),
                send: *dir != "receive",
                receive: *dir != "send",
            })
        }
        ["partners", "unlink", id, link] => AdminWhat::Partners(Partners::Link {
            id: id.to_string(),
            link: Some(link.to_string()),
            workspace: String::new(),
            send: false,
            receive: false,
        }),
        ["partners", "links"] => return Err("links needs a partner id (see partners list).".into()),
        ["partners", "link", ..] => {
            return Err("link needs a partner id, your workspace id and both, send or receive (for an offer of theirs: the link id before your workspace id).".into())
        }
        ["partners", "unlink", ..] => {
            return Err("unlink needs a partner id and a link id (see partners links <id>).".into())
        }
        ["partners", act @ ("confirm" | "pause" | "resume" | "remove" | "block" | "retry"), id] => {
            AdminWhat::Partners(Partners::Act(id.to_string(), act.to_string()))
        }
        ["partners", "accept"] => return Err("accept needs the invite text their admin sent you.".into()),
        ["partners", "confirm" | "pause" | "resume" | "remove" | "block" | "retry"] => {
            return Err("this needs a partner id (see partners list).".into())
        }
        [] => return Err("admin needs a command. Try 'orch-relay --help'.".into()),
        _ => {
            return Err(format!(
                "unknown admin command '{}'. Try 'orch-relay --help'.",
                w.join(" ")
            ))
        }
    };
    if a.confirm_lost && a.what != AdminWhat::KeysNew {
        return Err("--confirm-lost only goes with keys new.".into());
    }
    if a.dry_run
        && matches!(
            a.what,
            AdminWhat::WorkspacesList
                | AdminWhat::GroupsList
                | AdminWhat::KeysShow
                | AdminWhat::Name(_)
                | AdminWhat::KeysNew
                | AdminWhat::Partners(_)
        )
    {
        return Err("--dry-run only goes with remove and cleanup.".into());
    }
    Ok(a)
}

// ---------- start checks ----------

#[cfg(unix)]
pub fn is_root() -> bool {
    unsafe extern "C" {
        fn geteuid() -> u32;
    }
    // SAFETY: geteuid has no preconditions and cannot fail.
    unsafe { geteuid() == 0 }
}

#[cfg(not(unix))]
pub fn is_root() -> bool {
    false
}

/// Refuse root unless the flag or ORCH_RELAY_ALLOW_ROOT=1 says so.
pub fn check_root(allow_flag: bool, root: bool) -> Result<(), String> {
    let allow_env = std::env::var("ORCH_RELAY_ALLOW_ROOT").is_ok_and(|v| v == "1");
    if root && !allow_flag && !allow_env {
        return Err(
            "refusing to run as root: files in the data folder would belong to root. \
                    Run it as the service user (orch-relay), or pass --allow-root."
                .into(),
        );
    }
    Ok(())
}

/// Keeps the data folder to this process while it lives.
pub struct DataLock(std::fs::File);

impl Drop for DataLock {
    /// Release the lock itself, not only our handle: a child forked by another thread shares the open lock file
    /// until it execs, and closing our handle alone would keep the folder locked for that moment.
    fn drop(&mut self) {
        let _ = self.0.unlock();
    }
}

/// Take the data folder for this process, or say which process has it.
pub fn lock_data_dir(dir: &Path, name: &str) -> Result<DataLock, String> {
    std::fs::create_dir_all(dir).map_err(|e| format!("data folder {}: {e}", dir.display()))?;
    let path = dir.join(format!(".{name}.lock"));
    let f = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(&path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    match f.try_lock() {
        Ok(()) => {
            let _ = f.set_len(0);
            let _ = std::io::Write::write_all(&mut &f, std::process::id().to_string().as_bytes());
            Ok(DataLock(f))
        }
        Err(std::fs::TryLockError::WouldBlock) => {
            let pid = std::fs::read_to_string(&path).unwrap_or_default();
            Err(format!(
                "the data folder {} is in use by another {name} (process {}). Stop it first.",
                dir.display(),
                pid.trim()
            ))
        }
        Err(std::fs::TryLockError::Error(e)) => Err(format!("{}: {e}", path.display())),
    }
}

// ---------- admin client ----------

/// Read KEY=VALUE lines of ORCH_RELAY_* settings (comments and blank lines skipped, quotes around the value removed).
pub fn read_env_file(path: &Path) -> Result<HashMap<String, String>, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut m = HashMap::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let line = line.strip_prefix("export ").unwrap_or(line);
        let Some((k, v)) = line.split_once('=') else {
            continue;
        };
        let k = k.trim();
        if k.starts_with("ORCH_RELAY_") {
            m.insert(
                k.to_string(),
                v.trim().trim_matches('"').trim_matches('\'').to_string(),
            );
        }
    }
    Ok(m)
}

/// The admin address and token: the environment first, then the env file (`--env-file`, else /etc/orch-relay/env).
pub fn admin_target(a: &Admin) -> Result<(String, String), String> {
    let file = match &a.env_file {
        Some(p) => read_env_file(p)?,
        None => read_env_file(Path::new("/etc/orch-relay/env")).unwrap_or_default(),
    };
    let get = |k: &str| {
        std::env::var(k)
            .ok()
            .or_else(|| file.get(k).cloned())
            .filter(|v| !v.is_empty())
    };
    let token = match (
        get("ORCH_RELAY_ADMIN_TOKEN"),
        get("ORCH_RELAY_ADMIN_TOKEN_FILE"),
    ) {
        (Some(t), _) => t,
        (None, Some(f)) => std::fs::read_to_string(&f)
            .map_err(|e| {
                format!(
                    "admin token file {f}: {e}. Run it as the service user (sudo -u orch-relay)."
                )
            })?
            .trim()
            .to_string(),
        _ => {
            return Err(
                "no admin token: set ORCH_RELAY_ADMIN_TOKEN or ORCH_RELAY_ADMIN_TOKEN_FILE, \
                        or pass --env-file /etc/orch-relay/env."
                    .into(),
            )
        }
    };
    let url = match &a.admin_url {
        Some(u) => u.trim_end_matches('/').to_string(),
        None => {
            let listen = get("ORCH_RELAY_ADMIN_LISTEN").unwrap_or("127.0.0.1:8412".into());
            // the interface form (wt0:port) becomes that interface's address, never a host name lookup
            let addr = crate::listen::client_addr("ORCH_RELAY_ADMIN_LISTEN", &listen)?;
            format!("http://{addr}")
        }
    };
    Ok((url, token))
}

struct Client {
    http: reqwest::Client,
    url: String,
    token: String,
}

impl Client {
    async fn call(&self, method: reqwest::Method, path: &str) -> Result<(u16, Value), String> {
        self.call_with(method, path, None).await
    }

    async fn call_with(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<Value>,
    ) -> Result<(u16, Value), String> {
        let mut r = self
            .http
            .request(method, format!("{}{path}", self.url))
            .header("X-Orch-Admin", &self.token);
        if let Some(b) = body {
            r = r.json(&b);
        }
        let r = r
            .send()
            .await
            .map_err(|e| format!("cannot reach the relay admin port at {}: {e}", self.url))?;
        let s = r.status().as_u16();
        let v: Value = r.json().await.unwrap_or(Value::Null);
        if !(200..300).contains(&s) {
            let msg = v["message"]
                .as_str()
                .unwrap_or("the relay refused the request");
            return Err(format!("{msg} (HTTP {s})"));
        }
        Ok((s, v))
    }
}

fn n(v: &Value, k: &str) -> i64 {
    v[k].as_i64().unwrap_or(0)
}

fn plural(k: i64, one: &str, many: &str) -> String {
    format!("{k} {}", if k == 1 { one } else { many })
}

fn counts_line(v: &Value) -> String {
    [
        plural(n(v, "messages"), "message", "messages"),
        plural(n(v, "files"), "file", "files"),
        plural(n(v, "problems"), "problem report", "problem reports"),
        plural(
            n(v, "sub_log"),
            "subscriber log line",
            "subscriber log lines",
        ),
        plural(
            n(v, "subscribers"),
            "subscriber changed",
            "subscribers changed",
        ),
    ]
    .join(", ")
}

/// Run one admin command; returns the text to print.
pub async fn run_admin(a: Admin) -> Result<String, String> {
    let (url, token) = admin_target(&a)?;
    let c = Client {
        http: reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(300))
            // The admin token is a custom header: never let a redirect carry it to another host.
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .map_err(|e| e.to_string())?,
        url,
        token,
    };
    run_with(&c, a).await
}

/// Run against a given address and token (tests).
pub async fn run_admin_at(a: Admin, url: &str, token: &str) -> Result<String, String> {
    let c = Client {
        http: reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .map_err(|e| e.to_string())?,
        url: url.trim_end_matches('/').to_string(),
        token: token.to_string(),
    };
    run_with(&c, a).await
}

fn enc(s: &str) -> String {
    percent_encoding::utf8_percent_encode(s, percent_encoding::NON_ALPHANUMERIC).to_string()
}

async fn run_with(c: &Client, a: Admin) -> Result<String, String> {
    use reqwest::Method;
    let mut out = String::new();
    match a.what {
        AdminWhat::None => return Err("admin needs a command.".into()),
        AdminWhat::WorkspacesList => {
            let (_, v) = c.call(Method::GET, "/admin/api/workspaces").await?;
            let items = v["items"].as_array().cloned().unwrap_or_default();
            out.push_str(&format!(
                "{}\n",
                plural(items.len() as i64, "workspace", "workspaces")
            ));
            for w in items {
                out.push_str(&format!(
                    "{}  {}  group: {}  last seen: {}\n",
                    w["id"].as_str().unwrap_or(""),
                    w["name"].as_str().unwrap_or(""),
                    w["group"].as_str().unwrap_or("-"),
                    match &w["last_seen"] {
                        Value::Null => "never".to_string(),
                        Value::String(t) => t.clone(),
                        x => x.to_string(),
                    },
                ));
            }
        }
        AdminWhat::WorkspacesRemove(id) => {
            let p = format!("/admin/api/workspaces/{}", enc(&id));
            let (_, v) = c.call(Method::GET, &format!("{p}/removal")).await?;
            if v["dry_run"] != Value::Bool(true) {
                return Err(
                    "the server gave no preview; nothing was removed (is it an older version?)"
                        .into(),
                );
            }
            let name = v["name"].as_str().unwrap_or("").to_string();
            let what = counts_line(&v["removes"]);
            if a.dry_run {
                out.push_str(&format!(
                    "Dry run: removing {id} ({name}) would delete {what}.\n"
                ));
            } else {
                c.call(Method::DELETE, &p).await?;
                out.push_str(&format!("Removed {id} ({name}): {what}.\n"));
            }
        }
        AdminWhat::GroupsList => {
            let (_, v) = c.call(Method::GET, "/admin/api/groups").await?;
            let items = v["items"]
                .as_array()
                .or_else(|| v.as_array())
                .cloned()
                .unwrap_or_default();
            out.push_str(&format!(
                "{}\n",
                plural(items.len() as i64, "group", "groups")
            ));
            for g in items {
                let members = g["members"].as_array().map(|m| m.len()).unwrap_or(0);
                out.push_str(&format!(
                    "{}  {}  {}\n",
                    g["id"].as_str().unwrap_or(""),
                    g["name"].as_str().unwrap_or(""),
                    plural(members as i64, "workspace", "workspaces")
                ));
            }
            let (_, v) = c.call(Method::GET, "/admin/api/talk-limits").await?;
            for p in v["items"].as_array().into_iter().flatten() {
                out.push_str(&format!(
                    "No group talk: {} and {}\n",
                    p["a"].as_str().unwrap_or(""),
                    p["b"].as_str().unwrap_or("")
                ));
            }
        }
        AdminWhat::GroupsTalk(x, y, talk) => {
            c.call_with(
                Method::PUT,
                "/admin/api/talk-limits",
                Some(serde_json::json!({"a": x, "b": y, "talk": talk})),
            )
            .await?;
            out.push_str(&if talk {
                format!("{x} and {y} may talk through their group again.\n")
            } else {
                format!("{x} and {y} may no longer talk through their group. Pair rules are unchanged.\n")
            });
        }
        AdminWhat::GroupsRemove(id) => {
            let (_, v) = c.call(Method::GET, "/admin/api/groups").await?;
            let items = v["items"]
                .as_array()
                .or_else(|| v.as_array())
                .cloned()
                .unwrap_or_default();
            let Some(g) = items.iter().find(|g| g["id"].as_str() == Some(id.as_str())) else {
                return Err(format!("No such group: {id}."));
            };
            let name = g["name"].as_str().unwrap_or("");
            let members = g["members"].as_array().map(|m| m.len()).unwrap_or(0);
            if a.dry_run {
                out.push_str(&format!(
                    "Dry run: removing group {id} ({name}) would take {} out of it; they stay.\n",
                    plural(members as i64, "workspace", "workspaces")
                ));
            } else {
                c.call(Method::DELETE, &format!("/admin/api/groups/{}", enc(&id)))
                    .await?;
                out.push_str(&format!(
                    "Removed group {id} ({name}); its {} stay, outside any group.\n",
                    plural(members as i64, "workspace", "workspaces")
                ));
            }
        }
        AdminWhat::Cleanup => {
            if a.dry_run {
                let (_, v) = c.call(Method::POST, "/admin/api/cleanup?dry_run=1").await?;
                out.push_str(&format!(
                    "Dry run: the clean-up would delete {}.\n",
                    counts_line(&v["removes"])
                ));
            } else {
                let (_, v) = c.call(Method::POST, "/admin/api/cleanup").await?;
                out.push_str(&format!("Cleaned up: {}.\n", counts_line(&v["removed"])));
            }
        }
        AdminWhat::Partners(p) => out.push_str(&partners_cmd(c, p).await?),
        AdminWhat::KeysShow => {
            let (_, v) = c.call(Method::GET, "/admin/api/relay-card").await?;
            out.push_str(&keys_text(&v));
        }
        AdminWhat::Name(name) => {
            let (_, v) = c
                .call_with(
                    Method::PUT,
                    "/admin/api/relay-card",
                    Some(serde_json::json!({ "name": name })),
                )
                .await?;
            out.push_str(&format!(
                "Partners see this relay as: {}\nPartners you are connected with see it within a day.\n",
                v["name"].as_str().unwrap_or("")
            ));
        }
        AdminWhat::KeysNew => {
            let (_, v) = c
                .call_with(
                    Method::POST,
                    "/admin/api/relay-keys/new",
                    Some(serde_json::json!({"confirm": "lost"})),
                )
                .await?;
            out.push_str(
                "Made new relay keys. Every partner must connect again and compare the new code.\n",
            );
            out.push_str(&keys_text(&v));
        }
    }
    Ok(out)
}

const SHOWN: [(&str, &str); 7] = [
    ("needs_you", "Compare the code"),
    ("waiting_them", "Waiting for them"),
    ("connected", "Connected"),
    ("paused_us", "Paused by you"),
    ("paused_them", "Paused by them"),
    ("removed", "Removed"),
    ("blocked", "Blocked"),
];

fn shown_words(v: &Value) -> &'static str {
    let s = v["shown"].as_str().unwrap_or("");
    SHOWN
        .iter()
        .find(|(k, _)| *k == s)
        .map(|x| x.1)
        .unwrap_or("Unknown")
}

fn partner_line(p: &Value) -> String {
    let s = |k: &str| p[k].as_str().unwrap_or("").to_string();
    format!(
        "{}  {}  {}  {}\n    their code: {}\n",
        s("id"),
        s("name"),
        s("origin"),
        shown_words(p),
        s("their_code")
    )
}

/// One link in the terminal: what passes, and its state.
fn link_line(l: &Value) -> String {
    let who = |k: &str| match &l[k] {
        Value::Null => "-".to_string(),
        w => format!(
            "{} ({})",
            w["name"].as_str().unwrap_or(""),
            w["id"].as_str().unwrap_or("")
        ),
    };
    let arrow = match (l["passes_out"] == true, l["passes_in"] == true) {
        (true, true) => "<->",
        (true, false) => "->",
        (false, true) => "<-",
        _ => "--",
    };
    let state = match l["state"].as_str().unwrap_or("") {
        "live" => "live",
        "offer" => "their offer: answer it",
        "waiting_them" => "waits for their admin",
        "waiting" => "waits: a pause, or their relay does not know your choice yet",
        "off" => "off here",
        "off_them" => "off on their side",
        "declined" => "declined",
        "refused" => "their relay refused it",
        "key_changed" => "your workspace has a new key: switch it off and share it again",
        _ => "nothing passes: the directions do not match",
    };
    format!(
        "{}  {} {arrow} {}  {state}\n",
        l["id"].as_str().unwrap_or(""),
        who("ours"),
        who("theirs")
    )
}

async fn partners_cmd(c: &Client, p: Partners) -> Result<String, String> {
    use reqwest::Method;
    let mut out = String::new();
    match p {
        Partners::List => {
            let (_, v) = c.call(Method::GET, "/admin/api/partners").await?;
            let items = v["items"].as_array().cloned().unwrap_or_default();
            out.push_str(&format!(
                "Your relay's code: {}\n",
                v["our_code"].as_str().unwrap_or("")
            ));
            out.push_str(&format!(
                "{}\n",
                plural(items.len() as i64, "partner", "partners")
            ));
            for p in &items {
                out.push_str(&partner_line(p));
            }
            for i in v["invites"].as_array().into_iter().flatten() {
                out.push_str(&format!(
                    "invite {}  {}  open until {}\n",
                    i["id"].as_str().unwrap_or(""),
                    i["label"].as_str().unwrap_or(""),
                    i["expires_at"].as_str().unwrap_or("")
                ));
            }
        }
        Partners::Invite(label) => {
            let (_, v) = c
                .call_with(
                    Method::POST,
                    "/admin/api/partners/invites",
                    Some(serde_json::json!({"label": label})),
                )
                .await?;
            out.push_str(&format!(
                "Send this invite text to the other relay's admin (it works once, until {}):\n\n{}\n\nThen call them and read your codes to each other. Your code: {}\n",
                v["expires_at"].as_str().unwrap_or(""),
                v["text"].as_str().unwrap_or(""),
                v["our_code"].as_str().unwrap_or("")
            ));
        }
        Partners::Accept(text) => {
            let (_, v) = c
                .call_with(
                    Method::POST,
                    "/admin/api/partners/accept",
                    Some(serde_json::json!({"invite": text})),
                )
                .await?;
            out.push_str(&format!(
                "{} ({}) is waiting. Call their admin and read your codes to each other.\n  their code: {}\n  your code:  {}\nWhen they match: orch-relay admin partners confirm {}\n",
                v["name"].as_str().unwrap_or(""),
                v["origin"].as_str().unwrap_or(""),
                v["their_code"].as_str().unwrap_or(""),
                v["our_code"].as_str().unwrap_or(""),
                v["id"].as_str().unwrap_or("")
            ));
        }
        Partners::Act(id, act) => {
            let (_, v) = c
                .call(
                    Method::POST,
                    &format!("/admin/api/partners/{}/{}", enc(&id), enc(&act)),
                )
                .await?;
            out.push_str(&partner_line(&v));
            if v["told"] == Value::Bool(false) {
                out.push_str(&format!(
                    "Done on this relay. Their relay could not be told now ({}).\n",
                    v["last_fail"].as_str().unwrap_or("no answer")
                ));
            }
        }
        Partners::Links(id) => {
            let (_, v) = c
                .call(Method::GET, &format!("/admin/api/partners/{}", enc(&id)))
                .await?;
            let links = v["links"].as_array().cloned().unwrap_or_default();
            out.push_str(&format!(
                "{}\n",
                plural(links.len() as i64, "link", "links")
            ));
            for l in &links {
                out.push_str(&link_line(l));
            }
        }
        Partners::Link {
            id,
            link,
            workspace,
            send,
            receive,
        } => {
            let path = match &link {
                None => format!("/admin/api/partners/{}/links", enc(&id)),
                Some(l) => format!("/admin/api/partners/{}/links/{}", enc(&id), enc(l)),
            };
            let mut b = serde_json::json!({"send": send, "receive": receive});
            if !workspace.is_empty() {
                b["workspace"] = workspace.into();
            }
            let (_, v) = c.call_with(Method::POST, &path, Some(b)).await?;
            out.push_str(&link_line(&v));
            if v["told"] == Value::Bool(false) {
                out.push_str("Done on this relay. Their relay did not take it now; see partners links and partners log.\n");
            }
        }
        Partners::Log => {
            let r = c
                .http
                .get(format!("{}/admin/api/partners/log.csv", c.url))
                .header("X-Orch-Admin", &c.token)
                .send()
                .await
                .map_err(|e| e.to_string())?;
            if !r.status().is_success() {
                return Err(format!("the server answered {}", r.status().as_u16()));
            }
            out.push_str(&r.text().await.map_err(|e| e.to_string())?);
        }
    }
    Ok(out)
}

fn keys_text(v: &Value) -> String {
    let s = |k: &str| v[k].as_str().unwrap_or("").to_string();
    match v["state"].as_str() {
        Some("ready") => format!(
            "Your relay's code: {}\nName: {}\nAddress: {}\nRelay id: {}\nKeys made: {}\nBack up the database and the master key together: the keys are sealed in the database.\n",
            s("fingerprint"),
            s("name"),
            s("origin"),
            s("relay_id"),
            s("created_at")
        ),
        Some("lost") => "This relay's keys are lost (missing, or the master key cannot open them). No relay card is served.\nRestore the database and the master key from a backup, or run: orch-relay admin keys new --confirm-lost\n".into(),
        _ => "This relay has no keys yet; they are made when the server starts.\n".into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(a: &[&str]) -> Result<Cmd, String> {
        parse(&a.iter().map(|s| s.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn help_and_version_never_serve() {
        for a in [
            &["--help"][..],
            &["-h"],
            &["help"],
            &["admin", "--help"],
            &["--allow-root", "-h"],
        ] {
            assert_eq!(p(a), Ok(Cmd::Help), "{a:?}");
        }
        assert_eq!(p(&["--version"]), Ok(Cmd::Version));
        assert_eq!(p(&["-V"]), Ok(Cmd::Version));
        assert!(HELP.contains("--help") && HELP.contains("workspaces remove"));
    }

    #[test]
    fn serve_and_unknown() {
        assert_eq!(p(&[]), Ok(Cmd::Serve { allow_root: false }));
        assert_eq!(p(&["--allow-root"]), Ok(Cmd::Serve { allow_root: true }));
        for a in [
            &["--hepl"][..],
            &["serve"],
            &["-x"],
            &["--allow-root", "x"],
            &["admin", "x"],
            &["admin"],
            &["admin", "workspaces", "list", "--force"],
            &["admin", "workspaces", "remove"],
            &["admin", "workspaces", "list", "--dry-run"],
            &["admin", "keys", "new"],
            &["admin", "name"],
            &["admin", "name", "set"],
            &["admin", "name", "clear", "--dry-run"],
            &["admin", "keys", "show", "--confirm-lost"],
            &["admin", "keys", "show", "--dry-run"],
            &["admin", "partners", "accept"],
            &["admin", "partners", "pause"],
            &["admin", "partners", "list", "--dry-run"],
            &["admin", "partners", "x", "pt_1"],
        ] {
            assert!(p(a).is_err(), "{a:?}");
        }
        assert!(p(&["--hepl"]).unwrap_err().contains("--hepl"));
    }

    #[test]
    fn admin_commands() {
        let a = |x: &[&str]| match p(x).unwrap() {
            Cmd::Admin(a) => a,
            c => panic!("{c:?}"),
        };
        assert_eq!(
            a(&["admin", "workspaces", "list"]).what,
            AdminWhat::WorkspacesList
        );
        let r = a(&["admin", "workspaces", "remove", "ws_abc", "--dry-run"]);
        assert_eq!(
            (r.what, r.dry_run),
            (AdminWhat::WorkspacesRemove("ws_abc".into()), true)
        );
        assert_eq!(
            a(&["admin", "groups", "remove", "g1"]).what,
            AdminWhat::GroupsRemove("g1".into())
        );
        assert_eq!(
            a(&[
                "admin",
                "partners",
                "accept",
                "orch-partner:1:https://r.example:rl_a:X:pi_b:s"
            ])
            .what,
            AdminWhat::Partners(Partners::Accept(
                "orch-partner:1:https://r.example:rl_a:X:pi_b:s".into()
            ))
        );
        assert_eq!(
            a(&["admin", "partners", "block", "pt_1"]).what,
            AdminWhat::Partners(Partners::Act("pt_1".into(), "block".into()))
        );
        assert_eq!(
            a(&["admin", "partners", "invite", "Acme", "AG"]).what,
            AdminWhat::Partners(Partners::Invite(Some("Acme AG".into())))
        );
        let link = |link: Option<&str>, ws: &str, send, receive| {
            AdminWhat::Partners(Partners::Link {
                id: "pt_1".into(),
                link: link.map(String::from),
                workspace: ws.into(),
                send,
                receive,
            })
        };
        assert_eq!(
            a(&["admin", "partners", "link", "pt_1", "ws_1", "both"]).what,
            link(None, "ws_1", true, true)
        );
        assert_eq!(
            a(&["admin", "partners", "link", "pt_1", "fl_1", "ws_1", "receive"]).what,
            link(Some("fl_1"), "ws_1", false, true)
        );
        assert_eq!(
            a(&["admin", "partners", "unlink", "pt_1", "fl_1"]).what,
            link(Some("fl_1"), "", false, false)
        );
        for bad in [
            &["admin", "partners", "links"][..],
            &["admin", "partners", "link", "pt_1", "ws_1"],
            &["admin", "partners", "link", "pt_1", "both"],
            &["admin", "partners", "unlink", "pt_1"],
        ] {
            assert!(p(bad).is_err(), "{bad:?}");
        }
        let c = a(&["admin", "--env-file", "/x/env", "cleanup", "--dry-run"]);
        assert_eq!(
            (c.what, c.dry_run, c.env_file),
            (AdminWhat::Cleanup, true, Some("/x/env".into()))
        );
    }

    #[test]
    fn root_is_refused_unless_allowed() {
        assert!(check_root(false, true).is_err());
        assert!(check_root(true, true).is_ok());
        assert!(check_root(false, false).is_ok());
    }

    #[test]
    fn data_folder_lock_is_exclusive() {
        let d = tempfile::tempdir().unwrap();
        let first = lock_data_dir(d.path(), "orch-relay").unwrap();
        let e = lock_data_dir(d.path(), "orch-relay").err().unwrap();
        assert!(e.contains("in use by another orch-relay"), "{e}");
        assert!(e.contains(&std::process::id().to_string()), "{e}");
        drop(first);
        assert!(lock_data_dir(d.path(), "orch-relay").is_ok());
    }

    #[test]
    fn lock_released_while_a_forked_child_still_holds_the_file() {
        // A process spawned by another thread shares the open lock file until it execs (ORCH-3188); a second
        // handle to the same open file stands in for that child, deterministically.
        let d = tempfile::tempdir().unwrap();
        let l = lock_data_dir(d.path(), "orch-relay").unwrap();
        let child_copy = l.0.try_clone().unwrap();
        drop(l);
        assert!(lock_data_dir(d.path(), "orch-relay").is_ok());
        drop(child_copy);
    }
}
