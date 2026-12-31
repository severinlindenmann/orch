//! Command line of `orch-publish`: help, version, the start checks (root, ports, data folder) and the admin commands
//! (`orch-publish admin ...`), which talk to the running server's admin port with the admin token.

use http_body_util::BodyExt;
use serde_json::Value;
use std::collections::HashMap;
use std::path::{Path, PathBuf};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// The commit the release build was made from (`ORCH_RELEASE`), `dev` for a local build.
pub fn commit() -> &'static str {
    option_env!("ORCH_RELEASE").unwrap_or("dev")
}

/// `orch-publish 0.2.0 (1a2b3c4d)`: the update command compares this line with the published version.
pub fn version_text() -> String {
    format!("orch-publish {} ({})", VERSION, commit())
}

pub const HELP: &str = "\
orch-publish: the orch publish server (private file links and small apps).

Usage:
  orch-publish [--allow-root]          start the server (settings come from ORCH_PUBLISH_* environment variables)
  orch-publish admin <command>         manage a running server through its admin port
  orch-publish --help | -h             show this help
  orch-publish --version | -V          show the version

Admin commands:
  workspaces list                      list the workspaces with their file and app counts
  workspaces remove <id> [--dry-run]   delete a workspace with its files and apps
  apps move <name> <workspace id> [--dry-run]
                                       give an app to another workspace; its name, code, data and
                                       variables stay. Says the ORCH_PUBLISH_APP_HOSTS line to change
                                       when the app has its own host name.
  apps set <name> [--memory 512MB] [--cpus 1] [--awake on|off] [--backup on|off]
                                       what one app may use (128MB to 2GB, 0.5 to 2 processors; a running app
                                       restarts), whether it never sleeps, and a sealed backup of its data every
                                       day. Without options: says what is set. An app with --awake or
                                       --backup on does not expire.
  apps backup <name>                   back the app's data up now
  apps backups <name>                  list its backups (they stay 30 days after an app is deleted)
  apps restore <name> <backup id> [--start] [--other-workspace]
  apps restore <name> --file <path> [--start]
                                       put a backup in the place of the app's data. The app is stopped and
                                       stays stopped without --start; a backup another workspace made
                                       under this name needs --other-workspace; the data it had is kept for a week.
  (publish has no groups; groups live on the relay: orch-relay admin groups ...)

Admin options:
  --env-file <path>                    read ORCH_PUBLISH_* settings from this file
                                       (default: /etc/orch-publish/env when it exists and can be read)
  --admin-url <url>                    admin address (default: http://<ORCH_PUBLISH_ADMIN_LISTEN>, 127.0.0.1:8411)
  --dry-run                            only say what would be removed or moved

The admin token comes from ORCH_PUBLISH_ADMIN_TOKEN, ORCH_PUBLISH_ADMIN_TOKEN_FILE, /etc/orch-publish/admin-token or
<data folder>/admin-token; the admin commands only read it, never make one.

Start checks: the server refuses to start as root (pass --allow-root or set ORCH_PUBLISH_ALLOW_ROOT=1 to allow it;
ORCH_PUBLISH_SANDBOX=systemd allows it too, as that sandbox needs root), when ORCH_PUBLISH_SANDBOX is
anything but container, systemd or empty, when its ports are taken, or when another orch-publish uses the same data folder.
";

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
    pub env_file: Option<PathBuf>,
    pub admin_url: Option<String>,
}

#[derive(Debug, PartialEq, Eq, Default)]
pub enum AdminWhat {
    #[default]
    None,
    WorkspacesList,
    WorkspacesRemove(String),
    AppsMove {
        name: String,
        to: String,
    },
    AppsSet {
        name: String,
        /// the body for the server; empty = only show
        change: Value,
    },
    AppsBackup(String),
    AppsBackups(String),
    AppsRestore {
        name: String,
        body: Value,
    },
}

fn on_off(k: &str, v: &str) -> Result<bool, String> {
    match v {
        "on" => Ok(true),
        "off" => Ok(false),
        _ => Err(format!("{k} is on or off.")),
    }
}

fn unknown(a: &str) -> String {
    format!("unknown argument '{a}'. Try 'orch-publish --help'.")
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
    let mut set = serde_json::Map::new();
    let (mut file, mut start, mut other) = (None::<String>, false, false);
    let mut it = args.iter();
    while let Some(x) = it.next() {
        match x.as_str() {
            "--dry-run" => a.dry_run = true,
            "--env-file" => a.env_file = Some(it.next().ok_or("--env-file needs a path.")?.into()),
            "--admin-url" => {
                a.admin_url = Some(it.next().ok_or("--admin-url needs an address.")?.clone())
            }
            "--memory" => {
                let v = it
                    .next()
                    .ok_or("--memory needs a size, for example 512MB.")?;
                let b = crate::s3::parse_size(v)
                    .filter(|b| v.to_ascii_uppercase().ends_with('B') && b % (1 << 20) == 0)
                    .ok_or("--memory needs a size in whole MB, for example 512MB.")?;
                set.insert("memory_mb".into(), (b >> 20).into());
            }
            "--cpus" => {
                let v = it.next().ok_or("--cpus needs a number, for example 1.")?;
                let n: f64 = v
                    .parse()
                    .map_err(|_| "--cpus needs a number, for example 1.")?;
                set.insert("cpus".into(), n.into());
            }
            "--awake" | "--backup" => {
                let v = it.next().ok_or(format!("{x} needs on or off."))?;
                set.insert(x[2..].into(), on_off(x, v)?.into());
            }
            "--file" => file = Some(it.next().ok_or("--file needs a path.")?.clone()),
            "--start" => start = true,
            "--other-workspace" => other = true,
            s if s.starts_with('-') => return Err(unknown(s)),
            s => words.push(s.to_string()),
        }
    }
    let w: Vec<&str> = words.iter().map(String::as_str).collect();
    a.what = match w.as_slice() {
        ["workspaces", "list"] => AdminWhat::WorkspacesList,
        ["workspaces", "remove", id] => AdminWhat::WorkspacesRemove(id.to_string()),
        ["workspaces", "remove"] => {
            return Err("remove needs a workspace id (see 'workspaces list').".into())
        }
        ["apps", "move", name, to] => AdminWhat::AppsMove {
            name: name.to_string(),
            to: to.to_string(),
        },
        ["apps", "move", ..] => return Err(
            "move needs an app name and the workspace id to move it to (see 'workspaces list')."
                .into(),
        ),
        ["apps", "set", name] => AdminWhat::AppsSet {
            name: name.to_string(),
            change: Value::Object(std::mem::take(&mut set)),
        },
        ["apps", "backup", name] => AdminWhat::AppsBackup(name.to_string()),
        ["apps", "backups", name] => AdminWhat::AppsBackups(name.to_string()),
        ["apps", "restore", name, rest @ ..] if rest.len() <= 1 => {
            let mut b = serde_json::Map::new();
            match (rest.first(), file.take()) {
                (Some(id), None) => b.insert("id".into(), (*id).into()),
                (None, Some(f)) => b.insert("file".into(), f.into()),
                _ => return Err(
                    "restore needs one backup: an id (see 'apps backups <name>') or --file <path>."
                        .into(),
                ),
            };
            b.insert("start".into(), std::mem::take(&mut start).into());
            if std::mem::take(&mut other) {
                b.insert("other_workspace".into(), true.into());
            }
            AdminWhat::AppsRestore {
                name: name.to_string(),
                body: Value::Object(b),
            }
        }
        ["groups", ..] => {
            return Err(
                "publish has no groups; use 'orch-relay admin groups ...' on the relay.".into(),
            )
        }
        [] => return Err("admin needs a command. Try 'orch-publish --help'.".into()),
        _ => {
            return Err(format!(
                "unknown admin command '{}'. Try 'orch-publish --help'.",
                w.join(" ")
            ))
        }
    };
    if a.dry_run
        && !matches!(
            a.what,
            AdminWhat::WorkspacesRemove(_) | AdminWhat::AppsMove { .. }
        )
    {
        return Err("--dry-run only goes with remove or move.".into());
    }
    if !set.is_empty() {
        return Err("--memory, --cpus, --awake and --backup only go with 'apps set'.".into());
    }
    if file.is_some() || start || other {
        return Err("--file, --start and --other-workspace only go with 'apps restore'.".into());
    }
    Ok(a)
}

/// What is set for an app and how its backups stand.
pub fn ops_text(name: &str, o: &Value) -> String {
    let on = |v: &Value| if v == &Value::Bool(true) { "on" } else { "off" };
    let mut s = format!(
        "{name}: memory {} MB, {} processors, stay awake {}, daily backup {}.\n",
        o["memory_mb"],
        o["cpus"],
        on(&o["stay_awake"]),
        on(&o["backup"]["on"])
    );
    if let Some(at) = o["last_end"]["at"].as_str() {
        s.push_str(&format!(
            "It last ended by itself at {at}: {}.\n",
            o["last_end"]["why"].as_str().unwrap_or("")
        ));
    }
    match o["backup"]["last_at"].as_str() {
        Some(at) => s.push_str(&format!(
            "Last backup: {at}, {}.\n",
            if o["backup"]["off_server"] == Value::Bool(true) {
                "also in S3"
            } else {
                "only on this server"
            }
        )),
        None if on(&o["backup"]["on"]) == "on" => s.push_str("No backup yet.\n"),
        None => {}
    }
    if o["backup"]["late"] == Value::Bool(true) {
        s.push_str("LATE: no good backup for more than 36 hours.\n");
    }
    if let Some(e) = o["backup"]["error"].as_str() {
        s.push_str(&format!("The last backup failed: {e}\n"));
    }
    s
}

/// The words of a move answer (preview or done): what stays, what the old workspace loses, the host lines.
pub fn move_text(v: &Value, dry_run: bool) -> String {
    let s = |k: &str| v[k].as_str().unwrap_or("").to_string();
    let who = |id: String, n: String| {
        if n.is_empty() {
            id
        } else {
            format!("{id} ({n})")
        }
    };
    let (from, to) = (who(s("from"), s("from_name")), who(s("to"), s("to_name")));
    let mut out = if dry_run {
        format!(
            "Dry run: app {} would move from {from} to {to}.\n",
            s("name")
        )
    } else {
        format!("Moved app {} from {from} to {to}.\n", s("name"))
    };
    out.push_str("It keeps its name, code, data and variables; it is not restarted.\n");
    if v["link_reset"] == Value::Bool(true) {
        out.push_str(
            "Its private link stops working: the new workspace makes a new one (orch publish settings <app> --new-token).\n",
        );
    }
    if v["open_address_reset"] == Value::Bool(true) {
        out.push_str("Its private-network address changes: the new workspace sees the new one in its list.\n");
    }
    if let Some(d) = v["domain_removed"].as_str() {
        out.push_str(&format!(
            "Its own domain {d} stops answering: the new workspace adds it again in the app's settings.\n"
        ));
    }
    for h in v["hosts"].as_array().into_iter().flatten() {
        let host = h["host"].as_str().unwrap_or("");
        if h["ready"] == Value::Bool(true) {
            out.push_str(&format!(
                "Host name {host}: ORCH_PUBLISH_APP_HOSTS already names the new workspace; it answers once the move is done.\n"
            ));
            continue;
        }
        out.push_str(&format!(
            "Host name {host} answers nothing until ORCH_PUBLISH_APP_HOSTS has\n  {}\ninstead of\n  {}\nand orch-publish is restarted.\n",
            h["line_after"].as_str().unwrap_or(""),
            h["line_now"].as_str().unwrap_or("")
        ));
    }
    out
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

/// Refuse root unless the flag or ORCH_PUBLISH_ALLOW_ROOT=1 says so.
pub fn check_root(allow_flag: bool, root: bool) -> Result<(), String> {
    let allow_env = std::env::var("ORCH_PUBLISH_ALLOW_ROOT").is_ok_and(|v| v == "1");
    // The systemd sandbox starts system units (systemd-run), which needs root: that setting is the permission.
    let systemd = crate::config::sandbox() == Ok(crate::config::Sandbox::Systemd);
    if root && !allow_flag && !allow_env && !systemd {
        return Err(
            "refusing to run as root: files in the data folder would belong to root. \
                    Run it as the service user, or pass --allow-root."
                .into(),
        );
    }
    Ok(())
}

/// The data folder from the environment, without reading or writing anything.
pub fn data_dir_from_env() -> PathBuf {
    PathBuf::from(crate::config::var("DATA_DIR").unwrap_or_else(|| "/var/lib/orch-publish".into()))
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

/// Read KEY=VALUE lines of ORCH_PUBLISH_* / PUBLISH_* settings (comments and blank lines skipped, quotes removed).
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
        if k.starts_with("ORCH_PUBLISH_") || k.starts_with("PUBLISH_") {
            m.insert(
                k.to_string(),
                v.trim().trim_matches('"').trim_matches('\'').to_string(),
            );
        }
    }
    Ok(m)
}

/// The admin address and token: the environment first, then the env file. Reads the token, never makes one.
pub fn admin_target(a: &Admin) -> Result<(String, String), String> {
    let file = match &a.env_file {
        Some(p) => read_env_file(p)?,
        None => read_env_file(Path::new("/etc/orch-publish/env")).unwrap_or_default(),
    };
    let get = |k: &str| {
        let names = [format!("ORCH_PUBLISH_{k}"), format!("PUBLISH_{k}")];
        names
            .iter()
            .find_map(|n| std::env::var(n).ok().filter(|v| !v.trim().is_empty()))
            .or_else(|| {
                names
                    .iter()
                    .find_map(|n| file.get(n).cloned().filter(|v| !v.trim().is_empty()))
            })
    };
    let data_dir = PathBuf::from(get("DATA_DIR").unwrap_or_else(|| "/var/lib/orch-publish".into()));
    let token = match get("ADMIN_TOKEN") {
        Some(t) => t.trim().to_string(),
        None => {
            let files = [
                get("ADMIN_TOKEN_FILE")
                    .map(PathBuf::from)
                    .unwrap_or_else(|| PathBuf::from("/etc/orch-publish/admin-token")),
                data_dir.join("admin-token"),
            ];
            files
                .iter()
                .find_map(|f| std::fs::read_to_string(f).ok())
                .map(|t| t.trim().to_string())
                .filter(|t| !t.is_empty())
                .ok_or_else(|| {
                    format!(
                        "no admin token found (ORCH_PUBLISH_ADMIN_TOKEN, {}, {}). \
                         Run it as the service user, or pass --env-file.",
                        files[0].display(),
                        files[1].display()
                    )
                })?
        }
    };
    let url = match &a.admin_url {
        Some(u) => u.trim_end_matches('/').to_string(),
        None => {
            let listen = get("ADMIN_LISTEN").unwrap_or("127.0.0.1:8411".into());
            // the interface form (wt0:port) becomes that interface's address, never a host name lookup
            let addr = crate::listen::client_addr("ORCH_PUBLISH_ADMIN_LISTEN", &listen)?;
            format!("http://{addr}")
        }
    };
    Ok((url, token))
}

struct Client {
    http: crate::Http,
    url: String,
    token: String,
}

impl Client {
    async fn call(&self, method: &str, path: &str) -> Result<Value, String> {
        self.call_with(method, path, None).await
    }

    async fn call_with(
        &self,
        method: &str,
        path: &str,
        body: Option<Value>,
    ) -> Result<Value, String> {
        let mut b = axum::http::Request::builder()
            .method(method)
            .uri(format!("{}{path}", self.url))
            .header("x-orch-admin", &self.token);
        let body = match body {
            Some(v) => {
                b = b.header("content-type", "application/json");
                axum::body::Body::from(v.to_string())
            }
            None => axum::body::Body::empty(),
        };
        let req = b.body(body).map_err(|e| e.to_string())?;
        let r = self
            .http
            .request(req)
            .await
            .map_err(|e| format!("cannot reach the publish admin port at {}: {e}", self.url))?;
        let s = r.status().as_u16();
        let body = r
            .into_body()
            .collect()
            .await
            .map_err(|e| e.to_string())?
            .to_bytes();
        let v: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
        if !(200..300).contains(&s) {
            let msg = v["message"]
                .as_str()
                .unwrap_or("the server refused the request");
            return Err(format!("{msg} (HTTP {s})"));
        }
        Ok(v)
    }
}

fn plural(k: i64, one: &str, many: &str) -> String {
    format!("{k} {}", if k == 1 { one } else { many })
}

/// Run one admin command against the configured server; returns the text to print.
pub async fn run_admin(a: Admin) -> Result<String, String> {
    let (url, token) = admin_target(&a)?;
    run_admin_at(a, &url, &token).await
}

fn backup_line(b: &Value) -> String {
    let yes = |k: &str| b[k] == Value::Bool(true);
    let place = match (yes("on_server"), yes("off_server")) {
        (true, true) => "on this server and in S3",
        (false, true) => "in S3",
        _ => "only on this server",
    };
    let note = b["note"].as_str().filter(|n| !n.is_empty());
    format!(
        "{}  {}  {}  {} MB  {place}{}\n",
        b["id"].as_str().unwrap_or(""),
        b["created_at"].as_str().unwrap_or(""),
        b["workspace"].as_str().unwrap_or(""),
        (b["size"].as_i64().unwrap_or(0) + (1 << 20) - 1) >> 20,
        note.map(|n| format!("  ({n})")).unwrap_or_default()
    )
}

fn enc(s: &str) -> String {
    s.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b == b'_' || b == b'-' {
                (b as char).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

/// Run against a given address and token.
pub async fn run_admin_at(a: Admin, url: &str, token: &str) -> Result<String, String> {
    let c = Client {
        http: hyper_util::client::legacy::Client::builder(hyper_util::rt::TokioExecutor::new())
            .build_http(),
        url: url.trim_end_matches('/').to_string(),
        token: token.to_string(),
    };
    let mut out = String::new();
    match a.what {
        AdminWhat::None => return Err("admin needs a command.".into()),
        AdminWhat::WorkspacesList => {
            let mut items = vec![];
            let mut after: Option<String> = None;
            loop {
                let p = match &after {
                    Some(n) => format!("/admin/api/workspaces?limit=100&after={}", enc(n)),
                    None => "/admin/api/workspaces?limit=100".to_string(),
                };
                let v = c.call("GET", &p).await?;
                items.extend(v["items"].as_array().cloned().unwrap_or_default());
                match v["next"].as_str() {
                    Some(n) if !n.is_empty() && items.len() < 100_000 => {
                        after = Some(n.to_string())
                    }
                    _ => break,
                }
            }
            out.push_str(&format!(
                "{}\n",
                plural(items.len() as i64, "workspace", "workspaces")
            ));
            for w in items {
                out.push_str(&format!(
                    "{}  {}  {}  {}\n",
                    w["id"].as_str().unwrap_or(""),
                    w["name"].as_str().unwrap_or(""),
                    plural(w["files"].as_i64().unwrap_or(0), "file", "files"),
                    plural(w["apps"].as_i64().unwrap_or(0), "app", "apps"),
                ));
            }
        }
        AdminWhat::WorkspacesRemove(id) => {
            let p = format!("/admin/api/workspaces/{}", enc(&id));
            let v = c.call("GET", &format!("{p}/removal")).await?;
            if v["dry_run"] != Value::Bool(true) {
                return Err(
                    "the server gave no preview; nothing was removed (is it an older version?)"
                        .into(),
                );
            }
            let name = v["name"].as_str().unwrap_or("").to_string();
            let what = format!(
                "{}, {}",
                plural(v["removes"]["files"].as_i64().unwrap_or(0), "file", "files"),
                plural(v["removes"]["apps"].as_i64().unwrap_or(0), "app", "apps")
            );
            if a.dry_run {
                out.push_str(&format!(
                    "Dry run: removing {id} ({name}) would delete {what}.\n"
                ));
            } else {
                c.call("DELETE", &p).await?;
                out.push_str(&format!("Removed {id} ({name}): {what}.\n"));
            }
        }
        AdminWhat::AppsMove { name, to } => {
            let p = format!("/admin/api/apps/{}/move", enc(&name));
            let v = c.call("GET", &format!("{p}?to={}", enc(&to))).await?;
            if v["dry_run"] != Value::Bool(true) {
                return Err(
                    "the server gave no preview; nothing was moved (is it an older version?)"
                        .into(),
                );
            }
            let v = if a.dry_run {
                v
            } else {
                c.call_with("POST", &p, Some(serde_json::json!({ "to": to })))
                    .await?
            };
            out.push_str(&move_text(&v, a.dry_run));
        }
        AdminWhat::AppsSet { name, change } => {
            let p = format!("/admin/api/apps/{}/ops", enc(&name));
            let turned_off = change["awake"] == false || change["backup"] == false;
            let v = c.call_with("PATCH", &p, Some(change)).await?;
            out.push_str(&ops_text(&name, &v));
            if v["restarted"] == Value::Bool(true) {
                out.push_str("The app was restarted with its new limits.\n");
            } else if v["status"] == "failed" {
                out.push_str("The app does not run now: see its log.\n");
            }
            if turned_off && v["stay_awake"] != true && v["backup"]["on"] != true {
                out.push_str("It has no end date: its workspace can set one again.\n");
            }
            if let Some(k) = v["key_file"].as_str() {
                out.push_str(&format!(
                    "Keep a copy of the key {k} somewhere off this server: without it no backup opens.\n"
                ));
                if v["s3"] != Value::Bool(true) {
                    out.push_str("This server has no S3 store: the backups stay on its own disk and are lost with it.\n");
                }
            }
        }
        AdminWhat::AppsBackup(name) => {
            let p = format!("/admin/api/apps/{}/backups", enc(&name));
            let v = c.call("POST", &p).await?;
            out.push_str(&backup_line(&v));
        }
        AdminWhat::AppsBackups(name) => {
            let p = format!("/admin/api/apps/{}/backups", enc(&name));
            let v = c.call("GET", &p).await?;
            let items = v["items"].as_array().cloned().unwrap_or_default();
            out.push_str(&format!(
                "{}\n",
                plural(items.len() as i64, "backup", "backups")
            ));
            for b in &items {
                out.push_str(&backup_line(b));
            }
        }
        AdminWhat::AppsRestore { name, body } => {
            let p = format!("/admin/api/apps/{}/restore", enc(&name));
            let v = c.call_with("POST", &p, Some(body)).await?;
            out.push_str(&format!("The data of {name} is back from the backup.\n"));
            if let Some(k) = v["kept"].as_str() {
                out.push_str(&format!("The data it had before is in {k} for a week.\n"));
            }
            out.push_str(match v["status"].as_str() {
                Some("running") => "The app runs.\n",
                Some("stopped") => "The app is stopped. It may do work again that it did after the backup (send an order, a mail): look first, then start it.\n",
                _ => "The app did not start: see its log.\n",
            });
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(a: &[&str]) -> Result<Cmd, String> {
        parse(&a.iter().map(|s| s.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn help_version_serve_unknown() {
        for a in [&["--help"][..], &["-h"], &["help"], &["admin", "-h"]] {
            assert_eq!(p(a), Ok(Cmd::Help), "{a:?}");
        }
        assert_eq!(p(&["-V"]), Ok(Cmd::Version));
        assert_eq!(p(&[]), Ok(Cmd::Serve { allow_root: false }));
        assert_eq!(p(&["--allow-root"]), Ok(Cmd::Serve { allow_root: true }));
        for a in [
            &["--hepl"][..],
            &["x"],
            &["admin"],
            &["admin", "groups", "list"],
            &["admin", "workspaces", "list", "--dry-run"],
            &["admin", "workspaces", "remove", "a", "--yes"],
        ] {
            assert!(p(a).is_err(), "{a:?}");
        }
    }

    #[test]
    fn admin_commands() {
        match p(&["admin", "workspaces", "remove", "ws_1", "--dry-run"]).unwrap() {
            Cmd::Admin(a) => {
                assert_eq!(a.what, AdminWhat::WorkspacesRemove("ws_1".into()));
                assert!(a.dry_run);
            }
            c => panic!("{c:?}"),
        }
        match p(&["admin", "apps", "move", "travel", "ws_2", "--dry-run"]).unwrap() {
            Cmd::Admin(a) => {
                assert_eq!(
                    a.what,
                    AdminWhat::AppsMove {
                        name: "travel".into(),
                        to: "ws_2".into()
                    }
                );
                assert!(a.dry_run);
            }
            c => panic!("{c:?}"),
        }
        for a in [
            &["admin", "apps", "move", "travel"][..],
            &["admin", "apps", "move"],
        ] {
            assert!(p(a).unwrap_err().contains("workspace id"), "{a:?}");
        }
    }

    #[test]
    fn root_and_lock() {
        assert!(check_root(false, true).is_err());
        assert!(check_root(true, true).is_ok());
        let d = tempfile::tempdir().unwrap();
        let l = lock_data_dir(d.path(), "orch-publish").unwrap();
        assert!(lock_data_dir(d.path(), "orch-publish").is_err());
        drop(l);
        assert!(lock_data_dir(d.path(), "orch-publish").is_ok());
    }

    #[test]
    fn lock_released_while_a_forked_child_still_holds_the_file() {
        // A process spawned by another thread shares the open lock file until it execs (ORCH-3188); a second
        // handle to the same open file stands in for that child, deterministically.
        let d = tempfile::tempdir().unwrap();
        let l = lock_data_dir(d.path(), "orch-publish").unwrap();
        let child_copy = l.0.try_clone().unwrap();
        drop(l);
        assert!(lock_data_dir(d.path(), "orch-publish").is_ok());
        drop(child_copy);
    }

    #[test]
    fn enc_keeps_ids_and_escapes_the_rest() {
        assert_eq!(enc("ws_ab-1"), "ws_ab-1");
        assert_eq!(enc("a/b?c"), "a%2Fb%3Fc");
    }
}
